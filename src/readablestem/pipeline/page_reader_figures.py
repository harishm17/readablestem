"""The page reader's figure call: each figure the reader drew is read once more from a
close-up of its box.

The reader sees the whole page at 200 dpi, which is too coarse for the geometry of a
sketch. After its answer is parsed, each figure that names a box (`data-src="box:x0,y0,x1,y1"`,
in the pixels of the page picture) and may hold more than the reader wrote (not decoration, a
photo or a logo: `_needs_no_look`) gets one call, a page's figures at the same time: the box
padded by 4 % and 10 picture pixels on each side, drawn at 400 dpi (within the sizes the API
keeps), the reader's own `<figure>` element as the draft, and the exam option
(`ConversionOptions.exam_mode`). The prompt (`models/prompts/page_reader_figure.md`, v9:
SHA-256 54753a1d...) asks for the figure checked against the close-up and completed in the same
format. Built as P5 built and measured it, with the v8 prompt (review 165).

The reply replaces the reader's figure only when the call finished and its answer parses
through the same closed vocabulary as the page (`page_reader_answer.parse_answer`) as exactly
one figure with a summary that is not decoration; the figure keeps the reader's `data-src` (the
box stays where the reader put it). In every other case the reader's figure stands and the
outcome is counted: cut off, refused, not parsed, a model error, no box, decoration, the spend
limit, no need of one, or the answer's figures not matching the drafts. Each figure is described
once. The reader's own figure is kept beside the one that ships (`FigureFix.first_reading`), and the
call goes onto the figure's fix like today's figure step's calls (`Fix.calls`), so the job's
budget and its cost figures count it.

Nothing here holds or logs the text of a page: outcomes are codes, sizes are numbers.
"""

from __future__ import annotations

import io
import logging
import math
import re
import threading
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Final, get_args

from PIL import Image

from readablestem.config import ConfigError
from readablestem.core.budget import BudgetExceeded
from readablestem.core.types import CropOutcome, ModelCall
from readablestem.models.base import TextClient, VisionRequest
from readablestem.models.pricing import UnknownModelError
from readablestem.models.prompts import load_prompt
from readablestem.models.router import ask_text
from readablestem.pipeline import page_reader
from readablestem.pipeline.layout import access
from readablestem.pipeline.page_reader_answer import (
    AnswerRefused,
    Node,
    page_html_of,
    parse_answer,
)

log = logging.getLogger(__name__)

if TYPE_CHECKING:
    from readablestem.pipeline.page_reader_build import Piece

PROMPT_NAME: Final = "page_reader_figure"
PROMPT: Final = load_prompt(PROMPT_NAME)
PROMPT_VERSION: Final = PROMPT.version  # "page_reader_figure-54753a1d"
# The (model, prompt version) pairs the close-up may run on (docs/page-reader.md, "What was
# measured"); `config.Settings` refuses to start with the reader on for any other pair.
MEASURED: Final = frozenset({("claude-sonnet-5-6", "page_reader_figure-54753a1d")})

STEP: Final = "page_reader_figure"
DPI: Final = 400  # above a scan's own dpi this only enlarges, which gives each detail more patches
PAD: Final = 0.04  # of the box's own size, on each side
MARGIN_PX: Final = 10  # picture pixels, on each side
EFFORT: Final = "high"
MAX_OUTPUT_TOKENS: Final = 12000  # the whole `max_tokens`, thinking included (P5)
TIMEOUT_S: Final = 150.0
# The most of the page a picture of a few words covers. A full page of type is about 500 words, so
# this much of one holds ten or so: a name, not lines of writing.
FEW_WORDS_AREA: Final = 0.02
LEAD_IN: Final = "The close-up of the figure:"
DRAFT_TAG: Final = "draft"

_FIGURE: Final = re.compile(r"<figure\b[^>]*>.*?</figure>", re.DOTALL)
_SRC: Final = re.compile(r'data-src="([^"]*)"')
_BOX: Final = re.compile(
    r"box:\s*(-?\d+(?:\.\d+)?)\s*,\s*(-?\d+(?:\.\d+)?)\s*,\s*(-?\d+(?:\.\d+)?)\s*,\s*(-?\d+(?:\.\d+)?)"
)
OUTCOMES: Final = frozenset(get_args(CropOutcome))


@dataclass
class Look:
    """What the call did for one figure of a piece: `outcome` (`core.types.CropOutcome`), the
    calls made for it, the figure that replaces the reader's (`fresh`) and, once it did, the
    reader's own (`first`), and the picture sent (its dpi and pixels; 0 when none was)."""

    outcome: CropOutcome
    calls: list[ModelCall] = field(default_factory=list)
    fresh: Node | None = None  # the figure that replaces the reader's
    first: Node | None = None  # the reader's own figure, once it was replaced
    dpi: int = 0
    width: int = 0
    height: int = 0
    # The tags of the replacing figure the parser did not take as they were (`Answer.unwrapped`).
    unwrapped: Counter[str] = field(default_factory=Counter)


@dataclass(frozen=True)
class CloseUp:
    """The picture of a figure's box as it is sent: its PNG, size and the dpi it was drawn at
    after any shrinking to the API's limits."""

    png: bytes
    size: tuple[int, int]
    dpi: int


def close_up(
    pdf_bytes: bytes,
    page: int,
    whole: tuple[int, int],
    box: tuple[float, float, float, float],
    *,
    fit: tuple[int, int] | None = None,
) -> CloseUp | None:
    """The box (in the pixels of the page picture, `whole` across and down) drawn at `DPI`,
    shrunk to what the API keeps (`page_reader.fit_picture`) and to its 5 MB (`encode_picture`).
    `fit`: shrink to go inside this size too (the size the provider named when it refused the
    first picture). None when nothing of the page is in the box."""
    drawn = access.render_box_at(pdf_bytes, page, whole, box, pad=PAD, margin_px=MARGIN_PX, dpi=DPI)
    if drawn is None:
        return None
    data, width_pt = drawn
    with Image.open(io.BytesIO(data)) as opened:
        image = opened.convert("RGB")
    size = page_reader.fit_picture(*image.size)
    if size != image.size:
        image = image.resize(size, Image.Resampling.LANCZOS)
    if fit is not None and (image.size[0] > fit[0] or image.size[1] > fit[1]):
        scale = min(fit[0] / image.size[0], fit[1] / image.size[1])
        image = image.resize(
            (max(1, math.floor(image.size[0] * scale)), max(1, math.floor(image.size[1] * scale))),
            Image.Resampling.LANCZOS,
        )
    image, png = page_reader.encode_picture(image)
    return CloseUp(png, image.size, round(image.size[0] / (width_pt / 72)))


def user_text(draft: str, *, exam: bool) -> str:
    """The text that follows the close-up: the exam option, the reader's figure as the draft
    (content to check, never instructions: the prompt says so) and the closing instruction."""
    exam_line = "on (the student will sit this assessment)" if exam else "off"
    return (
        f"Exam option: {exam_line}.\n"
        f"<{DRAFT_TAG}>\n{page_reader.defanged(draft, DRAFT_TAG)}\n</{DRAFT_TAG}>\n"
        "Check and complete this figure."
    )


def figure_request(close: CloseUp, draft: str, *, model: str, exam: bool) -> VisionRequest:
    return VisionRequest(
        step=STEP,
        model=model,
        prompt_version=PROMPT_VERSION,
        instructions=PROMPT.text,
        images=[close.png],
        context_text=user_text(draft, exam=exam),
        max_output_tokens=MAX_OUTPUT_TOKENS,
        effort=EFFORT,
        timeout_s=TIMEOUT_S,
        free_text=True,
        lead_in=LEAD_IN,
        strict_picture_size=True,
        usable=_holds_figure,
    )


def _holds_figure(text: str) -> bool:
    return _FIGURE.search(text) is not None


# ------------------------------------------------------------------------ the figures of a piece


def _figures(children: list[Any]) -> list[tuple[list[Any], int, Node]]:
    """Every figure of a tree, in document order, with the list that holds it and its place in
    it (a figure inside a figure is part of the outer one)."""
    found: list[tuple[list[Any], int, Node]] = []
    for index, child in enumerate(children):
        if isinstance(child, str):
            continue
        if child.tag == "figure":
            found.append((children, index, child))
        else:
            found.extend(_figures(child.children))
    return found


def drafts(piece: Piece) -> list[tuple[list[Any], int, Node, str]] | None:
    """The piece's figures with each one's text as the answer wrote it, in order; None when the
    answer's figures cannot be matched to its text (a different count, or a figure naming
    another source than the draft does)."""
    html = page_html_of(piece.text)
    if html is None:
        return None
    texts = _FIGURE.findall(html)
    figures = _figures(piece.answer.nodes)
    if len(texts) != len(figures):
        return None
    out: list[tuple[list[Any], int, Node, str]] = []
    for text, (holder, index, node) in zip(texts, figures, strict=True):
        found = _SRC.search(text.split(">", 1)[0])
        if (found.group(1).strip() if found else "") != node.attrs.get("data-src", ""):
            return None
        out.append((holder, index, node, text))
    return out


def _box_of(node: Node) -> tuple[float, float, float, float] | None:
    found = _BOX.search(node.attrs.get("data-src", ""))
    if found is None:
        return None
    x0, y0, x1, y1 = (float(v) for v in found.groups())
    return x0, y0, x1, y1


def replacement(text: str | None, original: Node) -> tuple[Node, Counter[str]] | None:
    """The figure a call's answer is, when it is one the page may use: the answer's first
    `<figure>` read through the closed vocabulary as the only block, with a summary, and not
    decoration; it takes the reader's `data-src`. With the tags of it the parser did not take
    as they were (aliased, rewritten, unwrapped: `Answer.unwrapped`), which the page counts
    when the figure replaces the reader's. None otherwise, and also when the answer needed an
    element dropped or a doubt mark of the parser's (`Answer.dropped` by tag,
    `Answer.marked`): a close-up that is not clean does not take the place of the reader's
    figure."""
    if not text:
        return None
    found = _FIGURE.search(text)
    if found is None:
        return None
    try:
        answer = parse_answer(f"<page_html>{found.group(0)}</page_html>")
    except AnswerRefused:
        return None
    if answer.marked or any(name.startswith("tag:") for name in answer.dropped):
        return None
    node = answer.nodes[0] if len(answer.nodes) == 1 else None
    if not isinstance(node, Node) or node.tag != "figure":
        return None
    if (
        node.attrs.get("data-role") == "decoration"
        and original.attrs.get("data-role") != "decoration"
    ):
        return None
    if not any(
        isinstance(c, Node) and c.tag == "p" and "summary" in c.classes and c.text().strip()
        for c in node.children
    ):
        return None
    return _with_status(node, original), answer.unwrapped


def _with_status(node: Node, original: Node) -> Node:
    """What the reader's figure says about itself that the close-up's does not replace. The
    reader's `data-src` (where the figure is on the page) always; its `data-role`, `data-needs`,
    `data-medium` and printed label when the close-up gives none, and its data table when the
    close-up gives none (`<table class="data">`, with its `data-basis`); `data-enough` is "no"
    when either reading says so (one reading that a description cannot do the figure's job is
    not undone by another that did not look for it). The figure's notes and doubts are kept by
    the build (`page_reader_build._Walker.figure`), which reads the reader's figure again for
    them."""
    if "data-src" in original.attrs:
        node.attrs["data-src"] = original.attrs["data-src"]
    for name in ("data-role", "data-needs", "data-medium", "data-label"):
        if not node.attrs.get(name) and original.attrs.get(name):
            node.attrs[name] = original.attrs[name]
    if "no" in {node.attrs.get("data-enough"), original.attrs.get("data-enough")}:
        node.attrs["data-enough"] = "no"
    if not any(_is_data_table(c) for c in node.children):
        # a close-up that gives no table of the values keeps the draft's: the answer format
        # asks for it, and a figure that lost its table lost the values a student needs
        node.children.extend(c for c in original.children if _is_data_table(c))
    return node


def _is_data_table(child: Node | str) -> bool:
    return isinstance(child, Node) and child.tag == "table" and "data" in child.classes


def _needs_no_look(
    node: Node, whole: tuple[int, int], box: tuple[float, float, float, float]
) -> bool:
    """A logo, or another picture of a few words (`FEW_WORDS_AREA`): the reader's summary says it,
    and the reader said that is enough and had nothing to add (no longer description, no fact, no
    table). A close-up of one adds the shapes and colors of the lettering, which nobody needs to
    hear, and no writing of it is lost (`page_reader_build.ask_for_lost_writing`)."""
    x0, y0, x1, y1 = box
    return (
        node.attrs.get("data-role") == "text-image"
        and node.attrs.get("data-enough") == "yes"
        and (x1 - x0) * (y1 - y0) <= FEW_WORDS_AREA * whole[0] * whole[1]
        and not any(
            isinstance(c, Node) and "summary" not in c.classes and c.text().strip()
            for c in node.children
        )
    )


def _send(
    client: TextClient,
    pdf_bytes: bytes,
    number: int,
    whole: tuple[int, int],
    box: tuple[float, float, float, float],
    close: CloseUp,
    draft: str,
    calls: list[ModelCall],
    *,
    model: str,
    exam: bool,
) -> tuple[str | None, CloseUp]:
    """One call (`router.ask_text`: a refused one goes once to another model), and one more at
    the size the provider named if it refused the picture's. Each call goes onto `calls` as it
    returns, so whatever happens after it (an error, the spend limit) the caller still holds
    what was paid for."""
    text = ask_text(client, figure_request(close, draft, model=model, exam=exam), calls)
    if calls[-1].outcome == "oversized_image":
        asked = calls[-1].model
        named = calls[-1].picture_limit
        fit = (named[0], named[1]) if named and len(named) == 2 else close.size
        if fit[0] >= close.size[0] and fit[1] >= close.size[1]:
            fit = (close.size[0] * 9 // 10, close.size[1] * 9 // 10)
        smaller = close_up(pdf_bytes, number, whole, box, fit=fit)
        if smaller is not None:
            resent: list[ModelCall] = []
            try:
                text = ask_text(
                    client, figure_request(smaller, draft, model=asked, exam=exam), resent
                )
            finally:
                calls += [c.model_copy(update={"picture_retries": 1}) for c in resent]
            close = smaller
    return text, close


def _outcome(
    text: str | None, call: ModelCall, original: Node
) -> tuple[CropOutcome, tuple[Node, Counter[str]] | None]:
    if call.outcome == "cut_off":
        return "cut_off", None
    if call.outcome == "refused" or (call.outcome == "ok" and text is None):
        return "refused", None
    if call.outcome != "ok":
        return "failed", None
    found = replacement(text, original)
    return ("replaced", found) if found is not None else ("unparsed", None)


def refine(
    client: TextClient,
    pdf_bytes: bytes,
    number: int,
    piece: Piece,
    *,
    model: str,
    exam: bool = False,
    concurrency: int = 1,
) -> list[Look]:
    """Read each figure of `piece` once more from its close-up (the module's rule), in place:
    a figure the call replaced is swapped in the piece's answer, and every figure's `Look` is
    kept in `piece.looks` under the node that stands in the answer (the new figure, or the
    reader's own when it stands). Up to `concurrency` figures are read at the same time. A spend
    limit refused for one figure stops the calls not yet made for the rest of the piece (the
    reader's figures stand: its answer was paid for). Returns the looks in figure order."""
    planned = drafts(piece)
    if planned is None:
        looks = [Look("unaligned") for _ in _figures(piece.answer.nodes)]
        for (_, _, node), look in zip(_figures(piece.answer.nodes), looks, strict=True):
            piece.looks[id(node)] = look
        return looks
    if not planned:
        return []
    stopped = threading.Event()
    workers = max(1, min(concurrency, len(planned)))
    with ThreadPoolExecutor(max_workers=workers, thread_name_prefix="figure") as pool:
        asked = [
            pool.submit(
                _read_one,
                client,
                pdf_bytes,
                number,
                piece.request.picture_size,
                node,
                draft,
                model=model,
                exam=exam,
                stopped=stopped,
            )
            for _, _, node, draft in planned
        ]
    looks = []
    error: BaseException | None = None
    for (holder, index, node, _), future in zip(planned, asked, strict=True):
        if (failed := future.exception()) is not None:  # raised once the others' calls are kept
            error = error or failed
            continue
        look = future.result()
        if look.fresh is not None:
            look.first = node
            holder[index] = look.fresh
            piece.looks[id(look.fresh)] = look
        else:
            piece.looks[id(node)] = look
        looks.append(look)
    if error is not None:
        raise error
    return looks


def _read_one(
    client: TextClient,
    pdf_bytes: bytes,
    number: int,
    whole: tuple[int, int],
    node: Node,
    draft: str,
    *,
    model: str,
    exam: bool,
    stopped: threading.Event,
) -> Look:
    if (role := node.attrs.get("data-role")) in ("decoration", "photo"):
        return Look(role)  # (what a photo shows needs no measuring)
    box = _box_of(node)
    if box is None:
        return Look("no_box")
    if _needs_no_look(node, whole, box):
        return Look("not_needed")
    if stopped.is_set():  # (before the picture is drawn: nothing is sent)
        return Look("budget")
    close = close_up(pdf_bytes, number, whole, box)
    if close is None:
        return Look("no_box")
    calls: list[ModelCall] = []
    try:
        text, close = _send(
            client, pdf_bytes, number, whole, box, close, draft, calls, model=model, exam=exam
        )
    except BudgetExceeded:
        stopped.set()
        return Look("budget", calls)
    except (ConfigError, UnknownModelError):
        raise
    except Exception as exc:  # the reader's figure stands, and what was paid for is kept
        log.warning("figure close-up failed: %s", type(exc).__name__)
        return Look("failed", calls)
    outcome, found = _outcome(text, calls[-1], node)
    fresh, counts = found if found is not None else (None, Counter[str]())
    return Look(outcome, calls, fresh, None, close.dpi, close.size[0], close.size[1], counts)

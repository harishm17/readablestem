"""The page reader's figure call: each figure the reader drew is read once more from a
close-up of its box.

The reader sees the whole page at 200 dpi, which is too coarse for the geometry of a
sketch. After its answer is parsed, each figure that is not decoration and names a box
(`data-src="box:x0,y0,x1,y1"`, in the pixels of the page picture) gets one call: the box
padded by 4 % and 10 picture pixels on each side, and further on each side whose border holds
ink (`ink_growth`), drawn at 400 dpi (within the sizes the API keeps), the reader's own `<figure>` element as the draft, and the exam option
(`ConversionOptions.exam_mode`). The prompt (`models/prompts/page_reader_figure.md`, frozen:
`PROMPT_SHA10`) asks for the figure checked against the close-up and completed in the same
format. Built as P5 built and measured it; none of P6's changes to it are in.

The reply replaces the reader's figure only when the call finished and its answer parses
through the same closed vocabulary as the page (`page_reader_answer.parse_answer`) as exactly
one figure with a summary that is not decoration; the figure keeps the reader's `data-src` (the
box stays where the reader put it). In every other case the reader's figure stands and the
outcome is counted: cut off, refused, not parsed, a model error, no box, decoration, the spend
limit, or the answer's figures not matching the drafts. Each figure is described once. The
reader's own figure is kept beside the one that ships (`FigureFix.first_reading`), and the
call goes onto the figure's fix like today's figure step's calls (`Fix.calls`), so the job's
budget and its cost figures count it.

Nothing here holds or logs the text of a page: outcomes are codes, sizes are numbers.
"""

from __future__ import annotations

import io
import logging
import math
import re
from collections import Counter
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Final, get_args

import numpy as np
from PIL import Image

from readablestem.config import ConfigError
from readablestem.core.budget import BudgetExceeded
from readablestem.core.types import CropOutcome, ModelCall
from readablestem.models.base import TextClient, VisionRequest
from readablestem.models.pricing import UnknownModelError
from readablestem.models.prompts import load_prompt
from readablestem.models.router import FallbackBudgetExceeded, calls_made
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
PROMPT_VERSION: Final = PROMPT.version  # "page_reader_figure-ae32c3ab"
# The first 10 hex digits of the SHA-256 of the prompt text P5 ran (`FIGURE_SYSTEM`).
PROMPT_SHA10: Final = "ae32c3ab47"
# The (model, prompt version) pairs the close-up was measured on (P5, S4: Sonnet 5.5, this
# prompt); `config.Settings` refuses to start with the reader on for any other pair.
MEASURED: Final = frozenset({("claude-sonnet-5-5", "page_reader_figure-ae32c3ab")})

STEP: Final = "page_reader_figure"
DPI: Final = 400  # above a scan's own dpi this only enlarges, which gives each detail more patches
PAD: Final = 0.04  # of the box's own size, on each side
MARGIN_PX: Final = 10  # picture pixels, on each side
# The crop grows past that on a side whose outer band holds ink (a label cut by the picture's
# edge, M10: 4 of 9 crops), a side at a time, until its band is clear. Every number is in pixels
# of the 200 dpi page picture the reader saw (`whole`), and the ink is found in that picture's
# resolution, not the 400 dpi close-up's:
INK_DARK: Final = 70  # a pixel is ink when it is this much darker than the paper (the median)
INK_BAND_PX: Final = 2  # the band along a side's edge that is looked at
INK_RUN_PX: Final = 4  # a run of ink along the band at least this long is ink on the side
GROW_STEP_PX: Final = 4  # how far a side moves at a time
GROW_LIMIT: Final = 1.0  # at most this many box widths (heights) of extra room on a side
EFFORT: Final = "high"
MAX_OUTPUT_TOKENS: Final = 6000  # the whole `max_tokens`, thinking included (P5)
TIMEOUT_S: Final = 150.0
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
    # How far each side (left, top, right, bottom) grew past the padded box, in page-picture
    # pixels (`ink_growth`); sent again with the same value when the picture is redrawn smaller.
    grow: tuple[float, float, float, float] = (0.0, 0.0, 0.0, 0.0)


def _longest_run(flags: Any) -> int:
    best = run = 0
    for flag in flags:
        run = run + 1 if flag else 0
        best = max(best, run)
    return best


def ink_growth(
    pdf_bytes: bytes,
    page: int,
    whole: tuple[int, int],
    box: tuple[float, float, float, float],
) -> tuple[float, float, float, float]:
    """How far each side of the crop (left, top, right, bottom) must grow, in page-picture
    pixels, for its outer band to hold no ink. The crop starts as the padded box (`PAD`,
    `MARGIN_PX`); a side whose band (`INK_BAND_PX` wide, along the crop's edge) holds a run of
    `INK_RUN_PX` ink pixels moves out `GROW_STEP_PX`, a side at a time, and stops at the first
    clear band, at `GROW_LIMIT` box widths (heights) of extra room, or at the page's edge. Ink
    that never clears (the figure runs into text) stops at the limit. One 200 dpi grayscale
    picture of the largest crop is drawn and looked at; nothing is drawn at the close-up's dpi."""
    x0, y0, x1, y1 = box
    bw, bh = x1 - x0, y1 - y0
    mx, my = bw * PAD + MARGIN_PX, bh * PAD + MARGIN_PX
    width, height = whole
    reach = (bw * GROW_LIMIT, bh * GROW_LIMIT, bw * GROW_LIMIT, bh * GROW_LIMIT)
    probe = (
        max(0.0, x0 - mx - reach[0]),
        max(0.0, y0 - my - reach[1]),
        min(float(width), x1 + mx + reach[2]),
        min(float(height), y1 + my + reach[3]),
    )
    drawn = access.render_box_at(
        pdf_bytes, page, whole, probe, pad=0.0, margin_px=0.0, dpi=page_reader.DPI
    )
    if drawn is None:
        return (0.0, 0.0, 0.0, 0.0)
    with Image.open(io.BytesIO(drawn[0])) as opened:
        gray = np.asarray(opened.convert("L"), dtype=np.int16)
    rows, cols = gray.shape
    kx, ky = cols / max(probe[2] - probe[0], 1e-6), rows / max(probe[3] - probe[1], 1e-6)
    dark = gray < int(np.median(gray)) - INK_DARK
    # the crop's edges in this picture: left, top, right, bottom (as indices, cut to the picture)
    edge = [
        round((x0 - mx - probe[0]) * kx),
        round((y0 - my - probe[1]) * ky),
        round((x1 + mx - probe[0]) * kx),
        round((y1 + my - probe[1]) * ky),
    ]
    edge = [min(max(e, 0), limit) for e, limit in zip(edge, (cols, rows, cols, rows), strict=True)]
    start = list(edge)
    band = INK_BAND_PX
    step = GROW_STEP_PX

    def inked(side: int) -> bool:
        left, top, right, bottom = edge
        if right - left < 1 or bottom - top < 1:
            return False
        if side == 0:
            strip = dark[top:bottom, left : left + band].any(axis=1)
        elif side == 2:
            strip = dark[top:bottom, max(right - band, 0) : right].any(axis=1)
        elif side == 1:
            strip = dark[top : top + band, left:right].any(axis=0)
        else:
            strip = dark[max(bottom - band, 0) : bottom, left:right].any(axis=0)
        return _longest_run(strip) >= INK_RUN_PX

    limits = (
        (0, -1, reach[0] * kx),
        (1, -1, reach[1] * ky),
        (2, 1, reach[2] * kx),
        (3, 1, reach[3] * ky),
    )
    for _ in range(4 * math.ceil(max(cols, rows) / step)):
        moved = False
        for side, sign, extra in limits:
            bound = (0, 0, cols, rows)[side]
            room = min(extra - abs(edge[side] - start[side]), abs(edge[side] - bound))
            if room < 1 or not inked(side):
                continue
            edge[side] += sign * round(min(step, room))
            moved = True
        if not moved:
            break
    scale = (kx, ky, kx, ky)
    return tuple(abs(e - s) / k for e, s, k in zip(edge, start, scale, strict=True))  # type: ignore[return-value]


def close_up(
    pdf_bytes: bytes,
    page: int,
    whole: tuple[int, int],
    box: tuple[float, float, float, float],
    *,
    fit: tuple[int, int] | None = None,
    grow: tuple[float, float, float, float] | None = None,
) -> CloseUp | None:
    """The box (in the pixels of the page picture, `whole` across and down) drawn at `DPI`,
    padded (`PAD`, `MARGIN_PX`) and grown on each side whose border holds ink (`ink_growth`;
    `grow`: the growth a first picture of this box had, kept when it is drawn smaller), shrunk
    to what the API keeps (`page_reader.fit_picture`) and to its 5 MB (`encode_picture`).
    `fit`: shrink to go inside this size too (the size the provider named when it refused the
    first picture). None when nothing of the page is in the box."""
    if grow is None:
        grow = ink_growth(pdf_bytes, page, whole, box)
    drawn = access.render_box_at(
        pdf_bytes, page, whole, box, pad=PAD, margin_px=MARGIN_PX, dpi=DPI, grow=grow
    )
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
    return CloseUp(png, image.size, round(image.size[0] / (width_pt / 72)), grow)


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
    )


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


def _box_of(node: Node, offset_y: int) -> tuple[float, float, float, float] | None:
    found = _BOX.search(node.attrs.get("data-src", ""))
    if found is None:
        return None
    x0, y0, x1, y1 = (float(v) for v in found.groups())
    return x0, y0 + offset_y, x1, y1 + offset_y


def replacement(text: str | None, original: Node) -> tuple[Node, Counter[str]] | None:
    """The figure a call's answer is, when it is one the page may use: the answer's first
    `<figure>` read through the closed vocabulary as the only block, with a summary, and not
    decoration; it takes the reader's `data-src`. With the tags of it the parser did not take
    as they were (aliased, rewritten, unwrapped: `Answer.unwrapped`), which the page counts when
    the figure replaces the reader's. None otherwise, and also when the answer needed an element
    dropped or a doubt mark of the parser's (`Answer.dropped` by tag, `Answer.marked`): a
    close-up that is not clean does not take the place of the reader's figure."""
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
    if len(answer.nodes) != 1 or answer.nodes[0].tag != "figure":
        return None
    node = answer.nodes[0]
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
    reader's `data-src` (where the figure is on the page) always; its `data-role`, `data-needs`
    and `data-medium` when the close-up gives none; `data-enough` is "no" when either reading
    says so (one reading that a description cannot do the figure's job is not undone by
    another that did not look for it). The figure's notes and doubts are kept by the build
    (`page_reader_build._Walker.figure`), which reads the reader's figure again for them."""
    if "data-src" in original.attrs:
        node.attrs["data-src"] = original.attrs["data-src"]
    for name in ("data-role", "data-needs", "data-medium"):
        if not node.attrs.get(name) and original.attrs.get(name):
            node.attrs[name] = original.attrs[name]
    if "no" in {node.attrs.get("data-enough"), original.attrs.get("data-enough")}:
        node.attrs["data-enough"] = "no"
    return node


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
    """One call, and one more at the size the provider named if it refused the picture's.
    Each call goes onto `calls` as it returns, so whatever happens after it (an error, the
    spend limit) the caller still holds what was paid for."""
    text, call = client.run_text(figure_request(close, draft, model=model, exam=exam))
    calls.append(call)
    if call.outcome == "oversized_image":
        named = call.picture_limit
        fit = (named[0], named[1]) if named and len(named) == 2 else close.size
        if fit[0] >= close.size[0] and fit[1] >= close.size[1]:
            fit = (close.size[0] * 9 // 10, close.size[1] * 9 // 10)
        smaller = close_up(pdf_bytes, number, whole, box, fit=fit, grow=close.grow)
        if smaller is not None:
            try:
                text, again = client.run_text(
                    figure_request(smaller, draft, model=model, exam=exam)
                )
            except BudgetExceeded as exc:
                raise FallbackBudgetExceeded(exc, list(calls)) from exc
            calls.append(again.model_copy(update={"picture_retries": 1}))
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
) -> list[Look]:
    """Read each figure of `piece` once more from its close-up (the module's rule), in place:
    a figure the call replaced is swapped in the piece's answer, and every figure's `Look` is
    kept in `piece.looks` under the node that stands in the answer (the new figure, or the
    reader's own when it stands). A spend limit refused for one figure stops the calls for the
    rest of the piece (the reader's figures stand: its answer was paid for). Returns the looks
    in figure order."""
    planned = drafts(piece)
    if planned is None:
        looks = [Look("unaligned") for _ in _figures(piece.answer.nodes)]
        for (_, _, node), look in zip(_figures(piece.answer.nodes), looks, strict=True):
            piece.looks[id(node)] = look
        return looks
    looks = []
    stopped = False
    for holder, index, node, draft in planned:
        look = _read_one(
            client, pdf_bytes, number, piece, node, draft, model=model, exam=exam, stopped=stopped
        )
        stopped = stopped or look.outcome == "budget"
        if look.fresh is not None:
            look.first = node
            holder[index] = look.fresh
            piece.looks[id(look.fresh)] = look
        else:
            piece.looks[id(node)] = look
        looks.append(look)
    return looks


def _read_one(
    client: TextClient,
    pdf_bytes: bytes,
    number: int,
    piece: Piece,
    node: Node,
    draft: str,
    *,
    model: str,
    exam: bool,
    stopped: bool,
) -> Look:
    if node.attrs.get("data-role") == "decoration":
        return Look("decoration")
    if stopped:  # (before the picture is drawn: nothing is sent)
        return Look("budget")
    box = _box_of(node, piece.request.offset_y)
    if box is None:
        return Look("no_box")
    whole = piece.request.whole_size
    close = close_up(pdf_bytes, number, whole, box)
    if close is None:
        return Look("no_box")
    calls: list[ModelCall] = []
    try:
        text, close = _send(
            client, pdf_bytes, number, whole, box, close, draft, calls, model=model, exam=exam
        )
    except BudgetExceeded as exc:
        return Look("budget", calls_made(exc))
    except (ConfigError, UnknownModelError):
        raise
    except Exception as exc:  # the reader's figure stands, and what was paid for is kept
        log.warning("figure close-up failed: %s", type(exc).__name__)
        return Look("failed", calls)
    outcome, found = _outcome(text, calls[-1], node)
    fresh, counts = found if found is not None else (None, Counter())
    return Look(outcome, calls, fresh, None, close.dpi, close.size[0], close.size[1], counts)

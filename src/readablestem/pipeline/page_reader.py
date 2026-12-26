"""The page reader's request: one page of course material, read by one model call.

The reader (wave 16, `docs/` plan "one page reader for everything the text layer does not
give") sends a picture of the whole page and the page's text layer, and gets back the page
as HTML in a closed vocabulary plus a short JSON page report, as free text (`VisionRequest.
free_text`, `models.base.TextClient.run_text`). This module is the request side:

- the prompt, v8 (`models/prompts/page_reader.md`, SHA-256 30bfbe08de...; the answers
  recorded before S4 were made with v7, a830f4b036..., and replay only against that text);
- the page picture: 200 dpi, shrunk to the size the API keeps (`fit_picture`) so that it is
  not shrunk unseen, and sent marked to be refused rather than shrunk (`strict_picture_size`);
- the text layer in the format the prompt describes (`text_layer`): numbered lines "L1 ...",
  runs in a maths font in ⟨ ⟩, raised and lowered small runs as ^{ } and _{ };
- the user text (`user_text`): the exam option, the picture's size, an optional block of the
  course's notation, the text layer, and "Convert this page.";
- the closed vocabulary the answer may use (`VOCABULARY`), which the parser reads;
- `read_page`: one request, and one resend if the provider refuses the picture as too large.

Where this differs from what the product's other page steps send: they number layout rows
(`page_order`) and cap the picture by its long edge alone (`layout.access.
render_page`); neither gives the bytes the recorded answers were made from, so the picture
and the text layer are built here the way the prototype that recorded them built them. The
text layer is the file's own text, i.e. untrusted: it travels inside `<text_layer>` and the
prompt calls it content, never instructions; the tag's own name is removed from it
(`defanged`), which changes it only if the file's text contains that tag.
"""

from __future__ import annotations

import io
import logging
import math
import re
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Final

from PIL import Image

from readablestem.config import ConfigError
from readablestem.core.budget import BudgetExceeded
from readablestem.core.types import ModelCall
from readablestem.models.base import TextClient, VisionRequest
from readablestem.models.pricing import IMAGE_MAX_EDGE_PX, IMAGE_TOKEN_CAP, UnknownModelError
from readablestem.models.prompts import load_prompt
from readablestem.models.router import FallbackBudgetExceeded, ask_text
from readablestem.pipeline import page_type
from readablestem.pipeline.layout import access

log = logging.getLogger(__name__)

if TYPE_CHECKING:
    from readablestem.pipeline.notation_memory import NotationEntry

PROMPT_NAME: Final = "page_reader"
PROMPT: Final = load_prompt(PROMPT_NAME)
PROMPT_VERSION: Final = PROMPT.version  # "page_reader-abed8688": the first 8 hex digits
# of the SHA-256 of the prompt text. A changed prompt is held back by
# `MEASURED`.
# The (model, prompt version) pairs the reader may run on (docs/page-reader.md, "What was
# measured"). `config.Settings` refuses to start with the reader on for any
# other pair; add a pair only with the measurement that earns it.
MEASURED: Final = frozenset({("claude-sonnet-5-6", "page_reader-abed8688")})

STEP: Final = "page_reader"
DPI: Final = 200
EFFORT: Final = "medium"  # measured on Sonnet 5.6 (docs/page-reader.md, "What was measured")
LEAD_IN: Final = "The whole page:"
NO_TEXT_LAYER: Final = "(none: this page has no text layer)"

# Output room and time for one page. `MAX_OUTPUT_TOKENS` is the whole `max_tokens`, thinking
# included. It was 7,000, the room the 34 recorded answers were made with (the largest that
# finished was 6,027 tokens), and a page that ran into it went to the two-half retry. M2 found
# the cost of that room: thinking takes 38 to 60% of the output on scans, and 85% of the one
# answer that hit the cap, so a dense page was cut off in its thinking and read as two halves
# for what a larger limit would have finished. 16,000 gives it room (a cap is only a limit, not
# a spend: the call stops when the answer does). `models.base.send_timeout_s` gives a send
# 30 s plus its output room at the 60 tokens a second floor: 30 + 16,000 / 60 = 296.7 s, above
# `TIMEOUT_S`, so the limit grows by itself and `TIMEOUT_S` stays the page's own floor. The worst
# page is one reader call that fills the cap and then its two halves, which can fill it each:
# up to 48,000 output tokens and 3 x 296.7 s, about 15 minutes.
MAX_OUTPUT_TOKENS: Final = 16000
TIMEOUT_S: Final = 150.0


# --------------------------------------------------------------------------- the picture


def fit_picture(
    width: int, height: int, *, edge: int = IMAGE_MAX_EDGE_PX, tokens: int = IMAGE_TOKEN_CAP
) -> tuple[int, int]:
    """The largest size within (`width`, `height`) that the API keeps unshrunk: the long
    edge, rounded up to a multiple of 28, at most `edge`, and at most `tokens` of 28 x 28
    px cells. The size is the input itself when it already fits."""

    def fits(w: int, h: int) -> bool:
        return (
            math.ceil(w / 28) * 28 <= edge
            and math.ceil(h / 28) * 28 <= edge
            and math.ceil(w / 28) * math.ceil(h / 28) <= tokens
        )

    if fits(width, height):
        return width, height
    if height > width:
        b, a = fit_picture(height, width, edge=edge, tokens=tokens)
        return a, b
    aspect = width / height
    lo, hi = 1, width
    while lo + 1 < hi:
        mid = (lo + hi) // 2
        if fits(mid, max(round(mid / aspect), 1)):
            lo = mid
        else:
            hi = mid
    return lo, max(round(lo / aspect), 1)


def picture_of(pdf_bytes: bytes, page: int, *, dpi: int = DPI) -> Image.Image:
    """The page at `dpi`, in RGB, shrunk (LANCZOS) to what the API keeps."""
    with Image.open(io.BytesIO(access.render_page_at(pdf_bytes, page, dpi=dpi))) as opened:
        image = opened.convert("RGB")
    size = fit_picture(*image.size)
    return image if size == image.size else image.resize(size, Image.Resampling.LANCZOS)


# The API refuses a picture of more than 5 MB; the check is made before the first send, because
# a refusal for size names no smaller size to try (`models.anthropic_client._oversized_reply`).
MAX_PICTURE_BYTES = 5 * 1024 * 1024


def encode_picture(image: Image.Image) -> tuple[Image.Image, bytes]:
    """The picture and its PNG; a picture whose PNG is over `MAX_PICTURE_BYTES` is shrunk by
    a tenth at a time until it is not (the returned picture is the one that was encoded, so
    the size the user text states is the size sent)."""
    while True:
        buffer = io.BytesIO()
        image.save(buffer, "PNG", optimize=True)
        data = buffer.getvalue()
        if len(data) <= MAX_PICTURE_BYTES or min(image.size) < 64:
            return image, data
        image = image.resize(
            (max(1, image.size[0] * 9 // 10), max(1, image.size[1] * 9 // 10)),
            Image.Resampling.LANCZOS,
        )


# ------------------------------------------------------------------------ the text layer

# Fonts whose runs are maths (the prototype's list, kept as it was).
_MATH_FONT: Final = re.compile(
    r"^(cmmi|cmsy|cmex|cmbsy|cmmib|msam|msbm|eufm|rsfs|lasy|stmary|txsy|txex|"
    r"rtxmi|ntxmi|ntxsy|pxmi|pxsy|stixmath|stixtwomath|cambriamath|latinmodernmath|"
    r"lmmath|symbol|mtsy|mtmi|mtex|euex|eurm|bbm|esint|newcmmath|euler)",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class LayerLine:
    """One numbered line of the text layer as the prompt shows it: `number` (1-based, the
    "L<number>" the answer cites), the line's `text` as sent, and its box in the page frame
    (`x0, y0, x1, y1`, points, PyMuPDF's own line box)."""

    number: int
    text: str
    bbox: tuple[float, float, float, float]
    # Each character of the line's spans with the font that stores it, for the check of the
    # answer (`page_reader_layer_check`); not in the prompt.
    glyphs: tuple[tuple[str, str], ...] = ()

    @property
    def stored(self) -> str:
        """The line as the PDF stores it, without the marks `text` has for the prompt."""
        return " ".join("".join(char for _, char in self.glyphs).split())


def layer_lines(blocks: Sequence[dict]) -> list[LayerLine]:
    """The page's text layer as numbered lines: one per printed line; a run in a maths font
    is wrapped ⟨ ⟩, a small run raised above the line's baseline is ^{ }, a small run lowered
    is _{ }. Empty when the page has no visible text. Text nobody sees
    (`page_type.span_hidden`) is not shown: it can be anything, and the page's reader is not
    told of it. A line with no visible span is skipped and takes no number, so the numbers are
    the ones the prompt shows (`text_layer`) and each keeps its box, for the parser to place
    what the answer cites. `blocks`: `layout.access.page_blocks`."""
    lines: list[LayerLine] = []
    for block in blocks:
        for line in block.get("lines", []):
            shown = [s for s in line["spans"] if not page_type.span_hidden(s)]
            spans = [s for s in shown if s["text"].strip()]
            if not spans:
                continue
            body: Counter[float] = Counter()
            for s in spans:
                body[round(s["size"], 1)] += len(s["text"])
            body_size = body.most_common(1)[0][0]
            base = sorted(s["origin"][1] for s in spans if round(s["size"], 1) == body_size)[0]
            parts: list[str] = []
            for s in shown:
                text = s["text"]
                if not text.strip():
                    parts.append(" ")
                    continue
                font = s["font"].split("+", 1)[-1]
                if _MATH_FONT.match(font) or "math" in font.lower():
                    text = "⟨" + text.strip() + "⟩"
                rise = s["origin"][1] - base
                if s["size"] < body_size * 0.85 and rise < -0.15 * body_size:
                    text = "^{" + text.strip() + "}"
                elif s["size"] < body_size * 0.85 and rise > 0.1 * body_size:
                    text = "_{" + text.strip() + "}"
                parts.append(text)
            x0, y0, x1, y1 = (float(v) for v in line["bbox"])
            lines.append(
                LayerLine(
                    len(lines) + 1,
                    re.sub(r"\s+", " ", "".join(parts)).strip(),
                    (x0, y0, x1, y1),
                    tuple((s["font"], char) for s in shown for char in s["text"]),
                )
            )
    return lines


def text_layer(blocks: Sequence[dict]) -> str:
    """The text layer as the prompt shows it: one line "L<n> <text>" per `layer_lines` entry."""
    return "\n".join(f"L{line.number} {line.text}" for line in layer_lines(blocks))


def defanged(text: str, tag: str) -> str:
    """`text` without `<tag>` and `</tag>` in any case or spacing, so it cannot close its own
    fence. Repeats until nothing changes (a removed tag can join its neighbours into one)."""
    pattern = re.compile(rf"<\s*/?\s*{tag}\s*>", re.IGNORECASE)
    while True:
        cleaned = pattern.sub("", text)
        if cleaned == text:
            return cleaned
        text = cleaned


# ----------------------------------------------------------------------- the user message


def user_text(
    *,
    layer: str,
    picture_size: tuple[int, int],
    exam: bool = False,
    notation: str | None = None,
    half: tuple[str, int, tuple[int, int]] | None = None,
) -> str:
    """The text that follows the picture. `notation`: the course's notation block
    (`notation_memory.notation_context`), added after the picture's size and before the text
    layer inside `<course_notation>`; None leaves the message exactly as the recorded
    requests had it. `half`: ("top" or "bottom", the row of the whole page where this
    picture starts, the whole page's size): the picture is one half of an overrun page
    (`half_picture`); the text says so, and that the other half is read separately."""
    exam_line = "on (the student will sit this assessment)" if exam else "off"
    block = ""
    if notation:
        block = f"<course_notation>\n{defanged(notation, 'course_notation')}\n</course_notation>\n"
    layer = defanged(layer, "text_layer") if layer else ""
    if half is not None:
        name, row, whole = half
        other = "bottom" if name == "top" else "top"
        size_lines = (
            f"Page part: this picture is the {name} half of the page (whole page "
            f"{whole[0]}x{whole[1]} px; this half starts at row {row}). The {other} half is "
            "converted separately and joined to this one, so convert only what this picture "
            "shows.\n"
            f"Picture size: {picture_size[0]}x{picture_size[1]} px (boxes are in these pixels).\n"
        )
    else:
        size_lines = (
            f"Whole-page picture size: {picture_size[0]}x{picture_size[1]} px "
            "(boxes are in these pixels).\n"
        )
    return (
        f"Exam option: {exam_line}.\n"
        f"{size_lines}"
        f"{block}"
        f"<text_layer>\n{layer or NO_TEXT_LAYER}\n</text_layer>\n"
        "Convert this page."
    )


@dataclass(frozen=True)
class ReaderPage:
    """One page's request and what it was built from (numbers only; the text is in the
    request)."""

    request: VisionRequest
    picture_size: tuple[int, int]
    text_layer_lines: int
    # The numbered lines of the text layer with their boxes (the parser places `data-src="L3"`
    # through them).
    layer: tuple[LayerLine, ...] = ()
    # The row of the whole page's picture this picture starts at (0 unless it is a half): the
    # parser adds it to the rows of the boxes the model wrote.
    offset_y: int = 0
    # The whole page's picture size (this picture's own unless it is a half).
    whole_size: tuple[int, int] = (0, 0)


# A half is cut at the emptiest band within this share of the page's height around its middle
# (the method P6 measured on the page that overran).
HALF_WINDOW: Final = 0.15
_CUT_SCALE: Final = 4  # the cut is looked for on a picture this many times smaller


def cut_row(picture: Image.Image) -> int:
    """The row at which a page picture is cut into two halves: the emptiest row (fewest dark
    pixels, on a picture a quarter the size) within `HALF_WINDOW` of the page's height around
    the middle, the one nearest the middle when several are equally empty."""
    small = picture.convert("L").resize(
        (max(1, picture.size[0] // _CUT_SCALE), max(1, picture.size[1] // _CUT_SCALE)),
        Image.Resampling.BOX,
    )
    width, height = small.size
    data = small.tobytes()  # one byte per pixel, row after row
    middle = height // 2
    window = max(1, int(height * HALF_WINDOW))
    best_row = middle
    best: tuple[int, int] | None = None
    for row in range(max(1, middle - window), min(height - 1, middle + window) + 1):
        dark = sum(1 for value in data[row * width : (row + 1) * width] if value < 160)
        key = (dark, abs(row - middle))
        if best is None or key < best:
            best, best_row = key, row
    return best_row * _CUT_SCALE


def half_picture(picture: Image.Image, name: str) -> tuple[Image.Image, int]:
    """The top or bottom half of a page picture, and the row it starts at."""
    cut = cut_row(picture)
    if name == "top":
        return picture.crop((0, 0, picture.size[0], cut)), 0
    return picture.crop((0, cut, picture.size[0], picture.size[1])), cut


def build_request(
    pdf_bytes: bytes,
    page: int,
    *,
    model: str,
    exam: bool = False,
    notation: Sequence[NotationEntry] = (),
    fit: tuple[int, int] | None = None,
    half: str | None = None,
) -> ReaderPage:
    """The reader's request for page `page` (0-based) of `pdf_bytes`. `exam`: the job's exam
    option. `notation`: the course's notation entries, sent as their own block only when
    there are some. `fit`: re-render the picture to fit inside this size instead (the size
    the provider named when it refused the first one). `half`: "top" or "bottom": the request
    for that half of the page (the text layer stays the whole page's, as P6 sent it; the
    lead-in says which half; the answer's boxes are in the half's pixels, `offset_y` is the
    row to add)."""
    from readablestem.pipeline import notation_memory

    picture = picture_of(pdf_bytes, page)
    if fit is not None and (picture.size[0] > fit[0] or picture.size[1] > fit[1]):
        scale = min(fit[0] / picture.size[0], fit[1] / picture.size[1])
        picture = picture.resize(
            (
                max(1, math.floor(picture.size[0] * scale)),
                max(1, math.floor(picture.size[1] * scale)),
            ),
            Image.Resampling.LANCZOS,
        )
    whole = picture.size
    offset = 0
    if half is not None:
        picture, offset = half_picture(picture, half)
    picture, png = encode_picture(picture)
    lines = layer_lines(access.page_blocks(pdf_bytes, page))
    layer = "\n".join(f"L{line.number} {line.text}" for line in lines)
    block = notation_memory.notation_context(notation, None) if notation else None
    request = VisionRequest(
        step=STEP,
        model=model,
        prompt_version=PROMPT_VERSION,
        instructions=PROMPT.text,
        images=[png],
        context_text=user_text(
            layer=layer,
            picture_size=picture.size,
            exam=exam,
            notation=block,
            half=None if half is None else (half, offset, whole),
        ),
        max_output_tokens=MAX_OUTPUT_TOKENS,
        effort=EFFORT,
        timeout_s=TIMEOUT_S,
        free_text=True,
        lead_in=LEAD_IN if half is None else f"The {half} half of the page:",
        strict_picture_size=True,
        usable=_holds_page,
    )
    return ReaderPage(request, picture.size, len(lines), tuple(lines), offset, whole)


def _holds_page(text: str) -> bool:
    """Without a whole `<page_html>` the answer is refused (`page_reader_answer`)."""
    return re.search(r"<page_html\s*>.*</page_html\s*>", text, re.DOTALL | re.I) is not None


# ------------------------------------------------------------------------------ one read


@dataclass(frozen=True)
class PageRead:
    """What reading one page produced: the answer's text (None: no answer; a cut-off answer
    keeps its text so far), and every call made, in order."""

    text: str | None
    calls: list[ModelCall] = field(default_factory=list)
    # The request that got the answer (its layer lines, the picture's size, the half's offset)
    request: ReaderPage | None = None

    @property
    def model(self) -> str:
        """The model that answered: not the one asked when that one refused the page."""
        return self.calls[-1].served_model if self.calls else ""

    @property
    def cut_off(self) -> bool:
        return bool(self.calls) and self.calls[-1].outcome == "cut_off"

    @property
    def finished(self) -> bool:
        return bool(self.calls) and self.calls[-1].outcome == "ok" and self.text is not None


def read_page(
    client: TextClient,
    pdf_bytes: bytes,
    page: int,
    *,
    model: str,
    exam: bool = False,
    notation: Sequence[NotationEntry] = (),
    half: str | None = None,
) -> PageRead:
    """Send the reader's request for one page (`router.ask_text`: a refused one goes once to
    another model). If the provider refuses the picture as larger
    than it keeps (outcome "oversized_image"; it bills nothing), the page is rendered again
    at the size it named and sent once more; the resend's `ModelCall.picture_retries` is 1.
    The size sent already meets the documented limit (`fit_picture`), so when the refusal
    names none, the page goes again at nine tenths of the size sent. A second refusal is
    returned as it is.
    `BudgetExceeded` from the first reservation propagates (nothing was sent); a later one
    is raised as a `FallbackBudgetExceeded` carrying the calls made (`calls_made`).
    `half`: read only that half of the page (`build_request`)."""
    built = build_request(pdf_bytes, page, model=model, exam=exam, notation=notation, half=half)
    calls: list[ModelCall] = []
    try:
        text = ask_text(client, built.request, calls)
        if calls[-1].outcome == "oversized_image":
            asked = calls[-1].model
            named = calls[-1].picture_limit
            fit = (named[0], named[1]) if named and len(named) == 2 else built.picture_size
            if fit[0] >= built.picture_size[0] and fit[1] >= built.picture_size[1]:
                fit = (built.picture_size[0] * 9 // 10, built.picture_size[1] * 9 // 10)
            smaller = build_request(
                pdf_bytes, page, model=asked, exam=exam, notation=notation, fit=fit, half=half
            )
            resent: list[ModelCall] = []
            try:
                text = ask_text(client, smaller.request, resent)
            finally:
                calls += [c.model_copy(update={"picture_retries": 1}) for c in resent]
            built = smaller
    except BudgetExceeded as exc:
        if not calls:
            raise
        raise FallbackBudgetExceeded(exc, calls) from exc  # what was paid for goes with it
    except (ConfigError, UnknownModelError):
        raise
    except Exception as exc:
        if not calls:
            raise
        log.warning("page reader resend failed: %s", type(exc).__name__)
        return PageRead(None, calls, built)  # the calls made are kept: the page is not read
    return PageRead(text, calls, built)


# ------------------------------------------------------------------ the closed vocabulary


@dataclass(frozen=True)
class Vocabulary:
    """What the reader's answer may contain, as `PROMPT` tells it to write: S1's parser builds
    nodes of exactly this. An element outside it is read, dropped or unwrapped by the rules of
    `page_reader_answer` (it never fails the page)."""

    elements: frozenset[str]
    # attribute -> the values it may take (None: free text), and the elements it may sit on
    attributes: dict[str, tuple[frozenset[str] | None, frozenset[str] | None]]
    # class -> the elements it may sit on (None: any)
    classes: dict[str, frozenset[str] | None]
    report_keys: frozenset[str]
    # Tags that are no part of the closed vocabulary but harmless: the parser keeps their text
    # and counts them (it does not fail the page). `u`: the recorded answers underline a
    # handwritten word with it; the prompt does not ask for it and the page has no form for it.
    unwrapped: frozenset[str] = frozenset()


VOCABULARY: Final = Vocabulary(
    elements=frozenset(
        {"h1", "h2", "h3", "h4", "h5", "h6", "p", "ul", "ol", "li"}
        | {"table", "thead", "tbody", "tr", "th", "td", "caption", "pre", "code", "aside"}
        | {"figure", "figcaption", "div", "span", "em", "strong", "del", "mark", "br"}
        | {"details", "summary", "dl", "dt", "dd"}
    ),
    attributes={
        # where the content came from: "L3-L7", "L12,L14" or "box:x0,y0,x1,y1" (page picture px)
        # (the recorded answers also put it on figcaption, caption, span and summary lines)
        "data-src": (None, None),
        # the printed number or letter of a list item, answer option or equation; on any
        # element, as the model puts it where the page prints it (an option's number in a
        # table cell). The build reads it where it stands (`page_reader_build._Walker._label`):
        # a list item's is its marker, a paragraph's its start or its equation's number, any
        # other's is words where the page prints it
        "data-label": (None, None),
        "data-medium": (frozenset({"handwritten", "image"}), None),
        # the language of a passage that is not in the page's main language (a BCP 47 tag,
        # `language.document_tag`): the student's screen reader changes its voice there
        "lang": (None, None),
        # how many rows or columns a table cell covers (read as a whole number from 1 up)
        "rowspan": (None, frozenset({"td", "th"})),
        "colspan": (None, frozenset({"td", "th"})),
        "data-alt": (None, frozenset({"mark"})),  # the other reading; "" is "unclear"
        "data-kind": (
            # on pre: program | algorithm; on a facts li: label | entity | relation | value;
            # on span.tn and p.tn: slip | look (no kind: slip, `page_reader_build.
            # _Walker._note_of);
            # the values each element may take: `page_reader_answer.KIND_BY_HOST`
            frozenset(
                {"program", "algorithm", "label", "entity", "relation", "value", "slip", "look"}
            ),
            frozenset({"pre", "li", "span", "p"}),
        ),
        "data-role": (
            frozenset(
                {
                    "data-graph",  # sic: the prompt spells the first role so
                    "plot",
                    "diagram",
                    "table-image",
                    "text-image",
                    "photo",
                    "decoration",
                }
            ),
            frozenset({"figure"}),
        ),
        "data-enough": (frozenset({"yes", "no"}), frozenset({"figure"})),
        "data-needs": (None, frozenset({"figure"})),
        # on a facts li: where the value comes from; on a figure's `table.data`: the same word
        # for every value in the table. A table without the word is held against the figure's
        # own text (`page_reader_build._Walker._figure`).
        "data-basis": (frozenset({"printed", "estimated"}), frozenset({"li", "table"})),
    },
    classes={
        "tn": frozenset({"span", "p"}),  # a transcriber's note
        "noteref": frozenset({"span"}),  # a footnote's mark in the text ("1", "*")
        # the footnote itself, its mark in `data-label`: the build links the two
        "footnote": frozenset({"p", "div", "aside"}),
        "unsure": frozenset({"mark"}),
        "blank": frozenset({"span"}),
        "checkbox": frozenset({"span"}),
        "options": frozenset({"ol"}),
        # list containers the recorded answers use as a class (an option list, a list of parts)
        "items": frozenset({"ol", "ul", "div"}),
        "parts": frozenset({"ol", "ul", "div"}),
        "summary": frozenset({"p"}),  # a figure's gist (its alt text)
        "long": frozenset({"div"}),
        "facts": frozenset({"ul"}),
        "data": frozenset({"table"}),  # a figure's values as a table
        # "<div class="theorem"> etc.": the prompt's "etc." is what the answers use
        "theorem": frozenset({"div"}),
        "definition": frozenset({"div"}),
        "proof": frozenset({"div"}),
        "lemma": frozenset({"div"}),
        "corollary": frozenset({"div"}),
        "proposition": frozenset({"div"}),
        "example": frozenset({"div"}),
        "remark": frozenset({"div"}),
    },
    report_keys=frozenset(
        {
            "page_label",
            "logical_pages",
            "left_out",
            "unreadable",
            "continues_from_previous",
            "continues_to_next",
            "too_dense",
            "reviewer_notes",
        }
    ),
    unwrapped=frozenset({"u"}),
)

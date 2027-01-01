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

Where this differs from the pictures the product's other steps send: they cap the picture by
its long edge alone (`pdf_pages.access.render_page`), which does not give the bytes the recorded
answers were made from, so the picture and the text layer are built here the way the prototype
that recorded them built them. The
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
from typing import TYPE_CHECKING, Any, Final

from PIL import Image

from readablestem.config import ConfigError
from readablestem.core.budget import BudgetExceeded
from readablestem.core.types import ModelCall
from readablestem.models.base import TextClient, VisionRequest
from readablestem.models.pricing import IMAGE_MAX_EDGE_PX, IMAGE_TOKEN_CAP, UnknownModelError
from readablestem.models.prompts import load_prompt
from readablestem.models.question import EncodedPicture
from readablestem.models.router import FallbackBudgetExceeded, ask_text
from readablestem.pipeline import hyphens, page_type
from readablestem.pipeline.pdf_pages import access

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
# included: a cap is only a limit, not a spend (the call stops when the answer does), and the
# largest of the 130 recorded answers was 12,942 tokens. A page that runs into it is asked once
# more of the other model (`page_reader_pass`). `models.base.send_timeout_s` gives a send 30 s
# plus its output room at the 60 tokens a second floor: 30 + 16,000 / 60 = 296.7 s, above
# `TIMEOUT_S`, so the limit grows by itself and `TIMEOUT_S` stays the page's own floor.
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
    return access.render_page_at(pdf_bytes, page, dpi=dpi, shrink=shrunk)


def shrunk(image: Image.Image) -> Image.Image:
    """The picture at the size the API keeps (`fit_picture`)."""
    size = fit_picture(*image.size)
    return image if size == image.size else image.resize(size, Image.Resampling.LANCZOS)


# The API refuses a picture of more than 5 MB; the check is made before the first send, because
# a refusal for size names no smaller size to try (`models.anthropic_client._oversized_reply`).
MAX_PICTURE_BYTES = 5 * 1024 * 1024


def _png(image: Image.Image, **how: Any) -> bytes:
    buffer = io.BytesIO()
    image.save(buffer, "PNG", **how)
    return buffer.getvalue()


def encode_picture(image: Image.Image) -> tuple[Image.Image, bytes]:
    """The picture and its PNG; a picture whose PNG is over `MAX_PICTURE_BYTES` is shrunk by
    a tenth at a time until it is not (the returned picture is the one that was encoded, so
    the size the user text states is the size sent). The smallest file is worth its time (six
    times as long) only for a picture that would else be shrunk."""
    while True:
        data = _png(image, compress_level=3)
        if len(data) > MAX_PICTURE_BYTES:
            data = _png(image, optimize=True)
        if len(data) <= MAX_PICTURE_BYTES or min(image.size) < 64:
            return image, EncodedPicture.of(data, image)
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
    # The letters and digits of the line stand at one height (a raised or lowered run that
    # `text` marks does not); not in the prompt.
    level: bool = True
    # Where each of `glyphs` is across the page (left, right); empty for a line that does not
    # run across it. Not in the prompt.
    across: tuple[tuple[float, float], ...] = ()

    @property
    def stored(self) -> str:
        """The line as the PDF stores it, without the marks `text` has for the prompt."""
        return self.stored_part(0, len(self.glyphs))

    def stored_part(self, start: int, end: int) -> str:
        """The same of its characters `start` to `end`."""
        chars = "".join(char for _, char in self.glyphs[start:end])
        return " ".join(hyphens.STORED_THRICE.sub("-", chars).split())


LEVEL = 0.1  # x the size of a line's letters: what stands higher or lower is raised or lowered


def layer_lines(blocks: Sequence[dict]) -> list[LayerLine]:
    """The page's text layer as numbered lines: one per printed line; a run in a maths font
    is wrapped ⟨ ⟩, a small run raised above the line's baseline is ^{ }, a small run lowered
    is _{ }. Empty when the page has no visible text. Text nobody sees
    (`page_type.span_hidden`) is not shown: it can be anything, and the page's reader is not
    told of it. A line with no visible span is skipped and takes no number, so the numbers are
    the ones the prompt shows (`text_layer`) and each keeps its box, for the parser to place
    what the answer cites. `blocks`: `pdf_pages.access.page_blocks`."""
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
            dx, dy = line.get("dir", (1.0, 0.0))
            heights = [
                s["origin"][1] * dx - s["origin"][0] * dy
                for s in spans
                if any(c.isalnum() for c in s["text"])
            ]
            lines.append(
                LayerLine(
                    len(lines) + 1,
                    re.sub(r"\s+", " ", "".join(parts)).strip(),
                    (x0, y0, x1, y1),
                    tuple((s["font"], char) for s in shown for char in s["text"]),
                    not heights or max(heights) - min(heights) <= LEVEL * body_size,
                    tuple(at for s in shown for at in _across(s)) if dx > 0.99 else (),
                )
            )
    return lines


def _across(span: dict) -> list[tuple[float, float]]:
    """The left and right of each character of a span: its own box where the span has it, else
    an even share of the span's (right at both its ends, near enough inside it)."""
    if chars := span.get("chars"):
        return [(float(c["bbox"][0]), float(c["bbox"][2])) for c in chars]
    x0, x1, count = float(span["bbox"][0]), float(span["bbox"][2]), len(span["text"])
    step = (x1 - x0) / max(1, count)
    return [(x0 + step * k, x0 + step * (k + 1)) for k in range(count)]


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
) -> str:
    """The text that follows the picture. `notation`: the course's notation block
    (`notation_memory.notation_context`), added after the picture's size and before the text
    layer inside `<course_notation>`; None leaves the message exactly as the recorded
    requests had it."""
    exam_line = "on (the student will sit this assessment)" if exam else "off"
    block = ""
    if notation:
        block = f"<course_notation>\n{defanged(notation, 'course_notation')}\n</course_notation>\n"
    layer = defanged(layer, "text_layer") if layer else ""
    return (
        f"Exam option: {exam_line}.\n"
        f"Whole-page picture size: {picture_size[0]}x{picture_size[1]} px "
        "(boxes are in these pixels).\n"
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


def build_request(
    pdf_bytes: bytes,
    page: int,
    *,
    model: str,
    exam: bool = False,
    notation: Sequence[NotationEntry] = (),
    fit: tuple[int, int] | None = None,
    cache_picture: bool = False,
) -> ReaderPage:
    """The reader's request for page `page` (0-based) of `pdf_bytes`. `exam`: the job's exam
    option. `notation`: the course's notation entries, sent as their own block only when
    there are some. `fit`: re-render the picture to fit inside this size instead (the size
    the provider named when it refused the first one). `cache_picture`: as in `read_page`."""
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
        ),
        max_output_tokens=MAX_OUTPUT_TOKENS,
        effort=EFFORT,
        timeout_s=TIMEOUT_S,
        free_text=True,
        lead_in=LEAD_IN,
        strict_picture_size=True,
        cache_pictures=cache_picture,
        usable=_holds_page,
    )
    return ReaderPage(request, picture.size, len(lines), tuple(lines))


def _holds_page(text: str) -> bool:
    """Without a whole `<page_html>` the answer is refused (`page_reader_answer`), and one with
    nothing in it builds no page."""
    whole = r"<page_html\s*>\s*(?!</page_html)\S.*</page_html\s*>"
    return re.search(whole, text, re.DOTALL | re.I) is not None


# ------------------------------------------------------------------------------ one read


@dataclass(frozen=True)
class PageRead:
    """What reading one page produced: the answer's text (None: no answer; a cut-off answer
    keeps its text so far), and every call made, in order."""

    text: str | None
    calls: list[ModelCall] = field(default_factory=list)
    # The request that got the answer (its layer lines, the picture's size)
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
    cache_picture: bool = False,
) -> PageRead:
    """Send the reader's request for one page (`router.ask_text`: a refused one goes once to
    another model). If the provider refuses the picture as larger
    than it keeps (outcome "oversized_image"; it bills nothing), the page is rendered again
    at the size it named and sent once more; the resend's `ModelCall.picture_retries` is 1.
    The size sent already meets the documented limit (`fit_picture`), so when the refusal
    names none, the page goes again at nine tenths of the size sent. A second refusal is
    returned as it is. `cache_picture`: the second look is about to send the same picture
    (`VisionRequest.cache_pictures`).
    `BudgetExceeded` from the first reservation propagates (nothing was sent); a later one
    is raised as a `FallbackBudgetExceeded` carrying the calls made (`calls_made`)."""
    built = build_request(
        pdf_bytes, page, model=model, exam=exam, notation=notation, cache_picture=cache_picture
    )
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
                pdf_bytes, page, model=asked, exam=exam, notation=notation, fit=fit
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
        # the number a list starts at, or an item has, in HTML's own way (whole numbers). The prompt
        # asks for `data-label`; an answer that wrote these still says what the page prints
        "start": (None, frozenset({"ol"})),
        "value": (None, frozenset({"li"})),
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

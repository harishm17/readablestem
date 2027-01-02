"""The text of a page as it is printed: its lines (`_page_rows`), form fields, ligatures and
right-to-left pairs put right, the glyphs with their colors (`page_glyphs`), and the marks that
strike text through or highlight it (`page_paint`).
"""

from __future__ import annotations

import statistics
from collections.abc import Sequence
from dataclasses import dataclass
from itertools import pairwise
from typing import Any

import pymupdf

from readablestem.core.types import (
    BBox,
)
from readablestem.pipeline import (
    font_codes,
    glyph_boxes,
    glyph_names,
    glyph_strokes,
    page_type,
)
from readablestem.pipeline.pdf_pages.access import (
    TEXT_FLAGS,
    _cached_page,
    without_covered,
)
from readablestem.pipeline.pdf_pages.glyphs import (
    _TEXT_MAP,
    _Char,
    face_traits,
    mark_greek_words,
)
from readablestem.pipeline.pdf_pages.shared import (
    _Display,
    _Row,
    mark_small_capitals,
)


def _text_blocks(page: pymupdf.Page, **kwargs: Any) -> list[dict]:
    """`page.get_text("rawdict", flags=TEXT_FLAGS, **kwargs)["blocks"]` with the codes of
    symbol and TeX fonts read as what they draw (`font_codes`) and each ligature's
    characters given their own share of the glyph's width (`_spread_ligatures`), and the
    glyphs of drawing fonts taken out of the text (`glyph_strokes`), and each span's size
    the size its glyphs are drawn at (`page_type.drawn_size`). Every place layout reads
    characters from the PDF goes through here (rows, line glyphs, the text pass's glyphs), so
    no path sees the zero-width boxes ligatures come out with, or a line set as glyphs."""
    flags = TEXT_FLAGS | page_type.actualtext_flag(page)  # the page's one choice (page_type)
    return _refine_blocks(page, glyph_boxes.raw_blocks(page, flags=flags, **kwargs))


def shown_blocks(pdf_bytes: bytes, page: int) -> list[dict]:
    """The page's text as layout reads it (`_text_blocks`), without the characters nobody sees,
    each span with its `text`: for a page whose own words are shown as they stand
    (`page_reader_pass.stored_text`). [] for a page the file does not have."""
    with _cached_page(pdf_bytes, page) as sheet:
        return [] if sheet is None else without_covered(_text_blocks(sheet), sheet)


def _refine_blocks(page: pymupdf.Page, blocks: list[dict]) -> list[dict]:
    """The refinements of `_text_blocks` made, in place, on a raw text dictionary's blocks that
    were extracted with `TEXT_FLAGS` and the page's ActualText choice."""
    for block in blocks:  # before anything measures by a span's size
        for line in block.get("lines", ()):
            for span in line["spans"]:
                span["size"] = page_type.drawn_size(span)
    glyph_strokes.take(blocks)  # the glyphs of drawing fonts are strokes, not text
    glyph_names.recover(page, blocks)
    font_codes.remap(blocks)
    glyph_names.mark_gaps(blocks)
    for block in blocks:
        if block.get("type") == 0:
            for line in block["lines"]:
                for span in line["spans"]:
                    _swap_lam_alef(span["chars"])
                    _spread_ligatures(span["chars"], line["dir"])
    return blocks


ALEFS = frozenset("\u0622\u0623\u0625\u0627\u0671")  # the alef family, the letters a lam joins


def _swap_lam_alef(chars: list[dict]) -> None:
    """A lam-alef ligature glyph is one glyph for the two letters, written lam then alef;
    MuPDF reverses the characters of right-to-left text and the pair with them, so the alef
    comes out before its lam ("إىل" for "إلى"; PDFium and Poppler do the same, and no second
    reading can catch it). Where an alef-family letter and a lam follow one another and share
    one glyph box (one has no width, at the other's edge, as `_spread_ligatures` finds the
    characters of a ligature), they are put back in order. The boxes stay where they are."""
    for first, second in pairwise(chars):
        if first["c"] in ALEFS and second["c"] == "\u0644":
            (a0, _, a1, _), (b0, _, b1, _) = first["bbox"], second["bbox"]
            if (a1 - a0 < 1e-3 or b1 - b0 < 1e-3) and min(abs(a0 - b1), abs(a1 - b0)) < 0.5:
                first["c"], second["c"] = second["c"], first["c"]


def _spread_ligatures(chars: list[dict], direction: Sequence[float]) -> None:
    """A ligature glyph ("ff", "ffi", "fl" in Latin Modern, Computer Modern, Times) is one
    glyph for several characters, and MuPDF gives the first the whole glyph box and the rest
    a box of no width at its end. Sorted by position, as rows, table cells and words are,
    the zero-width characters swap with the next letter ("Stiffness" came out "Stifnf ess").
    Each of the characters now gets an equal share of the glyph's box along the line, so
    position order is reading order. Only letters share a box: the other characters of no
    width (the arrow of a vector, a combining accent, a negation slash) are drawn over the
    letter before them and stay at its end. Text running left to right or top to bottom only;
    other directions are left as they are."""
    dx, dy = direction[0], direction[1]
    if dx >= 0.7:
        lo = 0
    elif dy >= 0.7:
        lo = 1
    else:
        return
    hi = lo + 2
    i = 1
    while i < len(chars):
        run = i
        while (
            run < len(chars)
            and chars[run]["bbox"][hi] - chars[run]["bbox"][lo] < 1e-3
            and chars[run]["c"].isalpha()
            and abs(chars[run]["bbox"][lo] - chars[i - 1]["bbox"][hi]) < 0.5
        ):
            run += 1
        head = chars[i - 1]
        width = head["bbox"][hi] - head["bbox"][lo]
        if run == i or width < 1e-3:
            i += 1
            continue
        parts = run - i + 1
        start, step = head["bbox"][lo], width / parts
        for k, ch in enumerate([head, *chars[i:run]]):
            box = list(ch["bbox"])
            box[lo], box[hi] = start + k * step, start + (k + 1) * step
            ch["bbox"] = tuple(box)
        i = run + 1


@dataclass(frozen=True, slots=True)
class FormField:
    """One fillable field of the page (an AcroForm widget), in display coordinates."""

    kind: str  # "text" | "choice" | "checkbox" | "signature"
    box: BBox
    value: str = ""  # a text or choice field's value, as one line
    checked: bool = False


_FIELD_KINDS = {
    "Text": "text",
    "ComboBox": "choice",
    "ListBox": "choice",
    "CheckBox": "checkbox",
    "RadioButton": "checkbox",
    "Signature": "signature",
}


_FIELD_UNSET = ("", "Off", "False", "None")
FIELD_BLANK = "_____"  # an empty field, written as a drawn blank is
FIELD_BOXES = {True: "☑", False: "☐"}  # a checkbox with its state
FIELD_SIGNATURE = f"{FIELD_BLANK} (signature field)"


def take_form_fields(page: pymupdf.Page) -> list[FormField]:
    """The page's text, choice, checkbox, radio and signature fields (SW39), in reading
    order, taken off the open page: what a field draws (its value, a tick, a frame, a
    picture of a signature) is then in no later read of the page's text, drawings or images,
    so it can be neither a stray paragraph nor a figure; `_field_rows` puts the field back
    as a token. Push buttons stay as they are. The document is the caller's copy, so
    nothing is written to the file. The caller holds `_LOCK`."""
    display = _Display.of(page)
    taken: list[tuple[pymupdf.Widget, FormField]] = []
    try:
        # (one walk: PyMuPDF's `widgets` starts the page's list again for each field)
        widget, widgets = page.first_widget, []
        while widget is not None:
            widgets.append(widget)
            widget = widget.next
        for widget in widgets:
            kind = _FIELD_KINDS.get(widget.field_type_string)
            if kind is None:
                continue
            raw = widget.field_value
            value = " ".join(
                " ".join(raw if isinstance(raw, (list, tuple)) else [str(raw or "")]).split()
            )
            if kind in ("text", "choice"):
                value = "" if value in _FIELD_UNSET else value
            checked = kind == "checkbox" and value not in _FIELD_UNSET
            taken.append((widget, FormField(kind, display.box(widget.rect), value, checked)))
        for widget, _ in taken:
            page.delete_widget(widget)
    except (RuntimeError, ValueError):
        pass  # a form this library cannot read is read as the page draws it
    return sorted((f for _, f in taken), key=lambda f: (round(f.box[1]), f.box[0]))


def _field_rows(fields: Sequence[FormField], rows: Sequence[_Row]) -> list[_Row]:
    """A row for each field, on the baseline and in the size of the line it stands in, so
    it merges with its label: an empty text field is a blank, a filled one its value, a
    checkbox its box with its state, a signature field a blank that is named. The text pass
    marks the blank and the box as runs (`text_pass.token_runs`)."""
    upright = [r for r in rows if not r.vertical]
    sizes = [r.size for r in upright]
    out: list[_Row] = []
    for f in fields:
        x0, y0, x1, y1 = f.box
        mid = (y0 + y1) / 2
        beside = [r for r in upright if r.bbox[1] <= mid <= r.bbox[3]]
        near = min(beside, key=lambda r: abs(r.x1 - x0), default=None)
        size = near.size if near else statistics.median(sizes) if sizes else 11.0
        baseline = near.baseline if near else mid + 0.35 * size
        if f.kind == "checkbox":
            shown = FIELD_BOXES[f.checked]
        elif f.kind == "signature":
            shown = FIELD_SIGNATURE
        else:
            shown = f.value or FIELD_BLANK
        step = min(0.5 * size, (x1 - x0) / len(shown)) if f.value else 0.5 * size
        chars = [
            _Char(
                c,
                x0 + i * step,
                baseline - 0.8 * size,
                x0 + (i + 1) * step,
                baseline + 0.2 * size,
                baseline=baseline,
                size=size,
                font="",
                flags=0,
            )
            for i, c in enumerate(shown)
        ]
        out.append(_Row(chars))
    return out


def _page_rows(
    page: pymupdf.Page,
    raw: list[dict] | None = None,
    covered: set[tuple] | frozenset[tuple] = frozenset(),
) -> list[_Row]:
    """One row per PyMuPDF line (not yet merged), in display coordinates.

    Only text a reader can see: a span in render mode 3 or at 5 % opacity or less
    (`page_type.span_hidden`, what iPad notes apps and OCR programs write), and a
    character painted over afterwards by an image or a filled shape (`covered`, origins
    from `page_type.text_stats`), are never content."""
    display = _Display.of(page)
    rows: list[_Row] = []
    for block in raw if raw is not None else _text_blocks(page):
        if block.get("type") != 0:
            continue
        for line in block["lines"]:
            dx, dy = display.vector(*line["dir"])
            chars: list[_Char] = []
            for span in line["spans"]:
                if page_type.span_hidden(span):
                    continue
                size, font, flags = float(span["size"]), span["font"], int(span["flags"])
                for ch in span["chars"]:
                    if covered and page_type.is_covered(ch, covered):
                        continue
                    box = display.box(ch["bbox"])
                    origin = display.point(*ch["origin"])
                    chars.append(
                        _Char(
                            ch["c"],
                            *box,
                            baseline=origin[1],
                            size=size,
                            font=font,
                            flags=flags,
                        )
                    )
            if any(not c.blank for c in chars):
                vertical = abs(dy) > 0.2 or dx < 0
                diagonal = abs(dx) > 0.2 and abs(dy) > 0.2
                chars = mark_greek_words(chars)
                level = not (vertical or diagonal)
                rows.append(_Row(mark_small_capitals(chars) if level else chars, vertical))
    return rows


@dataclass(frozen=True, slots=True)
class Glyph:
    """One printed character with the colour of its span, for the text pass
    (`pipeline.text_pass`), which finds links and coloured text by where glyphs are and
    maps them onto `Element.text`."""

    c: str
    bbox: BBox  # display coordinates, the frame of `Element.bbox`
    rgb: tuple[int, int, int]  # the span's fill colour, sRGB
    size: float = 0.0  # the span's font size in points (0: not known)
    # The face's weight, slant and pitch (`face_traits`), for the runs of emphasis.
    bold: bool = False
    italic: bool = False
    mono: bool = False


def page_glyphs(page: pymupdf.Page) -> list[Glyph]:
    """Every visible character of `page` with its span colour, in PyMuPDF's order.

    The same extraction as `_page_rows` (flags, display coordinates), kept apart so
    reading a page for layout does not change: only the text pass needs colours. Spaces
    are left out (element text has its own), characters go through `_TEXT_MAP` like
    element text, and text nobody sees (`page_type.span_hidden`: render mode 3, 5 %
    opacity or less) is skipped, as in `_page_rows`. The caller holds `_LOCK`.
    """
    display = _Display.of(page)
    glyphs: list[Glyph] = []
    for block in _text_blocks(page):
        if block.get("type") != 0:
            continue
        for line in block["lines"]:
            for span in line["spans"]:
                if page_type.span_hidden(span):
                    continue
                colour = int(span.get("color") or 0) & 0xFFFFFF
                rgb = ((colour >> 16) & 0xFF, (colour >> 8) & 0xFF, colour & 0xFF)
                size = float(span.get("size") or 0.0)
                traits = face_traits(str(span.get("font") or ""), int(span.get("flags") or 0))
                for ch in span["chars"]:
                    c = ch["c"].translate(_TEXT_MAP)
                    if c and not c.isspace():
                        box = display.box(ch["bbox"])
                        glyphs.append(Glyph(c[0], box, rgb, size, *traits))
    return glyphs


# A mark that may strike text through (`page_paint`): a horizontal line or a filled bar at
# most this thick. The text pass decides, glyph by glyph, whether it crosses text where a
# strikeout does (`text_pass.struck_glyphs`).
STRIKE_MAX_PT = 3.0


@dataclass(frozen=True, slots=True)
class Strike:
    """A thin horizontal mark on a page (`annotation` False: drawn; its box is the line with
    its thickness), or the area of a StrikeOut annotation (`annotation` True: its box holds
    the struck glyphs). Display coordinates, like `Glyph.bbox`."""

    bbox: BBox
    annotation: bool = False


# A filled rectangle that may be a highlight behind text (`page_paint`): at most this tall and
# wide, so a shaded box around a block never is one. The text pass decides, from the glyphs it
# holds, whether it hugs one line of text (`text_pass.highlighted_glyphs`).
HIGHLIGHT_MAX_PT = (36.0, 600.0)


@dataclass(frozen=True, slots=True)
class Highlight:
    """The area of a Highlight annotation (`rgb` None: its box holds the marked glyphs), or a
    filled rectangle that may sit behind text, with its fill colour. Display coordinates."""

    bbox: BBox
    rgb: tuple[int, int, int] | None = None


def _quads(annot: pymupdf.Annot, display: _Display) -> list[BBox]:
    """The boxes of an annotation's quads, in display coordinates."""
    points = list(annot.vertices or ())
    boxes: list[BBox] = []
    for i in range(0, len(points) - 3, 4):  # four points per quad, unrotated page space
        xs = [float(x) for x, _ in points[i : i + 4]]
        ys = [float(y) for _, y in points[i : i + 4]]
        boxes.append(display.box((min(xs), min(ys), max(xs), max(ys))))
    return boxes


def page_paint(page: pymupdf.Page, *, drawn: bool = True) -> tuple[list[Strike], list[Highlight]]:
    """The marks on `page` that may strike text through and the ones that may highlight it,
    for the text pass, from one read of the page's drawings and annotations.

    Strikes: every visible horizontal line (its box is the stroke's width around it) or filled
    bar no thicker than `STRIKE_MAX_PT`, and the quads of every StrikeOut annotation.
    Highlights: the quads of every Highlight annotation, and every visible filled rectangle
    within `HIGHLIGHT_MAX_PT`, with its colour. A page too complex to read its drawings
    (`page_type.too_complex`) gives its annotations only. The drawings are read as layout
    reads them (`page_type.page_drawings`): a line or a fill that a clip lets nowhere through is
    no strike and no highlight. Without `drawn` the annotations only: a drawn mark says nothing on
    a page with no character for it to strike or highlight. The caller holds `_LOCK`."""
    display = _Display.of(page)
    marks: list[Strike] = []
    lit: list[Highlight] = []
    for annot in page_type.annotations(page, pymupdf.mupdf.PDF_ANNOT_STRIKE_OUT):
        marks.extend(Strike(box, True) for box in _quads(annot, display))
    for annot in page_type.annotations(page, pymupdf.mupdf.PDF_ANNOT_HIGHLIGHT):
        lit.extend(Highlight(box) for box in _quads(annot, display))
    if not drawn:
        return marks, lit
    drawings = page_type.page_drawings(page)
    if page_type.too_complex(drawings):
        return marks, lit
    seen = page_type.paint_visibility(drawings)
    for drawing, (filled, stroked) in zip(drawings, seen, strict=True):
        items = drawing.get("items") or []
        if filled and drawing.get("fill") and _filled_rectangle(drawing):
            x0, y0, x1, y1 = (float(v) for v in drawing["rect"])
            if y1 - y0 <= HIGHLIGHT_MAX_PT[0] and x1 - x0 <= HIGHLIGHT_MAX_PT[1]:
                r, g, b = (round(float(v) * 255) for v in drawing["fill"][:3])
                lit.append(Highlight(display.box((x0, y0, x1, y1)), (r, g, b)))
        if any(item[0] == "c" for item in items):
            continue  # a curve: not a rule
        x0, y0, x1, y1 = (float(v) for v in drawing["rect"])
        if filled and y1 - y0 <= STRIKE_MAX_PT and x1 - x0 >= 2 * max(y1 - y0, 0.5):
            marks.append(Strike(display.box((x0, y0, x1, y1))))
            continue
        if not stroked:
            continue
        half = max(float(drawing.get("width") or 1.0), 0.1) / 2
        if 2 * half > STRIKE_MAX_PT:
            continue
        for item in items:
            if item[0] != "l":
                continue
            (px, py), (qx, qy) = item[1], item[2]
            if abs(py - qy) <= 0.25 and abs(px - qx) >= 2.0:
                y = (py + qy) / 2
                box = (min(px, qx), y - half, max(px, qx), y + half)
                marks.append(Strike(display.box(box)))
    return marks, lit


def page_rules(pdf_bytes: bytes, page: int) -> list[BBox]:
    """The thin horizontal lines drawn on a page (`page_paint`): fraction bars, the bars of
    roots, underlines, strikes. Same document cache, turn and lock as `render_page`."""
    with _cached_page(pdf_bytes, page) as sheet:
        return [] if sheet is None else [mark.bbox for mark in page_paint(sheet)[0]]


def _filled_rectangle(drawing: dict[str, Any]) -> bool:
    """The drawing is one axis-aligned rectangle (a `re` item, or four straight lines)."""
    items = drawing.get("items") or []
    if len(items) == 1:
        return items[0][0] == "re"
    return len(items) == 4 and all(item[0] == "l" for item in items)


@dataclass(frozen=True, slots=True)
class CheckPage:
    """What the text-layer check reads from one page, in display coordinates: layout's own rows
    (one per PyMuPDF line, rotated ones marked, each character with its box, baseline, size and
    font)."""

    width: float
    height: float
    rows: list[_Row]


def check_page(pdf_bytes: bytes, page: int) -> CheckPage | None:
    """The page's `CheckPage`, from the same extraction as the page's facts (`_page_rows`), or None
    for a page the file does not have."""
    with _cached_page(pdf_bytes, page) as sheet:
        if sheet is None:
            return None
        return CheckPage(float(sheet.rect.width), float(sheet.rect.height), _page_rows(sheet))

"""Page types: what is on a page, and can its text layer be trusted? Deterministic.

Why this exists: a PDF can carry text nobody sees. iPad notes apps write an invisible
layer of handwriting-recognition guesses over the ink (fill opacity 0), and OCR programs
write their guesses over a scan in render mode 3 or paint the page image over them. Read
as content, that layer became paragraphs and headings of garbage that looked "finished"
with nothing to decide (docs/pdf-pages.md "Hidden text and page types"). This module tells
such pages apart from typed ones, so the pipeline never uses hidden text and keeps
handwritten and scanned pages as page images, marked "Not converted", with a decision.

There is no handwriting or scan conversion (decided 2026-10-09): a page this module calls
handwritten or scanned is only ever kept as its page image.

Ported from the research classifier (detect v4, 996 labelled pages) with the changes the
design review asked for (C1): visible paint with no element is never lost (that rule
lives in `page_facts`, independent of this module), the hidden-ratio rule, opacity checks
before text is called covered, clip-mode text kept, "scan" only for a picture of a page,
and a time budget for the ink analysis. The accuracy that was measured, and what is not
detected, are in docs/pdf-pages.md; read them before trusting a kind.

What it reads (no model call, no second text extraction):

- the raw text dictionary the page visit already extracts (`get_text("rawdict")`): each span's
  `alpha` (0-255) and `char_flags` (FILLED 16, STROKED 32, CLIPPED 64);
- the drawings the page visit already extracts (`get_cdrawings()`), for the ink analysis;
- MuPDF's image blocks (`get_text("blocks")` with images; boxes clipped by the clip path
  in force, and no image is decoded), for how much of the page is a picture;
- paint order (`get_bboxlog`, `get_texttrace`), to find visible text painted over by an
  image or a filled shape afterwards. Such text is "covered" only when removing it does
  not change the rendered page there (`_cover_test`, on a one-page copy): that is the
  opacity check, and it covers soft masks, colour-key and stencil masks, constant alpha
  and blend modes alike.

Page kinds (`PageTypeResult.kind`):

  born_digital        visible text, nothing hidden
  mixed_ink           visible text plus handwritten ink
  mixed_hidden_text   visible text plus some invisible or covered words
  scan_no_text        a picture of a page, no usable text
  scan_ocr            a picture of a page with a hidden OCR layer
  handwritten         vector ink, no text layer
  handwritten_ocr     vector ink with a hidden recognition layer
  vector_no_text      drawings, little or no text
  blank               nothing painted

`route` says where the page's content would have to come from (`ROUTE`); this app reads
only text layers, so `kept_reason` says which pages become page images instead.

Content-free: kinds, reason codes and counts, never text (`to_record`).
"""

from __future__ import annotations

import functools
import itertools
import math
import re
import statistics
import time
import unicodedata
from collections import Counter, defaultdict
from collections.abc import Collection, Generator, Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

import pymupdf

from readablestem.core.images import within_budget
from readablestem.pipeline import contrast, glyph_boxes

if TYPE_CHECKING:  # ink_strokes imports this module; the helpers are imported where used. The
    # record's module makes every model of the result: an upload's child has no use for them
    from readablestem.core.types import PageType
    from readablestem.pipeline import ink_strokes

# Stored with every page's classification: raise it when a page can be classified differently.
CLASSIFIER_VERSION = "page-type-v5.6"

BBox = tuple[float, float, float, float]

# ---------------------------------------------------------------------------- thresholds

# Text visibility. In rawdict, render mode 3 is a span with neither the filled nor the
# stroked char flag; a fill under an ExtGState alpha of 0 (what iOS writes) is alpha 0.
# Text used as a clip (render mode 7: a gradient- or picture-filled title) also has alpha
# 0, but it carries the CLIPPED flag and is visible, so alpha alone never hides it.
INVISIBLE_OPACITY = 0.05  # alpha at or under this paints nothing a reader can see
INVISIBLE_ALPHA = round(INVISIBLE_OPACITY * 255)  # 13 on rawdict's 0-255 scale
# Text a sighted reader cannot see although it is painted (WS14.2): a span drawn under
# TINY_PT points (`drawn_size`: a bitmap TeX font states a size far under what it draws),
# or one whose box on the rendered page is flat, its lightest and darkest pixels under
# FLAT_CONTRAST (WCAG contrast ratio) apart: white on white, navy on navy, black on a black
# box. Visible text leaves glyph-coloured pixels beside background ones. The render is made
# only for a page with a span that could be flat (`_may_be_flat`): light text, or text over
# an image or an opaque fill; dark text on the bare page is seen without one.
TINY_PT = glyph_boxes.TINY_PT
FLAT_CONTRAST = 1.25
FLAT_DPI = 100
FLAT_LIGHT = 2.0  # text lighter than this contrast against white can be lost on the page
CHAR_FILLED, CHAR_STROKED, CHAR_CLIPPED = 16, 32, 64  # mupdf.FZ_STEXT_FILLED, ...
IMAGE_FLAGS = pymupdf.TEXT_PRESERVE_IMAGES | pymupdf.TEXT_MEDIABOX_CLIP
# The flags of the one text extraction per page (`access.TEXT_FLAGS` is this): defined
# here so the upload probe can read pages the same way without importing layout.
TEXT_FLAGS = (
    pymupdf.TEXT_PRESERVE_WHITESPACE | pymupdf.TEXT_MEDIABOX_CLIP | pymupdf.TEXT_ACCURATE_BBOXES
)

# Covered text: visible text painted, then covered by an image or a filled shape painted
# later (ABBYY-style "text under the page image" OCR, a black box over a line). A cover
# must hold this share of a glyph's box (its middle), so an underline or a strikeout is
# not one. Whether the text still shows (a transparent PNG, a 30 % wash, a multiply
# blend) is decided by rendering: removing the text must change at most this share of
# its pixels by more than COVER_PIXEL_DELTA levels. At most COVER_TEST_SPANS text runs
# are tested per page (the largest); the others follow the majority.
COVER_CORE = 0.6
COVER_ZOOM = 2.0
COVER_PIXEL_DELTA = 24
COVER_CHANGED_SHARE = 0.01
COVER_SEEN_SHARE = 0.2  # of the text's box, clear of other text, for the test to say anything
COVER_TEST_SPANS = 24
COVER_MIN_AREA = 4.0  # pt^2: a painted box smaller than this covers nothing
REDACT_INSET = 0.5  # pt: how far inside a run of glyphs the removal stays
THICK_STROKE = 3.0  # pt: a stroked line this wide can cover the middle of a glyph

# Raster coverage: the union of image boxes on a 64 x 64 grid. A scan is one or more
# images covering most of the page; margin crops, letter-on-A4 and strip tiling stay
# above 0.75 (measured 0.86-1.0). A page is only called a scan when it is a picture of a
# page: its images cover PICTURE_COVERAGE of it (the threshold layout drops a page
# background at), or it has no visible text at all (C1.5: a slide title over a photo is
# a typed page with a figure, not a scan).
SCAN_COVERAGE = 0.5
PICTURE_COVERAGE = 0.85
GRID = 64
SHARE_GRID = 128  # finer, for the shares below: a line of type is under one 64-grid cell tall
# A visible text layer is the page's content only when it covers the page's content. A
# page-sized picture (a photo of a notebook page) or a page of handwriting (vector ink)
# that no visible text lies over, with little text on the page as a whole, is content the
# text layer does not hold: a watermark, a stamp, a header, a page number or a stray
# recognition layer sits over it (`TEXT_NOT_COVERING`). Shares are of the page area on a
# SHARE_GRID (boxes of text lines, images). Measured: three photographed
# notebook pages under a watermark text layer (145 characters) have a 0.88-0.91 picture, 0.78-0.81
# of the page picture with no text over it and 0.08 of it covered by text; typed pages of
# arXiv papers (153 pages) have pictures of at most 0.47 of the page (figure-heavy ones).
UNCOVERED_PICTURE = 0.6  # share of the page that is picture with no visible text over it
PAGE_PICTURE = 0.75  # and the pictures cover this much of the page
THIN_TEXT = 0.12  # and the visible text covers less than this share of it
PAGE_NUMBER_CHARS = 15  # a header or footer span this short is furniture over writing
BODY_MAX = 20  # characters of body text (not furniture) a text layer may have and still not cover
FURNITURE_BAND = 0.08  # header and footer bands, as a share of the page height
FURNITURE_ALPHA = 200  # spans fainter than this (of 255) are a watermark's
PICTURE_INK_MIN = 0.02  # share of the page: less is a blank or see-through picture (0.007)
INK_RENDER_DPI = 72  # the render that is measured
INK_TONE_DELTA = 45  # grey levels (of 255) from the page's usual tone that count as ink
TEXT_NOT_COVERING = "text_not_covering_content"  # reason code (page record, notices)

# Text amounts, in non-space characters.
TEXT_MIN = 40  # visible chars for a page to "have a text layer" (about one line of type)
OCR_MIN = 20  # untrusted chars that alone (no image, no ink) mean an OCR layer
HIDDEN_FEW = 3  # untrusted chars that make a page "_ocr" or "mixed_hidden_text"
# Left-out chars on a typed page from which the notice is one to check (`hidden_text_check`): a
# paragraph or more. Measured on the 212 PDFs of the corpus and the real-world sets: the pages with
# less than this were debris (a repeated stamp, a few labels, words also printed on the page); the
# pages with more had a text layer of their own (484 to 2,767 chars) beside drawings.
HIDDEN_BLOCK = 400

# Ink strokes: a handwriting stroke is a small, curved, wiggly, one-off path. Where a
# comment says "the reference lecture", it means one real iPad lecture that is kept
# private and is not in this repository (only its measurements are quoted).
STROKE_MIN_SIDE = 1.5  # pt; smaller is a dot or noise
STROKE_MAX_SIDE = 90.0  # pt; larger is a plot line, a frame or a long rule
STROKE_MIN_POINTS = 8  # flattened points; circle markers and arrowheads have fewer
# A filled pen outline has two sides: the reference lecture's 10th percentile is 28 points;
# quiver arrows and other machine polygons have 4 to 8.
FILLED_MIN_POINTS = 12
OBLIQUE_MIN = 3  # segments off the axes; fewer and no curves means boxes, grids, ticks
CLOSED_TURNING = 2.6 * math.pi  # any convex outline turns exactly 2 pi; pen strokes wiggle
OPEN_TURNING = 1.25 * math.pi  # an open pen stroke bends more than a half circle
RIBBON_MAX_RATIO = 0.3  # filled outline: 2 x area / perimeter (its mean width) at most this
#                         share of its longest side. A pen ribbon is ~0.1; a disc is 0.5.
ZIGZAG_ANGLE = 0.35  # rad (20 degrees): a "sharp" turn, for the zigzag measure
ZIGZAG_MAX = 0.3  # share of turns that are sharp and reverse the last sharp turn. Pen
#                   strokes bend one way at a time (reference lecture p90 0.16, synthetic
#                   p90 0.17); TikZ random steps 0.49, random-walk tracks 0.43.
SIG_GRID = 0.2  # pt / pt^2: perimeter and area rounded to this are compared for repeats
SIG_TURN = 0.25  # rad: total turning rounded to this; coarse, as PDF coordinates are
#                  written with few decimals and copies differ by rounding noise

# Pen consistency (filled ribbons only): one pen gives one ribbon width. Share of filled
# strokes whose width is within PEN_BAND x the median of strokes of the same colour.
# reference lecture: 0.95-0.98; synthetic ribbons 0.97; a filled contour map 0.24; the
# outlined lettering of a seal 0.55; quiver arrows 0.79.
PEN_BAND = (0.75, 1.33)
PEN_SHARE_MIN = 0.8

# Writing rows: strokes grouped into bands along a baseline (level, or tilted up to 15
# degrees). A band of writing is at most this tall and holds at least this many strokes.
# Plots, contour fields and diagrams make one tall band instead.
ROW_MAX_HEIGHT = 60.0
ROW_MIN_STROKES = 3
ROW_STROKE_SHARE = 0.6  # pen strokes among the strokes and machine shapes in the band
ROW_ANGLES = (-15, -10, -5, 0, 5, 10, 15)  # degrees; baselines tried for tilted notes
# Regularity guard: machine layouts repeat box sizes to rounding precision (every panel
# of a small-multiples plot draws its curve to fill the same box); hands never do.
SIZE_TWIN_TOLERANCE = 0.001
SIZE_TWIN_ABS = 0.01  # pt
SIZE_TWIN_MAX = 0.5  # share of strokes with a twin above which the "ink" is a layout

# Page-level ink decisions.
# Strokes for a page of handwriting (the reference lecture's sparsest page has 220).
INK_PAGE_STROKES = 40
INK_PAGE_ROWS = 3  # rows of writing for a page of handwriting
INK_MIXED_STROKES = 12  # strokes for "some handwriting" on a typed page
INK_MIXED_ROWS = 1
# With no visible text and no page image, a few clean strokes in one row are already the
# page's content (a short note): nothing else on the page could explain them.
INK_ALONE_STROKES = 5
INK_MAX_REPEATS = 0.35  # typed glyph outlines and plot markers repeat exactly; ink never
# A page with little text is "vector_no_text" only if something is drawn: at least this
# many visible paths, or an image. Otherwise its little text is all there is.
VECTOR_MIN_PATHS = 3
# Paper rules (ruled, squared, margin or Cornell paper) are separate lines at least this
# share of the page across; shorter or joined horizontal and vertical lines are marks.
RULE_MIN_SHARE = 0.5

# Work budget (C1.6, plan WS14.9). The ink analysis is pure Python and dense pages are slow
# (the densest corpus page, 117,162 path items, takes about 1.6 s). Each page is bounded by
# counts of work, which are the same on every machine, so what a page holds never depends on
# the machine or on how long the pages before it took: a page with more than INK_MAX_ITEMS
# path items, or whose paths the analysis cuts into more than INK_MAX_SEGMENTS pieces, is not
# analysed (cause INK_WORK). Measured on the corpus (2026-11-11, 329 pages): at most 117,162
# items and 207,522 pieces on a page, so the limits leave 1.7 and 2.4 times that. A clock stays
# only as a guard against a hang, INK_GUARD_S a page, about 40 times the slowest corpus page
# (cause INK_TIME). A page not analysed says so (reason "ink_not_analysed" and its cause);
# with drawings and no visible text at all, it is kept as a page image with a decision
# (`kept_reason`), never answered "unreadable".
INK_MAX_ITEMS = 200_000
INK_MAX_SEGMENTS = 500_000
INK_GUARD_S = 60.0
INK_WORK = "work"
INK_TIME = "time"
# The upload probe (`probe_pages`, `count_image_pages`) runs inside the upload request, in a
# child that is killed after 30 s (`web.uploads.INSPECT_TIMEOUT_S`), so its ink analysis has a
# smaller allowance than the conversion's (INK_MAX_ITEMS a page): PROBE_MAX_ITEMS path items for
# the whole document (a page of dense handwriting has 35,000), and PROBE_GUARD_S as a clock only
# against a hang. A page past the allowance is not read at all (`_probe_ink`) and never refused;
# with less than a line of text it still counts as an unread page (`ImagePageCount`), and the
# split between handwritten and unread waits for the job.
PROBE_MAX_ITEMS = 50_000
PROBE_GUARD_S = 20.0
# The page cap (docs/pdf-pages.md "Page cap"). Every analysis step after the drawings are
# extracted costs time and memory for each path (a page of 86,000 strokes took 5 to 9 s
# and 50 MB of Python objects in layout alone, 30 such pages 4 minutes and 1.8 GB), so a
# page with more than PAGE_MAX_PATHS drawings, or more than PAGE_MAX_ITEMS path items, is
# not read for drawings at all: its ink is not analysed (`ink_not_analysed`), it says
# `drawings_over_cap`, and `kept_reason` keeps it as its page image with a decision,
# reading its visible typed text. The largest real page found (a dense handwritten note,
# a map) has under 30,000 paths.
PAGE_MAX_PATHS = 50_000
PAGE_MAX_ITEMS = 500_000
OVER_CAP_REASON = "drawings_over_cap"

OCR_FONT = re.compile(r"GlyphLess|^\.SF|^\.Apple|^\.Helvetica", re.IGNORECASE)
SPACES = frozenset({0x20, 0xA0, 0x09, 0x0A, 0x0D, 0x3000})

ROUTE = {
    "born_digital": "text_layer",
    "mixed_ink": "text_layer_and_ink_regions",
    "mixed_hidden_text": "visible_text_layer",
    "scan_no_text": "vision_page",
    "scan_ocr": "vision_page",
    "handwritten": "vision_page",
    "handwritten_ocr": "vision_page",
    "vector_no_text": "vision_page",
    "blank": "nothing",
}

# Fix reasons (and notice codes) of the pages and regions kept as images.
SCANNED_PAGE = "scanned_page"
HANDWRITTEN_PAGE = "handwritten_page"
HANDWRITING_ON_PAGE = "handwriting_on_page"
UNREAD_PAGE = "unread_page"  # painted, but nothing could be read from it
# Layout raised while reading the page (a bug, not a property of the page): kept as its image,
# the other pages are read. Set by `pdf_pages.page_facts`, never by `kept_reason`.
PAGE_READ_FAILED = "page_read_failed"
# The page could not be drawn in the probe's child process (it crashed or ran out of time or
# memory there): not read at all, no picture of it either. Set by `pdf_pages.page_facts`.
PAGE_NOT_RENDERED = "page_not_rendered"
# The page reader took the page and did not build it, so it is not converted yet: its picture,
# with the text lines the PDF stores (`page_reader_pass`). One code for each cause.
READER_SERVICE_FAILED = "reader_service_failed"  # the model service gave no answer
READER_LIMIT_REACHED = "reader_limit_reached"  # a spend limit refused the request
READER_ANSWER_UNUSABLE = "reader_answer_unusable"  # refused, or no answer that could be used
UNREAD_BY_READER = frozenset({READER_SERVICE_FAILED, READER_LIMIT_REACHED, READER_ANSWER_UNUSABLE})
# The reasons of what is kept as an image: a whole page, and with it a region of handwriting on
# a typed page.
KEPT_PAGE_REASONS = (
    frozenset({SCANNED_PAGE, HANDWRITTEN_PAGE, UNREAD_PAGE, PAGE_READ_FAILED, PAGE_NOT_RENDERED})
    | UNREAD_BY_READER
)
KEPT_IMAGE_REASONS = KEPT_PAGE_REASONS | {HANDWRITING_ON_PAGE}


# ---------------------------------------------------------------------------- visibility


def drawn_size(span: dict[str, Any]) -> float:
    """The size a span's glyphs are drawn at, in points. It is the span's stated size, except
    for a font whose glyphs are measured in pixels: dvips writes each bitmap font as a Type 3
    font with the matrix [1 0 0 -1 0 0] and sets it at 72 over the printer's resolution, so
    10 pt text is stated as 0.24 pt (300 dpi) or 0.12 pt (600 dpi). There the font's height in
    its own units times the stated size is what the reader sees. Layout writes this over the
    span's `size` where it reads the text (`page_text._text_blocks`)."""
    size = float(span.get("size", TINY_PT))
    if size >= TINY_PT:
        return size
    height = float(span.get("ascender", 1.0)) - float(span.get("descender", 0.0))
    return size * height if size * height >= TINY_PT else size


def span_hidden(span: dict[str, Any]) -> bool:
    """A rawdict span nobody sees: render mode 3 (neither filled nor stroked), drawn under
    TINY_PT points (`drawn_size`), or an alpha of 5 % or less, unless it is text used as a
    clip (C1.4). Text in the colour of what is behind it needs the rendered page
    (`_flat_spans`)."""
    return _unpainted(span) or drawn_size(span) < TINY_PT


def _unpainted(span: dict[str, Any]) -> bool:
    """Render mode 3 or an alpha near 0: how an OCR program or a tablet writes its guess at
    a page's words. Text that is painted and cannot be seen (tiny, or in the colour of what
    is behind it) is hidden too, and says nothing about the page being a scan."""
    flags = int(span.get("char_flags", CHAR_FILLED))
    if not flags & (CHAR_FILLED | CHAR_STROKED):
        return True
    return int(span.get("alpha", 255)) <= INVISIBLE_ALPHA and not flags & CHAR_CLIPPED


# A sideways page (WS14.3): at least SIDEWAYS_SHARE of the characters of a page with no
# /Rotate run up the page (turn it 90 degrees clockwise to read it) or down it (270), and
# the page has SIDEWAYS_MIN_CHARS characters. A label set sideways on an upright page (a
# figure's axis, an arXiv stamp) is nowhere near it.
SIDEWAYS_SHARE = 0.8
SIDEWAYS_MIN_CHARS = 60


def sideways_turn(page: pymupdf.Page) -> int:
    """How far to turn the page clockwise to read it: 90 or 270 when it was saved sideways
    with no /Rotate (a landscape page printed to PDF, `sidewaystable`), else 0. Only visible
    text votes (`span_hidden`)."""
    if page.rotation % 360 or glyph_boxes.textless(page):
        return 0
    # Glyph by glyph (below) costs ten times this look, which settles nearly every page.
    plain = glyph_boxes.read_text(page, "dict", flags=0)["blocks"]
    lines = [line for block in plain for line in block.get("lines", ())]
    if lines and not any(abs(line["dir"][0]) < 0.02 for line in lines):
        return 0
    if not lines and not glyph_boxes.look_for_text(page):
        return 0
    up = down = total = 0
    for block in glyph_boxes.dict_blocks(page, flags=0):
        for line in block.get("lines", ()):
            n = sum(
                1
                for span in line["spans"]
                if not span_hidden(span)
                for ch in span["text"]
                if _ink(ch)
            )
            total += n
            dx, dy = line["dir"]
            if abs(dx) < 0.02 and dy < 0:
                up += n
            elif abs(dx) < 0.02 and dy > 0:
                down += n
    if total < SIDEWAYS_MIN_CHARS:
        return 0
    if up >= SIDEWAYS_SHARE * total:
        return 90
    return 270 if down >= SIDEWAYS_SHARE * total else 0


def turn_page(page: pymupdf.Page) -> int:
    """Set the page's /Rotate to the turn that reads it (`sideways_turn`) and return it. In
    the open document only: everything that reads the page after this sees it upright, in
    the display frame a /Rotate page has. Every reader that opens a PDF and works with
    layout's boxes calls this on the pages it uses."""
    turn = sideways_turn(page)
    if turn:
        page.set_rotation(turn)
    return turn


# ActualText: a file can replace the characters a span draws by the text it says they mean
# (Chrome writes it for Hindi conjuncts and CJK, tagged PDFs for a figure's label or a scan's
# hidden layer). MuPDF applies it to every span it covers; the plain reading
# (`pymupdf.TEXT_IGNORE_ACTUALTEXT`: each glyph's own character) keeps the labels a replacement
# drops but turns the script ActualText exists for into U+FFFD, Kangxi radicals or private-use
# codes. `actualtext_flag` chooses once per page.
MAX_XREF_SCAN = 200_000  # objects looked at for "/ActualText"; a file with more reads as today


def _undecoded(char: str) -> bool:
    """U+FFFD, a Kangxi radical (U+2F00 to U+2FDF) or a private-use character: what the
    glyphs of a script come out as when its text is not decoded."""
    return char == "\ufffd" or "\u2f00" <= char <= "\u2fdf" or unicodedata.category(char) == "Co"


def _printed(text: str) -> str:
    """A reading without what ActualText may change at no loss: spaces, hyphens (a file marks a
    hyphen at a line end as a soft one), format characters, and composed against decomposed
    forms. Two readings equal in this say the same words."""
    return "".join(
        c
        for c in unicodedata.normalize("NFKC", text)
        if not c.isspace() and c not in "-\u2010\u2011" and unicodedata.category(c) != "Cf"
    )


class _ActualTextFacts:
    """What is known of one open document's ActualText, kept on the document object (PyMuPDF
    documents take attributes, and nothing else is shared between the steps that read a
    page: the text pass, the equation readers and the probe open the file on their own), so
    that each reader of a page finds the choice made for it."""

    def __init__(self) -> None:
        self.carries: bool | None = None  # an object or a form says "/ActualText" somewhere
        self.flags: dict[int, int] = {}  # page number -> the flag its readers add


def _carries_actualtext(doc: pymupdf.Document) -> bool:
    """Whether some object (a structure element, a property list) or form XObject of the
    document holds ActualText. It can sit in any of them, so the objects are read once; a
    page's own content is read by `actualtext_flag`."""
    try:
        for xref in range(1, min(doc.xref_length(), MAX_XREF_SCAN)):
            text = doc.xref_object(xref, compressed=False)
            if "/ActualText" in text:
                return True
            if (
                "/Form" in text
                and doc.xref_is_stream(xref)
                and b"ActualText" in (doc.xref_stream(xref) or b"")
            ):
                return True
    except (RuntimeError, ValueError):  # a damaged object: read as today
        return False
    return False


def actualtext_flag(page: pymupdf.Page) -> int:
    """`pymupdf.TEXT_IGNORE_ACTUALTEXT` where the page is to be read without ActualText, else 0.
    Every reader of a page's characters adds it to the flags it reads with, so that no two
    steps disagree about what the page says.

    A page that carries ActualText is read both ways. It keeps ActualText where the two
    readings say the same words (`_printed`: what differs is then a soft hyphen or a space the
    file knows better), and where the plain reading holds more U+FFFD, Kangxi radicals and
    private-use characters than the reading with it (the script ActualText exists for); any
    other page reads without it, so the labels a replacement dropped come back. No choice is
    made per span. A page with no ActualText is not read twice, and its flag is 0. Made once
    a page and kept on the document."""
    doc = page.parent
    if doc is None:  # a page whose document is gone cannot be read twice
        return 0
    facts = vars(doc).setdefault("_actualtext_facts", _ActualTextFacts())
    if page.number not in facts.flags:
        if facts.carries is None:
            facts.carries = _carries_actualtext(doc)
        facts.flags[page.number] = _choose(page, facts.carries)
    return facts.flags[page.number]


def _choose(page: pymupdf.Page, carries: bool) -> int:
    try:
        if not carries and b"ActualText" not in page.read_contents():
            return 0
        with_text = page.get_text("text", flags=TEXT_FLAGS)
        plain = page.get_text("text", flags=TEXT_FLAGS | pymupdf.TEXT_IGNORE_ACTUALTEXT)
    except (RuntimeError, ValueError):  # a page that cannot be read twice reads as today
        return 0
    if _printed(plain) == _printed(with_text):
        return 0
    if sum(map(_undecoded, plain)) > sum(map(_undecoded, with_text)):
        return 0
    return pymupdf.TEXT_IGNORE_ACTUALTEXT


def origin_key(origin: Sequence[float]) -> tuple[int, int]:
    """A character's origin rounded to half a point: how layout's characters are matched
    to the covered ones found in the paint-order trace (both in unrotated page space)."""
    return round(origin[0] * 2), round(origin[1] * 2)


def origin_keys(origins: Iterable[Sequence[float]]) -> list[tuple[int, int]]:
    """`origin_key` of each origin: one call for a span's characters."""
    return [(round(x * 2), round(y * 2)) for x, y in origins]


def is_covered(char: Mapping[str, Any], covered: Collection[tuple]) -> bool:
    """Is this character of a raw text dictionary one of `TextStats.covered`?"""
    key = origin_key(char["origin"])
    return key in covered or _spot(key, char["origin"], char["c"]) in covered


def _spot(key: tuple[int, int], origin: Sequence[float], char: str) -> tuple:
    """A character by its exact place, where another one that is seen shares its `origin_key`."""
    return (*key, round(origin[0] * 20), round(origin[1] * 20), char)


def _ink(ch: str) -> bool:
    return ord(ch[:1] or " ") not in SPACES


# ---------------------------------------------------------------------------- results


@dataclass
class TextStats:
    visible_chars: int = 0
    invisible_chars: int = 0  # render mode 3 or alpha ~0
    covered_chars: int = 0  # painted, then covered by an image or a fill painted later
    # Painted where nobody can see it: under TINY_PT, or flat on the rendered page. Left out
    # and counted in the notice like the two above, and not evidence of an OCR layer: a typed
    # page with a long white sentence is still a typed page (`untrusted` leaves it out).
    unseen_chars: int = 0
    ocr_font_chars: int = 0  # GlyphLessFont (Tesseract), Apple ".SF..." (iOS)
    # Origins (`origin_key`) of the characters layout must leave out although their span
    # looks visible: covered ones, and clip text nothing was painted through (counted as
    # invisible). With the character where another one that is seen starts on the same spot.
    covered: set[tuple] = field(default_factory=set)
    text_share: float = 0.0  # share of the page the visible text's boxes cover
    uncovered_picture: float = 0.0  # share of the page that is picture with no visible text
    # Measured only when the picture rule might apply: the share of the page, outside the
    # text, with ink on it (`_ink_outside_text`); 1.0 when it was not measured.
    picture_ink: float = 1.0
    body_chars: int = 0  # visible characters that are not furniture (`_furniture`)
    # ... and, for a page of writing, a header or footer line longer than a page number is
    # not furniture either (a typed header over notes is a typed header).
    typed_chars: int = 0

    @property
    def untrusted(self) -> int:
        return self.invisible_chars + self.covered_chars

    @property
    def left_out(self) -> int:
        """Every character of the page's text layer that the reader leaves out."""
        return self.untrusted + self.unseen_chars


@dataclass
class InkStats:
    analysed: bool = True  # False: over a count of work, or the clock guard fired
    cause: str = ""  # ... why: INK_WORK or INK_TIME (`InkBudget`)
    over_cap: bool = False  # too many drawings to read at all (`too_complex`)
    paths: int = 0  # visible drawings
    marks: int = 0  # ... that are not only straight lines (a paper template's rules)
    items: int = 0  # their path items
    candidates: int = 0  # small curved complex subpaths, repeats included
    repeated: int = 0  # ... with a twin on the page (same perimeter, area and turning)
    strokes: int = 0  # handwriting-like one-off strokes
    filled_strokes: int = 0
    pen_share: float = 0.0  # share of filled strokes near their colour's median width
    annot_strokes: int = 0  # strokes in /Ink annotations
    rows: int = 0  # bands of writing
    size_twins: float = 0.0  # share of strokes with a same-size twin
    stroke_boxes: list[BBox] = field(default_factory=list)  # display space

    @property
    def repeat_share(self) -> float:
        return self.repeated / self.candidates if self.candidates else 0.0

    @property
    def clean(self) -> bool:
        """Ink one hand wrote: few exact repeats, one pen width (filled strokes), few
        strokes with a same-size twin (`decide`)."""
        return (
            self.repeat_share <= INK_MAX_REPEATS
            and _pen_like(self)
            and self.size_twins <= SIZE_TWIN_MAX
        )


@dataclass
class PageTypeResult:
    kind: str
    trust: str  # which characters may be used: "all" | "visible_only" | "none" | "empty"
    route: str
    reasons: list[str]
    text: TextStats
    ink: InkStats
    image_coverage: float
    producer: str = "other"
    # The clockwise turn (90 or 270) a page saved with no /Rotate was read with (`turn_page`),
    # else 0. Not in the stored record: the notice `page_turned` says it.
    turn: int = 0

    def to_record(self, page: int) -> PageType:
        """The content-free record stored on the result (`core.types.PageType`)."""
        from readablestem.core.types import PageType

        return PageType(
            page=page,
            kind=self.kind,
            trust=self.trust,
            route=self.route,
            reasons=list(self.reasons),
            visible_chars=self.text.visible_chars,
            invisible_chars=self.text.invisible_chars,
            covered_chars=self.text.covered_chars,
            unseen_chars=self.text.unseen_chars,
            image_coverage=round(self.image_coverage, 3),
            ink_strokes=self.ink.strokes,
            annot_strokes=self.ink.annot_strokes,
            ink_cause=None if self.ink.analysed else self.ink.cause or INK_WORK,
            producer=self.producer,
            classifier_version=CLASSIFIER_VERSION,
        )


class InkOverrun(Exception):
    """The ink analysis of a page stopped: `cause` is INK_WORK (a count ran out) or INK_TIME
    (the clock guard fired)."""

    def __init__(self, cause: str) -> None:
        super().__init__(cause)
        self.cause = cause


class InkBudget:
    """What the ink analysis may spend (C1.6, plan WS14.9). Counted in work, per page: at most
    INK_MAX_SEGMENTS pieces of path (`cut`), with INK_MAX_ITEMS checked by the callers. A
    clock is only a guard against a hang: `seconds` (INK_GUARD_S unless given) from the start
    of each page (`page`), or with `per_page` False one deadline for everything (the upload
    probe). `items` is an allowance of path items for the whole document (`take`; None, the
    conversion's case, for none). `ran_out` says the guard fired, so something was left
    unread; whoever made the budget says so in the conversion's facts
    (`core.types.NotFinished`), because a slower machine reaches it and a faster one does not."""

    def __init__(
        self,
        seconds: float | None = None,
        *,
        per_page: bool = True,
        items: int | None = None,
        segments: int | None = None,
    ) -> None:
        self.seconds = INK_GUARD_S if seconds is None else seconds
        self.per_page = per_page
        self.items_left = items
        self.segments = INK_MAX_SEGMENTS if segments is None else segments
        self.ran_out = False
        self._cut = 0
        self._deadline = time.monotonic() + self.seconds

    def page(self) -> None:
        """A page starts: nothing of it is cut yet, and with a guard per page its clock
        starts again."""
        self._cut = 0
        if self.per_page:
            self._deadline = time.monotonic() + self.seconds

    def take(self, items: int) -> bool:
        """Spend `items` path items of the document's allowance; False when they do not fit,
        and then nothing is left for the pages after it either."""
        if self.items_left is None:
            return True
        if items > self.items_left:
            self.items_left = 0
            return False
        self.items_left -= items
        return True

    def cut(self, pieces: int) -> None:
        """Count `pieces` of path the analysis made; over the page's allowance it stops."""
        self._cut += pieces
        if self._cut > self.segments:
            raise InkOverrun(INK_WORK)

    def left(self) -> bool:
        if time.monotonic() < self._deadline:
            return True
        self.ran_out = True
        return False

    def check(self) -> None:
        """Stop the analysis when the guard has fired."""
        if not self.left():
            raise InkOverrun(INK_TIME)


# ---------------------------------------------------------------------------- geometry


def _area(r: Sequence[float]) -> float:
    return max(0.0, r[2] - r[0]) * max(0.0, r[3] - r[1])


def _clip(r: Sequence[float], w: float, h: float) -> BBox:
    return (max(r[0], 0.0), max(r[1], 0.0), min(r[2], w), min(r[3], h))


def _core_inside(box: Sequence[float], outer: Sequence[float]) -> bool:
    """The middle COVER_CORE of `box` lies inside `outer`."""
    mx = (1 - COVER_CORE) / 2 * (box[2] - box[0])
    my = (1 - COVER_CORE) / 2 * (box[3] - box[1])
    return (
        outer[0] <= box[0] + mx
        and box[2] - mx <= outer[2]
        and outer[1] <= box[1] + my
        and box[3] - my <= outer[3]
    )


class _Grid:
    """Coarse occupancy grid: the union area of many boxes, cheaply."""

    def __init__(self, w: float, h: float, n: int = GRID) -> None:
        self.w, self.h, self.n = w, h, n
        self.cells: set[int] = set()

    def add(self, r: Sequence[float]) -> None:
        n, w, h = self.n, self.w, self.h
        if w <= 0 or h <= 0:
            return
        i0 = max(0, math.ceil(r[0] / w * n - 0.5))  # cells whose centre is inside the box
        i1 = min(n - 1, math.floor(r[2] / w * n - 0.5))
        j0 = max(0, math.ceil(r[1] / h * n - 0.5))
        j1 = min(n - 1, math.floor(r[3] / h * n - 0.5))
        for j in range(j0, j1 + 1):
            self.cells.update(range(j * n + i0, j * n + i1 + 1))

    @property
    def fraction(self) -> float:
        return len(self.cells) / (self.n * self.n)


class _Display:
    """Unrotated page coordinates -> display coordinates (layout's frame)."""

    def __init__(self, page: pymupdf.Page) -> None:
        m = page.rotation_matrix
        self.m = (m.a, m.b, m.c, m.d, m.e, m.f)
        self.rotated = page.rotation % 360 != 0

    def box(self, r: Sequence[float]) -> BBox:
        if not self.rotated:
            return r[0], r[1], r[2], r[3]
        a, b, c, d, e, f = self.m
        x0, y0 = r[0] * a + r[1] * c + e, r[0] * b + r[1] * d + f
        x1, y1 = r[2] * a + r[3] * c + e, r[2] * b + r[3] * d + f
        return min(x0, x1), min(y0, y1), max(x0, x1), max(y0, y1)


# ---------------------------------------------------------------------------- images


def image_boxes(page: pymupdf.Page) -> tuple[list[BBox], float]:
    """Visible boxes of raster images (unrotated page space) and their union coverage of
    the page. MuPDF's image blocks are clipped by the clip path in force, unlike
    get_image_info and get_bboxlog (Google Docs and Canva crop screenshots with clip
    paths); "blocks" output does not decode or copy any image. The page is its CropBox
    (what a reader sees), in whose frame MuPDF gives every box: a scan cropped to trim
    the scanner's margins covers all of it."""
    frame = page.cropbox  # the visible page: text, images and drawings are read in its frame
    grid = _Grid(frame.width, frame.height)
    boxes = []
    for block in page.get_text("blocks", flags=IMAGE_FLAGS):
        if block[6] != 1:
            continue
        box = _clip(block[:4], frame.width, frame.height)
        if _area(box) > 0:
            boxes.append(box)
            grid.add(box)
    return boxes, grid.fraction


# ---------------------------------------------------------------------------- text


def text_stats(
    page: pymupdf.Page,
    raw_blocks: Iterable[dict[str, Any]],
    images: Sequence[BBox],
    drawings: Sequence[dict[str, Any]] | None = None,
) -> TextStats:
    """Visible, invisible and covered characters, from the rawdict layout extracts.

    The paint order is read only when a visible span lies inside an image or an opaque
    filled shape (`_maybe_covered`), so a page with neither costs nothing more."""
    stats = TextStats()
    tall = page.cropbox.height
    spans: list[BBox] = []
    glyphs: list[BBox] = []  # what the visible text covers, for the shares
    clips: list[tuple[BBox, list[tuple[int, int]], int]] = []
    boxes = _fill_boxes(images, drawings)
    fills = None if boxes is None else _Strips((b, b) for b in boxes)
    maybe_flat: list[tuple[BBox, list[tuple[int, int]], dict[str, Any]]] = []  # `_flat_spans`
    for block in raw_blocks:
        if block.get("type") != 0:
            continue
        for line in block.get("lines", ()):
            for span in line.get("spans", ()):
                n = sum(1 for ch in span.get("chars", ()) if _ink(ch.get("c", "")))
                if n == 0:
                    continue
                if OCR_FONT.search(span.get("font") or ""):
                    stats.ocr_font_chars += n
                if span_hidden(span):
                    if _unpainted(span):
                        stats.invisible_chars += n
                    else:
                        stats.unseen_chars += n
                    continue
                stats.visible_chars += n
                b = span["bbox"]
                spans.append((b[0], b[1], b[2], b[3]))
                if not _furniture(span, line.get("dir"), b, tall):
                    stats.body_chars += n
                if not _furniture(span, line.get("dir"), b, tall, short=n):
                    stats.typed_chars += n
                if _axis_aligned(line.get("dir")):
                    glyphs.append((b[0], b[1], b[2], b[3]))
                else:  # a slanted line's box is mostly empty page: its characters' boxes
                    glyphs.extend(
                        (g[0], g[1], g[2], g[3])
                        for ch in span.get("chars", ())
                        if _ink(ch.get("c", "")) and (g := ch.get("bbox"))
                    )
                if (run := _clip_run(span)) is not None:
                    clips.append(run)
                elif _may_be_flat(span, b, fills):
                    # A thin or no-break space paints nothing anywhere: not "text left out".
                    origins = [
                        origin_key(ch["origin"])
                        for ch in span["chars"]
                        if _ink(ch["c"]) and not ch["c"].isspace()
                    ]
                    if origins:
                        maybe_flat.append(((b[0], b[1], b[2], b[3]), origins, span))
    _text_shares(page, stats, glyphs, images)
    if spans and _maybe_covered(spans, images, drawings, fills):
        covered = _covered(page, _thick_strokes(drawings))
        if covered:
            stats.covered = covered
            stats.covered_chars = min(len(covered), stats.visible_chars)
            stats.visible_chars -= stats.covered_chars
    if clips:
        hidden = _cover_test(page, clips)
        for (_, origins, _), gone in zip(clips, hidden, strict=True):
            if gone:  # a clip that nothing was painted through: nobody sees it
                _hide(stats, origins)
    # Text the render shows nothing of (`_flat_spans`): left out like text in render mode 3.
    # What a cover already hides is not looked at again.
    maybe_flat = [run for run in maybe_flat if not stats.covered.issuperset(run[1])]
    if maybe_flat:
        for (_, origins, _), gone in zip(maybe_flat, _flat_spans(page, maybe_flat), strict=True):
            if gone:
                _hide(stats, origins, seen_by_nobody=True)
    return stats


@dataclass(frozen=True)
class Unseen:
    """What nobody sees on a page although its span looks visible. Nothing in it can be changed:
    it is kept with the open document (`pdf_pages.access`)."""

    covered: frozenset[tuple]  # `TextStats.covered`, for `is_covered`
    faint: tuple[BBox, ...]  # the boxes of those characters, in unrotated page space
    tiny: tuple[BBox, ...]  # ... and of the spans printed under TINY_PT


def unseen(page: pymupdf.Page) -> Unseen:
    """`Unseen` of a page read outside layout. The boxes are the fitted ones (`glyph_boxes`): a
    large integral hangs below the box its font states."""
    raw = glyph_boxes.raw_blocks(page)
    if not raw:  # a page of pen strokes, or a scan: no character for a picture or a fill to hide
        return Unseen(frozenset(), (), ())
    stats = text_stats(page, raw, image_boxes(page)[0], page_drawings(page))
    spans = [s for block in raw for line in block.get("lines", ()) for s in line["spans"]]
    chars = (ch for span in spans for ch in span["chars"]) if stats.covered else ()
    return Unseen(
        frozenset(stats.covered),
        tuple(tuple(ch["bbox"]) for ch in chars if is_covered(ch, stats.covered)),
        tuple(tuple(s["bbox"]) for s in spans if span_hidden(s) and not _unpainted(s)),
    )


def wash_out(
    pixmap: pymupdf.Pixmap, faint: Sequence[pymupdf.Rect], tiny: Sequence[pymupdf.Rect]
) -> None:
    """Paint out the characters nobody sees (`Unseen`, in the picture's own space): what no
    person reads there, a model does. A `faint` one is painted in its box's middle colour where
    the picture is flat in it (FLAT_CONTRAST), a `tiny` one in the colour round it where that is
    flat. A box with a picture or other ink there is left as it is."""
    import numpy as np

    levels, weights = _linear_levels(), np.array([0.2126, 0.7152, 0.0722])
    for box, frame in [*((box, 0) for box in faint), *((box, 1) for box in tiny)]:
        x0, y0, x1, y1 = box.irect
        area = pymupdf.IRect(x0 - frame, y0 - frame, x1 + frame, y1 + frame) & pixmap.irect
        if area.is_empty:
            continue
        part = pymupdf.Pixmap(pixmap.colorspace, area, False)
        part.copy(pixmap, area)
        rows = np.frombuffer(part.samples, dtype=np.uint8).reshape(area.height, area.width, 3)
        edges = (rows[0], rows[-1], rows[:, 0], rows[:, -1])
        pixels = np.concatenate(edges) if frame else rows.reshape(-1, 3)
        lum = levels[pixels] @ weights
        if (frame or lum.min() < lum.max()) and _flat(float(lum.max()), float(lum.min())):
            pixmap.set_rect(area, tuple(int(v) for v in np.median(pixels, axis=0)))


def _flat(light: float, dark: float) -> bool:
    return (light + 0.05) / (dark + 0.05) < FLAT_CONTRAST


def _hide(
    stats: TextStats, origins: Iterable[tuple[int, int]], *, seen_by_nobody: bool = False
) -> None:
    """Characters nobody sees although their span looks visible: their origins are what
    layout leaves out (`TextStats.covered`). A clip nothing was painted through is counted
    as invisible; text that is flat on the render (`seen_by_nobody`) as unseen."""
    new = {o for o in origins if o not in stats.covered}
    stats.covered |= new
    n = min(len(new), stats.visible_chars)
    if seen_by_nobody:
        stats.unseen_chars += n
    else:
        stats.invisible_chars += n
    stats.visible_chars -= n


def _fill_boxes(
    images: Sequence[BBox], drawings: Sequence[dict[str, Any]] | None
) -> list[BBox] | None:
    """What can lie behind text and change its background: the images (MuPDF's image
    blocks include shadings) and the opaque filled shapes, each at least 4 pt^2. None when
    the drawings were not read (`_maybe_covered` looks at the paint order then)."""
    if drawings is None:
        return None
    shapes = list(images)
    for d in drawings:
        fill = d.get("fill")
        opacity = d.get("fill_opacity")
        if fill is None or (isinstance(opacity, int | float) and opacity <= INVISIBLE_OPACITY):
            continue
        rect = d.get("rect")
        if rect is not None and _area(rect) >= 4.0:
            shapes.append((rect[0], rect[1], rect[2], rect[3]))
    return shapes


@functools.cache
def _linear_levels() -> Any:
    """Linear light of each of the 256 levels of an sRGB channel, as a numpy array."""
    import numpy as np

    return np.array([contrast.relative_luminance((v, v, v)) for v in range(256)])


def _may_be_flat(span: dict[str, Any], box: Sequence[float], fills: _Strips[BBox] | None) -> bool:
    """The span could be lost on the page: its colour is light (`FLAT_LIGHT` against white),
    or it lies over an image or an opaque fill (`_across`: a rule that touches its edge is not
    behind it). Dark text on the bare page is seen, and needs no render."""
    if fills is None:
        return False  # drawings not read: a page that complex is kept as its image anyway
    rgb = int(span.get("color") or 0)
    white = contrast.contrast_ratio((rgb >> 16 & 0xFF, rgb >> 8 & 0xFF, rgb & 0xFF), contrast.WHITE)
    if white < FLAT_LIGHT:
        return True
    b = (box[0], box[1], box[2], box[3])
    return any(_across(b, f) for f in fills.near(b))


def _flat_spans(
    page: pymupdf.Page, runs: Sequence[tuple[BBox, list[tuple[int, int]], dict[str, Any]]]
) -> list[bool]:
    """For each run (a span and its box, unrotated): is the text lost in what is behind it,
    the rendered page flat inside the box and of the text's own colour? Dark text whose box
    is all white was not lost: its box is not where it is drawn (a large integral hangs below
    the box its font states), or something covers it, which `_covered` sees. One
    render of the page at FLAT_DPI, with its annotations (the whole page: MuPDF paints a
    clipped region of a picture whose stated size is not its real one as one black patch).
    The lightest and darkest pixels of the box are compared as WCAG luminance; a box whose
    contrast is under FLAT_CONTRAST shows no text. Nothing is rendered, and no text is hidden,
    on a page with a picture over the pixel budget (`core.images`: it is never decoded), or
    when the page cannot be rendered: the text is kept."""
    import numpy as np

    try:
        if not all(within_budget(i["width"], i["height"]) for i in page.get_image_info()):
            return [False] * len(runs)
        pix = glyph_boxes.draw(page, dpi=FLAT_DPI, colorspace=pymupdf.csRGB, alpha=False)
    except Exception:  # a page MuPDF cannot paint: its text is kept
        return [False] * len(runs)
    pixels = np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.height, pix.width, 3)
    scale = FLAT_DPI / 72
    display = _Display(page)
    levels, weights = _linear_levels(), np.array([0.2126, 0.7152, 0.0722])
    verdicts = []
    for run in runs:
        x0, y0, x1, y1 = display.box(run[0])
        # One pixel more on every side: a hairline glyph (a minus sign, a bar) has a box thinner
        # than a pixel, and its ink lands on the rows beside it. Ink next to the box can only
        # keep text, never hide it.
        left, top = max(0, int(x0 * scale) - 1), max(0, int(y0 * scale) - 1)
        right, bottom = min(pix.width, int(x1 * scale) + 2), min(pix.height, int(y1 * scale) + 2)
        if right <= left or bottom <= top:
            verdicts.append(False)
            continue
        lum = levels[pixels[top:bottom, left:right]] @ weights
        light, dark = float(lum.max()), float(lum.min())
        rgb = int(run[2].get("color") or 0)
        own = contrast.relative_luminance((rgb >> 16 & 0xFF, rgb >> 8 & 0xFF, rgb & 0xFF))
        behind, alpha = float(lum.mean()), int(run[2].get("alpha", 255)) / 255
        text = alpha * own + (1 - alpha) * behind
        verdicts.append(_flat(max(light, text), min(dark, text)))
    return verdicts


def _furniture(
    span: dict[str, Any],
    direction: Sequence[float] | None,
    box: Sequence[float],
    height: float,
    short: int | None = None,
) -> bool:
    """Text that is a page's furniture, not its body: translucent (a watermark), slanted, or in
    the header or footer band (a running header, a page number, a stamp). A text layer made only
    of furniture does not cover a picture it lies over (`TEXT_NOT_COVERING`)."""
    if int(span.get("alpha", 255)) < FURNITURE_ALPHA or not _axis_aligned(direction):
        return True
    middle = (box[1] + box[3]) / 2
    if short is not None and short > PAGE_NUMBER_CHARS:  # (strict: a typed header is text)
        return False
    return middle < FURNITURE_BAND * height or middle > (1 - FURNITURE_BAND) * height


def _axis_aligned(direction: Sequence[float] | None) -> bool:
    if not direction:
        return True
    return min(abs(direction[0]), abs(direction[1])) < 0.02


def _text_shares(
    page: pymupdf.Page, stats: TextStats, spans: Sequence[BBox], images: Sequence[BBox]
) -> None:
    """How much of the page the visible text covers (`spans`: the boxes of its lines, or of
    its characters on a slanted line), and how much of it is picture that no visible text
    lies over (`UNCOVERED_PICTURE`)."""
    frame = page.cropbox
    text = _Grid(frame.width, frame.height, SHARE_GRID)
    for box in spans:
        text.add(box)
    stats.text_share = text.fraction
    if images:
        pictures = _Grid(frame.width, frame.height, SHARE_GRID)
        for box in images:
            pictures.add(box)
        stats.uncovered_picture = len(pictures.cells - text.cells) / (pictures.n * pictures.n)
        if (
            spans
            and pictures.fraction >= PAGE_PICTURE
            and stats.uncovered_picture >= UNCOVERED_PICTURE
            and stats.text_share < THIN_TEXT
            and stats.body_chars < BODY_MAX
        ):
            stats.picture_ink = _ink_outside_text(page, spans)


def _ink_outside_text(page: pymupdf.Page, spans: Sequence[BBox]) -> float:
    """The share of the page, outside the boxes of the visible text, whose tone differs
    from the page's usual one (a low-resolution render): writing, a drawing or a photo's
    detail on a picture the text layer does not cover. A blank or see-through picture over
    typed text has none. Measured only for a page the picture rule might apply to."""
    pix = glyph_boxes.draw(page, dpi=INK_RENDER_DPI, colorspace=pymupdf.csGRAY, alpha=False)
    width, height = pix.width, pix.height
    samples = pix.samples
    if width < 8 or height < 8:
        return 0.0
    step = max(1, len(samples) // 4096)
    usual = sorted(samples[::step])[len(samples[::step]) // 2]
    display, frame = _Display(page), page.rect
    sx, sy = width / frame.width, height / frame.height
    text = bytearray(width * height)
    for span in spans:
        x0, y0, x1, y1 = display.box(span)
        for y in range(max(0, int(y0 * sy) - 1), min(height, int(y1 * sy) + 2)):
            for x in range(max(0, int(x0 * sx) - 1), min(width, int(x1 * sx) + 2)):
                text[y * width + x] = 1
    ink = sum(
        1 for i, value in enumerate(samples) if not text[i] and abs(value - usual) >= INK_TONE_DELTA
    )
    return ink / (width * height)


def _clip_run(span: dict[str, Any]) -> tuple[BBox, list[tuple[int, int]], int] | None:
    """Text used as a clip that paints nothing itself (render mode 7: MuPDF gives it the
    CLIPPED flag and alpha 0): a run for the render test, which tells a gradient- or
    picture-filled title (visible) from a clip nothing was painted through (C1.4)."""
    flags = int(span.get("char_flags", CHAR_FILLED))
    if not flags & CHAR_CLIPPED or int(span.get("alpha", 255)) > INVISIBLE_ALPHA:
        return None
    chars = [ch for ch in span.get("chars", ()) if _ink(ch.get("c", ""))]
    if not chars:
        return None
    box = (
        min(ch["bbox"][0] for ch in chars),
        min(ch["bbox"][1] for ch in chars),
        max(ch["bbox"][2] for ch in chars),
        max(ch["bbox"][3] for ch in chars),
    )
    return box, [origin_key(ch["origin"]) for ch in chars], len(chars)


def _maybe_covered(
    spans: Sequence[BBox],
    images: Sequence[BBox],
    drawings: Sequence[dict[str, Any]] | None,
    fills: _Strips[BBox] | None,
) -> bool:
    """Some visible span lies under an image, a shading, an opaque filled shape or a
    thick stroke (either order): the shape spans the middle of the line's height and
    overlaps it sideways, so a box over one word of a line counts (`_covered` then looks
    glyph by glyph). Annotations count: MuPDF lists their appearance with the drawings.
    MuPDF's image blocks include shadings. `fills`: the boxes of `_fill_boxes`."""
    if fills is None:  # unknown: look at the paint order
        fills = _Strips((b, b) for b in (*images, (-1e9, -1e9, 1e9, 1e9)))
    thick = _Strips((b, b) for b in _thick_strokes(drawings) or ())
    return any(_across(s, b) for s in spans for held in (fills, thick) for b in held.near(s))


def _thick_strokes(drawings: Sequence[dict[str, Any]] | None) -> list[BBox] | None:
    """Boxes of the stroked drawings with a pen of at least THICK_STROKE, grown by half
    the pen (a marker scribble or a white bar drawn as a line): strokes that can cover
    the middle of a glyph. None when the drawings were not read (every stroke may)."""
    if drawings is None:
        return None
    boxes = []
    for d in drawings:
        width = float(d.get("width") or 0.0)
        opacity = d.get("stroke_opacity")
        if width < THICK_STROKE or d.get("color") is None:
            continue
        if isinstance(opacity, int | float) and opacity <= INVISIBLE_OPACITY:
            continue
        r, half = d["rect"], width / 2
        boxes.append((r[0] - half, r[1] - half, r[2] + half, r[3] + half))
    return boxes


def _across(span: Sequence[float], shape: Sequence[float]) -> bool:
    """`shape` covers the middle COVER_CORE of `span`'s height somewhere along it."""
    my = (1 - COVER_CORE) / 2 * (span[3] - span[1])
    return (
        shape[1] <= span[1] + my
        and span[3] - my <= shape[3]
        and shape[0] < span[2]
        and span[0] < shape[2]
    )


def _covered(
    page: pymupdf.Page,
    thick: Sequence[BBox] | None = None,
    log: Sequence[tuple[str, BBox]] | None = None,
) -> set[tuple]:
    """Origins of visible characters painted before an image, a shading, a filled shape
    or a thick stroke that covers them, and that do not show through it (`_cover_test`).
    Annotations are painted after the page, so a box drawn with an annotation tool is a
    cover like any other. A stroke is a cover only when it matches one of the `thick`
    strokes (`_thick_strokes`; None: any stroke may be), so the thin rules of a table drawn
    over its cells are not tested. Words typed on the cover can start on the very spot of the
    words under it: such an origin comes with its character. `log`: the page's `get_bboxlog`,
    where it was read already."""
    log = page.get_bboxlog() if log is None else log
    covers = [
        (i, box)
        for i, (kind, box) in enumerate(log)
        if _area(box) >= COVER_MIN_AREA
        and (
            kind in ("fill-image", "fill-imgmask", "fill-path", "fill-shade")
            or (kind == "stroke-path" and (thick is None or any(_same_box(box, t) for t in thick)))
        )
    ]
    if not covers:
        return set()
    at_height = _Strips((box, (i, box)) for i, box in covers)
    # One run per line of a trace span (a span can hold a whole paragraph): the box of its
    # covered glyphs only, so the render test removes nothing else.
    runs: list[tuple[BBox, list[tuple[int, int]], int]] = []  # (glyphs' box, places, chars)
    spans = [
        span
        for span in glyph_boxes.trace(page)
        if span.get("type") in (0, 1) and float(span.get("opacity", 1.0)) > INVISIBLE_OPACITY
    ]
    for s, span in enumerate(spans):
        seq = int(span.get("seqno", -1))
        sbox = span["bbox"]
        later = [b for i, b in at_height.near(sbox) if i > seq and _overlap(sbox, b)]
        if not later:
            continue
        lines: dict[int, list[tuple[Sequence[float], tuple[int, int]]]] = {}
        for c, ch in enumerate(span.get("chars", ())):
            if _ink(_char(ch)) and any(_core_inside(ch[3], b) for b in later):
                lines.setdefault(round(ch[2][1]), []).append((ch[3], (s, c)))
        for glyphs in lines.values():
            box = (
                min(g[0][0] for g in glyphs),
                min(g[0][1] for g in glyphs),
                max(g[0][2] for g in glyphs),
                max(g[0][3] for g in glyphs),
            )
            runs.append((box, [g[1] for g in glyphs], len(glyphs)))
    if not runs:
        return set()
    under = {place for _, places, _ in runs for place in places}
    tested_near = _Strips((box, box) for box, _, _ in runs)
    over = [
        ch[3]
        for s, span in enumerate(spans)
        if any(_overlap(span["bbox"], box) for box in tested_near.near(span["bbox"]))
        for c, ch in enumerate(span.get("chars", ()))
        if (s, c) not in under
    ]
    tested = _cover_test(page, runs, over)
    hidden = {p for (_, places, _), h in zip(runs, tested, strict=True) if h for p in places}
    if not hidden:
        return set()
    shown: set[tuple] = set()
    for s, span in enumerate(spans):
        for c, ch in enumerate(span.get("chars", ())):
            if (s, c) not in hidden:
                key = origin_key(ch[2])
                shown |= {key, _spot(key, ch[2], _char(ch))}
    found: set[tuple] = set()
    for s, c in hidden:
        ch = spans[s]["chars"][c]
        key = origin_key(ch[2])
        found.add(_spot(key, ch[2], _char(ch)) if key in shown else key)
    return found - shown  # (a letter drawn twice on one spot is seen)


def _char(glyph: Sequence[Any]) -> str:
    """The character of a glyph of the paint-order trace."""
    return chr(glyph[0]) if isinstance(glyph[0], int) else str(glyph[0])


STRIP_PT = 16.0  # a line of text with its leading
STRIPS = 320  # (past the largest page taken; what is above or below is in the first or the last)


class _Strips[T]:
    """Things kept by the strips of the page their box reaches, so that a box is held only
    against those at its height: a form can have thousands of words and of ruled cells."""

    def __init__(self, things: Iterable[tuple[Sequence[float], T]] = ()) -> None:
        self._held: defaultdict[int, list[T]] = defaultdict(list)
        for box, thing in things:
            self.add(box, thing)

    def add(self, box: Sequence[float], thing: T) -> None:
        for strip in self._reached(box):
            self._held[strip].append(thing)

    def near(self, box: Sequence[float]) -> Iterable[T]:
        """What was added with a box that can meet `box`, once for each strip both reach."""
        if not self._held:  # (most pages, asked for each word)
            return ()
        reached = self._reached(box)
        if len(reached) == 1:
            return self._held.get(reached[0], ())
        return itertools.chain.from_iterable(self._held.get(strip, ()) for strip in reached)

    def last_first(self, y: float) -> Iterator[T]:
        """What was added with a box that can hold the height `y`, the latest first."""
        return reversed(self._held.get(self._strip(y), []))

    def _reached(self, box: Sequence[float]) -> range:
        a, b = self._strip(box[1]), self._strip(box[3])
        return range(min(a, b), max(a, b) + 1)

    @staticmethod
    def _strip(y: float) -> int:
        return int(min(STRIPS - 1, max(0.0, y / STRIP_PT)))


def _overlap(a: Sequence[float], b: Sequence[float]) -> bool:
    return a[0] < b[2] and b[0] < a[2] and a[1] < b[3] and b[1] < a[3]


def _same_box(a: Sequence[float], b: Sequence[float]) -> bool:
    """Two boxes of one drawing (the paint log's and the drawings list's): they share at
    least half of the smaller one."""
    w = min(a[2], b[2]) - max(a[0], b[0])
    h = min(a[3], b[3]) - max(a[1], b[1])
    if w <= 0 or h <= 0:
        return False
    return w * h >= 0.5 * min(_area(a), _area(b))


def _cover_test(
    page: pymupdf.Page,
    runs: list[tuple[BBox, list[tuple[int, int]], int]],
    over: Sequence[BBox] = (),
) -> list[bool]:
    """For each candidate run of covered text: is it really hidden? Render the page (a
    one-page copy, unrotated, with its annotations: a box drawn with an annotation tool
    hides like one in the page), remove the runs with a redaction that removes text only,
    render again: text that still showed changes pixels in its box. `over`: the boxes of the
    page's other glyphs, which are not looked at: a redaction takes them too where they are
    printed on top of the cover. The largest
    COVER_TEST_SPANS runs are tested; the rest follow the majority. Any failure means
    "not hidden", so the text is kept as it was before this check existed."""
    order = sorted(range(len(runs)), key=lambda i: -runs[i][2])
    tested = order[:COVER_TEST_SPANS]
    verdict: dict[int, bool] = {}
    copy = pymupdf.open()
    try:
        copy.insert_pdf(page.parent, from_page=page.number, to_page=page.number, annots=True)
        # Icons a reader opens or moves (a sticky note, an attached file) hide nothing.
        _drop_icons(copy[0])
        # Annotations become page content first: applying a redaction deletes the ones it
        # touches (a FreeText box), which would make covered text look visible.
        copy.bake(annots=True, widgets=True)
        one = copy[0]
        one.set_rotation(0)
        clip = pymupdf.Rect(runs[tested[0]][0])
        for i in tested[1:]:
            clip |= pymupdf.Rect(runs[i][0])
        clip &= one.rect
        if clip.is_empty:
            return [False] * len(runs)
        matrix = pymupdf.Matrix(COVER_ZOOM, COVER_ZOOM)
        before = one.get_pixmap(matrix=matrix, clip=clip, colorspace=pymupdf.csGRAY, alpha=False)
        boxes = []
        for i in tested:  # a little inside the glyphs, so their neighbours stay
            x0, y0, x1, y1 = runs[i][0]
            inset = min(REDACT_INSET, (x1 - x0) / 4)
            boxes.append(pymupdf.Rect(x0 + inset, y0, x1 - inset, y1))
        _mark_for_removal(copy, one, boxes)
        one.apply_redactions(
            images=pymupdf.mupdf.PDF_REDACT_IMAGE_NONE,
            graphics=pymupdf.mupdf.PDF_REDACT_LINE_ART_NONE,
            text=pymupdf.mupdf.PDF_REDACT_TEXT_REMOVE,
        )
        after = one.get_pixmap(matrix=matrix, clip=clip, colorspace=pymupdf.csGRAY, alpha=False)
        if (before.width, before.height) != (after.width, after.height):
            return [False] * len(runs)
        for i in tested:
            verdict[i] = _unchanged(before, after, clip, runs[i][0], over)
    except Exception:  # a page the redaction cannot rewrite: keep its text
        return [False] * len(runs)
    finally:
        copy.close()
    hidden_votes = sum(verdict.values())
    majority = hidden_votes * 2 > len(verdict)
    return [verdict.get(i, majority) for i in range(len(runs))]


def _mark_for_removal(doc: pymupdf.Document, page: pymupdf.Page, boxes: list[pymupdf.Rect]) -> None:
    """One redaction that holds all the boxes, in place of one for each: every annotation made
    and every change of one looks through all that MuPDF keeps of the pages read before. After
    a hundred pages full of small pictures 24 redactions took 0.1 s on each page."""
    redaction = page.add_redact_annot(boxes[0], fill=(), cross_out=False)
    to_pdf = ~page.transformation_matrix
    corners = [p * to_pdf for box in boxes for p in (box.tl, box.tr, box.bl, box.br)]
    numbers = " ".join(f"{p.x:f} {p.y:f}" for p in corners)
    doc.xref_set_key(redaction.xref, "QuadPoints", f"[{numbers}]")


# Annotations shown as an icon the reader opens or moves: never drawn to hide anything.
ICON_ANNOTS = frozenset(
    {
        pymupdf.mupdf.PDF_ANNOT_TEXT,
        pymupdf.mupdf.PDF_ANNOT_FILE_ATTACHMENT,
        pymupdf.mupdf.PDF_ANNOT_SOUND,
        pymupdf.mupdf.PDF_ANNOT_POPUP,
        pymupdf.mupdf.PDF_ANNOT_CARET,
    }
)


# What a reviewer draws over a page, whose appearance is not the page's own art: the icons
# above, the marks on text (highlight, underline, squiggle, strike-out), the shapes and lines
# around it, and the box of a text box. Its drawings are not figures and not handwriting
# (`without_annotation_art`). A pen stroke (Ink) is not here: it is read as handwriting.
ANNOTATION_ART = ICON_ANNOTS | {
    pymupdf.mupdf.PDF_ANNOT_HIGHLIGHT,
    pymupdf.mupdf.PDF_ANNOT_UNDERLINE,
    pymupdf.mupdf.PDF_ANNOT_SQUIGGLY,
    pymupdf.mupdf.PDF_ANNOT_STRIKE_OUT,
    pymupdf.mupdf.PDF_ANNOT_SQUARE,
    pymupdf.mupdf.PDF_ANNOT_CIRCLE,
    pymupdf.mupdf.PDF_ANNOT_LINE,
    pymupdf.mupdf.PDF_ANNOT_POLYGON,
    pymupdf.mupdf.PDF_ANNOT_POLY_LINE,
    pymupdf.mupdf.PDF_ANNOT_FREE_TEXT,
}
_ART_SLACK = 1.0  # pt: an appearance is inside its annotation's box, bar rounding
_NOT_LISTED = (
    pymupdf.mupdf.PDF_ANNOT_LINK,
    pymupdf.mupdf.PDF_ANNOT_POPUP,
    pymupdf.mupdf.PDF_ANNOT_WIDGET,
    pymupdf.mupdf.PDF_ANNOT_UNKNOWN,
)
_NOT_SHOWN = pymupdf.mupdf.PDF_ANNOT_IS_HIDDEN | pymupdf.mupdf.PDF_ANNOT_IS_NO_VIEW


_PAINT = frozenset({"f", "s", "fs"})


def page_drawings(page: pymupdf.Page) -> list[dict[str, Any]]:
    """`page.get_cdrawings()` with the paint that no clip lets through made invisible.

    A PDF that embeds the art of several pages (an editor's export of a lecture's figures)
    can clip each page to its own part and still carry the rest: painted nowhere, yet listed
    (arXiv 2407.20815 pages 2 and 4: figure rules boxed the text over such art). The extended
    list holds the clips between the drawings, `level` saying how deep each nests; a drawing
    whose box, with half its line width, lies outside the box of a clip it is inside of is
    hidden, and gets opacity 0, which every reader of paint already takes as not seen
    (`paint_visibility`, the ink analysis). The extended list is read for the clips only: it
    splits a filled and stroked path in two where the plain list keeps one, so the plain list
    is the one returned, with the same drawings in the same places (`seqno` ties the two)."""
    drawn = page.get_cdrawings()
    if not drawn:
        return drawn
    clips: list[Sequence[float] | None] = []  # the clip box (None: no box) of each open level
    shown: set[int] = set()
    hidden: set[int] = set()
    for d in page.get_cdrawings(extended=True):
        level = int(d.get("level", 0))
        if d["type"] not in _PAINT:
            del clips[level:]
            clips.append(d.get("scissor") if d["type"] == "clip" else None)
            continue
        pad = float(d.get("width") or 0.0) / 2 if d.get("color") is not None else 0.0
        x0, y0, x1, y1 = d["rect"]
        outside = any(
            box is not None
            and (x1 + pad < box[0] or x0 - pad > box[2] or y1 + pad < box[1] or y0 - pad > box[3])
            for box in clips[:level]
        )
        (hidden if outside else shown).add(d["seqno"])
    gone = hidden - shown
    if gone:
        for d in drawn:
            if d.get("seqno") in gone:
                for key in ("fill_opacity", "stroke_opacity"):
                    if key in d:
                        d[key] = 0.0
    return drawn


def annotations(page: pymupdf.Page, *kinds: int) -> Generator[pymupdf.Annot]:
    """`page.annots(types=kinds)` (of every kind with none given), from one walk over the page's
    list. PyMuPDF starts that list again for each annotation, so 4,000 on a page took a minute. None
    may be deleted during the walk."""
    annot = page.first_annot
    while annot is not None:
        kind = annot.type[0]
        # As PyMuPDF has it: not one of an unknown kind, nor one written in the list itself.
        if kind not in _NOT_LISTED and (not kinds or kind in kinds) and annot.xref:
            yield annot
        annot = annot.next


def without_annotation_art(
    page: pymupdf.Page, drawings: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    """`page.get_cdrawings()` without the drawings that annotations paint (`ANNOTATION_ART`).

    Annotations are painted after the page's own content, so their drawings are the last of
    the list: from the end, every drawing that lies inside the box of a shown annotation is
    one of theirs, and the first that does not is the page's. Of those, the ones inside the
    box of an annotation of `ANNOTATION_ART` are left out; a pen stroke's stay. The page's own
    drawings keep their places in the list. Nothing is changed on the page: the hidden-text
    checks still see an annotation that covers words."""
    if page.first_annot is None:
        return drawings
    turned = page.rotation  # the drawings are in unrotated space, a sticky note's box is not
    page.set_rotation(0)
    try:
        shown = [a for a in annotations(page) if not a.flags & _NOT_SHOWN]
        boxes = [(tuple(a.rect), a.type[0]) for a in shown]
    finally:
        page.set_rotation(turned)
    if not any(kind in ANNOTATION_ART for _, kind in boxes):
        return drawings
    s = _ART_SLACK
    grown = [((b[0] - s, b[1] - s, b[2] + s, b[3] + s), kind) for b, kind in boxes]
    every = _Strips((b, b) for b, _ in grown)
    art = _Strips((b, b) for b, kind in grown if kind in ANNOTATION_ART)

    def inside(rect: Sequence[float], within: _Strips[BBox]) -> bool:
        return any(
            b[0] <= rect[0] and b[1] <= rect[1] and rect[2] <= b[2] and rect[3] <= b[3]
            for b in within.near(rect)
        )

    start = len(drawings)
    while start > 0 and inside(drawings[start - 1]["rect"], every):
        start -= 1
    return [d for i, d in enumerate(drawings) if i < start or not inside(d["rect"], art)]


def _drop_icons(page: pymupdf.Page) -> None:
    """Delete the page's icon annotations (`ICON_ANNOTS`): a comment's icon over a word
    does not make the word covered."""
    icons = [a.xref for a in annotations(page, *ICON_ANNOTS)]
    for xref in icons:
        annot = page.load_annot(xref)
        if annot is not None:
            page.delete_annot(annot)


def _unchanged(
    before: pymupdf.Pixmap,
    after: pymupdf.Pixmap,
    clip: pymupdf.Rect,
    box: BBox,
    over: Sequence[BBox] = (),
) -> bool:
    """Removing the text in `box` changed almost no pixels of it, or almost none outside the
    boxes `over` (where that leaves COVER_SEEN_SHARE of it to look at)."""

    def pixels(box: Sequence[float]) -> tuple[int, int, int, int]:
        return (
            max(0, int((box[0] - clip.x0) * COVER_ZOOM)),
            max(0, int((box[1] - clip.y0) * COVER_ZOOM)),
            min(before.width, math.ceil((box[2] - clip.x0) * COVER_ZOOM)),
            min(before.height, math.ceil((box[3] - clip.y0) * COVER_ZOOM)),
        )

    x0, y0, x1, y1 = pixels(box)
    if x1 <= x0 or y1 <= y0:
        return False
    masks = [pixels(other) for other in over if _overlap(other, box)]
    a, b, stride = before.samples, after.samples, before.stride
    changed = seen = whole = 0
    for y in range(y0, y1):
        row = y * stride
        ra, rb = bytearray(a[row + x0 : row + x1]), bytearray(b[row + x0 : row + x1])
        if ra != rb:
            whole += sum(1 for p, q in zip(ra, rb, strict=True) if abs(p - q) > COVER_PIXEL_DELTA)
        looked = bytearray(b"\x01") * (x1 - x0)
        for mx0, my0, mx1, my1 in masks:
            # (a pixel more on each side: a letter's edge is drawn a little outside its box)
            left, right = max(0, mx0 - 1 - x0), min(x1 - x0, mx1 + 1 - x0)
            if my0 - 1 <= y <= my1 and left < right:
                rb[left:right] = ra[left:right]
                looked[left:right] = bytes(right - left)
        seen += sum(looked)
        if ra != rb:
            changed += sum(1 for p, q in zip(ra, rb, strict=True) if abs(p - q) > COVER_PIXEL_DELTA)
    total = (x1 - x0) * (y1 - y0)
    if whole <= max(2, COVER_CHANGED_SHARE * total):
        return True
    return seen >= COVER_SEEN_SHARE * total and changed <= max(2, COVER_CHANGED_SHARE * seen)


# ---------------------------------------------------------------------------- ink


# Near-white paint (every colour component at least WHITE) shows only on something darker
# painted under it: a fill of at least UNDER_MIN_AREA painted before it at UNDER_MIN_OPACITY
# or more, or a picture. On the white page it is invisible (a white box over nothing, a
# knockout). A dark slide's white diagram or chalk-style ink was dropped as invisible.
WHITE = 0.97
UNDER_MIN_AREA = 100.0  # pt^2
UNDER_MIN_OPACITY = 0.5


def _white(colour: object) -> bool:
    return isinstance(colour, tuple | list) and bool(colour) and all(v >= WHITE for v in colour)


def paint_visibility(
    drawings: Sequence[dict[str, Any]], images: Sequence[Sequence[float]] = ()
) -> list[tuple[bool, bool]]:
    """(fill seen, stroke seen) for each drawing, in the drawings' own frame. Paint at 1 %
    opacity or less is never seen. Near-white paint is seen only when the topmost fill
    painted before it that holds its middle is not near-white (a slide's dark background,
    a coloured panel), or when no fill holds it and a picture does (`images`, in the same
    frame; pictures are taken to be painted first)."""
    under = _Strips[tuple[Sequence[float], bool]]()  # (box, near-white) of opaque fills
    out = []
    for d in drawings:
        rect = d.get("rect")
        fill = _seen(d.get("fill"), d.get("fill_opacity"), rect, under, images)
        stroke = _seen(d.get("color"), d.get("stroke_opacity"), rect, under, images)
        out.append((fill, stroke))
        opacity = d.get("fill_opacity")
        if (
            fill
            and rect is not None
            and _area(rect) >= UNDER_MIN_AREA
            and not (isinstance(opacity, int | float) and opacity < UNDER_MIN_OPACITY)
        ):
            under.add(rect, (rect, _white(d.get("fill"))))
    return out


def _seen(
    colour: object,
    opacity: object,
    rect: Sequence[float] | None,
    under: _Strips[tuple[Sequence[float], bool]],
    images: Sequence[Sequence[float]],
) -> bool:
    """Paint of `colour` over `rect` is seen (`paint_visibility`)."""
    if colour is None or (isinstance(opacity, int | float) and opacity <= 0.01):
        return False
    if not _white(colour):
        return True
    if rect is None:
        return False
    mx, my = (rect[0] + rect[2]) / 2, (rect[1] + rect[3]) / 2
    for box, white in under.last_first(my):
        if box[0] <= mx <= box[2] and box[1] <= my <= box[3]:
            return not white
    return any(b[0] <= mx <= b[2] and b[1] <= my <= b[3] for b in images)


def paper_rules(drawing: dict[str, Any], width: float, height: float) -> bool:
    """The rules of ruled, squared or margin paper (a page with only these is blank
    paper): stroked, not filled, horizontal and vertical lines only, each a line of its
    own (not continuing the one before it) and long, at least RULE_MIN_SHARE of the
    page across. A square wave, a step plot or a line-drawn block diagram joins its
    lines into one path, or has short ones: it is a mark."""
    if drawing.get("fill") is not None:
        return False
    last = None
    for item in drawing.get("items") or ():
        if item[0] != "l":
            return False
        (x0, y0), (x1, y1) = item[1], item[2]
        if abs(x0 - x1) > 0.5 and abs(y0 - y1) > 0.5:
            return False
        if last is not None and _near(item[1], last[1]):
            if _near(item[2], last[0]):
                continue  # the same line back: a closed one-line subpath
            return False  # continues the line before it: a polyline
        long_x = abs(x1 - x0) >= RULE_MIN_SHARE * width
        long_y = abs(y1 - y0) >= RULE_MIN_SHARE * height
        if not (long_x or long_y):
            return False
        last = (item[1], item[2])
    return True


def _near(p: Sequence[float], q: Sequence[float]) -> bool:
    return abs(p[0] - q[0]) <= 0.5 and abs(p[1] - q[1]) <= 0.5


def _polylines(
    items: Sequence[Any],
) -> Generator[tuple[list[tuple[float, float]], int, int]]:
    """The polyline of each subpath of a drawing (a Bezier contributes its midpoint), its curves
    and its lines. The items are split where the pen jumps (a new moveto); a rectangle or a quad is
    a subpath of its own, with no points. One walk, since a page of pen strokes has 100,000
    points."""
    pts: list[tuple[float, float]] = []
    curves = lines = 0
    end: Any = None  # where the pen is
    x = y = 0.0  # the last point of `pts`
    for it in items:
        op = it[0]
        if op in ("re", "qu"):
            if end is not None:
                yield pts, curves, lines
                pts, curves, lines, end = [], 0, 0, None
            yield [], 0, 0
            continue
        start = it[1]
        px, py = start
        if end is not None:
            dx, dy = px - end[0], py - end[1]
            if dx > 0.05 or dx < -0.05 or dy > 0.05 or dy < -0.05:
                yield pts, curves, lines
                pts, curves, lines = [], 0, 0
        if not pts:
            pts.append((px, py))
            x, y = px, py
        else:
            dx, dy = px - x, py - y
            if dx > 1e-3 or dx < -1e-3 or dy > 1e-3 or dy < -1e-3:
                pts.append((px, py))
                x, y = px, py
        end = it[-1]
        qx, qy = end
        if op == "l":
            lines += 1
        else:
            curves += 1
            ax, ay = it[2]
            bx, by = it[3]
            mx, my = (px + 3 * ax + 3 * bx + qx) / 8, (py + 3 * ay + 3 * by + qy) / 8
            dx, dy = mx - x, my - y
            if dx > 1e-3 or dx < -1e-3 or dy > 1e-3 or dy < -1e-3:
                pts.append((mx, my))
                x, y = mx, my
        dx, dy = qx - x, qy - y
        if dx > 1e-3 or dx < -1e-3 or dy > 1e-3 or dy < -1e-3:
            pts.append((qx, qy))
            x, y = qx, qy
    if end is not None:
        yield pts, curves, lines


def _box(pts: Sequence[tuple[float, float]]) -> BBox:
    xs, ys = zip(*pts, strict=True)
    return (min(xs), min(ys), max(xs), max(ys))


@dataclass
class _Candidate:
    box: BBox  # display space
    sig: tuple  # rotation-invariant: (closed, curves, lines, perimeter, area or chord, turning)
    stroke: bool  # passes the complexity, turning and ribbon tests
    filled: bool
    ribbon: float  # filled: mean width 2A/P; stroked: line width
    colour: tuple = ()
    machine: bool = False  # rejected on evidence of machine drawing (blob, jagged)
    complex: bool = True  # enough points to compare shapes; simple shapes collide by chance


def _candidate(
    pts: list[tuple[float, float]],
    around: BBox,
    curves: int,
    lines: int,
    closed: bool,
    filled: bool,
    width: float,
    display: _Display,
    colour: tuple = (),
) -> _Candidate | None:
    """None for anything that cannot be a pen stroke (too small, too big, rectilinear).
    `around` is the box of `pts`."""
    if len(pts) < 2:
        return None
    x0, y0, x1, y1 = around
    side = max(x1 - x0, y1 - y0)
    if side < STROKE_MIN_SIDE or side > STROKE_MAX_SIDE:
        return None
    oblique = 0
    perimeter = 0.0
    area2 = 0.0
    turning = 0.0
    zigzags = 0  # sharp turns against the direction of the previous sharp turn
    turns = 0
    last_sign = 0
    n = len(pts)
    hypot, atan2 = math.hypot, math.atan2
    last_dx = last_dy = 0.0  # the step before
    ax, ay = pts[0]
    for bx, by in pts:  # the first is no step
        dx, dy = bx - ax, by - ay
        if not dx and not dy:
            continue
        if not curves:
            adx, ady = abs(dx), abs(dy)
            s = adx + ady
            if adx > 0.08 * s and ady > 0.08 * s:  # more than ~5 degrees off both axes
                oblique += 1
        perimeter += hypot(dx, dy)
        area2 += ax * by - bx * ay
        if last_dx or last_dy:
            angle = atan2(last_dx * dy - last_dy * dx, last_dx * dx + last_dy * dy)
            size = -angle if angle < 0 else angle
            turning += size
            turns += 1
            if size > ZIGZAG_ANGLE:
                sign = 1 if angle > 0 else -1
                if last_sign and sign != last_sign:
                    zigzags += 1
                last_sign = sign
        last_dx, last_dy = dx, dy
        ax, ay = bx, by
    if curves == 0 and oblique < OBLIQUE_MIN:
        return None  # rectangles, rules, ticks, table grids, step lines
    box = display.box((x0, y0, x1, y1))
    if closed:
        ax, ay = pts[-1]
        bx, by = pts[0]
        perimeter += math.hypot(bx - ax, by - ay)
        area2 += ax * by - bx * ay
        if (last_dx or last_dy) and (ax, ay) != (bx, by):
            dx, dy = bx - ax, by - ay
            turning += abs(atan2(last_dx * dy - last_dy * dx, last_dx * dx + last_dy * dy))
        third = round(abs(area2) / 2 / SIG_GRID)
    else:
        third = round(math.dist(pts[0], pts[-1]) / SIG_GRID)
    sig = (closed, curves, lines, round(perimeter / SIG_GRID), third, round(turning / SIG_TURN))
    ribbon = (abs(area2) / perimeter if perimeter else 0.0) if (filled and closed) else width
    zig = zigzags / turns if turns else 0.0
    if n < (FILLED_MIN_POINTS if filled else STROKE_MIN_POINTS):
        return _Candidate(box, sig, False, filled, ribbon, colour, False, False)
    ok = turning >= (CLOSED_TURNING if closed else OPEN_TURNING)
    machine = False
    if ok and filled and closed and ribbon > RIBBON_MAX_RATIO * side:
        ok, machine = False, True  # a blob (disc, region, island), not a pen ribbon
    if ok and zig > ZIGZAG_MAX:
        ok, machine = False, True  # jagged: random-step decorations, random walks
    return _Candidate(box, sig, ok, filled and closed, ribbon, colour, machine)


def _size_twin_share(boxes: Sequence[BBox]) -> float:
    """Share of strokes with another stroke of the same box size (width and height within
    SIZE_TWIN_TOLERANCE). Machine layouts repeat sizes; hands do not."""
    if len(boxes) < 2:
        return 0.0
    step = math.log1p(SIZE_TWIN_TOLERANCE)
    cells: dict[tuple[int, int], list[tuple[float, float]]] = {}
    sizes = []
    for b in boxes:
        w, h = max(b[2] - b[0], 0.01), max(b[3] - b[1], 0.01)
        key = (int(math.log(w) / step), int(math.log(h) / step))
        cells.setdefault(key, []).append((w, h))
        sizes.append((w, h, key))
    furthest = 1 + int(1 / step)  # a side is 0.01 or more, the absolute tolerance
    outward = sorted(range(-furthest, furthest + 1), key=abs)  # a stroke's own cell first
    twins = 0
    for w, h, (i, j) in sizes:
        tw = max(SIZE_TWIN_TOLERANCE * w, SIZE_TWIN_ABS)
        th = max(SIZE_TWIN_TOLERANCE * h, SIZE_TWIN_ABS)
        reach_i = 1 + int(tw / w / step)  # cells to look at either side
        reach_j = 1 + int(th / h / step)
        found = 0
        for di in outward[: 2 * reach_i + 1]:
            for dj in outward[: 2 * reach_j + 1]:
                for w2, h2 in cells.get((i + di, j + dj), ()):
                    if abs(w2 - w) <= tw and abs(h2 - h) <= th:
                        found += 1
                        if found > 1:  # itself and one other: no more are asked for
                            break
                if found > 1:
                    break
            if found > 1:
                break
        twins += found > 1
    return twins / len(boxes)


def _rows(shapes: list[tuple[BBox, int]]) -> int:
    """Rows of writing: the best count over a few baseline angles."""
    if not shapes:
        return 0
    return max(_rows_at(shapes, math.radians(a)) for a in ROW_ANGLES)


def _rows_at(shapes: list[tuple[BBox, int]], theta: float) -> int:
    """Bands of writing along baselines turned by theta. Each shape votes +1 (pen
    stroke), -1 (machine: an exact repeat, a blob, a jagged path) or 0 (too simple to
    say). A band is a row of writing when it is at most ROW_MAX_HEIGHT tall, holds at
    least ROW_MIN_STROKES pen strokes, and pen strokes are at least ROW_STROKE_SHARE of
    the strokes and machine shapes in it."""
    s, c = math.sin(theta), math.cos(theta)
    cores = []
    for b, vote in shapes:
        cx, cy = (b[0] + b[2]) / 2, (b[1] + b[3]) / 2
        ext = abs(b[3] - b[1]) * c + abs(b[2] - b[0]) * abs(s)  # extent across the baseline
        y = cy * c - cx * s
        cores.append((y - 0.25 * ext, y + 0.25 * ext, y - 0.5 * ext, y + 0.5 * ext, vote))
    cores.sort()
    bands: list[list[float]] = []  # [core top, core bottom, top, bottom, strokes, machine]
    for c0, c1, top, bottom, vote in cores:
        if not (bands and c0 <= bands[-1][1]):
            bands.append([c0, c1, top, bottom, 0, 0])
        band = bands[-1]
        band[1] = max(band[1], c1)
        band[2] = min(band[2], top)
        band[3] = max(band[3], bottom)
        band[4] += vote > 0
        band[5] += vote < 0
    return sum(
        1
        for b in bands
        if b[4] >= ROW_MIN_STROKES
        and b[4] >= ROW_STROKE_SHARE * (b[4] + b[5])
        and b[3] - b[2] <= ROW_MAX_HEIGHT
    )


def too_complex(drawings: Sequence[dict[str, Any]]) -> bool:
    """The page has more drawings (or path items) than it is worth reading (PAGE_MAX_PATHS,
    PAGE_MAX_ITEMS)."""
    if len(drawings) > PAGE_MAX_PATHS:
        return True
    return sum(len(d.get("items") or ()) for d in drawings) > PAGE_MAX_ITEMS


def ink_stats(
    page: pymupdf.Page,
    drawings: Sequence[dict[str, Any]],
    budget: InkBudget | None = None,
    seen: Sequence[tuple[bool, bool]] | None = None,
) -> InkStats:
    """Handwriting evidence from the drawings layout extracted. Counts the visible paths
    always; the stroke analysis only within the item cap and the `budget` (`InkBudget`: a
    count of path pieces, the document's allowance of items when it has one, and the clock
    guard). `seen` is `paint_visibility` of these drawings when the caller has it already."""
    stats = InkStats()
    frame = page.cropbox  # the visible page: text, images and drawings are read in its frame
    if too_complex(drawings):  # nothing below is worth its time on such a page
        stats.analysed, stats.over_cap, stats.cause = False, True, INK_WORK
        stats.paths = stats.marks = len(drawings)  # unknown: not blank, not refused
        stats.items = sum(len(d.get("items") or ()) for d in drawings)
        return stats
    if seen is None:
        seen = paint_visibility(drawings, image_boxes(page)[0])
    for d, (filled, stroked) in zip(drawings, seen, strict=True):
        if not (filled or stroked):
            continue
        rect = d["rect"]
        if rect[2] < 0 or rect[3] < 0 or rect[0] > frame.width or rect[1] > frame.height:
            continue
        stats.paths += 1
        stats.items += len(d.get("items") or ())
        if not paper_rules(d, frame.width, frame.height):
            stats.marks += 1
    for annot in annotations(page, pymupdf.mupdf.PDF_ANNOT_INK):
        stats.annot_strokes += len(annot.vertices or [])
    if stats.items > INK_MAX_ITEMS:
        stats.analysed, stats.cause = False, INK_WORK
        return stats
    if not stats.paths:
        return stats
    if budget is not None:
        budget.page()
        if not budget.take(stats.items):
            stats.analysed, stats.cause = False, INK_WORK
            return stats
    try:
        if budget is not None:
            budget.check()
        cands = _ink_candidates(page, drawings, seen, budget)
        if budget is not None:
            budget.check()
    except InkOverrun as stop:
        return InkStats(
            analysed=False,
            cause=stop.cause,
            paths=stats.paths,
            marks=stats.marks,
            items=stats.items,
            annot_strokes=stats.annot_strokes,
        )
    return _summarise(stats, cands)


def _ink_candidates(
    page: pymupdf.Page,
    drawings: Sequence[dict[str, Any]],
    seen: Sequence[tuple[bool, bool]] | None = None,
    budget: InkBudget | None = None,
) -> list[_Candidate]:
    """Every subpath that could be a pen stroke. /Ink annotation appearances are in the
    drawings already (MuPDF traces them), so they are not added again. The pieces each path
    is cut into are counted against the `budget` (`InkOverrun` when it is spent)."""
    frame = page.cropbox  # the visible page: text, images and drawings are read in its frame
    sheet = page.rect  # asked for once: a page of handwriting has some 25,000 pen samples
    display = _Display(page)
    cands: list[_Candidate] = []
    # Stroked ink: Xournal++ writes one segment per path object, so open subpaths that
    # continue where the previous one ended, in the same colour, are chained into one.
    chain: list[tuple[float, float]] = []
    counts = [0, 0]
    chain_colour: tuple = ()
    chain_width = 0.0
    # Per-sample ink (one small filled shape per pen sample): the short filled shapes in
    # paint order, None where another kind of subpath was painted, and the candidate made
    # from each. `ink_strokes` decides which runs of them are pen strokes.
    seq: list[ink_strokes.Prim | None] = []
    owners: list[_Candidate | None] = []
    tones: dict[str, tuple] = {}

    def other() -> None:
        if seq and seq[-1] is not None:
            seq.append(None)
            owners.append(None)

    def flush() -> None:
        nonlocal chain
        if chain:
            box = _box(chain)
            c = _candidate(chain, box, counts[0], counts[1], False, False, chain_width, display)
            if c:
                cands.append(c)
        chain = []
        counts[0] = counts[1] = 0

    if seen is None:
        seen = paint_visibility(drawings, image_boxes(page)[0])
    for index, d in enumerate(drawings):
        if budget is not None and not index & 255:
            budget.check()
        filled, stroked = seen[index]
        if not (filled or stroked):
            continue
        rect = d["rect"]
        if rect[2] < 0 or rect[3] < 0 or rect[0] > frame.width or rect[1] > frame.height:
            continue
        if rect[2] - rect[0] < STROKE_MIN_SIDE and rect[3] - rect[1] < STROKE_MIN_SIDE and filled:
            tone = _tone(d, tones)
            # A dot is a sample of a stroke still.
            for pts, _, _ in _polylines(d.get("items") or ()):
                if budget is not None:
                    budget.cut(len(pts))
                prim = _sample_prim(pts, _box(pts), tone, index, sheet) if pts else None
                if prim is None:
                    other()
                else:
                    seq.append(prim)
                    owners.append(None)
            continue  # a dot; a stroked tiny segment may still be part of a chain
        width = float(d.get("width") or 0.0)
        tone = _tone(d, tones) if filled else None
        for pts, curves, lines in _polylines(d.get("items") or ()):
            if budget is not None:
                budget.cut(len(pts))
            if not pts:
                if not filled:
                    flush()
                continue
            closed = (
                filled
                or bool(d.get("closePath"))
                or (
                    len(pts) > 3
                    and abs(pts[0][0] - pts[-1][0]) < 0.3
                    and abs(pts[0][1] - pts[-1][1]) < 0.3
                )
            )
            if not closed:
                colour = tuple(d.get("color") or ())
                joined = (
                    chain
                    and colour == chain_colour
                    and abs(pts[0][0] - chain[-1][0]) < 0.3
                    and abs(pts[0][1] - chain[-1][1]) < 0.3
                )
                if joined:
                    chain.extend(pts[1:])
                else:
                    flush()
                    chain = list(pts)
                    chain_colour, chain_width = colour, width
                counts[0] += curves
                counts[1] += lines
                other()
                continue
            flush()
            box = _box(pts)
            if max(box[2] - box[0], box[3] - box[1]) > STROKE_MAX_SIDE:
                other()
                continue
            colour = tones[tone[0]] if tone else tuple(round(v, 2) for v in d.get("color") or ())
            c = _candidate(pts, box, curves, lines, True, filled, width, display, colour)
            if c:
                cands.append(c)
            prim = _sample_prim(pts, box, tone, index, sheet) if tone else None
            if prim is None:
                other()
            else:
                seq.append(prim)
                owners.append(c)
    flush()
    return _with_sample_strokes(cands, seq, owners, display, tones)


def _tone(d: dict[str, Any], tones: dict[str, tuple]) -> tuple[str, float]:
    """The name of a filled drawing's colour, kept in `tones`, and its opacity."""
    colour = tuple(round(v, 2) for v in d["fill"])
    key = repr(colour)
    tones[key] = colour
    opacity = d.get("fill_opacity")
    return key, 1.0 if opacity is None else float(opacity)


def _sample_prim(
    pts: list[tuple[float, float]],
    box: BBox,
    tone: tuple[str, float],
    index: int,
    sheet: pymupdf.Rect,
) -> ink_strokes.Prim | None:
    """The filled subpath as `ink_strokes` reads it, when that is a short pen-sample shape."""
    from readablestem.pipeline import ink_strokes

    if len(pts) < 3 or max(box[2] - box[0], box[3] - box[1]) > ink_strokes.SHORT_MAX:
        return None  # not a pen sample: skips the shape measures
    prim = ink_strokes.filled_prim(pts, box, *tone, index, index, sheet, Counter())
    return prim if prim is not None and prim.kind == "short" else None


def _with_sample_strokes(
    cands: list[_Candidate],
    seq: list[ink_strokes.Prim | None],
    owners: list[_Candidate | None],
    display: _Display,
    tones: dict[str, tuple],
) -> list[_Candidate]:
    """Pen strokes drawn as one small filled shape per sample: the runs `ink_strokes`
    takes for strokes (`sample_run_end`, dot grids left out) replace the candidates of
    their shapes, which are discs to `_candidate`, with one candidate each."""
    if not any(p is not None for p in seq):
        return cands
    from readablestem.pipeline import ink_strokes

    grid = ink_strokes.dot_grid_members(seq)
    live = [(p, c) for i, (p, c) in enumerate(zip(seq, owners, strict=True)) if i not in grid]
    shapes = [p for p, _ in live]
    gone: set[int] = set()
    runs: list[_Candidate] = []
    i = 0
    while i < len(live):
        j = ink_strokes.sample_run_end(shapes, i)
        run = [p for p, _ in live[i:j] if p is not None]
        if ink_strokes.is_sample_stroke(run):
            gone.update(id(c) for _, c in live[i:j] if c is not None)
            pts = [ink_strokes.centre(p.box) for p in run]
            x0, y0 = min(p.box[0] for p in run), min(p.box[1] for p in run)
            x1, y1 = max(p.box[2] for p in run), max(p.box[3] for p in run)
            if STROKE_MIN_SIDE <= max(x1 - x0, y1 - y0) <= STROKE_MAX_SIDE:
                length = sum(math.dist(a, b) for a, b in itertools.pairwise(pts))
                sig = (
                    False,
                    0,
                    len(pts),
                    round(length / SIG_GRID),
                    round(math.dist(pts[0], pts[-1]) / SIG_GRID),
                    0,
                )
                width = statistics.median(p.width for p in run)
                runs.append(
                    _Candidate(display.box((x0, y0, x1, y1)), sig, True, True, width,
                               tones[run[0].colour])
                )  # fmt: skip
        i = max(j, i + 1)
    return [c for c in cands if id(c) not in gone] + runs


def _summarise(stats: InkStats, cands: list[_Candidate]) -> InkStats:
    # Repeats are counted among complex shapes only: two short simple strokes of a small
    # hand can share perimeter, area and turning by chance; glyph outlines and plot
    # markers are complex and repeat exactly.
    counts = Counter(c.sig for c in cands if c.complex)
    stats.candidates = sum(1 for c in cands if c.complex)
    stats.repeated = sum(1 for c in cands if c.complex and counts[c.sig] > 1)
    strokes = [c for c in cands if c.stroke and counts[c.sig] == 1]
    stats.strokes = len(strokes)
    if not strokes:
        return stats
    filled = [c for c in strokes if c.filled]
    stats.filled_strokes = len(filled)
    if filled:
        by_colour: dict[tuple, list[float]] = {}
        for c in filled:
            by_colour.setdefault(c.colour, []).append(c.ribbon)
        near = 0
        for widths in by_colour.values():
            med = statistics.median(widths)
            near += sum(1 for w in widths if PEN_BAND[0] * med <= w <= PEN_BAND[1] * med)
        stats.pen_share = near / len(filled)
    boxes = [c.box for c in strokes]
    stats.size_twins = _size_twin_share(boxes)
    shapes = [
        (c.box, -1 if ((c.complex and counts[c.sig] > 1) or c.machine) else (1 if c.stroke else 0))
        for c in cands
    ]
    stats.rows = _rows(shapes)
    stats.stroke_boxes = boxes
    return stats


def producer_hint(doc: pymupdf.Document) -> str:
    """A coarse family of the producing software. Recorded as a hint, never decides."""
    meta = doc.metadata or {}
    s = f"{meta.get('producer') or ''} {meta.get('creator') or ''}".lower()
    for word, hint in (
        ("ios version", "apple_mobile"),
        ("ipados", "apple_mobile"),
        ("goodnotes", "note_app"),
        ("notability", "note_app"),
        ("xournal", "note_app"),
        ("onenote", "note_app"),
        ("remarkable", "note_app"),
        ("ocrmypdf", "ocr_tool"),
        ("tesseract", "ocr_tool"),
        ("abbyy", "ocr_tool"),
        ("finereader", "ocr_tool"),
        ("paper capture", "ocr_tool"),
        ("scan", "scanner"),
    ):
        if word in s:
            return hint
    if TEX_PRODUCER.search(s):
        return "tex"
    for word, hint in (("skia", "chromium"), ("microsoft", "office"), ("word", "office")):
        if word in s:
            return hint
    return "other"


# What TeX leaves in /Producer and /Creator, as whole words (a substring match took "PDFContext" of
# Quartz and "iText" for TeX): the engines pdfTeX, XeTeX, LuaTeX and LuaHBTeX, the drivers xdvipdfmx
# (XeLaTeX, which Overleaf offers), dvipdfm(x) and dvips, Tectonic, and "LaTeX" or "TeX" in a
# creator ("LaTeX with Beamer class", "TeX output ..." from dvips), arXiv's compiler ("arXiv GenPDF
# (tex2pdf:...)", whose "tex2pdf" is one word that `tex` does not match), and VTeX. Ghostscript
# alone is not TeX: a file it made says so only when its creator names one of these.
TEX_PRODUCER = re.compile(
    r"\b(?:pdftex|pdflatex|xetex|xelatex|luatex|lualatex|luahbtex|xdvipdfmx|dvipdfmx?|dvips(?:k)?"
    r"|tectonic|tex2pdf|vtex|latex|tex)\b",
    re.IGNORECASE,
)


# ---------------------------------------------------------------------------- decision


def _pen_like(ink: InkStats) -> bool:
    """Ink that is mostly filled ribbons must share one pen width (typed glyph outlines
    and vector art do not)."""
    if ink.filled_strokes * 2 < ink.strokes:
        return True
    return ink.pen_share >= PEN_SHARE_MIN


def _hidden_page(text: TextStats, coverage: float) -> bool:
    """The hidden-ratio rule (C1.2): more hidden than visible text, or a page image with a
    hidden layer, is a picture or ink page whatever its visible text (a scan with a visible
    "Downloaded from" stamp; notes under a typed template header)."""
    return text.untrusted >= OCR_MIN and (
        text.untrusted >= text.visible_chars or coverage >= SCAN_COVERAGE
    )


def decide(
    text: TextStats,
    ink: InkStats,
    image_coverage: float,
    producer: str = "other",
    *,
    picture_counts: bool = True,
) -> PageTypeResult:
    """The page's kind. `picture_counts` False: a picture over the page is not content
    here (layout found it to be the template's background or one plain colour), so a thin
    text layer over it is the page's text."""
    untrusted = text.untrusted
    has_text = text.visible_chars >= TEXT_MIN
    clean = ink.clean
    writing = clean and ink.strokes >= INK_PAGE_STROKES and ink.rows >= INK_PAGE_ROWS
    some_ink = clean and ink.strokes >= INK_MIXED_STROKES and ink.rows >= INK_MIXED_ROWS
    ocr = untrusted >= HIDDEN_FEW  # any hidden words: the layer must not be read
    # A few clean strokes in one row are a short note only on a page with no typed text:
    # under a typed title they are as likely a row of machine-drawn curves (five waves,
    # five inductor coils), so such a page needs some ink or a second row. A hidden layer
    # over the strokes is a recogniser's guess at them: machine drawings have none, so
    # with one they are a note whatever the title.
    ink_alone = clean and ink.strokes >= INK_ALONE_STROKES and ink.rows >= 1
    if text.visible_chars and not ocr:
        ink_alone = some_ink or (ink_alone and ink.rows >= 2)
    # Rows of writing made of pen strokes, though the clean checks rejected the ink
    # (exact repeats among tiny strokes): what dense handwriting looks like; typed glyph
    # outlines vote against their own rows (they repeat), so they make none.
    written_rows = ink.strokes >= INK_MIXED_STROKES and ink.rows >= INK_PAGE_ROWS
    reasons: list[str] = []
    if text.invisible_chars:
        reasons.append("invisible_text")
    if text.covered_chars:
        reasons.append("text_covered")
    if text.ocr_font_chars:
        reasons.append("ocr_font")
    if not ink.analysed:
        reasons.append("ink_not_analysed")
        if ink.over_cap:
            reasons.append(OVER_CAP_REASON)
    elif writing:
        reasons.append("ink_writing")
    elif some_ink:
        reasons.append("ink_some")
    elif ink.strokes >= INK_MIXED_STROKES:
        reasons.append("ink_rejected")  # strokes, but repeats, no single pen, or a layout
    if image_coverage >= SCAN_COVERAGE:
        reasons.append("page_image")

    if text.visible_chars + untrusted == 0:
        trust = "empty"
    elif untrusted == 0:
        trust = "all"
    elif text.visible_chars == 0:
        trust = "none"
    else:
        trust = "visible_only"

    def result(kind: str, extra: list[str] | None = None) -> PageTypeResult:
        return PageTypeResult(
            kind, trust, ROUTE[kind], reasons + (extra or []), text, ink, image_coverage, producer
        )

    hidden_page = _hidden_page(text, image_coverage)
    if hidden_page:
        reasons.append("hidden_ratio")
    # A text layer that does not cover the content (module constants: a watermark over a
    # photographed page, a stamp, a page number, a typed title over a page of handwriting)
    # does not make the page typed: the picture or the ink is the content.
    uncovered_picture = picture_counts and _text_misses_picture(text, image_coverage)
    # The same for a page of writing (vector ink): text that is only furniture over it.
    uncovered_ink = has_text and writing and text.typed_chars < BODY_MAX
    if text.visible_chars and not hidden_page and (uncovered_picture or uncovered_ink):
        reasons.append(TEXT_NOT_COVERING)
    if has_text and not hidden_page and TEXT_NOT_COVERING not in reasons:
        # A page with a real visible text layer is never a picture of a page as a whole.
        # At most it is mixed_ink, which keeps the text layer.
        if some_ink:
            return result("mixed_ink")
        if ocr:
            return result("mixed_hidden_text")
        return result("born_digital", [] if reasons else ["visible_text"])
    if writing or (ink_alone and image_coverage < SCAN_COVERAGE):
        if "ink_writing" not in reasons and "ink_some" not in reasons:
            reasons.append("ink_few")
        return result("handwritten_ocr" if ocr else "handwritten")
    picture = (
        image_coverage >= PICTURE_COVERAGE
        or text.visible_chars == 0
        or (TEXT_NOT_COVERING in reasons and uncovered_picture)
    )
    if image_coverage >= SCAN_COVERAGE and picture:
        return result("scan_ocr" if ocr else "scan_no_text")
    if untrusted >= OCR_MIN:
        # A hidden layer that is not over a picture of a page. Over pen strokes it is a
        # handwriting recogniser's; over other drawings (text turned into outlines, a slide's
        # diagram) an OCR program's: the page is drawings, not a scan, so it is never refused as
        # one, and the page reader reads its picture (`reader_route.OUTLINED_TEXT`).
        kind = "scan_ocr"
        if image_coverage < SCAN_COVERAGE:
            if some_ink or written_rows or not ink.analysed:
                kind = "handwritten_ocr"
            elif ink.marks:
                kind = "vector_no_text"
        return result(kind, ["invisible_without_image"])
    if ink.marks >= VECTOR_MIN_PATHS or ink.candidates >= VECTOR_MIN_PATHS or image_coverage > 0:
        return result("vector_no_text", ["little_text"])
    if text.visible_chars:
        return result("born_digital", ["little_text"])
    if ink.marks:
        return result("vector_no_text", ["little_text"])
    return result("blank", ["paper_only"] if ink.paths else ["empty"])


def classify(
    page: pymupdf.Page,
    raw_blocks: Iterable[dict[str, Any]],
    drawings: Sequence[dict[str, Any]],
    *,
    budget: InkBudget | None = None,
    producer: str = "other",
    images: tuple[list[BBox], float] | None = None,
    seen: Sequence[tuple[bool, bool]] | None = None,
    covers: Sequence[dict[str, Any]] | None = None,
) -> PageTypeResult:
    """The page's type, from the rawdict blocks and drawings layout already extracted.
    `images` (`image_boxes`) and `seen` (`paint_visibility` of these drawings and those
    images) are passed by a caller that has them already. `covers`: the drawings the
    hidden-text check reads, when they are more than `drawings` (which the ink analysis
    reads): the annotations' drawings, left out of the ink (`without_annotation_art`), can
    still hide words."""
    boxes, coverage = images if images is not None else image_boxes(page)
    text = text_stats(page, raw_blocks, boxes, drawings if covers is None else covers)
    ink = ink_stats(page, drawings, budget, seen)
    return decide(text, ink, coverage, producer)


# ---------------------------------------------------------------------------- what to do


HANDWRITTEN_KINDS = frozenset({"handwritten", "handwritten_ocr"})
SCAN_KINDS = frozenset({"scan_no_text", "scan_ocr"})


def kept_reason(page: PageTypeResult | PageType) -> str | None:
    """The Fix reason when this app keeps the whole page as its image (nothing on it is
    converted), else None. There is no handwriting or scan conversion: handwritten and
    scanned pages are kept as images, and so is a page with drawings and less than a line
    of visible text whose ink was not analysed (C1.6: a page of notes with a typed title,
    over a count of work or stopped by the clock guard, may be handwriting; its title is
    kept in the page image). Works on a classifier result and on the stored record alike."""
    if page.kind in HANDWRITTEN_KINDS:
        return HANDWRITTEN_PAGE
    if page.kind == "scan_no_text" and _visible_chars(page):
        # A full-page picture with a little visible typed text and nothing hidden: a
        # scan with a typed header, or a title slide on a photo. Not called a scan; its
        # visible text is read (layout), and the page is kept as an image beside it.
        return UNREAD_PAGE
    if page.kind in SCAN_KINDS:
        return SCANNED_PAGE
    if OVER_CAP_REASON in page.reasons:
        return UNREAD_PAGE  # its drawings are not read; any visible typed text is
    if (
        page.kind == "vector_no_text"
        and "ink_not_analysed" in page.reasons
        and _visible_chars(page) < TEXT_MIN
    ):
        return UNREAD_PAGE
    return None


def ink_stops(pages: Mapping[int, PageTypeResult]) -> dict[int, str]:
    """The pages whose ink was not analysed, each with its cause (INK_WORK: a count ran out,
    the same on every machine; INK_TIME: the clock guard fired), in page order. Such a page
    is typed without its ink."""
    return {
        number: page.ink.cause or INK_WORK
        for number, page in sorted(pages.items())
        if not page.ink.analysed
    }


def image_kind(page: PageTypeResult | PageType) -> str | None:
    """What the page reader reads this page as ("scanned", "handwritten" or "unread"), or
    None when it does not read it (ADR 0007). The one predicate for every place that asks:
    the route (`reader_route`) and the count (`count_image_pages`). A kept page
    whose content is a picture or ink is read where the deployment reads scans
    and handwriting: a scanned or handwritten page, a picture of a page under a
    text layer that does not cover it (`TEXT_NOT_COVERING`: a scan as far as the reader is
    concerned), and an unread page of vector ink (notes under a typed title whose ink was not
    analysed, a page over the drawings cap). Not a full-page picture with a few typed
    characters and nothing hidden: it may be a title slide on a photo (`kept_reason`). Works
    on a classifier result and on the stored record alike."""
    reason = kept_reason(page)
    if reason == HANDWRITTEN_PAGE:
        return "handwritten"
    if reason == SCANNED_PAGE:
        return "scanned"
    if reason != UNREAD_PAGE:
        return None
    if page.kind == "scan_no_text":
        return "scanned" if TEXT_NOT_COVERING in page.reasons else None
    # A page over the drawings cap may be a typed page with one dense plot: its typed text is
    # exact and stays as layout read it. Only a page with less than a line of type is ink.
    return "unread" if _visible_chars(page) < TEXT_MIN else None


def reads_image(page: PageTypeResult | PageType) -> bool:
    """Is this page one the page reader reads (`image_kind`)?"""
    return image_kind(page) is not None


def keeps_text(page: PageTypeResult | PageType) -> bool:
    """A kept page whose visible typed text is still read (layout): a little text and a
    picture or ink of something unread (`unread_page`), or a text layer that does not cover
    the page's content (`TEXT_NOT_COVERING`: a watermark over handwriting, a stamp on a
    scan). If the page reader reads the page, what it reads replaces that text
    (`pipeline.run`)."""
    reason = kept_reason(page)
    if not _visible_chars(page):
        return False
    return reason == UNREAD_PAGE or (reason is not None and TEXT_NOT_COVERING in page.reasons)


def _visible_chars(page: PageTypeResult | PageType) -> int:
    return page.text.visible_chars if isinstance(page, PageTypeResult) else page.visible_chars


def _untrusted_chars(page: PageTypeResult | PageType) -> int:
    record = page.text if isinstance(page, PageTypeResult) else page
    return record.invisible_chars + record.covered_chars


def without_picture(result: PageTypeResult) -> PageTypeResult:
    """`result` decided again with the picture over the page not counted as content (a
    background layout recognised: `decide` `picture_counts`)."""
    return decide(
        result.text, result.ink, result.image_coverage, result.producer, picture_counts=False
    )


def written_on(result: PageTypeResult) -> bool:
    """Is there handwriting on the typed page (mixed_ink), in strokes that were found?"""
    return result.kind == "mixed_ink" and bool(result.ink.stroke_boxes)


# ---------------------------------------------------------------------------- the upload


def _certain(page: PageTypeResult | PageType) -> str | None:
    """`kept_reason` for a page that is certainly handwritten or a scan. A handwritten page
    is, whatever its typed title: a few machine-drawn curves under a title are not called
    handwriting in the first place (`decide`). A scan needs no visible text or a hidden
    layer: a full-page picture with a few visible characters and nothing hidden may be a
    slide with a background photo and a title (it is called an unread page, kept as an
    image with a decision when the PDF is converted, and never refuses the upload)."""
    reason = kept_reason(page)
    if reason == HANDWRITTEN_PAGE:
        return reason
    if reason == SCANNED_PAGE and (
        _visible_chars(page) == 0 or _untrusted_chars(page) >= HIDDEN_FEW
    ):
        return reason
    return None


def refusal_code(pages: Sequence[PageTypeResult | PageType]) -> str | None:
    """Why a whole document cannot be converted, or None if some page can (the upload
    probe, and the worker for a document the probe did not see whole).

    Every page certainly handwritten or scanned (`_certain`), or blank, and at least one
    not blank: "handwritten" (with a hidden recognition layer) or "handwritten_no_text"
    when handwritten pages are at least as many as scanned ones, else "scanned_ocr" (a
    hidden OCR layer) or "scanned". Every page blank: "no_content". A page whose ink was
    not analysed in time is never refused: the conversion keeps it as an image with a
    decision."""
    if not pages:
        return None
    certain = [(p, reason) for p in pages if (reason := _certain(p))]
    if len(certain) + sum(p.kind == "blank" for p in pages) < len(pages):
        return None
    if not certain:
        return "no_content"
    hand = sum(reason == HANDWRITTEN_PAGE for _, reason in certain)
    hidden = any(_untrusted_chars(p) >= HIDDEN_FEW for p, _ in certain)
    if hand * 2 >= len(certain):
        return "handwritten" if hidden else "handwritten_no_text"
    return "scanned_ocr" if hidden else "scanned"


def clearly_convertible(text: TextStats, coverage: float) -> bool:
    """A page that is a typed page whatever its ink: enough visible text, and not the
    hidden-ratio rule. The upload probe stops at the first one."""
    return (
        text.visible_chars >= TEXT_MIN
        and not _hidden_page(text, coverage)
        and not _text_misses_picture(text, coverage)
    )


def _text_misses_picture(text: TextStats, coverage: float) -> bool:
    return (
        coverage >= PAGE_PICTURE
        and text.uncovered_picture >= UNCOVERED_PICTURE
        and text.text_share < THIN_TEXT
        and text.picture_ink >= PICTURE_INK_MIN
        and text.body_chars < BODY_MAX
    )


def _probe_ink(page: pymupdf.Page, budget: InkBudget) -> InkStats:
    if not budget.left():  # the guard: not even the drawings are read
        return InkStats(analysed=False, cause=INK_TIME, paths=1, marks=1)  # unknown
    if budget.items_left == 0:  # the allowance is spent: reading the drawings would cost more
        return InkStats(analysed=False, cause=INK_WORK, paths=1, marks=1)  # than analysing them
    return ink_stats(page, without_annotation_art(page, page.get_cdrawings()), budget)


_TEXT_PAINT = frozenset({"fill-text", "stroke-text"})  # `get_bboxlog`: text a reader may see
_PICTURE_PAINT = frozenset({"fill-image", "fill-imgmask", "fill-shade"})  # MuPDF's image blocks
_PATH_PAINT = frozenset({"fill-path", "stroke-path"})
_NO_SPACES = dict.fromkeys(SPACES)  # for `str.translate`: the characters `_ink` counts
PAINT_TESTS = 100_000  # boxes compared on a page before its paint order is read glyph by glyph


def _text_bounds(page: pymupdf.Page) -> tuple[int, int] | None:
    """`(seen, other)` from the page's spans, before anything painted over them is counted.
    `seen` is no more than the characters `text_stats` calls visible: those of spans that are
    painted, of a readable size, not a clip, and on the page. `other` is no less than those it
    may call hidden: every other character MuPDF has, off the page too, as
    `glyph_boxes.raw_blocks` can give one back. None for a page with a box to put back."""
    flags = TEXT_FLAGS | actualtext_flag(page)
    blocks = page.get_text("dict", flags=flags, clip=glyph_boxes.EVERYWHERE)["blocks"]
    if glyph_boxes.fit(blocks):
        return None
    paper = pymupdf.Rect(page.rect * page.derotation_matrix)
    left, top, right, bottom = paper.x0, paper.y0, paper.x1, paper.y1
    seen = other = 0
    for block in blocks:
        for line in block.get("lines", ()):
            for span in line["spans"]:
                n = len(span["text"].translate(_NO_SPACES))
                x0, y0, x1, y1 = span["bbox"]
                if (
                    left <= x0
                    and x1 <= right
                    and top <= y0
                    and y1 <= bottom
                    and not int(span.get("char_flags", CHAR_FILLED)) & CHAR_CLIPPED
                    and not span_hidden(span)
                ):
                    seen += n
                else:
                    other += n
    return seen, other


def surely_convertible(page: pymupdf.Page) -> bool:
    """Whether `clearly_convertible` is certain to hold for this page, from its spans and the
    boxes of what it paints: reading every glyph costs three to four times as much, and an upload
    has to be checked in seconds (`web.uploads.INSPECT_TIMEOUT_S`). False says nothing about the
    page: it is then read glyph by glyph, and that decides.

    Certain, because each number is a bound on what `text_stats` finds (`_text_bounds`). Text
    under later paint is none where nothing painted later meets a text item, and is otherwise
    counted by `_covered`, as `text_stats` does. The boxes of the painted pictures hold the
    clipped ones of `image_boxes`, so they cover no less of the page."""
    bounds = _text_bounds(page)
    if bounds is None:
        return False
    seen, other = bounds
    if seen < TEXT_MIN or other >= seen:
        return False
    pictures = _Grid(page.cropbox.width, page.cropbox.height)
    texts: list[BBox] = []
    tests, over_text = 0, False
    log = page.get_bboxlog()
    for kind, box in log:
        if not all(map(math.isfinite, box)):  # a matrix that overflows: its place is not known
            return False
        if kind in _TEXT_PAINT:
            texts.append(box)
            continue
        if kind in _PICTURE_PAINT:
            pictures.add(box)
        elif kind not in _PATH_PAINT:
            continue
        if not over_text and _area(box) >= COVER_MIN_AREA:
            tests += len(texts)
            over_text = tests > PAINT_TESTS or any(_overlap(box, t) for t in texts)
    if pictures.fraction >= SCAN_COVERAGE and image_boxes(page)[1] >= SCAN_COVERAGE:
        return False
    covered = len(_covered(page, log=log)) if over_text else 0
    return seen - covered >= TEXT_MIN and other + covered < seen - covered


def probe_pages(
    doc: pymupdf.Document, *, count: bool = False, only_blank: bool = False
) -> tuple[str | None, ImagePageCount]:
    """`(refusal_code, image page count)` of a whole open document (the upload probe). A page
    that is surely typed is told from its spans (`surely_convertible`); of any other the text is
    read first, glyph by glyph, so only a page that is not clearly typed pays for the drawings
    and the ink analysis (within `PROBE_MAX_ITEMS` path items, with `PROBE_GUARD_S` for the
    whole document as the guard). A page whose ink was not analysed is never refused: the
    conversion keeps it as an image with a decision. Without `count` the text is read only as
    far as the first clearly typed page (the document is then not refused and its count is not
    made); with it every page is read, and the refusal and the count come from one analysis of
    the same pages (`count_image_pages`, `ImagePageCount.unanalysed` for a page whose ink was
    not analysed). `only_blank` (without `count`): the caller takes scans and handwriting, so only
    a document of blank pages is refused, and the first page that is not blank ends the reading."""
    candidates: list[tuple[pymupdf.Page, TextStats, float]] = []
    typed = False
    looks = InkBudget(PROBE_GUARD_S, per_page=False, items=PROBE_MAX_ITEMS)  # of `only_blank`
    for number in range(doc.page_count):
        page = doc[number]
        convertible = surely_convertible(page)
        if not convertible:
            raw = glyph_boxes.raw_blocks(page, flags=TEXT_FLAGS | actualtext_flag(page))
            images, coverage = image_boxes(page)
            stats = text_stats(page, raw, images, None)
            convertible = clearly_convertible(stats, coverage)
            if not convertible and only_blank:
                if decide(stats, _probe_ink(page, looks), coverage).kind != "blank":
                    return None, ImagePageCount()
            elif not convertible:
                candidates.append((page, stats, coverage))
        if convertible:
            typed = True
            if not count:
                return None, ImagePageCount()
    if only_blank:
        return "no_content", ImagePageCount()
    if not candidates:
        return None, ImagePageCount()
    budget = InkBudget(PROBE_GUARD_S, per_page=False, items=PROBE_MAX_ITEMS)
    hint = producer_hint(doc)
    found = [
        decide(stats, _probe_ink(page, budget), coverage, hint)
        for page, stats, coverage in candidates
    ]
    return (None if typed else refusal_code(found)), count_image_pages(found)


@dataclass(frozen=True)
class ImagePageCount:
    """How many pages the page reader reads (`image_kind`), by kind, and `unanalysed`
    pages whose ink was not analysed, any of which may be one more."""

    scanned: int = 0
    handwritten: int = 0
    unread: int = 0  # unread pages of ink or drawings (`image_kind`)
    unanalysed: int = 0

    @property
    def found(self) -> int:
        return self.scanned + self.handwritten + self.unread

    @property
    def possible(self) -> bool:
        """The document may have such a page: one was found, or one could not be told."""
        return self.found > 0 or self.unanalysed > 0


def count_image_pages(pages: Iterable[PageTypeResult | PageType]) -> ImagePageCount:
    """The count by kind of the pages the page reader reads (`image_kind`) among classifier
    results or page records: the one place a count is made, for the upload probe and for a stored
    result. A
    page the pass does not read whose ink was not analysed is counted apart: it may be
    handwriting."""
    kinds: Counter[str] = Counter()
    unanalysed = 0
    for page in pages:
        if (kind := image_kind(page)) is not None:
            kinds[kind] += 1
        elif "ink_not_analysed" in page.reasons:
            unanalysed += 1
    return ImagePageCount(kinds["scanned"], kinds["handwritten"], kinds["unread"], unanalysed)

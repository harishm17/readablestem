"""The region tree (docs/layout.md "The region tree"): pages a single gutter cannot read and the
tree reads in order.

Each page is generated here: lines of text in a few blocks whose first word is a tag (a letter and
two digits). The reading order is the tags' letters, with a run of one letter counted once, so
"ABC" means all of block A, then all of block B, then all of block C.
"""

from __future__ import annotations

import itertools
import re
from pathlib import Path

import pymupdf

from readablestem.pipeline import layout
from test_tables_detect import grid_table

TAG = re.compile(r"[A-Z]\d\d")
WORDS = "alpha beta gamma delta epsilon zeta eta theta iota kappa lambda mu nu xi omicron pi rho"


def _lines(page: pymupdf.Page, tag: str, x: float, top: float, count: int, width: int) -> None:
    for i in range(count):
        page.insert_text((x, top + 13 * i), f"{tag}{i:02d} {WORDS}"[:width], fontsize=9)


def _read(doc: pymupdf.Document, pattern: re.Pattern[str] = TAG) -> str:
    """The letters of the tags in reading order, a run of one letter counted once."""
    result = layout.analyze(doc.tobytes())
    words = [
        w
        for e in result.elements
        for w in [e.list_marker or "", *(e.text or "").split()]
        if pattern.fullmatch(w)
    ]
    return "".join(k for k, _ in itertools.groupby(w[0] for w in words))


def _page() -> tuple[pymupdf.Document, pymupdf.Page]:
    doc = pymupdf.open()
    return doc, doc.new_page(width=595, height=842)


def _reads(doc: pymupdf.Document, wanted: str, pattern: re.Pattern[str] = TAG) -> None:
    assert _read(doc, pattern) == wanted


def test_a_notes_column_is_read_after_the_body():
    doc, page = _page()
    _lines(page, "A", 40, 100, 30, 58)
    _lines(page, "N", 440, 100, 12, 20)
    _reads(doc, "AN")


def test_text_on_both_sides_of_a_picture_is_two_columns():
    doc, page = _page()
    _lines(page, "A", 40, 100, 30, 32)
    _lines(page, "B", 380, 100, 30, 32)
    pixels = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 100, 200), False)
    pixels.set_rect(pixels.irect, (120, 160, 200))
    page.insert_image(pymupdf.Rect(250, 120, 350, 400), pixmap=pixels)
    _reads(doc, "AB")


def test_a_boxed_region_is_read_whole_after_the_text_that_wraps_it():
    doc, page = _page()
    _lines(page, "P", 40, 100, 7, 140)
    page.draw_rect(pymupdf.Rect(330, 190, 556, 280), color=(0, 0, 0), fill=(0.9, 0.9, 0.9))
    _lines(page, "B", 338, 205, 5, 40)
    _lines(page, "P", 40, 191, 7, 66)
    _lines(page, "Q", 40, 296, 5, 140)
    _reads(doc, "PBQ")


def test_a_line_drawn_across_the_columns_ends_them():
    # Without the line the columns run on: A, C, then B, D. It also keeps the groups of rows of a
    # ruled table of four columns from being read as four columns of text.
    doc, page = _page()
    for left, right, top in (("A", "B", 100), ("C", "D", 265)):
        _lines(page, left, 40, top, 12, 44)
        _lines(page, right, 320, top, 12, 44)
    page.draw_line((40, 250), (555, 250), width=0.7)
    _reads(doc, "ABCD")


SELFMADE = Path(__file__).parent / "workflows" / "corpus" / "selfmade"


def _tables(name: str, page: int) -> tuple[list, layout.Layout]:
    result = layout.analyze((SELFMADE / f"{name}.pdf").read_bytes())
    return [e for e in result.elements if e.page == page and e.kind.value == "table"], result


def test_two_text_columns_are_no_table():
    # The text boxes of a syllabus's body and of its sidebar paired at their sentence ends are
    # read as a grid: most of its lines hold one cell, so it is two columns of text
    # (`tables._text_block_dropped`). The grading table, in one column, is kept.
    tables, result = _tables("s02_syllabus_sidebar", 0)
    assert [t.bbox[2] < 400 for t in tables] == [True]
    texts = {e.text for e in result.elements if e.page == 0 and e.kind.value == "heading"}
    assert {"Learning Outcomes", "Key Dates"} <= texts


def test_a_ruled_table_that_spans_the_columns_on_purpose_is_kept():
    doc, page = _page()
    _lines(page, "A", 40, 80, 12, 44)
    _lines(page, "B", 320, 80, 12, 44)
    rows = [["term and its meaning", "what the term means here", "an example of the term"]] + [
        [f"term {i} is described", f"meaning {i} in plain words", f"example {i} given here"]
        for i in range(5)
    ]
    grid_table(page, rows, x0=40, y0=260, widths=[170.0, 170.0, 170.0], height=20)
    _lines(page, "C", 40, 420, 12, 44)
    _lines(page, "D", 320, 420, 12, 44)
    result = layout.analyze(doc.tobytes())
    assert [e.kind.value for e in result.elements].count("table") == 1

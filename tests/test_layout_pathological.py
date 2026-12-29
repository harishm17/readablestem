"""Layout analysis of pages made of tens of thousands of tiny vector paths.

A scanned-looking or handwritten PDF can be 86,000 separate strokes a page. Layout used to
spend minutes and gigabytes on 30 such pages (a quadratic clustering of the strokes, and
every stroke held as an object for every page). These tests build small synthetic files
(`layout_synth`) and check the guards: the clustering gives the groups the plain scan
gave, a page over the drawing cap is kept as its page image (with its typed text) at once,
the table detector leaves a page of pen strokes alone, and every one finishes under a bound
set far above what it takes, so only a return of the old cost fails them.
"""

from __future__ import annotations

import time

import pymupdf

from layout_synth import bordered_table_page, dots_page, ink_document, slide_with_ink
from readablestem.core.types import Element, Kind
from readablestem.pipeline import layout, page_type, reader_route, text_pass

# A ceiling for "bounded time", not a benchmark: the slowest of these takes about 50 s alone and
# over 60 s with 16 xdist workers on a busy box. The unbounded scan took far longer.
BOUND_S = 180.0


def _timed(data: bytes) -> tuple[layout.Layout, float]:
    started = time.monotonic()
    result = layout.analyze(data)
    return result, time.monotonic() - started


# ------------------------------------------------------------------------- the page cap


def test_a_document_of_over_cap_pages_is_read_in_bounded_time(monkeypatch):
    monkeypatch.setattr(page_type, "PAGE_MAX_PATHS", 2000)  # the same code, smaller pages
    data = ink_document(2, 2500, typed_first=True)  # (about 6 s a page)
    result, seconds = _timed(data)
    assert seconds < BOUND_S
    assert sorted(result.kept_pages) == [0, 1]
    assert all(r == page_type.UNREAD_PAGE for r in result.kept_pages.values())
    assert {e.page for e in result.elements} <= {0}  # only the typed paragraph of page 1


def test_a_page_of_many_separate_dots_is_read_in_bounded_time():
    result, seconds = _timed(dots_page(40_000))
    assert seconds < BOUND_S
    assert result.page_types[0].kind in {"born_digital", "mixed_ink"}


def test_a_heat_map_of_ten_thousand_cells_is_read_in_bounded_time():
    """It takes about 1 s; comparing every cell with every other took over 16 s."""
    data = dots_page(10_000, side=4.4)
    takes = reader_route.Takes(image_pages=False, scans=True, typed_pages=True)  # as the site runs
    started = time.process_time()
    result = layout.analyze(data, reader_takes=takes)
    assert time.process_time() - started < 8
    assert any(e.kind == "figure" for e in result.elements)


def test_ten_thousand_shapes_over_each_other_are_read_in_bounded_time():
    """It takes about 1 s; comparing each with every other near it took over 60 s."""
    data = dots_page(10_000, side=120)
    started = time.process_time()
    result = layout.analyze(data)
    assert time.process_time() - started < 10
    assert result.page_count == 1


def test_the_struck_number_of_a_large_bordered_table_is_found_in_bounded_time():
    """It takes under 1 s; holding every border against every character took over 20 s."""
    data = bordered_table_page(150)
    table = Element(id="t", kind=Kind.TABLE, page=0, bbox=(40, 40, 600, 1840), order=0)
    started = time.process_time()
    result = text_pass.apply(data, [table], pages=[0])
    assert time.process_time() - started < 8
    assert [n.element_id for n in result.notices if n.code == "struck_not_kept"] == ["t"]


def test_a_page_of_five_thousand_notes_is_read_in_bounded_time():
    """As many as an upload may have on a page. It takes 3 to 10 s; PyMuPDF's own list of
    them, which starts again for each note, took 40 s."""
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((72, 100), "The words under the notes are still read.")
    notes = []
    for i in range(5000):
        notes.append(doc.get_new_xref())
        x, y = 20 + i % 70 * 8, 640 + i // 70 * 2
        box = f"[{x} {y} {x + 6} {y + 1.5}]"
        doc.update_object(notes[-1], f"<</Type/Annot/Subtype/Square/Rect{box}/C[1 0 0]>>")
    doc.xref_set_key(page.xref, "Annots", "[" + " ".join(f"{n} 0 R" for n in notes) + "]")
    data = doc.tobytes()
    started = time.process_time()
    result = layout.analyze(data)
    assert time.process_time() - started < 20
    assert any("still read" in (e.text or "") for e in result.elements)


# ------------------------------------------------------------------------- the detector


def test_the_whole_slide_with_pen_strokes_is_read_in_bounded_time():
    result, seconds = _timed(slide_with_ink(400, 80))
    assert seconds < BOUND_S
    assert result.page_count == 1

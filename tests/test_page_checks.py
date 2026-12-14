"""What the page reader's build and the text-layer check leave on a page: the one optional note for
a printed label the build lost, the note's place on the page, a nested list's labels, and the words
the reader dropped that the page's own text layer puts back."""

from __future__ import annotations

import pymupdf
import pytest

from readablestem.core.types import Fix, Kind, Status
from readablestem.pipeline import notices
from readablestem.pipeline.page_reader import ReaderPage
from readablestem.pipeline.page_reader_answer import parse_answer
from readablestem.pipeline.page_reader_build import (
    OMITTED_WORDS_CHECK,
    OMITTED_WORDS_REASON,
    Piece,
    add_omitted_words_checks,
    add_omitted_words_notes,
    build_page,
)
from readablestem.pipeline.page_reader_layer_check import check_page as layer_check_page

FEED = "Fertiliser should be applied once every season in the early spring for best growth."
WATER = "Water the seedlings gently after planting and keep the soil moist but not soaked."
END = "</page_html><page_report>{}</page_report>"


def _built(answer: str):
    built = build_page(
        0,
        [Piece(parse_answer(answer), None)],  # type: ignore[arg-type]
        box=(0.0, 0.0, 612.0, 792.0),
        png=None,
        model="m",
    )
    assert built is not None
    return built


@pytest.mark.parametrize(
    ("markup", "notes"),
    [
        # a printed label with no line of its own to flag: in a table, on a handwritten table,
        # or left on a figure the build decorates away, is lost, and the page gets one note
        ('<table><tr><td>week 1</td></tr><span data-label="Figure 3"></span></table>', 1),
        (
            '<table data-medium="handwritten"><tr><td>week 1</td></tr>'
            '<span data-label="(b)"></span></table>',
            1,
        ),
        (
            '<figure data-role="decoration" data-label="Figure 3"><figcaption>Growth</figcaption>'
            '<table class="data" data-label="Table 2"><tr><td>v</td></tr></table></figure>',
            1,
        ),
        # a label the build reads where the page prints it is not lost
        ('<table><tr><td data-label="Figure 3">week 1</td></tr></table>', 0),
        # words outside the answer's wrappers, a report that cannot be read, and a chart's
        # table that makes no grid have no place in the page: the same one note
        (f"{END} and the last line of the page", 1),
        ('</page_html><page_report>{"left_out": [</page_report>', 1),
        (
            '<figure data-role="plot"><p class="summary">A line.</p>'
            '<table class="data"><caption>Speeds by week</caption></table></figure>',
            1,
        ),
        # a report in a code fence is read
        ("</page_html><page_report>```json\n{}\n```</page_report>", 0),
    ],
    ids=["table", "handwritten-table", "decoration", "read", "outside", "report", "grid", "fence"],
)
def test_a_printed_label_the_build_loses_leaves_the_page_one_note_and_one_it_reads_leaves_none(
    markup: str, notes: int
) -> None:
    tail = "" if "</page_html>" in markup else END
    built = _built(f"<page_html><p>{WATER}</p>{markup}{tail}")
    counts = add_omitted_words_notes({0: built})
    assert dict(counts.get(0, {})) == ({"omitted_note_placed": 1} if notes else {})
    placed = [c for f in built.fixes.values() for c in f.checks if c.name == OMITTED_WORDS_CHECK]
    assert len(placed) == notes


def test_the_note_is_never_lost_on_a_page_with_no_paragraph() -> None:
    """A table takes the note; a page of only a heading carries it as a reason until the heading's
    fix exists, where it shows even when that fix is clean; both are counted in the page's
    record."""
    lost = '<span data-label="Figure 3"></span>'
    table = f"<table><tr><th>a</th><th>b</th></tr><tr><td>1</td><td>2</td></tr>{lost}</table>"
    built = _built(f"<page_html>{table}</page_html>")
    assert dict(add_omitted_words_notes({0: built})[0]) == {"omitted_note_placed": 1}
    assert [c.name for f in built.fixes.values() for c in f.checks].count(OMITTED_WORDS_CHECK) == 1
    built = _built("<page_html><h1>Garden notes</h1></page_html>")
    built.record.reader["labels_lost"] = 1  # (no block of this page can lose a label itself)
    assert dict(add_omitted_words_notes({0: built})[0]) == {"omitted_note_deferred": 1}
    held = next(e for e in built.elements if OMITTED_WORDS_REASON in e.reasons)
    assert held.kind is Kind.HEADING
    clean = Fix(element_id=held.id, kind=Kind.HEADING, status=Status.ACCEPTED)
    assert add_omitted_words_checks(built.elements, {clean.element_id: clean}) == {}
    assert clean.optional_note  # a clean fix lists no card unless the note raises its tier


def test_ink_on_a_scan_that_no_block_of_the_reader_holds_leaves_the_page_one_note() -> None:
    """The image-page pass's ink check runs on a page the reader read from its picture: ink no
    block's box holds is the same optional page note (not a decision while the check is
    unmeasured on reader pages, `READER_INK_CHECK_REQUIRED`); a reading that holds it all
    leaves none."""
    doc = pymupdf.open()
    page = doc.new_page()
    for top in (120, 520):
        for k in range(3):
            page.insert_text((72, top + k * 22), FEED, fontsize=12)
    pix = page.get_pixmap(dpi=100)
    scale = pix.width / page.rect.width
    boxes = [
        ",".join(str(round(v * scale)) for v in (66, top - 14, 560, top + 50)) for top in (120, 520)
    ]
    request = ReaderPage(None, (pix.width, pix.height), 0, whole_size=(pix.width, pix.height))  # type: ignore[arg-type]
    for kept, notes in ((boxes[:1], 1), (boxes, 0)):
        blocks = "".join(f'<p data-src="box:{b}">{FEED}</p>' for b in kept)
        built = build_page(
            0,
            [Piece(parse_answer(f"<page_html>{blocks}{END}"), request)],
            box=(0.0, 0.0, 612.0, 792.0),
            png=pix.tobytes("png"),
            model="m",
        )
        assert built is not None
        add_omitted_words_notes({0: built})
        placed = [
            c for f in built.fixes.values() for c in f.checks if c.name == OMITTED_WORDS_CHECK
        ]
        assert len(placed) == notes and not built.record.required


def test_a_list_item_that_holds_only_a_nested_list_keeps_its_printed_label() -> None:
    answer = (
        '<page_html><ol><li data-label="1."><ol><li data-label="(i)">First part words here.</li>'
        '<li data-label="(ii)">Second part words here.</li></ol></li></ol></page_html>'
    )
    items = [e.list_marker for e in _built(answer).elements if e.kind is Kind.LIST_ITEM]
    assert items == ["1. (i)", "(ii)"]


def test_a_word_the_reader_dropped_comes_back_from_the_pages_own_text() -> None:
    """The reader's paragraph misses "soil"; the text layer has it on the line the paragraph
    cites, between two words both sides share, so it is put back (and the count is kept)."""
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((72, 200), FEED, fontsize=11)
    page.insert_text((72, 240), WATER, fontsize=11)
    short = WATER.replace("the soil moist", "the moist")
    built = _built(f"<page_html><p>{FEED}</p><p>{short}</p></page_html>")
    built.elements[:] = [
        e.model_copy(update={"source_hint": "L1" if (e.text or "").startswith("Fert") else "L2"})
        for e in built.elements
    ]
    counts = layer_check_page(doc.tobytes(), 0, built, "", None)
    assert [e.text for e in built.elements if e.text] == [FEED, WATER]
    assert counts["layer_restored"] == 1 and counts["layer_unrestored"] == 0
    # the restore is noted for the reviewer and counted on the job page
    assert [n.code for n in notices.from_layer_notes(built.elements)] == ["layer_words_noted"]


def test_a_word_dropped_between_two_inline_equations_comes_back_in_its_own_place() -> None:
    """Words between two inline equations are offset from the start of the paragraph's text, so
    the dropped word goes between its own neighbours and not at another space."""
    line = "As x we see it is really true for y here."
    doc = pymupdf.open()
    doc.new_page().insert_text((72, 200), line, fontsize=11)
    built = _built(r"<page_html><p>As \(x\) we see it is true for \(y\) here.</p></page_html>")
    built.elements[:] = [e.model_copy(update={"source_hint": "L1"}) for e in built.elements]
    counts = layer_check_page(doc.tobytes(), 0, built, "", None)
    (paragraph,) = [e for e in built.elements if e.kind is Kind.PARAGRAPH]
    assert " it is really true for " in (paragraph.text or "")
    assert counts["layer_restored"] == 1

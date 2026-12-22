"""What the page reader's build and the text-layer check leave on a page: the one optional note for
a printed label the build lost, the note's place on the page, a nested list's labels, and the words
the reader dropped that the page's own text layer puts back."""

from __future__ import annotations

import pymupdf
import pytest

from readablestem.core.types import IMAGE_PAGE_OMISSION_REASON, Fix, Kind, Status
from readablestem.pipeline import checked, notices
from readablestem.pipeline.page_reader_answer import parse_answer
from readablestem.pipeline.page_reader_build import (
    OMITTED_WORDS_CHECK,
    OMITTED_WORDS_REASON,
    Piece,
    add_omitted_words_checks,
    add_omitted_words_notes,
    build_page,
)
from readablestem.pipeline.page_reader_layer_check import add_checks as add_layer_checks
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


def test_a_paragraph_the_reader_dropped_asks_a_person_at_its_place_with_the_pages_words() -> None:
    """The reader leaves out a whole paragraph the text layer has. Words cannot be put back
    there, so its place in the reading is a required decision (the one for writing the reading
    left out), and the reviewer is given the layer's words."""
    harvest = "Harvest the ripe tomatoes in the late afternoon when the fruit is dry and warm."
    doc = pymupdf.open()
    page = doc.new_page()
    for y, line in ((200, FEED), (240, WATER), (280, harvest)):
        page.insert_text((72, y), line, fontsize=11)
    built = _built(f"<page_html><p>{FEED}</p><p>{harvest}</p></page_html>")
    counts = layer_check_page(doc.tobytes(), 0, built, "", None)
    blocks = [e for e in built.elements if e.text or IMAGE_PAGE_OMISSION_REASON in e.reasons]
    assert [e.text or "" for e in blocks] == [FEED, "", harvest]
    asked = built.fixes[blocks[1].id]
    assert asked.review == "required" and [c.code for c in asked.checks] == ["omitted_region"]
    assert WATER.rstrip(".") in " ".join(n.text for n in blocks[1].notes)
    assert counts["layer_unrestored"] == 1
    # the words are on the decision's card, not counted as words put back
    assert notices.from_layer_notes(built.elements) == []


def test_words_the_reader_added_that_the_page_does_not_have_ask_a_person() -> None:
    """The reader's paragraph ends with a sentence the page does not have. The paragraph is a
    required decision (once the steps have made its fix, if it had none), and the reviewer is
    given the added words."""
    added = "The reaction therefore always doubles the stated value."
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((72, 200), FEED, fontsize=11)
    page.insert_text((72, 240), WATER, fontsize=11)
    built = _built(f"<page_html><p>{FEED} {added}</p><p>{WATER}</p></page_html>")
    layer_check_page(doc.tobytes(), 0, built, "", None)
    add_layer_checks(built.elements, built.fixes)
    host = next(e for e in built.elements if (e.text or "").startswith("Fert"))
    asked = built.fixes[host.id]
    assert asked.review == "required"
    assert "layer_words_differ" in [c.code for c in asked.checks]
    assert "always doubles" in " ".join(n.text for n in host.notes)
    other = next(e for e in built.elements if (e.text or "").startswith("Water"))
    assert other.id not in built.fixes or built.fixes[other.id].review != "required"


def test_a_table_row_the_reader_dropped_asks_a_person() -> None:
    """A ruled table is a box layout keeps as a figure; its lines are the table's when the
    reader's table cites them, so a row the reader left out is a required decision too."""
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((72, 100), FEED, fontsize=11)
    rows = [("Month", "Rainfall"), ("March", "41 mm"), ("April", "57 mm"), ("May", "38 mm")]
    for r, (a, b) in enumerate(rows):
        page.insert_text((80, 146 + r * 24), a, fontsize=11)
        page.insert_text((240, 146 + r * 24), b, fontsize=11)
    for r in range(len(rows) + 1):
        page.draw_line((72, 130 + r * 24), (400, 130 + r * 24))
    for x in (72, 230, 400):
        page.draw_line((x, 130), (x, 130 + len(rows) * 24))
    kept = "".join(f"<tr><td>{a}</td><td>{b}</td></tr>" for a, b in rows if a != "April")
    built = _built(f"<page_html><p>{FEED}</p><table>{kept}</table></page_html>")
    built.elements[:] = [
        e.model_copy(update={"source_hint": "L2-L9" if e.kind is Kind.TABLE else "L1"})
        for e in built.elements
    ]
    layer_check_page(doc.tobytes(), 0, built, "", None)
    asked = [e for e in built.elements if IMAGE_PAGE_OMISSION_REASON in e.reasons]
    assert len(asked) == 1 and built.fixes[asked[0].id].review == "required"
    assert "April 57 mm" in " ".join(n.text for n in asked[0].notes)


def test_a_digit_the_reader_changed_asks_and_a_dropped_display_counts_as_an_equation() -> None:
    """A formula whose digits are not the page's is the equation check's decision, and a
    display the reader left out is an equation of the page's summary that is not MathML."""
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((72, 100), "Solve 5y - 4 = 21 for y.", fontsize=11)
    page.insert_text((150, 140), "x = 3y + 12", fontsize=11)
    built = _built(r"<page_html><p>Solve \(5y - 4 = 24\) for y.</p></page_html>")
    built.elements[:] = [
        e.model_copy(update={"source_hint": "L1" if e.kind is Kind.PARAGRAPH else None})
        for e in built.elements
    ]
    layer_check_page(doc.tobytes(), 0, built, "", None)
    formula = next(e for e in built.elements if e.kind is Kind.EQUATION)
    assert built.fixes[formula.id].review == "required"
    assert "symbol_mismatch" in [c.code for c in built.fixes[formula.id].checks]
    summary = checked.converted(built.elements, built.fixes.values())
    assert summary.equations == 2
    assert summary.pictures_by_kind.get("equation") == 1


@pytest.mark.parametrize(
    ("line", "read", "asked"),
    [
        # the changed digit is in the second formula; the first holds the same digit, rightly
        ("Take x = 1 and y = 2 here.", (r"x = 1", r"y = 1"), [r"y = 1"]),
        # a digit left out is in no formula of the reading; the first holds it, rightly
        ("Take x = 1 and y = 12 here.", (r"x = 1", r"y = 2"), [r"y = 2"]),
        # two digits exchanged leave every count alike
        ("Take x = 1 and y = 2 here.", (r"x = 2", r"y = 1"), [r"x = 2", r"y = 1"]),
    ],
)
def test_a_digit_that_differs_asks_on_the_formula_it_is_in(line, read, asked) -> None:
    doc = pymupdf.open()
    doc.new_page().insert_text((72, 100), line, fontsize=11)
    x, y = read
    built = _built(rf"<page_html><p>Take \({x}\) and \({y}\) here.</p></page_html>")
    built.elements[:] = [
        e.model_copy(update={"source_hint": "L1" if e.kind is Kind.PARAGRAPH else None})
        for e in built.elements
    ]
    layer_check_page(doc.tobytes(), 0, built, "", None)
    formulas = [f for f in built.fixes.values() if f.equation is not None]
    assert [f.equation.latex for f in formulas if f.review == "required"] == asked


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

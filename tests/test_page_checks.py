"""What the page reader's build and the text-layer check leave on a page: the one optional note for
a printed label the build lost, the note's place on the page, a nested list's labels, and the words
the reader dropped that the page's own text layer puts back."""

from __future__ import annotations

import json

import pymupdf
import pytest

from readablestem.core.types import Fix, Kind, Status
from readablestem.pipeline import notices
from readablestem.pipeline.page_reader_answer import parse_answer
from readablestem.pipeline.page_reader_build import (
    OMITTED_WORDS_CHECK,
    OMITTED_WORDS_REASON,
    Piece,
    add_omitted_words_checks,
    add_omitted_words_notes,
    build_page,
)
from readablestem.pipeline.page_reader_layer_check import check_pages

FEED = "Fertiliser should be applied once every season in the early spring for best growth."
WATER = "Water the seedlings gently after planting and keep the soil moist but not soaked."
END = "</page_html><page_report>{}</page_report>"


def _built(answer: str):
    built = build_page(
        0,
        Piece(parse_answer(answer), None),  # type: ignore[arg-type]
        box=(0.0, 0.0, 612.0, 792.0),
        png=None,
        model="m",
    )
    assert built is not None
    return built


@pytest.mark.parametrize(
    ("markup", "notes"),
    [
        # a printed label with no line of its own to flag: in a table, or left on a figure the
        # build decorates away, is lost, and the page gets one note
        ('<table><tr><td>week 1</td></tr><span data-label="Figure 3"></span></table>', 1),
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
    ids=["table", "decoration", "read", "outside", "report", "grid", "fence"],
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
    assert items == ["1.", "(i)", "(ii)"]


@pytest.mark.parametrize("shaded", [False, True])
def test_a_word_the_reader_dropped_comes_back_from_the_pages_own_text(shaded: bool) -> None:
    """The reader's paragraph misses "soil"; the text layer has it on the line the paragraph
    cites, between two words both sides share, so it is put back (and the count is kept). The
    same in a shaded box, or on the background a browser prints: a box is not a figure."""
    doc = pymupdf.open()
    page = doc.new_page()
    if shaded:
        page.draw_rect(pymupdf.Rect(50, 50, 560, 700), color=None, fill=(0.95, 0.95, 0.95))
    page.insert_text((72, 200), FEED, fontsize=11)
    page.insert_text((72, 240), WATER, fontsize=11)
    short = WATER.replace("the soil moist", "the moist")
    built = _built(f"<page_html><p>{FEED}</p><p>{short}</p></page_html>")
    built.elements[:] = [
        e.model_copy(update={"source_hint": "L1" if (e.text or "").startswith("Fert") else "L2"})
        for e in built.elements
    ]
    counts = check_pages(doc.tobytes(), {0: built}, [])[0]
    assert [e.text for e in built.elements if e.text] == [FEED, WATER]
    assert counts["layer_restored"] == 1 and counts["layer_lost"] == 0
    # the restore is noted for the reviewer and counted on the job page
    assert [n.code for n in notices.from_layer_notes(built.elements)] == ["layer_words_noted"]


def test_a_line_left_out_comes_back_beside_a_note_that_holds_the_same_words() -> None:
    doc = pymupdf.open()
    page = doc.new_page()
    lines = ["1 Reading of the lab notes.", "Read the text on page 4.", "Then draw a cart."]
    for i, line in enumerate(lines):
        page.insert_text((72, 200 + 40 * i), line, fontsize=11)
    built = _built(f"<page_html><p>2 Reading of the lab notes.</p><p>{lines[2]}</p></page_html>")
    built.elements[:] = [
        e.model_copy(update={"source_hint": "L3" if e.text == lines[2] else "L1"})
        for e in built.elements
    ]
    check_pages(doc.tobytes(), {0: built}, [])
    assert lines[1] in [e.text for e in built.elements]
    assert any("1 Reading" in note.text for e in built.elements for note in e.notes)


@pytest.mark.parametrize(
    ("printed", "read", "line"),
    [
        ("5.2 kg", "5.3 kg", "We found that a load of {} was moved by the crane on the first day."),
        (
            "-5.2 kg",
            "5.2 kg",
            "We found that a load of {} was moved by the crane on the first day.",
        ),
        ("5.2 kg", "5.2 g", "We found that a load of {} was moved by the crane on the first day."),
        ("-5", "5", "{} is the minimum of the function on the closed interval"),  # a line's start
        ("15", "16", "The graph for this part is explained in the text of problem {}"),  # its end
    ],
)
def test_a_wrong_digit_sign_or_unit_in_a_sentence_is_noted_and_not_changed(
    printed: str, read: str, line: str
) -> None:
    doc = pymupdf.open()
    doc.new_page().insert_text((72, 200), line.format(printed), fontsize=11)
    built = _built(f"<page_html><p>{line.format(read)}</p></page_html>")
    built.elements[:] = [e.model_copy(update={"source_hint": "L1"}) for e in built.elements]
    check_pages(doc.tobytes(), {0: built}, [])[0]
    (paragraph,) = [e for e in built.elements if e.kind is Kind.PARAGRAPH]
    assert paragraph.text == line.format(read)
    (note,) = paragraph.notes
    assert note.kind == "layer" and all(w in note.text for w in {*printed.split(), *read.split()})


ALPHA = "a + b"  # as the PDF stores it: set in a symbol font, it is printed as Greek
BY_HAND = 'data-medium="handwritten"'
HAN = "\u690d\u7269\u9700\u8981\u6c34\u548c\u9633\u5149"  # (plants need water and sunlight)


@pytest.mark.parametrize(
    ("line", "answer", "report", "review", "drawn"),
    [
        (WATER, "", {}, "optional", None),
        # words in a row that are not all the page shows: a power, the bar of a root
        (WATER, "", {}, "required", "raised"),
        (WATER, "", {}, "required", -9.5),
        (WATER, "", {}, "optional", 2),  # underlined
        (WATER, "", {}, "optional", "heading"),  # the line right above it is
        (f"{WATER} {ALPHA}", "", {}, "required", None),  # maths
        (HAN, "", {}, "optional", None),  # no spaces between its words
        # the reader's word that it left the line out is no excuse, but for a line that repeats
        (WATER, "", {"what": "a paragraph", "where": "L2", "why": "not needed"}, "optional", None),
        (
            WATER,
            "",
            {"what": "running head", "where": "L2", "why": "running head"},
            "optional",
            None,
        ),
        # the same words in another order, a formula's names, a figure's description, and a line
        # the PDF stores as other letters than it prints
        (WATER, f"<p>{' '.join(reversed(WATER.split()))}</p>", {}, None, None),
        ("cosh log max lim sup", r"<p>\\(\\cosh \\log \\max\\)</p>", {}, None, None),
        (
            WATER,
            f'<figure data-role="photo"><p class="summary">A sign: {WATER}</p></figure>',
            {},
            None,
            None,
        ),
        ("Skdvh fdqqrw vwduw", "<p>Plants cannot grow well</p>", {}, None, None),
        # an OCR program's letters for handwriting, which the reader read as it is, and the
        # printed words of the same scan
        ("r_;, Kq+ +o graph 7' s", f"<p {BY_HAND}>Colour it in</p>", {}, None, "scan"),
        (WATER, f"<p {BY_HAND}>Colour it in</p>", {}, "optional", "scan"),
    ],
    ids=[
        "line",
        "raised",
        "bar",
        "underlined",
        "under-a-heading",
        "maths",
        "han",
        "left-out",
        "mid-page-head",
        "order",
        "names",
        "figure",
        "garbled",
        "handwriting",
        "print-by-handwriting",
    ],
)
def test_a_line_the_reading_lacks_is_put_back_in_place_and_asked_about_when_it_has_maths(
    line: str,
    answer: str,
    report: dict[str, str],
    review: str | None,
    drawn: str | float | None,
) -> None:
    """`drawn` at the end of the line: a figure at full size raised above it, or a thin line at
    that distance under the letters' feet. "heading": the line before it is right above it and
    underlined. "scan": the page is a picture under its words."""
    doc = pymupdf.open()
    page = doc.new_page()
    above = 300 - 13.2 if drawn == "heading" else 200
    page.insert_text((72, above), FEED, fontsize=11)
    words = line.removesuffix(ALPHA)
    page.insert_text((72, 300), words, fontsize=11, fontname="china-s" if line == HAN else "helv")
    after = 72 + pymupdf.get_text_length(words, fontsize=11)
    if words != line:
        page.insert_text((after, 300), ALPHA, fontsize=11, fontname="symb")
    if drawn == "raised":
        page.insert_text((after, 295), "2", fontsize=11)
        line += "2"
    elif drawn == "scan":
        picture = pymupdf.Pixmap(pymupdf.csGRAY, pymupdf.IRect(0, 0, 60, 80))
        picture.clear_with(250)
        page.insert_image(page.rect, pixmap=picture, overlay=False, keep_proportion=False)
    elif drawn == "heading":
        page.draw_line((72, above + 1.5), (200, above + 1.5), width=0.5)
    elif drawn is not None:
        page.draw_line((after - 40, 300 + drawn), (after, 300 + drawn), width=0.5)
    page.insert_text((72, 400), "The last sentence of this page is here.", fontsize=11)
    left_out = json.dumps({"left_out": [report]} if report else {})
    built = _built(
        f"<page_html><p>{FEED}</p>{answer}"
        "<p>The last sentence of this page is here.</p></page_html>"
        f"<page_report>{left_out}</page_report>"
    )
    for at, cited in (
        (0, "L1"),
        *([(-2, "L2")] if answer and BY_HAND not in answer else []),
        (-1, "L3"),
    ):
        built.elements[at] = built.elements[at].model_copy(update={"source_hint": cited})
    before = [e.text for e in built.elements]
    counts = check_pages(doc.tobytes(), {0: built}, [])[0]
    if review is None:
        assert [e.text for e in built.elements] == before and not counts["layer_lost"]
        noted = [n.text for e in built.elements for n in e.notes]  # (what is left out is said)
        assert any(line in text for text in noted) == (drawn == "scan")
        return
    assert [e.text for e in built.elements] == [before[0], line, *before[1:]]
    fix = built.fixes[built.elements[1].id]
    assert (fix.review, fix.pending) == (review, review == "required")


@pytest.mark.parametrize(("read", "noted"), [("3.1", 0), ("3.7", 1)])
def test_a_table_whose_numbers_are_not_the_pages_is_noted(read: str, noted: int) -> None:
    doc = pymupdf.open()
    page = doc.new_page()
    for row, text in enumerate(("Cart  Time", "two  3.1", "one  2.5")):
        page.insert_text((72, 200 + 40 * row), text, fontsize=11)
    built = _built(
        "<page_html><table><tr><th>Cart</th><th>Time</th></tr><tr><td>one</td>"
        f"<td>2.5</td></tr><tr><td>two</td><td>{read}</td></tr></table>{END}"
    )
    built.elements[:] = [e.model_copy(update={"source_hint": "L1-L3"}) for e in built.elements]
    check_pages(doc.tobytes(), {0: built}, [])
    (table,) = [e for e in built.elements if e.kind is Kind.TABLE]
    assert len(table.notes) == noted and all(
        w in n.text for n in table.notes for w in (read, "3.1")
    )


def test_a_word_dropped_between_two_inline_equations_comes_back_in_its_own_place() -> None:
    """Words between two inline equations are offset from the start of the paragraph's text, so
    the dropped word goes between its own neighbours and not at another space."""
    line = "As x we see it is really true for y here."
    doc = pymupdf.open()
    doc.new_page().insert_text((72, 200), line, fontsize=11)
    built = _built(r"<page_html><p>As \(x\) we see it is true for \(y\) here.</p></page_html>")
    built.elements[:] = [e.model_copy(update={"source_hint": "L1"}) for e in built.elements]
    counts = check_pages(doc.tobytes(), {0: built}, [])[0]
    (paragraph,) = [e for e in built.elements if e.kind is Kind.PARAGRAPH]
    assert " it is really true for " in (paragraph.text or "")
    assert counts["layer_restored"] == 1

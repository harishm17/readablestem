"""The report-only page checks (S1e): a page the page reader read is compared with the page's own
text layer. One contract test per family, through `run_checks` (the record that goes on the run
result), on a small page made here with neutral text."""

from __future__ import annotations

import pymupdf
import pytest

from readablestem.config import Settings
from readablestem.core.budget import InMemorySpendGuard, JobBudget
from readablestem.core.types import Fix, Kind, Status
from readablestem.models.fake import FakeVisionClient
from readablestem.pipeline import notices
from readablestem.pipeline.page_align import Reading
from readablestem.pipeline.page_check_maths import run_checks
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
from readablestem.pipeline.page_reader_pass import read_pages

HEAD = "The area of the square garden bed is given by"
TAIL = "and the ratio of water per day is"
FEED = "Fertiliser should be applied once every season in the early spring for best growth."
WATER = "Water the seedlings gently after planting and keep the soil moist but not soaked."


def _page(*, rule: bool = True) -> bytes:
    """A page of text, one line of maths (A = s squared, set in italics with a raised 2) and one
    fraction (W = a over b, with its bar), and a letter with a bar over it."""
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((72, 100), HEAD, fontsize=11)
    page.insert_text((72, 130), "A", fontsize=11, fontname="tiit")
    page.insert_text((80, 130), "=", fontsize=11)
    page.insert_text((90, 130), "s", fontsize=11, fontname="tiit")
    page.insert_text((96, 125), "2", fontsize=7.5)
    page.insert_text((104, 130), TAIL, fontsize=11)
    page.insert_text((72, 160), FEED, fontsize=11)
    page.insert_text((72, 190), "W", fontsize=11, fontname="tiit")
    page.insert_text((82, 190), "=", fontsize=11)
    page.insert_text((94, 183), "a", fontsize=11, fontname="tiit")
    page.insert_text((94, 199), "b", fontsize=11, fontname="tiit")
    if rule:
        page.draw_line((92, 188), (102, 188))
    page.insert_text((72, 230), WATER, fontsize=11)
    return doc.tobytes()


def _answer(area: str = r"A = s^{2}", fraction: str = r"W = \frac{a}{b}", feed: str = FEED) -> str:
    return (
        f"<page_html><p>{HEAD} \\({area}\\) {TAIL}</p><p>{feed}</p>"
        f"<p>\\({fraction}\\)</p><p>{WATER}</p></page_html>"
    )


def _kinds(answer: str, pdf: bytes | None = None) -> tuple[list[str], int, int]:
    readings = {0: [Reading(parse_answer(answer).nodes)]}
    (record,) = run_checks(pdf or _page(), readings)
    assert not record.failed and not record.no_text_layer
    return [f.kind for f in record.flags], record.lines, record.lines_accounted


def test_an_answer_that_matches_the_page_raises_no_flag() -> None:
    kinds, lines, accounted = _kinds(_answer())
    assert kinds == [] and lines == accounted == 6


def _read_kinds(answer: str, pdf: bytes) -> tuple[list[str], int, int]:
    """`_kinds` for an answer the reader pass built (the labels it lost are known to the checks)."""
    client = FakeVisionClient(
        budget=JobBudget(guard=InMemorySpendGuard(cap_usd=5.0), max_usd=5.0, max_calls=100),
        text_responders={"page_reader": lambda request: f"{answer}<page_report>{{}}</page_report>"},
    )
    settings = Settings(
        _env_file=None,  # type: ignore[call-arg]
        model_provider="anthropic",
        feature_image_pages=True,
        feature_page_reader=True,
        page_reader_scans=True,
    )
    outcome = read_pages(
        client, settings, pdf, [0], {}, box_default=(0.0, 0.0, 612.0, 792.0), concurrency=1
    )[0]
    assert outcome.built is not None
    (record,) = run_checks(pdf, {0: outcome.built.readings})
    return [f.kind for f in record.flags], record.lines, record.lines_accounted


@pytest.mark.parametrize(
    ("printed", "markup", "flags"),
    [
        (
            "Figure 3 Growth of the seedlings over time",
            '<figure data-label="Figure 3"><figcaption>Growth of the seedlings over time'
            '</figcaption><p class="summary">A rising line.</p></figure><p>week 1 week 2</p>',
            [],
        ),
        # (a table-image figure's table is the page's, whatever its class: the build lifts it)
        (
            "Figure 3 Growth of the seedlings over time",
            '<figure data-label="Figure 3" data-role="table-image"><table class="data"><caption>'
            "Growth of the seedlings over time</caption><tr><td>week 1</td><td>week 2</td></tr>"
            "</table></figure>",
            [],
        ),
        # (a label on a checkbox or on a handwritten cell is read where the page prints it)
        (
            "B. Growth of the seedlings over time",
            '<table><tr><td><span class="checkbox" data-label="B."></span> Growth of the '
            "seedlings over time</td></tr></table><p>week 1 week 2</p>",
            [],
        ),
        (
            "(1)",
            '<table><tr><td data-medium="handwritten" data-label="(1)">Growth of the seedlings '
            "over time</td></tr></table>"
            "<p>week 1 week 2</p>",
            [],
        ),
        (
            "(1)",
            '<div data-medium="handwritten"><p data-label="(1)">Growth of the seedlings over time'
            "</p></div><p>week 1 week 2</p>",
            [],
        ),
        # (a decoration keeps its label and caption, and the build shows them)
        (
            "Figure 3 Growth of the seedlings over time",
            '<figure data-label="Figure 3" data-role="decoration"><figcaption>Growth of the '
            "seedlings over time</figcaption></figure><p>week 1 week 2</p>",
            [],
        ),
        # (a page's table in a decoration is lifted out of it, as in any figure)
        (
            "Figure 3 Growth of the seedlings over time",
            '<figure data-label="Figure 3" data-role="decoration"><figcaption>Growth of the '
            "seedlings over time</figcaption><table><tr><td>week 1</td><td>week 2</td></tr>"
            "</table></figure>",
            [],
        ),
        # (a label in a figure's own description is shown with it)
        (
            "(s) Growth of the seedlings over time",
            "<figure><figcaption>Growth of the seedlings over time</figcaption>"
            '<p class="summary" data-label="(s)">A rising line.</p></figure><p>week 1 week 2</p>',
            [],
        ),
        # (handwriting in a numbered item leaves the item's number drawn by the list)
        (
            "1. Growth of the seedlings over time",
            '<ol><li>Growth of the seedlings over time <div data-medium="handwritten">about '
            "nine inches</div></li></ol><p>week 1 week 2</p>",
            [],
        ),
        # (a handwritten or image picture has no glyphs: its facts and table are not the page's)
        (
            "Growth of the seedlings over time",
            '<figure data-medium="handwritten" data-src="box:0,0,4000,4000"><figcaption>Growth '
            'of the seedlings over time</figcaption><ul class="facts"><li data-basis="printed">'
            "peak 42 cm</li></ul></figure><p>week 1 week 2</p>",
            [],
        ),
        (
            "Growth of the seedlings over time",
            '<figure data-role="table-image" data-medium="image"><figcaption>Growth of the '
            "seedlings over time</figcaption><table><tr><td>peak</td><td>42 cm</td></tr></table>"
            "</figure><p>week 1 week 2</p>",
            [],
        ),
        # (a label the build lost is not declared: the line that prints it is left out)
        (
            "Figure 3 Growth of the seedlings over time",
            "<p>Growth of the seedlings over time</p><table><tr><td>week 1</td><td>week 2</td></tr>"
            '<span data-label="Figure 3"></span></table>',
            ["omitted"],
        ),
    ],
    ids=[
        "label",
        "table-image",
        "checkbox",
        "handwritten",
        "inside-handwriting",
        "decoration",
        "decoration-table",
        "summary-label",
        "list-handwriting",
        "handwritten-figure-facts",
        "image-figure-table",
        "lost",
    ],
)
def test_a_printed_label_the_build_reads_is_not_flagged_as_words_left_out_and_one_it_loses_is(
    printed: str, markup: str, flags: list[str]
) -> None:
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((72, 100), WATER, fontsize=11)
    page.insert_text((72, 140), printed, fontsize=11)
    page.insert_text((72, 170), "week 1 week 2", fontsize=11)
    kinds, lines, accounted = _read_kinds(
        f"<page_html><p>{WATER}</p>{markup}</page_html>", doc.tobytes()
    )
    assert kinds == flags and lines == 3 and (accounted == 3) == (not flags)


def test_words_the_page_does_not_have_and_lines_the_answer_leaves_out_are_flagged() -> None:
    changed = _answer(feed="Never overwater the seedlings in July.")
    kinds, lines, accounted = _kinds(changed)
    assert "unsupported" in kinds  # words the page has nowhere
    assert "omitted" in kinds  # and the line they replaced is not in the answer
    assert accounted < lines
    dropped = _answer().replace(f"<p>{FEED}</p>", "")
    kinds, *_ = _kinds(dropped)
    assert kinds == ["omitted"]


@pytest.mark.parametrize(
    ("changes", "kind"),
    [
        ({"area": r"A = s_{2}"}, "script-mismatch"),
        ({"fraction": r"W = \frac{b}{a}"}, "fraction-mismatch"),
        ({"fraction": r"W = a b"}, "fraction-mismatch"),
        ({"area": r"A = \mathbf{s}^{2}"}, "style-mismatch"),
        ({"area": r"A = \overline{s}^{2}"}, "overline-mismatch"),
    ],
)
def test_maths_that_differs_from_the_page_in_structure_is_flagged(changes: dict, kind: str) -> None:
    kinds, *_ = _kinds(_answer(**changes))
    assert kinds == [kind]


def test_a_page_without_a_text_layer_is_recorded_and_not_checked_and_a_lost_label_is_noted() -> (
    None
):
    doc = pymupdf.open()
    doc.new_page()
    readings = {0: [Reading(parse_answer(_answer()).nodes)]}
    (record,) = run_checks(doc.tobytes(), readings)
    assert record.no_text_layer and record.flags == []
    (clean,) = run_checks(_page(), readings)
    assert not clean.no_text_layer and clean.flags == []
    # (a printed label the build lost gets the page's note, also where no line can be flagged:
    # no text layer, a handwritten label; a decoration keeps no data table, nor its label)
    for checked, markup, notes in (
        (record, '<table><tr><td>week 1</td></tr><span data-label="Figure 3"></span></table>', 1),
        (record, '<table><tr><td data-label="Figure 3">week 1</td></tr></table>', 0),
        (
            clean,
            '<table data-medium="handwritten"><tr><td>week 1</td></tr>'
            '<span data-label="(b)"></span></table>',
            1,
        ),
        (
            clean,
            '<figure data-role="decoration" data-label="Figure 3"><figcaption>Growth</figcaption>'
            '<table class="data" data-label="Table 2"><tr><td>v</td></tr></table></figure>',
            1,
        ),
    ):
        built = _built(f"<page_html><p>{WATER}</p>{markup}</page_html>")
        counts = add_omitted_words_notes([checked], {0: built})
        assert dict(counts.get(0, {})) == ({"omitted_note_placed": 1} if notes else {})


def _notes(answer: str) -> list[str]:
    """The notes `add_omitted_words_notes` leaves on the page the answer builds, as the check
    names of its fixes that failed a warning (the page's decision, if any)."""
    return _made(answer)[0]


def _made(answer: str):
    """`_notes`, the page's counts, the kinds of the elements the note is deferred on, and the
    page's elements."""
    readings = {0: [Reading(parse_answer(answer).nodes)]}
    checked = run_checks(_page(), readings)
    built = build_page(
        0,
        [Piece(parse_answer(answer), None)],  # type: ignore[arg-type]
        box=(0.0, 0.0, 612.0, 792.0),
        png=None,
        model="m",
    )
    assert built is not None
    counts = add_omitted_words_notes(checked, {0: built})
    names = [
        c.name for f in built.fixes.values() for c in f.checks if c.name == OMITTED_WORDS_CHECK
    ]
    deferred = [e.kind.value for e in built.elements if OMITTED_WORDS_REASON in e.reasons]
    return names, dict(counts.get(0, {})), deferred, built.elements


def test_words_left_out_of_a_page_leave_one_optional_note_and_a_style_flag_alone_leaves_none() -> (
    None
):
    dropped = _answer().replace(f"<p>{FEED}</p>", "").replace(f"<p>{WATER}</p>", "")
    assert _notes(dropped) == [OMITTED_WORDS_CHECK]  # two lines left out: still one note a page
    assert _notes(_answer(area=r"A = \mathbf{s}^{2}")) == []  # a style flag stays in the log
    assert _notes(_answer()) == []


def test_the_note_is_never_lost_on_a_page_with_no_paragraph() -> None:
    """A table takes the note; a page of only a heading carries it as a reason until the heading's
    fix exists, where it shows even when that fix is clean; both are counted in the page's
    record."""
    table = "<table><tr><th>a</th><th>b</th></tr><tr><td>1</td><td>2</td></tr></table>"
    names, counts, _, _ = _made(f"<page_html>{table}</page_html>")
    assert names == [OMITTED_WORDS_CHECK] and counts == {"omitted_note_placed": 1}
    names, counts, deferred, elements = _made("<page_html><h1>Garden notes</h1></page_html>")
    assert names == [] and counts == {"omitted_note_deferred": 1} and deferred == ["heading"]
    held = next(e for e in elements if OMITTED_WORDS_REASON in e.reasons)
    clean = Fix(element_id=held.id, kind=Kind.HEADING, status=Status.ACCEPTED)
    assert add_omitted_words_checks(elements, {clean.element_id: clean}) == {}
    assert clean.optional_note  # a clean fix lists no card unless the note raises its tier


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

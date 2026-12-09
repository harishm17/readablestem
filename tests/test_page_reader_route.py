"""The page reader's route (`feature_page_reader`): the answer it gives becomes a page's
elements and decisions, a page it cannot use goes the image-page way, and an answer that ran
into its output limit is read again as two halves."""

from __future__ import annotations

from typing import Any

import pymupdf
import pytest

from image_page_support import block, scan_pdf, text
from readablestem.config import Settings
from readablestem.core.budget import InMemorySpendGuard, JobBudget
from readablestem.core.types import DocumentResult, Kind, ModelCall
from readablestem.models.base import VisionRequest
from readablestem.models.fake import FakeVisionClient
from readablestem.pipeline import figure_details, page_reader_build, page_reader_pass, run
from readablestem.pipeline.page_reader_answer import AnswerRefused, parse_answer

LINK = '<p><a href="https://example.test/x">kept words</a></p>'
PAGE_HTML = (
    "<page_html>"
    "<h1>Motion</h1>"
    '<p>The speed \\(v\\) is <mark class="unsure" data-alt="3|8">\\unsure{5}</mark> m/s.</p>'
    '<ol><li data-label="(a)">First part</li><li>Second <u>part</u></li></ol>'
    '<table class="data"><thead><tr><th>t</th><th>d</th></tr></thead>'
    '<tbody><tr><td>1</td><td colspan="2">5</td></tr></tbody></table>'
    f"{LINK}"
    "</page_html>"
    '<page_report>{"left_out": [], "unreadable": []}</page_report>'
)

CLEAN = PAGE_HTML.replace(LINK, "")


def test_an_answer_becomes_one_page_of_elements_and_decisions_with_the_vocabulary_enforced():
    answer = parse_answer("<page_report> a stray opening before the answer\n" + CLEAN)
    built = page_reader_build.build_page(
        0,
        [page_reader_build.Piece(answer, None)],  # type: ignore[arg-type]
        box=(0.0, 0.0, 612.0, 792.0),
        png=None,
        model="m",
    )
    assert built is not None
    kinds = [e.kind for e in built.elements]
    assert Kind.HEADING in kinds and Kind.TABLE in kinds and kinds.count(Kind.LIST_ITEM) == 2
    markers = [e.list_marker for e in built.elements if e.kind is Kind.LIST_ITEM]
    assert markers == ["(a)", "2."]  # a printed label is kept, the other is counted
    assert built.record.route == "page_reader"
    assert built.record.reader["doubts"] == 1  # the reader's own mark is the only doubt source
    assert built.record.reader["attrs_dropped"] >= 1  # colspan is not in the vocabulary
    assert built.record.reader["tags_unwrapped"] == 1  # <u>: the words stay

    with pytest.raises(AnswerRefused):  # an element outside the vocabulary fails the page
        parse_answer(PAGE_HTML.replace("<h1>Motion</h1>", "<script>x</script>"))


def test_a_figure_keeps_its_role_needs_enough_facts_basis_and_maths_as_fields():
    answer = parse_answer(
        "<page_html>"
        '<figure data-role="plot" data-enough="no" data-needs="read the slope off the line">'
        '<p class="summary">A straight line rising.</p>'
        '<div class="long">It starts at \\(0\\) and rises.<ul><li>first \\(x^2\\)</li>'
        "<li>second</li></ul></div>"
        '<ul class="facts"><li data-kind="label" data-basis="printed">axis t</li>'
        '<li data-kind="value" data-basis="estimated">about 3 at the end</li></ul>'
        "</figure></page_html><page_report>{}</page_report>"
    )
    built = page_reader_build.build_page(
        0,
        [page_reader_build.Piece(answer, None)],  # type: ignore[arg-type]
        box=(0.0, 0.0, 612.0, 792.0),
        png=None,
        model="m",
    )
    assert built is not None
    fix = next(f for f in built.fixes.values() if f.figure is not None)
    figure = fix.figure
    assert figure is not None
    assert (figure.role, figure.figure_type, figure.enough) == ("plot", "chart", False)
    assert figure.needs == "read the slope off the line"
    assert [(f.kind, f.basis) for f in figure.facts] == [
        ("label", "printed"),
        ("value", "estimated"),
    ]
    assert figure.long_description is not None
    assert figure.long_description.splitlines()[1:] == ["\u2022 first \\(x^2\\)", "\u2022 second"]
    assert "\\(0\\)" in figure.long_description  # maths stays maths, not its speech
    assert built.record.reader.get("unconverted", 0) == 0 and fix.review == "required"
    # Only the printed fact reaches the student; the estimated one waits for a reviewer.
    shown = figure_details.facts_shown(figure)
    assert [f.text for f in shown] == ["axis t"]


def test_every_note_in_an_answer_is_placed_once_wherever_it_stands():
    """A note in a heading, a caption, a figure's description, a list between its items, after
    a block, inside another note or in a cell is the note of the block it is in (or the one
    before it): none is lost and none lands on a block it is not in."""
    answer = parse_answer(
        "<page_html>"
        '<h1>Motion <span class="tn" data-kind="slip">in the heading</span></h1>'
        '<p>Some <span class="tn">outer <span class="tn">inner</span> words</span> here.</p>'
        '<ul><li>Item</li><p class="tn" data-kind="look">between items</p><li>Next</li></ul>'
        '<figure data-role="diagram"><figcaption>Fig <span class="tn">in the caption</span>'
        '</figcaption><p class="summary">A box. <span class="tn">in the summary</span></p>'
        "</figure>"
        '<table><caption>Cap <span class="tn">in the table caption</span></caption>'
        '<tbody><tr><td>1 <span class="tn">in the cell</span></td></tr></tbody></table>'
        '<p class="tn">after the table</p>'
        "</page_html>"
        '<page_report>{"reviewer_notes": ["a slip in question 2"]}</page_report>'
    )
    built = page_reader_build.build_page(
        0,
        [page_reader_build.Piece(answer, None)],  # type: ignore[arg-type]
        box=(0.0, 0.0, 612.0, 792.0),
        png=None,
        model="m",
    )
    assert built is not None
    reader = built.record.reader
    assert (reader["notes_found"], reader["notes_placed"], reader["notes_lost"]) == (8, 8, 0)
    notes: dict[Kind, list[str]] = {}
    for e in built.elements:
        notes.setdefault(e.kind, []).extend(n.text for n in e.notes)
    assert notes[Kind.HEADING] == ["in the heading"]
    assert notes[Kind.PARAGRAPH] == ["outer inner words"]  # one note, all its words
    assert notes[Kind.FIGURE] == ["in the caption", "in the summary"]
    assert notes[Kind.LIST_ITEM] == ["between items"]
    assert sorted(notes[Kind.TABLE]) == ["after the table", "in the table caption"]
    table = next(f.table for f in built.fixes.values() if f.table is not None)
    assert [n.text for c in table.grid.cells for n in c.notes] == ["in the cell"]


def settings(**kw: Any) -> Settings:
    return Settings(_env_file=None, feature_image_pages=True, **kw)  # type: ignore[call-arg]


def convert(answer: str) -> Any:
    budget = JobBudget(guard=InMemorySpendGuard(cap_usd=5.0), max_usd=5.0, max_calls=100)
    fake = FakeVisionClient(
        budget=budget,
        text_responders={"page_reader": lambda request: answer},
        responders={
            "image_page": lambda request: {"blocks": [block("paragraph", runs=[text("Hi")])]}
        },
    )
    out = run.convert_pdf(scan_pdf(), settings=settings(feature_page_reader=True), client=fake)
    return out.result, fake


def test_a_scanned_page_is_read_by_the_reader_and_a_bad_answer_goes_the_image_page_way():
    told = CLEAN.replace(
        '{"left_out": [], "unreadable": []}',
        '{"left_out": [], "unreadable": [], "reviewer_notes": ["question 2 has a slip"]}',
    )
    result, fake = convert(told)
    record = result.image_pages.per_page[0]  # type: ignore[union-attr]
    assert record.route == "page_reader" and record.outcome == "converted"
    assert [r.step for r in fake.requests].count("page_reader") == 1
    # What the reader told the reviewer is kept with the result, and survives its storage.
    assert result.reader_notes == {0: ["question 2 has a slip"]}
    assert DocumentResult.model_validate_json(result.model_dump_json()).reader_notes == {
        0: ["question 2 has a slip"]
    }

    result, fake = convert("this is not an answer")
    record = result.image_pages.per_page[0]  # type: ignore[union-attr]
    assert record.route == "page_reader_fallback" and record.outcome == "converted"
    assert any(r.step == "image_page" for r in fake.requests)  # today's path read it


class OverrunThenHalves:
    """A client whose whole-page answer runs into its limit and whose halves finish."""

    def __init__(self) -> None:
        self.requests: list[VisionRequest] = []

    def run_text(
        self, request: VisionRequest, *, is_fallback: bool = False
    ) -> tuple[str | None, ModelCall]:
        self.requests.append(request)
        half = (
            "top"
            if "top half" in (request.lead_in or request.context_text or "")
            else (
                "bottom" if "bottom half" in (request.lead_in or request.context_text or "") else ""
            )
        )
        call = ModelCall(
            step=request.step, model=request.model, prompt_version=request.prompt_version
        )
        if not half:
            call.outcome = "cut_off"
            return "<page_html><p>cut", call
        body = "<h1>Top</h1>" if half == "top" else "<p>Bottom words</p>"
        return f"<page_html>{body}</page_html><page_report>{{}}</page_report>", call


def test_an_answer_that_ran_out_of_room_is_read_again_as_two_halves_and_joined():
    client = OverrunThenHalves()
    out = page_reader_pass.read_pages(
        client,  # type: ignore[arg-type]
        settings(feature_page_reader=True),
        scan_pdf(),
        [0],
        {},
        box_default=(0.0, 0.0, 612.0, 792.0),
        concurrency=1,
    )[0]
    assert len(client.requests) == 3  # the whole page, then its top and bottom halves
    assert out.halves and out.built is not None
    assert out.built.record.route == "page_reader_halves"
    kinds = [e.kind for e in out.built.elements if e.kind is not Kind.FIGURE]
    assert kinds == [Kind.HEADING, Kind.PARAGRAPH]  # the top half's block first


def figure_html(name: str, box: str = "box:40,60,300,260", role: str = "diagram") -> str:
    # alpha's reader says a description is not enough, and doubts a word, and notes a slip
    more = (
        ' data-enough="no"' if name == "alpha" else "",
        ' <mark class="unsure">maybe</mark><span class="tn">a slip</span>'
        if name == "alpha"
        else "",
    )
    return (
        f'<figure data-role="{role}" data-src="{box}" data-needs="find the angle"{more[0]}>'
        f'<p class="summary">{name} as first read.</p>'
        f'<div class="long">The reader saw {name}.{more[1]}</div></figure>'
    )


FIGURES_ANSWER = (
    "<page_html><p>Look at the figures.</p>"
    + figure_html("alpha")
    + figure_html("beta", "box:40,300,300,500")
    + figure_html("gamma", "box:40,520,300,700", role="decoration")
    + "</page_html><page_report>{}</page_report>"
)
CLOSE_UP = (
    '<figure data-role="diagram" data-src="box:1,1,2,2" data-enough="yes">'
    '<p class="summary">alpha after the close-up.</p>'
    '<div class="long">The close-up saw alpha.</div>'
    '<ul class="facts"><li data-kind="relation" data-basis="printed">B is above A</li></ul>'
    "</figure>"
)


def convert_figures(responder: Any, **fake: Any) -> tuple[Any, FakeVisionClient]:
    budget = JobBudget(guard=InMemorySpendGuard(cap_usd=5.0), max_usd=5.0, max_calls=100)
    client = FakeVisionClient(
        budget=budget,
        text_responders={
            "page_reader": lambda request: FIGURES_ANSWER,
            "page_reader_figure": responder,
        },
        responders={
            "image_page": lambda request: {"blocks": [block("paragraph", runs=[text("Hi")])]}
        },
        **fake,
    )
    out = run.convert_pdf(scan_pdf(), settings=settings(feature_page_reader=True), client=client)
    return out.result, client


def test_each_figure_is_read_again_from_a_close_up_and_replaced_only_by_an_answer_that_parses():
    def answer(request: VisionRequest) -> str:
        # alpha gets a finished figure; beta's answer is not a figure the page can use
        return CLOSE_UP if "alpha" in (request.context_text or "") else "I cannot say."

    result, client = convert_figures(answer)
    sent = [r for r in client.requests if r.step == "page_reader_figure"]
    assert len(sent) == 2  # the decoration figure has no call
    assert all(r.free_text and len(r.images) == 1 for r in sent)
    assert "alpha as first read" in (sent[0].context_text or "")  # the reader's figure is the draft
    figures = {f.figure.alt: f for f in result.fixes if f.figure is not None and f.figure.crop}
    shipped = figures["alpha after the close-up."]
    assert shipped.figure is not None and shipped.figure.crop is not None
    assert shipped.figure.crop.outcome == "replaced" and shipped.figure.crop.dpi > 0
    assert [c.step for c in shipped.calls] == [
        "page_reader_figure"
    ]  # on the fix, so it is paid for
    assert shipped.figure.first_reading is not None  # kept beside it, for whoever compares them
    assert shipped.figure.first_reading.alt == "alpha as first read."
    assert [f.kind for f in shipped.figure.facts] == ["relation"]
    # What the reader's figure said about itself is not lost to the close-up: its need, its
    # "not enough" (the close-up said "yes"), its note and its doubt.
    assert shipped.figure.needs == "find the angle" and shipped.figure.enough is False
    held = next(e for e in result.elements if e.id == shipped.element_id)
    assert [n.text for n in held.notes] == ["a slip"] and [d.reading for d in held.doubts] == [
        "maybe"
    ]
    stands = figures["beta as first read."]
    assert stands.figure is not None and stands.figure.crop is not None
    assert stands.figure.crop.outcome == "unparsed" and stands.figure.first_reading is None
    (decoration,) = (f for f in figures.values() if f.figure and f.figure.decorative)
    assert decoration.figure is not None and decoration.figure.crop is not None
    assert not decoration.figure.alt  # (a decorative figure has no alt text)
    assert decoration.figure.crop.outcome == "decoration" and not decoration.calls
    # The student reads the figure once, as the close-up described it; the first reading is not
    # on the page.
    assert "The close-up saw alpha" in result.html and "The reader saw alpha" not in result.html
    assert result.image_pages is not None
    reader = result.image_pages.per_page[0].reader
    assert (reader["figure_close_up_replaced"], reader["figure_close_up_unparsed"]) == (1, 1)
    again = DocumentResult.model_validate_json(result.model_dump_json())
    assert sum(1 for f in again.fixes if f.figure and f.figure.first_reading is not None) == 1


@pytest.mark.parametrize(
    ("fake", "outcome"),
    [({"text_outcomes": {"page_reader_figure": "cut_off"}}, "cut_off"), ({}, "refused")],
)
def test_a_close_up_that_is_cut_off_or_refused_leaves_the_readers_figure_and_is_counted(
    fake: dict[str, Any], outcome: str
):
    result, _ = convert_figures(lambda request: CLOSE_UP if fake else None, **fake)
    mine = [f for f in result.fixes if f.figure is not None and f.figure.crop is not None]
    assert {f.figure.alt for f in mine if f.figure} == {  # type: ignore[union-attr]
        "alpha as first read.",
        "beta as first read.",
        "",  # the decorative figure has no alt text
    }
    outcomes = sorted(f.figure.crop.outcome for f in mine if f.figure and f.figure.crop)
    assert outcomes == sorted([outcome, outcome, "decoration"])
    assert all(f.figure.first_reading is None for f in mine if f.figure)
    assert "The reader saw alpha" in result.html


def test_every_doubt_the_reader_writes_is_counted_once_and_asks_on_the_block_that_holds_it():
    """A doubt in a heading, a paragraph, a list item, a cell, a figure's summary or fact, a
    note or a formula is one entry on its block, which asks for a decision; a cell keeps its
    struck words and blank as runs."""
    answer = parse_answer(
        "<page_html>"
        '<h1>Motion <mark class="unsure">fast</mark></h1>'
        '<p>Is <mark class="unsure" data-alt="3|8">5</mark> m/s, and \\(a=\\unsure{2}{3}\\).</p>'
        '<ul><li>Item <mark class="unsure">one</mark></li></ul>'
        '<table><tbody><tr><td><del>9</del> 4 <span class="blank"></span></td>'
        '<td><mark class="unsure" data-alt="7">1</mark></td></tr></tbody></table>'
        '<figure data-role="diagram"><p class="summary">A box <mark class="unsure">big</mark>.</p>'
        '<ul class="facts"><li>edge <mark class="unsure" data-alt="2">3</mark></li></ul></figure>'
        '<p>Note <span class="tn">a <mark class="unsure">slip</mark></span> here.</p>'
        "</page_html><page_report>{}</page_report>"
    )
    built = page_reader_build.build_page(
        0,
        [page_reader_build.Piece(answer, None)],  # type: ignore[arg-type]
        box=(0.0, 0.0, 612.0, 792.0),
        png=None,
        model="m",
    )
    assert built is not None
    reader = built.record.reader
    held = sum(len(e.doubts) for e in built.elements)
    assert reader["doubts"] == reader["doubts_raised"] == held == 8
    for element in built.elements:
        if not element.doubts:
            continue
        fix = built.fixes.get(element.id)  # a heading has none yet: the step that makes it asks
        if fix is None:
            assert page_reader_build.DOUBT_REASON in element.reasons, element.kind
        else:
            assert any(c.code == "reader_doubt" for c in fix.checks), element.kind
    table = next(f.table for f in built.fixes.values() if f.table is not None)
    first = next(c for c in table.grid.cells if (c.row, c.col) == (0, 0))
    assert {r.kind for r in first.runs} == {"deleted", "blank"}


def test_a_page_that_fails_after_calls_were_made_keeps_those_calls_and_goes_the_image_page_way(
    monkeypatch: pytest.MonkeyPatch,
):
    def broken(*args: Any, **kwargs: Any) -> None:
        raise RuntimeError("the build failed")

    monkeypatch.setattr(page_reader_build, "build_page", broken)
    budget = JobBudget(guard=InMemorySpendGuard(cap_usd=5.0), max_usd=5.0, max_calls=100)
    client = FakeVisionClient(budget=budget, text_responders={"page_reader": lambda request: CLEAN})
    outcomes = page_reader_pass.read_pages(
        client,
        settings(feature_page_reader=True),
        scan_pdf(),
        [0],
        {},
        box_default=(0, 0, 612, 792),
    )
    assert outcomes[0].reason == "error" and outcomes[0].built is None
    assert [c.step for c in outcomes[0].calls] == ["page_reader"]  # paid for, so on the record


def maths_pdf() -> bytes:
    """A typed page: sentences around one displayed formula."""
    doc = pymupdf.open()
    page = doc.new_page(width=612, height=792)
    for line in range(6):
        page.insert_text((72, 100 + 22 * line), f"Cart number {line} runs along the track.")
    page.insert_text((72, 260), "v = d / t", fontsize=14)
    for line in range(4):
        page.insert_text((72, 300 + 22 * line), f"Then cart {line} slows on rough ground.")
    return doc.tobytes()


MATHS_ANSWER = (
    "<page_html><p>Reader words only.</p>"
    "<p>\\[v = \\frac{d}{t}\\]</p></page_html><page_report>{}</page_report>"
)


def convert_maths(answer: str, **kw: Any) -> tuple[Any, FakeVisionClient]:
    budget = JobBudget(guard=InMemorySpendGuard(cap_usd=5.0), max_usd=5.0, max_calls=100)
    fake = FakeVisionClient(budget=budget, text_responders={"page_reader": lambda request: answer})
    out = run.convert_pdf(maths_pdf(), settings=settings(**kw), client=fake, options=None)
    return out.result, fake


def test_a_typed_maths_page_is_the_readers_when_it_is_on_and_stays_layouts_otherwise():
    # The decision is the same whatever the setting says: it is recorded on the result.
    off, fake = convert_maths(MATHS_ANSWER)
    assert [(r.page, r.route) for r in off.page_routes] == [(0, "r2")]
    assert not [r for r in fake.requests if r.step == "page_reader"] and off.image_pages is None
    layout_words = " ".join(e.text or "" for e in off.elements)
    assert "Cart number 0" in layout_words

    on, fake = convert_maths(MATHS_ANSWER, feature_page_reader=True)
    assert [r.step for r in fake.requests].count("page_reader") == 1
    assert on.page_routes == off.page_routes
    record = on.image_pages.per_page[0]  # type: ignore[union-attr]
    assert (record.route, record.outcome) == ("page_reader", "converted")
    words = " ".join(e.text or "" for e in on.elements)
    assert "Reader words only." in words and "Cart number" not in words  # replaced, not doubled
    assert "Cart number" not in on.html

    # No usable answer: the page is what layout made of it, and the record says so.
    failed, fake = convert_maths("not an answer", feature_page_reader=True)
    assert not any(
        r.step == "image_page" for r in fake.requests
    )  # today's path never read this page
    record = failed.image_pages.per_page[0]  # type: ignore[union-attr]
    assert record.route == "page_reader_fallback" and record.outcome != "converted"
    assert (failed.image_pages.fell_back, failed.image_pages.left_typed) == (0, 1)  # type: ignore[union-attr]
    assert "Cart number 0" in " ".join(e.text or "" for e in failed.elements)
    assert failed.html == off.html


def test_a_scanned_page_is_routed_to_the_reader_and_a_typed_page_beside_it_is_not():
    budget = JobBudget(guard=InMemorySpendGuard(cap_usd=5.0), max_usd=5.0, max_calls=100)
    fake = FakeVisionClient(
        budget=budget,
        responders={
            "image_page": lambda request: {"blocks": [block("paragraph", runs=[text("Hi")])]}
        },
    )
    out = run.convert_pdf(scan_pdf(typed_first=True), settings=settings(), client=fake)
    assert [(r.page, r.route, r.reason) for r in out.result.page_routes] == [
        (1, "r1", "scanned_page")
    ]
    stored = DocumentResult.model_validate_json(out.result.model_dump_json())
    assert stored.page_routes == out.result.page_routes

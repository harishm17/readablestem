"""web.job_page: the wording and counting rules of the job page, without the app.

The page tests (test_web_job_page*.py) check what a user sees; these check the rules one
by one: the steps of live progress, the headline of every state, one breakdown whose
parts add up, the before/after card (specific, honest, no score), the reading of a text
layer, the notices lists and the language.
"""

from __future__ import annotations

from readablestem.core import page_checks
from readablestem.core.types import (
    DocumentResult,
    DocumentStats,
    Element,
    EquationFix,
    FigureFix,
    Fix,
    HeadingFix,
    Kind,
    Link,
    Notice,
    SourceFacts,
    Status,
)
from readablestem.web import failed_checks, job_page, states

MATH = "http://www.w3.org/1998/Math/MathML"


def math(body: str) -> str:
    return f'<math xmlns="{MATH}" display="block">{body}</math>'


# --------------------------------------------------------------------------- headline


def outage_result(failed: int, total: int) -> dict:
    fixes = [
        {"element_id": f"e{i}", "kind": "equation", "status": "failed", "reason": "model_api_error"}
        for i in range(failed)
    ] + [
        {"element_id": f"k{i}", "kind": "figure", "status": "accepted"}
        for i in range(total - failed)
    ]
    return {"fixes": fixes}


def test_an_ai_outage_is_not_finished():
    def state(failed: int, total: int) -> states.State:
        stored = outage_result(failed, total)
        facts = states.Facts(id="j", status="done", result_json=stored, opened=True)
        return states.state_of(facts)

    outage = state(1, 4)
    assert outage.key == "not_finished" and not outage.shareable
    assert [g.code for g in outage.gaps] == ["service_outage"]
    assert "1 of 4 equations and figures" in outage.message
    assert outage.primary is not None and outage.primary.kind == "missing"
    # No outage gap; without a summary of what was converted the job is never "Ready to
    # share" (SW7), only "Ready".
    assert state(0, 4).key == "ready_remains"


def test_a_notice_no_decision_stands_behind_holds_back_ready_to_share():
    from readablestem.pipeline import checked

    whole = states.counts_of(checked.summarize(elements=[], fixes=[], html_checks=[]))

    def state(code: str, review: str) -> states.State:
        result = {"notices": [{"code": code, "review": review}]}
        facts = states.Facts(id="j", status="done", result_json=result, opened=True)
        return states.state_of(facts, whole)

    assert state("office_comments", "optional").key == "ready"
    # a formula LaTeX could not read has its own decision: the notice is not a second hold
    assert state("source_error", "required").key == "ready"
    # how a Word or LaTeX file was made says nothing of this file in particular
    assert state("source_not_compared", "optional").key == "ready"
    holding = [
        "office_tracked_changes",
        "word_tracked_changes",
        "word_table_flattened",
        "word_objects",
        "source_unplaced",
        "rtl_text",
        "option_labels",
        "tables_not_searched",
        "hidden_text_check",
        "annotations_read",
        "drawings_not_analysed",
        "file_cut_off",
        "lang_assumed",
        "lang_mixed",
    ]
    for code in holding:
        assert state(code, page_checks.TABLE[code].tier).key == "look_first", code
    # every one is said, not the first alone, and so is what else remains
    notices = [{"code": c, "review": "required"} for c in ("rtl_text", "annotations_read")]
    facts = states.Facts(id="j", status="done", result_json={"notices": notices})
    said = states.state_of(facts, states.Counts(0, False, "1 table is an image.")).message
    assert "right-to-left" in said and "comments" in said and "1 table is an image." in said


# --------------------------------------------------------------------------- the card


def el(eid: str, kind: Kind, order: int, **kw) -> Element:
    return Element(id=eid, kind=kind, page=0, bbox=(0, 0, 1, 1), order=order, **kw)


def eq_fix(eid: str, mathml: str, speech: str, status=Status.ACCEPTED) -> Fix:
    return Fix(element_id=eid, kind=Kind.EQUATION, status=status, confidence=0.9,
               equation=EquationFix(latex="x", mathml=mathml, speech=speech))  # fmt: skip


def card_result(facts: SourceFacts | None, **kw) -> DocumentResult:
    elements = [
        el("e1", Kind.EQUATION, 1, text="λ2 − 5λ = 0", display="block", equation_label="(3.1)"),
        el("e2", Kind.EQUATION, 2, text="v0", display="inline"),
        el("e3", Kind.EQUATION, 3, text="x = 5", display="block"),
        el("e4", Kind.EQUATION, 4, text="a/b"),
        el("f1", Kind.FIGURE, 5),
        el("h1", Kind.HEADING, 0, text="Vectors"),
        el("l1", Kind.LIST_ITEM, 6, text="one", list_marker="•", list_ordered=False, list_level=1),
        el("l2", Kind.LIST_ITEM, 7, text="two", list_marker="•", list_ordered=False, list_level=1),
    ]
    fixes = [
        eq_fix("e1", math("<msup><mi>λ</mi><mn>2</mn></msup><mo>−</mo><mn>5</mn><mi>λ</mi>"),
               "lambda squared minus 5 lambda equals 0"),
        eq_fix("e2", math("<msub><mi>v</mi><mn>0</mn></msub>"), "v sub 0"),
        eq_fix("e3", math("<mi>x</mi><mo>=</mo><mn>5</mn>"), "x equals 5"),
        Fix(element_id="e4", kind=Kind.EQUATION, status=Status.REJECTED, reviewed=True),
        Fix(element_id="f1", kind=Kind.FIGURE, status=Status.ACCEPTED,
            figure=FigureFix(figure_type="chart", alt="A rising line.")),
        Fix(element_id="h1", kind=Kind.HEADING, status=Status.ACCEPTED,
            heading=HeadingFix(level=1, text="Vectors")),
    ]  # fmt: skip
    return DocumentResult(
        pipeline_version="0.4.0",
        title="Vectors",
        elements=elements,
        fixes=fixes,
        stats=DocumentStats(pages=1, cost_usd=0, latency_ms=0, model_calls=0),
        source_facts=facts,
        **kw,
    )


UNTAGGED = SourceFacts(
    tagged=False, images=1, equations=4, equations_flattened=2, bold_maths_letters=3, links=2
)


def test_a_tagged_pdf_whose_pictures_were_not_all_read_is_not_said_to_have_none_described():
    facts = UNTAGGED.model_copy(update={"tagged": True, "images_with_alt": None})
    card = job_page.before_after(card_result(facts))
    assert card is not None
    row = {r.question: r for r in card.rows}["hear what a figure shows"]
    assert "we did not check" in row.pdf
    assert "none with a description" not in row.pdf


def test_an_example_is_read_as_the_rules_now_say_it():
    result = card_result(UNTAGGED)
    for fix in result.fixes:
        if fix.equation is not None:
            fix.equation.speech = "of older rules"
    card = job_page.before_after(result)
    assert card is not None
    said = {e.element_id: e.html_reading for e in card.examples}
    assert said == {"e1": "lambda squared minus 5 lambda", "e2": "v sub 0"}


def test_the_links_of_the_file_are_not_set_against_the_clickable_areas_of_the_pdf():
    """A link over two lines is two areas of the PDF: fewer links in the file is no loss."""
    result = card_result(UNTAGGED.model_copy(update={"links": 11}))
    result.elements[5].links = [Link(start=0, end=7, kind="crossref", target_id="e1")]
    card = job_page.before_after(result)
    assert card is not None
    row = {r.question: r for r in card.rows}["follow the links"]
    assert "11" not in row.pdf + row.html and not row.href


# --------------------------------------------------------------------------- language


def test_setting_the_language_answers_its_notices_and_unmarks_passages():
    """The job page's control uses the text work's rule (`set_document_language`)."""
    from readablestem.pipeline.text_pass import set_document_language

    result = card_result(UNTAGGED, notices=[Notice(code="lang_assumed"), Notice(code="footnote")])
    result.elements[5].lang = "fr"
    changed = set_document_language(result, "fr")
    assert (changed.lang, changed.lang_source) == ("fr", "user")
    assert [n.code for n in changed.notices] == ["footnote"]
    assert changed.elements[5].lang is None
    # The stored result is replaced by the caller, not changed in place.
    assert (result.lang, result.elements[5].lang, len(result.notices)) == ("en", "fr", 2)


# --------------------------------------------------------------------------- failed checks


def test_a_table_without_headers_is_told_by_why_it_has_none():
    grid = {"rows": 1, "cols": 2, "cells": [{"row": 0, "col": c, "text": "x"} for c in (0, 1)]}

    def table(name: str, code: str, reviewed: bool = False) -> dict:
        check = {"name": "table.headers", "passed": False, "severity": "warning", "code": code}
        return {
            "element_id": name,
            "kind": "table",
            "status": "accepted",
            "table": {"grid": grid},
            "checks": [check],
            "reviewed": reviewed,
        }

    result = DocumentResult.model_validate(
        {
            "source_name": "a.pdf",
            "pipeline_version": "0",
            "stats": {"pages": 1, "cost_usd": 0, "latency_ms": 0, "model_calls": 0},
            "elements": [
                {"id": i, "page": 0, "bbox": [0, 0, 9, 9], "kind": "table", "order": n}
                for n, i in enumerate("abc")
            ],
            "fixes": [
                table("a", "none_printed"),
                table("b", "no_headers"),
                table("c", "none_printed", reviewed=True),
            ],
            "html_checks": [
                {
                    "name": "html.table_headers",
                    "passed": False,
                    "severity": "error",
                    "code": "table_no_headers",
                }
            ],
        }
    )
    lines = failed_checks.lines(result, paged=True)
    must = failed_checks.MUST_BE_FIXED
    # The headers nobody marked come first, the table whose page shows none is worth a look, and
    # the one a person has decided asks for nothing.
    assert [(line.item, line.severity == must) for line in lines if line.ask] == [
        ("b", True),
        ("a", False),
    ]
    assert len(lines) == 3

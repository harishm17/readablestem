"""Review screen under the "meaning-level only" policy (2026-10-08): what needs a decision
(counted, blocks "done"), optional notes (accepted, still
editable), and the order the questions are asked in.
"""

from __future__ import annotations

from readablestem.core import triage
from readablestem.core.types import (
    Check,
    DocumentResult,
    DocumentStats,
    Element,
    EquationFix,
    Fix,
    HeadingFix,
    Kind,
    Status,
)
from readablestem.web import queue, review


def risk_result() -> DocumentResult:
    """Four decisions placed so that kind order and risk order differ: an equation held only by
    its confidence (page 1, band 4), an equation with a failed check (page 2, band 2), a figure
    kept as it was (page 3, band 1), and a heading of a stored result (page 1, band 5)."""
    layout = [
        ("p1-e0", Kind.EQUATION, 0), ("p1-e1", Kind.HEADING, 0),
        ("p2-e0", Kind.EQUATION, 1), ("p3-e0", Kind.FIGURE, 2),
    ]  # fmt: skip
    elements = [
        Element(id=eid, kind=kind, page=page, bbox=(0, n, 1, n + 1), order=n, text="x")
        for n, (eid, kind, page) in enumerate(layout)
    ]
    equation = EquationFix(
        latex="x", mathml="<math><mi>x</mi></math>", speech="x", display="inline"
    )
    failed = Check(name="equation.latex", passed=False, code="unknown_command")
    heading = HeadingFix(level=3, text="x")
    fixes = [
        Fix(element_id="p1-e0", kind=Kind.EQUATION, status=Status.NEEDS_REVIEW, equation=equation),
        Fix(element_id="p1-e1", kind=Kind.HEADING, status=Status.NEEDS_REVIEW, heading=heading),
        Fix(element_id="p2-e0", kind=Kind.EQUATION, status=Status.NEEDS_REVIEW, equation=equation,
            checks=[failed]),
        Fix(element_id="p3-e0", kind=Kind.FIGURE, status=Status.FAILED, reason="figure_failed"),
    ]  # fmt: skip
    triage.stamp(fixes)
    return DocumentResult(
        pipeline_version="test",
        title="t",
        elements=elements,
        fixes=fixes,
        stats=DocumentStats(pages=3, cost_usd=0, latency_ms=1, model_calls=0),
        html="<!doctype html><html><head><title>t</title></head><body></body></html>",
    )


def test_one_function_decides_the_tier_and_the_review_walks_the_risk_bands():
    """The walk was equations, figures, then headings, each in page order: the figure nothing was
    made for came after both equations. It now goes band by band, and the stopping line comes
    once bands 1 to 3 are decided, whatever the decisions did to the checks."""
    result = risk_result()
    walk = [d.key for d in queue.decisions(result)]
    assert walk == ["p3-e0", "p2-e0", "p1-e0", "p1-e1"]  # bands 1, 2, 4, 5
    assert [d.band for d in triage.decisions(result)] == [4, 5, 2, 1]
    assert dict(triage.review_load(result.fixes).required_by_band) == {
        "1": 1,
        "2": 1,
        "4": 1,
        "5": 1,
    }
    assert queue.stopping_words(result.fixes) == ""
    # A result stored before tiers existed: waiting is required whatever its stored tier says.
    old = result.fixes[0].model_copy(update={"review": "none"})
    assert triage.tier_for(old) == "required"
    assert triage.required_decisions([old]) == 1
    # "Next" follows the review's order, not the page's: the equation of band 2 comes before the
    # one of band 4 although it sits on a later page.
    assert [review.next_to_review(result, key) for key in ("p2-e0", "p1-e0", "p3-e0")] == [
        "p1-e0",
        "p3-e0",
        "p1-e1",
    ]
    # Deciding the first two (the failed check is replaced by the edit) moves nobody.
    for fix in result.fixes:
        if fix.element_id in {"p3-e0", "p2-e0"}:
            fix.status, fix.reviewed, fix.checks = Status.EDITED, True, []
    assert [d.key for d in queue.decisions(result)] == walk
    assert "2 lower-risk questions are left" in queue.stopping_words(result.fixes)
    # With no decision above the line there is no line to reach: nothing was made yet.
    below = [f for f in result.fixes if f.element_id not in {"p3-e0", "p2-e0"}]
    assert queue.stopping_words(below) == ""

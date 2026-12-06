"""Metric arithmetic for the pipeline evals, checked against hand-computed values."""

from __future__ import annotations

import pytest

from readablestem.core.types import Check, Element, ModelCall
from readablestem.eval import pipeline_eval as pe

MAIN, CHEAP = "gpt-6.1-sol", "gpt-6-luna"


# --------------------------------------------------------------------------- stats


def test_wilson_interval_matches_published_values():
    # 8 of 10: Wilson 95% interval is 0.490 to 0.943 (e.g. Newcombe 1998, Table I style).
    low, high = pe.wilson_interval(8, 10)
    assert (low, high) == (pytest.approx(0.4902, abs=1e-4), pytest.approx(0.9433, abs=1e-4))
    low, high = pe.wilson_interval(0, 10)
    assert low == 0.0 and high == pytest.approx(0.2775, abs=1e-4)
    assert pe.wilson_interval(0, 0) is None


# ------------------------------------------------------------------- equations


def item(conf, exact, teds, *, proposal=True, status="accepted", route="main", display="block"):
    return {
        "has_proposal": proposal,
        "confidence": conf,
        "exact_lenient": exact,
        "exact_strict": exact,
        "teds": teds,
        "status": status,
        "route": route,
        "display": display,
    }


ITEMS = [
    item(0.95, True, 1.0),
    item(0.60, False, 0.5, status="needs_review", route="escalated", display="inline"),
    item(None, False, 0.0, proposal=False, status="failed", route="fallback"),
    item(0.70, True, 1.0, status="needs_review", route="cheap", display="inline"),
]


def test_equation_metrics_count_missing_proposals_as_wrong():
    metrics = pe.equation_metrics(ITEMS)
    assert metrics["exact_lenient"] == 0.5
    assert metrics["mean_teds"] == pytest.approx(2.5 / 4)
    assert metrics["proposal_rate"] == 0.75
    assert metrics["by_status"] == {
        "accepted": {"n": 1, "share": 0.25, "exact_lenient": 1.0, "mean_teds": 1.0},
        "needs_review": {"n": 2, "share": 0.5, "exact_lenient": 0.5, "mean_teds": 0.75},
        "failed": {"n": 1, "share": 0.25, "exact_lenient": 0.0, "mean_teds": 0.0},
    }
    assert list(metrics["by_route"]) == ["cheap", "main", "escalated", "fallback"]
    assert metrics["by_display"]["inline"]["exact_lenient"] == 0.5
    low, high = metrics["exact_lenient_ci95"]
    assert low < 0.5 < high


def call(model, *, fallback=False, outcome="ok"):
    return ModelCall(
        step="equation", model=model, prompt_version="v", is_fallback=fallback, outcome=outcome
    )


def _settings():
    from test_eval_support import settings

    return settings()


# -------------------------------------------------------------------- alignment


def same(a, b):
    return 1.0 if a == b else 0.0


# --------------------------------------------------------------------- headings


def h(level, text, context=None):
    return {"level": level, "text": text, "context": context}


def p(level, text, status="accepted"):
    return {"level": level, "text": text, "status": status}


def test_heading_page_item_matches_fuzzy_text_and_relative_levels():
    gold = [
        h(2, "2.1 Motion"),
        h(3, "Teacher Support", "os-teacher"),
        h(3, "Speed"),
        h(4, "Worked Example"),
    ]
    predicted = [
        p(1, "2.1 Motion"),
        p(3, "Teacher support", "needs_review"),  # relative level 2, gold relative 1
        p(2, "Sped"),  # ratio 8/9 >= 0.85
        p(2, "Running footer"),
    ]
    row = pe.heading_page_item("physics/p", gold, predicted)
    assert (row["n_gold"], row["n_pred"], row["matched"], row["level_correct"]) == (4, 4, 3, 2)
    assert [m["text"] for m in row["missed"]] == ["Worked Example"]
    assert [e["text"] for e in row["extra"]] == ["Running footer"]
    assert [m["level_correct"] for m in row["pairs"]] == [True, False, True]


# ---------------------------------------------------------------------- figures


def fig(outcome, *, passed=None, score=None, checks=True, proposal=True, factual=False):
    return {
        "judge_outcome": outcome,
        "judge_pass": passed,
        "judge_score": score,
        "judge_factual_error": factual if outcome == "judged" else None,
        "checks_passed": checks and proposal,
        "failed_checks": [] if checks else ["alt.too_long"],
        "has_proposal": proposal,
        "status": "accepted" if proposal else "abstained",
        "figure_type": "diagram" if proposal else None,
        "decorative": False if proposal else None,
    }


# --------------------------------------------------------------------- document


def element(eid, kind, order, text=None, display=None):
    return Element(
        id=eid, kind=kind, page=0, bbox=(0, 0, 1, 1), order=order, text=text, display=display
    )


# WP4's html_checks results, verbatim: what axe_checks returns when it did not run.
AXE_SKIPPED = Check(name="axe", passed=True, severity="warning", code="skipped")
AXE_ERROR = Check(name="axe", passed=False, severity="warning", code="axe_error")


def test_axe_error_is_a_run_that_did_not_happen_not_a_clean_page():
    """Regression: a crashed axe (e.g. Playwright refusing a second sync session in the
    thread) was a warning, so it counted as zero violations and not as skipped."""
    clean = pe.document_page_item("p/clean", [], [], {}, [], [Check(name="axe", passed=True)])
    crashed = pe.document_page_item("p/crashed", [], [], {}, [], [AXE_ERROR])
    missing = pe.document_page_item("p/missing", [], [], {}, [], [AXE_SKIPPED])
    image_alt = Check(name="axe.image-alt", passed=False, code="image-alt")
    found = pe.document_page_item("p/found", [], [], {}, [], [image_alt])
    assert [r["axe_status"] for r in (clean, crashed, missing, found)] == [
        "ran",
        "error",
        "skipped",
        "ran",
    ]
    metrics = pe.document_metrics([clean, crashed, missing, found])
    assert metrics["axe_violations"] == 1 and metrics["axe_violation_codes"] == {"image-alt": 1}
    assert (
        metrics["axe_checked_pages"],
        metrics["axe_skipped_pages"],
        metrics["axe_error_pages"],
    ) == (2, 1, 1)
    # Any lone failed "axe" check is a broken run, whatever its code.
    broken = [Check(name="axe", passed=False, code="browser_crash")]
    assert pe.axe_status(broken) == "error"
    assert pe.document_page_item("p", [], [], {}, [], broken)["axe_violations"] == []
    assert pe.axe_status([]) is None  # no HTML to check (the page failed earlier)

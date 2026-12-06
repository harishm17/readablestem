"""The audit: a blind sample, and precision and recall from a person's labels."""

from __future__ import annotations

import pytest

from readablestem.eval.invented import audit
from readablestem.eval.invented.score import Verdict
from readablestem.eval.invented.text import Reference

REFERENCE = Reference.from_pages(
    ["Average speed is the distance traveled divided by the time.\nA drop of 5 degrees today."]
)


def verdicts(n_flagged, n_unflagged, kind="sentence"):
    out = []
    for i in range(n_flagged):
        out.append(Verdict(kind, i, f"invented words number {i} appear here", True))
    for i in range(n_unflagged):
        out.append(Verdict(kind, n_flagged + i, f"average speed is the distance {i}", False))
    return out


def sources():
    return [
        audit.AuditSource("alpha", "s1", "1", verdicts(80, 120), REFERENCE),
        audit.AuditSource("alpha", "s2", "1", verdicts(10, 10, "heading"), REFERENCE),
        audit.AuditSource("beta", "s1", "1", verdicts(10, 0), REFERENCE),
    ]


def test_precision_recall_and_the_audited_rate_from_labels():
    # 100 flagged, 900 unflagged; 40 of 50 sampled flagged and 5 of 50 sampled unflagged invented
    row = audit.audit_stratum([True] * 40 + [False] * 10, [True] * 5 + [False] * 45, 100, 900)
    assert row["precision"] == pytest.approx(0.8)
    assert row["miss_rate"] == pytest.approx(0.1)
    assert row["recall"] == pytest.approx(80 / (80 + 90))
    assert row["raw_rate"] == pytest.approx(0.1)
    assert row["audited_rate"] == pytest.approx(170 / 1000)
    low, high = row["recall_bootstrap95"]
    assert low < row["recall"] < high
    low, high = row["precision_wilson95"]
    assert low < 0.8 < high
    assert row["population"] == {"flagged": 100, "unflagged": 900}

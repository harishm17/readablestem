"""The audit: a blind sample, and precision and recall from a person's labels."""

from __future__ import annotations

import pytest

from readablestem.eval.invented import audit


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

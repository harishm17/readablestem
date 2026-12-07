"""Intervals of the proof tables: the cluster bootstrap by section, as the preregistration
fixes it (NumPy default_rng(0), resample whole sections, percentile interval)."""

from __future__ import annotations

import numpy as np
import pytest

from readablestem.proof import stats


def test_ratio_and_f1_of_counts_are_none_when_undefined():
    assert stats.ratio(np.array([3.0, 4.0])) == 0.75
    assert stats.ratio(np.array([0.0, 0.0])) is None
    # (matched, predicted, gold): precision 1/2, recall 1/4 -> F1 1/3
    assert stats.f1_of_counts(np.array([1.0, 2.0, 4.0])) == pytest.approx(1 / 3)
    assert stats.f1_of_counts(np.array([0.0, 2.0, 4.0])) is None  # precision + recall = 0
    assert stats.f1_of_counts(np.array([0.0, 0.0, 4.0])) is None  # nothing predicted


def test_the_point_estimate_pools_numerators_and_denominators():
    # A mean of the two section rates would be 0.5; the pooled rate is 4/12.
    per_section = {"a": [1.0, 2.0], "b": [3.0, 10.0]}
    assert stats.point(per_section, stats.ratio) == pytest.approx(4 / 12)
    assert stats.point({}, stats.ratio) is None


def test_a_paired_difference_refuses_different_sections():
    with pytest.raises(ValueError, match="same sections"):
        stats.paired_difference({"a": [1.0, 2.0]}, {"b": [1.0, 2.0]}, stats.ratio, n_boot=10)


def _pairs(a_values, b_values):
    """Per-section (numerator, denominator) vectors whose rates are the given numbers."""
    a = {f"s{i:02d}": [v * 10.0, 10.0] for i, v in enumerate(a_values)}
    b = {f"s{i:02d}": [v * 10.0, 10.0] for i, v in enumerate(b_values)}
    return a, b


def test_sign_flip_matches_a_hand_count():
    # Differences +0.3, -0.1, +0.2: sums over the 8 sign patterns are 0.6, 0.4, 0.2, 0.0 and
    # their negatives; |sum| >= 0.4 in 4 of 8 patterns.
    a, b = _pairs([0.4, 0.1, 0.3], [0.1, 0.2, 0.1])
    assert stats.sign_flip(a, b, stats.ratio).p == pytest.approx(4 / 8)

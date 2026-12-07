"""Pooling and intervals: sums over sections, never means of rates (pre-registration, 8)."""

from __future__ import annotations

import pytest

from readablestem.eval.invented import pool
from readablestem.eval.invented.score import TYPES


def entry(section, run="1", pages=10, **counts):
    """A score dict with the given (n, unsupported[, n_authored, unsupported_authored])."""
    full = {
        kind: {
            "n": 0,
            "unsupported": 0,
            "n_authored": 0,
            "unsupported_authored": 0,
            "unchecked": 0,
            "too_short": 0,
        }
        for kind in TYPES
    }
    for kind, values in counts.items():
        names = ("n", "unsupported", "n_authored", "unsupported_authored")
        full[kind].update(dict(zip(names, values, strict=False)))
    return {
        "section": section,
        "run": run,
        "score": {
            "counts": full,
            "reference": {"pages": pages},
            "equation_symbols": {"added": 0, "aligned_output_symbols": 0, "aligned_pairs": 0},
        },
    }


def test_the_rate_is_pooled_by_sums_not_by_averaging_section_rates():
    entries = [
        entry("a", sentence=(1, 1)),  # rate 1.0
        entry("b", sentence=(99, 0)),  # rate 0.0
    ]
    row = pool.pooled(entries, "sentence")
    assert (row["n"], row["unsupported"]) == (100, 1)
    assert row["rate"] == pytest.approx(0.01)  # not 0.5

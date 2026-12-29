"""The "symbols" score for the component evals (secondary): two formulas' symbol streams
(`pipeline.formula_symbols`) compared."""

from __future__ import annotations

import xml.etree.ElementTree as ET
from collections.abc import Sequence
from dataclasses import asdict, dataclass

from readablestem.eval import equations_v2 as v2
from readablestem.pipeline.formula_symbols import (
    GROUP_CLOSE,
    GROUP_OPEN,
    _walk,
    symbols_of,
    symbols_of_latex,
)
from readablestem.pipeline.formula_tree import MathMLError

__all__ = ["GROUP_CLOSE", "GROUP_OPEN", "_walk", "symbols_of_latex"]

LABEL = "symbols (secondary; tables flattened; the primary scorer is exact_lenient)"
SCORER = "symbols"


@dataclass
class SymbolScore:
    exact: bool
    similarity: float
    gold_atoms: int
    pred_atoms: int
    error: str | None = None

    def to_dict(self) -> dict:
        return asdict(self)


def score_symbols(pred: str | ET.Element, gold: str | ET.Element) -> SymbolScore:
    """Score predicted MathML against gold MathML as symbol streams. An unparseable
    prediction scores zero with the error, like the primary scorer."""
    gold_stream = symbols_of(gold)
    try:
        pred_stream = symbols_of(pred)
    except MathMLError as exc:
        return SymbolScore(False, 0.0, len(gold_stream), 0, str(exc))
    largest = max(len(pred_stream), len(gold_stream))
    distance = v2.edit_distance(pred_stream, gold_stream)
    return SymbolScore(
        exact=pred_stream == gold_stream,
        similarity=1.0 if largest == 0 else max(0.0, 1.0 - distance / largest),
        gold_atoms=len(gold_stream),
        pred_atoms=len(pred_stream),
    )


def missing_symbols(gold: str | ET.Element) -> SymbolScore:
    """Score for "no proposal": wrong, like a missing prediction in the primary scorer."""
    return SymbolScore(False, 0.0, len(symbols_of(gold)), 0, "no proposal")


def summarize(scores: Sequence[SymbolScore]) -> dict:
    """Aggregate secondary scores; rates are over all items, errors included."""
    n = len(scores)
    if n == 0:
        return {"scorer": SCORER, "label": LABEL, "n": 0}
    return {
        "scorer": SCORER,
        "label": LABEL,
        "n": n,
        "exact": sum(s.exact for s in scores) / n,
        "mean_similarity": sum(s.similarity for s in scores) / n,
        "errors": sum(s.error is not None for s in scores),
    }

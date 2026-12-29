"""Equation scores for the component evals: exact match and tree-edit-distance similarity on
the normalised trees of `pipeline.formula_tree`."""

from __future__ import annotations

import xml.etree.ElementTree as ET
from dataclasses import asdict, dataclass

from readablestem.eval.ted import Node, tree_edit_distance
from readablestem.pipeline.formula_tree import (
    MathMLError,
    _serialize,
    canonical,
    latex_to_mathml,
    normalize,
    parse_mathml,
)

__all__ = ["MathMLError", "canonical", "latex_to_mathml", "normalize", "parse_mathml"]


def to_tree(elem: ET.Element) -> Node:
    """Convert a normalised element into a TED tree. Labels include attributes and text."""
    label = elem.tag
    if elem.attrib:
        label += "[" + ",".join(f"{k}={v}" for k, v in sorted(elem.attrib.items())) + "]"
    if len(elem) == 0 and elem.text:
        label += ":" + elem.text
    return Node(label, [to_tree(child) for child in elem])


# ------------------------------------------------------------------------ scoring


@dataclass
class EquationScore:
    exact_strict: bool
    exact_lenient: bool
    ted: int
    teds: float
    gold_nodes: int
    pred_nodes: int
    error: str | None = None

    def to_dict(self) -> dict:
        return asdict(self)


def score_mathml(pred: str | ET.Element, gold: str | ET.Element) -> EquationScore:
    """Score predicted MathML against gold MathML."""
    gold_strict = normalize(gold)
    gold_tree = to_tree(gold_strict)
    try:
        pred_strict = normalize(pred)
    except MathMLError as exc:
        return EquationScore(False, False, gold_tree.size(), 0.0, gold_tree.size(), 0, str(exc))
    pred_tree = to_tree(pred_strict)
    distance = tree_edit_distance(pred_tree, gold_tree)
    largest = max(pred_tree.size(), gold_tree.size())
    return EquationScore(
        exact_strict=_serialize(pred_strict) == _serialize(gold_strict),
        exact_lenient=canonical(pred, lenient=True) == canonical(gold, lenient=True),
        ted=distance,
        teds=max(0.0, 1.0 - distance / largest),
        gold_nodes=gold_tree.size(),
        pred_nodes=pred_tree.size(),
    )


def score_latex(pred_latex: str, gold: str | ET.Element) -> EquationScore:
    """Convert predicted LaTeX to MathML, then score. Conversion failure scores zero."""
    try:
        pred = latex_to_mathml(pred_latex)
    except MathMLError as exc:
        gold_size = to_tree(normalize(gold)).size()
        return EquationScore(False, False, gold_size, 0.0, gold_size, 0, str(exc))
    return score_mathml(pred, gold)


def summarize(scores: list[EquationScore]) -> dict:
    """Aggregate scores. Rates are over all items, errors included."""
    n = len(scores)
    if n == 0:
        return {"n": 0}
    return {
        "n": n,
        "exact_strict": sum(s.exact_strict for s in scores) / n,
        "exact_lenient": sum(s.exact_lenient for s in scores) / n,
        "mean_teds": sum(s.teds for s in scores) / n,
        "errors": sum(s.error is not None for s in scores),
    }

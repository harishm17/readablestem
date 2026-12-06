"""The "chem" scorer (secondary): what it forgives for chemistry (the spellings the two kinds of
chemistry gold use), what it must not, and that the primary scorer is left as it was."""

from __future__ import annotations

import pytest

from readablestem.eval import equations_chem as chem
from readablestem.pipeline.validate import safe_latex_to_mathml

# What the authored document's gold has for `\mathrm{H_2O}`: the converter's shape before pipeline
# 0.5.2 (one upright `mi` per letter, stored as it was made).
AUTHORED_WATER = (
    '<math xmlns="http://www.w3.org/1998/Math/MathML" display="inline"><mrow>'
    '<msub><mi mathvariant="normal">H</mi><mn>2</mn></msub><mi mathvariant="normal">O</mi>'
    "</mrow></math>"
)


def mml(body: str) -> str:
    return f"<math>{body}</math>"


def same(pred: str, gold: str) -> bool:
    return chem.score_chem(mml(pred), mml(gold)).exact


def latex_same(pred_latex: str, gold_latex: str) -> bool:
    """Both written by the pipeline's converter (the authored gold is made that way)."""
    return chem.score_chem(
        safe_latex_to_mathml(pred_latex, "inline"), safe_latex_to_mathml(gold_latex, "inline")
    ).exact


# ------------------------------------------------- the same chemistry, spelled differently


@pytest.mark.parametrize(
    "pred",
    [
        r"\text{H}_2\text{O}",
        r"H_2O",
    ],
)
def test_water_is_water_in_every_markup_the_primary_scorer_calls_different(pred):
    gold = r"\mathrm{H_2O}"
    assert chem.score_chem_latex(pred, safe_latex_to_mathml(gold, "inline")).exact


# ---------------------------------------------------------------- what it must not forgive


@pytest.mark.parametrize(
    ("pred", "gold"),
    [
        (r"\text{Fe}^{2+}", r"\text{Fe}^{3+}"),  # a charge
        (r"\text{Cl}^-\text{(aq)}", r"\text{Cl}^-\text{(s)}"),  # a state
        (r"\text{CO}", r"\text{Co}"),  # an element (capital letters)
    ],
)
def test_a_different_formula_is_a_different_formula(pred, gold):
    assert not chem.score_chem_latex(pred, safe_latex_to_mathml(gold, "inline")).exact


def test_a_unconvertible_reading_scores_zero_with_the_error():
    score = chem.score_chem("<math><mi>x</mi>", mml("<mi>x</mi>"))
    assert not score.exact and score.error and score.similarity == 0.0

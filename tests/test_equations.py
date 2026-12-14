"""MathML normalisation and equation scoring on known pairs."""

from __future__ import annotations

import pytest

from readablestem.eval import equations_symbols, equations_v2
from readablestem.eval.equations import (
    canonical,
    score_latex,
    score_mathml,
)

# Shape copied from OpenStax archive output (Physics 2.2, a scalar equation): semantics
# wrapper, nested mrows, a MathML-Content annotation, whitespace between tags, mtext
# subscripts, trailing period. It has no bold vector; see OPENSTAX_BOLD_D1 for that shape.
OPENSTAX_DELTA_T = """
<math display="block"><semantics><mrow>
 <mrow>
  <mi>Δ</mi><mi>t</mi><mo>=</mo><msub>
   <mi>t</mi>
   <mtext>f</mtext>
  </msub>
  <mo>−</mo><msub>
   <mi>t</mi>
   <mtext>0</mtext>
  </msub>
  <mo>.</mo>
 </mrow>
</mrow><annotation-xml encoding="MathML-Content"><mrow>
  <mi>Δ</mi><mi>t</mi></mrow></annotation-xml></semantics></math>
"""


# Copied verbatim from data/gold (openstax/physics/2-1-.../eq-005). OpenStax writes every
# bold vector as an mstyle wrapper; 16 of the 30 sample equations contain one.
OPENSTAX_BOLD_D1 = """<math display="inline" xmlns="http://www.w3.org/1998/Math/MathML"><semantics><mrow>
                  <mrow>
                    <mtext>Δ</mtext><msub>
                      <mstyle mathvariant="bold" mathsize="normal"><mi>d</mi></mstyle>
                      <mn>1</mn>
                    </msub>

                  </mrow>
                </mrow><annotation-xml encoding="MathML-Content"><mrow>
                    <mtext>Δ</mtext><msub>
                      <mstyle mathvariant="bold" mathsize="normal"><mi>d</mi></mstyle>
                      <mn>1</mn>
                    </msub>

                  </mrow></annotation-xml></semantics></math>"""


@pytest.mark.parametrize(
    ("a", "b"),
    [
        # Attribute order and presentation-only attributes do not matter.
        (
            '<math><mi mathvariant="bold" class="x" id="1">v</mi></math>',
            '<math display="block"><mi id="2" mathvariant="bold">v</mi></math>',
        ),
        # Redundant mrows and mstyle wrappers.
        (
            "<math><mrow><mrow><mi>a</mi><mo>+</mo></mrow><mi>b</mi></mrow></math>",
            '<math><mstyle displaystyle="true"><mi>a</mi><mo>+</mo><mi>b</mi></mstyle></math>',
        ),
        # Math alphanumeric characters vs mathvariant.
        ('<math><mi mathvariant="bold">v</mi></math>', "<math><mi>\U0001d42f</mi></math>"),
    ],
)
def test_equivalent_markup_normalises_identically(a, b):
    assert canonical(a) == canonical(b)


@pytest.mark.parametrize(
    ("a", "b"),
    [
        (
            "<math><msup><mi>x</mi><mn>2</mn></msup></math>",
            "<math><msup><mi>x</mi><mn>3</mn></msup></math>",
        ),
        ('<math><mi mathvariant="bold">v</mi></math>', "<math><mi>v</mi></math>"),
    ],
)
def test_different_maths_stays_different(a, b):
    assert canonical(a) != canonical(b)


# ----------------------------------------------------------- lenient punctuation


def test_latex_round_trip_exact_match():
    score = score_latex(r"\Delta t = t_\text{f} - t_\text{0}.", OPENSTAX_DELTA_T)
    assert score.exact_strict and score.exact_lenient
    assert score.ted == 0 and score.teds == 1.0


def test_lenient_forgives_token_type_and_trailing_period():
    # LaTeX t_0 gives <mn>0</mn>, OpenStax has <mtext>0</mtext>; no trailing period.
    score = score_latex(r"\Delta t = t_f - t_0", OPENSTAX_DELTA_T)
    assert not score.exact_strict
    assert score.exact_lenient
    # Two token relabels (mi f -> mtext f, mn 0 -> mtext 0) plus one inserted period.
    assert score.ted == 3
    assert score.gold_nodes == 12 and score.pred_nodes == 11
    assert score.teds == pytest.approx(1 - 3 / 12)


def _primary():
    score = score_mathml("<math><mi>x</math>", OPENSTAX_DELTA_T)
    return score.error, score.exact_strict, score.teds


def _stream():
    score = equations_v2.score_stream("<math><mi>x</mi>", "<math><mi>x</mi></math>")
    return score.error, score.exact, score.similarity


def _stream_latex():
    score = equations_v2.score_stream_latex(r"\frac{", "<math><mi>x</mi></math>")
    return score.error, score.exact, score.similarity


def _symbols():
    score = equations_symbols.score_symbols("<math><mi>x</mi>", "<math><mi>x</mi></math>")
    return score.error, score.exact, score.similarity


@pytest.mark.parametrize("scorer", [_primary, _stream, _stream_latex, _symbols])
def test_unparseable_prediction_scores_zero_with_error(scorer):
    error, exact, similarity = scorer()
    assert error and not exact and similarity == 0.0

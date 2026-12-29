"""The normalised form two formulas are compared in (`pipeline.formula_tree`,
`pipeline.formula_symbols`): what counts as the same formula, and what must not."""

from __future__ import annotations

import xml.etree.ElementTree as ET

import pytest

from readablestem.pipeline.formula_symbols import symbols_of
from readablestem.pipeline.formula_tree import latex_to_mathml, normalize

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


def canonical(source: str, *, lenient: bool = False) -> tuple:
    def of(node: ET.Element) -> tuple:
        return node.tag, sorted(node.attrib.items()), node.text or "", [of(c) for c in node]

    return of(normalize(source, lenient=lenient))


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
        # A function name, as an operator or as an identifier.
        ("<math><mo>sin</mo><mi>x</mi></math>", "<math><mi>sin</mi><mi>x</mi></math>"),
    ],
)
def test_equivalent_markup_normalises_identically(a, b):
    assert canonical(a) == canonical(b)


def test_different_maths_stays_different():
    bold = '<math><mi mathvariant="bold">v</mi></math>'
    assert canonical(bold) != canonical("<math><mi>v</mi></math>")


def test_latex_reads_as_the_published_mathml():
    published = r"\Delta t = t_\text{f} - t_\text{0}."
    assert canonical(latex_to_mathml(published)) == canonical(OPENSTAX_DELTA_T)
    # `t_0` gives a number where OpenStax has text, and has no closing period: the same formula
    # to a lenient comparison only.
    plain = latex_to_mathml(r"\Delta t = t_f - t_0")
    assert canonical(plain) != canonical(OPENSTAX_DELTA_T)
    assert canonical(plain, lenient=True) == canonical(OPENSTAX_DELTA_T, lenient=True)


def same(one: str, other: str) -> bool:
    return symbols_of(f"<math>{one}</math>") == symbols_of(f"<math>{other}</math>")


GOLD_H3O = (
    "<msub><mrow><mo>[</mo><msub><mtext>H</mtext><mn>3</mn></msub>"
    "<msup><mtext>O</mtext><mtext>+</mtext></msup><mo>]</mo></mrow><mn>0</mn></msub>"
    "<mo>=</mo><mn>0.100</mn><mi>M</mi>"
)


def test_the_charge_as_text_or_operator_is_the_same_symbol():
    assert same(
        "<msup><mtext>OH</mtext><mtext>−</mtext></msup>",
        "<msup><mi>OH</mi><mrow><mo>-</mo></mrow></msup>",
    )
    assert not same(
        "<msup><mtext>OH</mtext><mtext>−</mtext></msup>",
        "<msup><mtext>OH</mtext><mtext>+</mtext></msup>",
    )


def test_a_wrong_charge_or_subscript_is_still_wrong():
    assert not same(GOLD_H3O, GOLD_H3O.replace("<mn>3</mn>", "<mn>2</mn>"))
    assert not same(GOLD_H3O, GOLD_H3O.replace("<mn>0</mn></msub><mo>=", "<mn>1</mn></msub><mo>="))

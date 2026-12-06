r"""Chemistry in the speech reading (`pipeline.speech_chem`): formulas, ions, state symbols,
arrows and concentrations as a teacher says them, from the converter's MathML (the model's
`\ce` written out) and from OpenStax's (one `mtext` for "HSO", empty-based charges). What is
not chemistry reads as it did."""

from __future__ import annotations

import pytest

from readablestem.pipeline.chem import convert_ce_commands
from readablestem.pipeline.speech import mathml_to_speech
from readablestem.pipeline.validate import safe_latex_to_mathml


def say(latex: str) -> str:
    return mathml_to_speech(safe_latex_to_mathml(convert_ce_commands(latex), "inline"))


@pytest.mark.parametrize(
    ("latex", "speech"),
    [
        # formulas: counts are numbers, element symbols are spelled
        (r"\ce{H2O}", "H 2 O"),
        # ions: the charge is a sign, with its number first
        (r"\ce{Na+}", "N a plus"),
        (r"\ce{CH3CO2-}", "C H 3 C O 2 minus"),
        (r"\ce{CO2(g)}", "C O 2 gas"),
        (r"\ce{Na+ + Cl- -> NaCl}", "N a plus, plus C l minus reacts to form N a C l"),
        (
            r"\ce{^{14}_{6}C -> ^{14}_{7}N + e-}",
            "carbon 14, atomic number 6 reacts to form nitrogen 14, atomic number 7 plus e minus",
        ),
    ],
)
def test_chemistry_is_read_as_a_teacher_says_it(latex, speech):
    assert say(latex) == speech


MATHML = "<math xmlns='http://www.w3.org/1998/Math/MathML'>{}</math>"


@pytest.mark.parametrize(
    ("body", "speech"),
    [
        # OpenStax: an ion whose species has a count carries its charge on an empty base
        (
            "<msub><mtext>HSO</mtext><mn>3</mn></msub><msup><mrow></mrow><mtext>−</mtext></msup>"
            "<mo>(</mo><mi>a</mi><mi>q</mi><mo>)</mo>",
            "H S O 3 minus aqueous",
        ),
        # the cell notation bars
        ("<mtext>Pt</mtext><mo>│</mo><mtext>Cu</mtext>", "vertical bar"),
    ],
)
def test_openstax_shaped_mathml_is_read_the_same_way(body, speech):
    said = mathml_to_speech(MATHML.format(body))
    assert speech in said


@pytest.mark.parametrize(
    ("latex", "speech"),
    [
        (r"\mathrm{H}", "cap H"),  # one upright letter is not chemistry
        (r"{}^{14}_{6}\mathrm{C}", "carbon 14, atomic number 6"),
    ],
)
def test_what_is_not_chemistry_reads_as_before(latex, speech):
    assert say(latex) == speech

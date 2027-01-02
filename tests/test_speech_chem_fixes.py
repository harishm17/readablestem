r"""Chemistry speech defects found by reading what a listener hears: a redox couple read as
division, a state with conditions spelled out, an arrow in its own table cell, an excited
nuclide, and units read inconsistently. Every case below was wrong before; the last tests
pin what must read as it did (maths, physics, a coefficient that looks like a unit)."""

# ruff: noqa: E501

from __future__ import annotations

import pytest

from readablestem.pipeline.speech import mathml_to_speech
from readablestem.pipeline.validate import safe_latex_to_mathml


def say(latex: str) -> str:
    return mathml_to_speech(safe_latex_to_mathml(latex, "inline"))


# ------------------------------------------------------------------ redox couples


@pytest.mark.parametrize(
    ("latex", "speech"),
    [
        (r"\mathrm{Cu^{2+}/Cu}", "C u charge 2 plus slash C u"),
        (
            r"E^\circ_{\text{cell}} = E^\circ(\text{Cu}^{2+}/\text{Cu}) - E^\circ(\text{Zn}^{2+}/\text{Zn})",
            "cap E sub cell end sub superscript circle equals cap E superscript circle open parenthesis C u charge 2 "
            "plus slash C u close parenthesis minus cap E superscript circle open parenthesis Z n charge 2 plus "
            "slash Z n close parenthesis",
        ),
    ],
)
def test_a_couple_is_not_a_quotient(latex: str, speech: str) -> None:
    assert say(latex) == speech


def test_division_still_reads_as_division() -> None:
    latex, speech = (r"x/y", "x slash y")
    assert say(latex) == speech


# ------------------------------------------------------- states with conditions


@pytest.mark.parametrize(
    ("latex", "speech"),
    [
        (r"\mathrm{Zn^{2+}(aq,\ 0.10\ M)}", "Z n charge 2 plus aqueous, 0.10 molar"),
        (r"\text{Zn}^{2+}(\text{aq}) + \text{OH}^-", "Z n charge 2 plus aqueous, plus O H minus"),
    ],
)
def test_state_with_conditions(latex: str, speech: str) -> None:
    assert say(latex) == speech


# --------------------------------------------------------- arrows in table cells


@pytest.mark.parametrize(
    ("rest", "speech"),
    [
        (
            r"\rightleftharpoons & \mathrm{H^+(aq)} + \mathrm{OH^-(aq)}",
            "H 2 O liquid, is in equilibrium with H plus aqueous, plus O H minus aqueous",
        ),
        # a second arrow, which is no chemistry: every cell is read alone
        (
            r"\leftrightharpoons & \mathrm{H^+(aq)} & \to & x",
            "H 2 O liquid equilibrium arrow H plus aqueous right arrow x",
        ),
    ],
)
def test_equilibrium_arrow_cell(rest: str, speech: str) -> None:
    assert say(rf"\begin{{array}}{{ccccc}} \mathrm{{H_2O(l)}} & {rest} \end{{array}}") == speech


# ------------------------------------------------------------- excited nuclides


@pytest.mark.parametrize(
    ("latex", "speech"),
    [
        (
            r"{}^{60}_{28}\text{Ni}^* \longrightarrow {}^{60}_{28}\text{Ni} + \gamma",
            "nickel 60, atomic number 28, excited state reacts to form nickel 60, "
            "atomic number 28 plus gamma",
        ),
        (r"{}^{60}_{28}\text{Ni}", "nickel 60, atomic number 28"),
    ],
)
def test_excited_nuclide(latex: str, speech: str) -> None:
    assert say(latex) == speech


# ------------------------------------------------------------------------ units


@pytest.mark.parametrize(
    ("latex", "speech"),
    [
        (
            r"0.00300\ \text{mol}\ \text{L}^{-1}\ \text{s}^{-1}",
            "0.00300 moles per liter second",
        ),
        (
            r"k = 5.75 \times 10^4\ \text{mol}^{-1}\ \text{L}\ \text{s}^{-1}",
            "k equals 5.75 times 10 to the power 4 end power liters per mole second",
        ),
        (r"8.314\ \mathrm{J/mol\ K}", "8.314 joules per mole kelvin"),
        (r"9\ \mathrm{H}", "9 cap H"),  # hydrogens in a count, no henrys
        (r"0.5\ \mathrm{H}", "0.5 henrys"),
        (r"L = 2\ \mathrm{H} + 3\ \mathrm{H}", "cap L equals 2 henrys plus 3 henrys"),
        (
            r"(2\,\mathrm{H})(3\,\mathrm{A})",
            "open parenthesis 2 henrys close parenthesis open parenthesis 3 amperes close"
            " parenthesis",
        ),
        (  # what a bracketed concentration loses, no bond
            r"[\mathrm{NH_3}]_0 - [\mathrm{OH^-}]",
            "open bracket N H 3 close bracket sub 0 end sub minus open bracket O H minus close"
            " bracket",
        ),
    ],
)
def test_rate_and_molar_units(latex: str, speech: str) -> None:
    assert say(latex) == speech


@pytest.mark.parametrize(
    ("latex", "speech"),
    [
        (r"\text{H}_2\text{O} + \text{CO}_2 \uparrow", "H 2 O plus C O 2 gas given off"),
        (r"f \downarrow", "f down arrow"),
    ],
)
def test_gas_and_precipitate_marks(latex: str, speech: str) -> None:
    assert say(latex) == speech


@pytest.mark.parametrize(
    ("latex", "speech"),
    [
        # one shell after a noble-gas core
        (r"[\mathrm{Ne}]3s^2", "open bracket N e close bracket 3 s 2"),
        # the label over an arrow comes before the one under it
        (
            r"\mathrm{C_2H_4} \xrightarrow[\text{heat}]{\mathrm{H_2}} \mathrm{C_2H_6}",
            "C 2 H 4 right arrow with H 2 above and heat below, C 2 H 6",
        ),
        # one pause between two cells, whatever the first ends with
        (
            r"\begin{array}{ll} \mathrm{NaCl(s)} \qquad & \mathrm{H_2O(l)} \end{array}",
            "N a C l solid, H 2 O liquid",
        ),
        # a mass number typed after a sign, a delta or a bracket is the next symbol's
        (r"\delta^{18}\mathrm{O}", "delta oxygen 18"),
        (
            r"{}^{14}\mathrm{N}(\alpha, p)^{17}\mathrm{O}",
            "nitrogen 14 open parenthesis alpha comma p close parenthesis oxygen 17",
        ),
        (r"\mathrm{H_2}^{18}\mathrm{O}", "H 2 oxygen 18"),
        (r"(x+1)^2 C", "open parenthesis x plus 1 close parenthesis squared cap C"),
        # names of several letters set apart by spaces
        (r"\mathit{vg}\ b\ \mathit{pr}", "v g, b, p r"),
    ],
)
def test_what_belongs_together_is_said_together(latex: str, speech: str) -> None:
    assert say(latex) == speech

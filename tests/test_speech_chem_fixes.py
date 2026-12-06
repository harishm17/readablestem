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


def say_mathml(inner: str) -> str:
    return mathml_to_speech(f'<math xmlns="http://www.w3.org/1998/Math/MathML">{inner}</math>')


# ------------------------------------------------------------------ redox couples


@pytest.mark.parametrize(
    ("latex", "speech"),
    [
        (r"\mathrm{Cu^{2+}/Cu}", "C u 2 plus slash C u"),
        (
            r"E^\circ_{\text{cell}} = E^\circ(\text{Cu}^{2+}/\text{Cu}) - E^\circ(\text{Zn}^{2+}/\text{Zn})",
            "cap E sub cell end sub degrees equals cap E degrees open parenthesis C u 2 plus "
            "slash C u close parenthesis minus cap E degrees open parenthesis Z n 2 plus "
            "slash Z n close parenthesis",
        ),
    ],
)
def test_a_couple_is_not_a_quotient(latex: str, speech: str) -> None:
    assert say(latex) == speech


@pytest.mark.parametrize(
    ("latex", "speech"),
    [
        (r"x/y", "x divided by y"),
    ],
)
def test_division_still_reads_as_division(latex: str, speech: str) -> None:
    assert say(latex) == speech


# ------------------------------------------------------- states with conditions


@pytest.mark.parametrize(
    ("latex", "speech"),
    [
        (r"\mathrm{Zn^{2+}(aq,\ 0.10\ M)}", "Z n 2 plus aqueous, 0.10 molar"),
        (r"\text{Zn}^{2+}(\text{aq}) + \text{OH}^-", "Z n 2 plus aqueous, plus O H minus"),
    ],
)
def test_state_with_conditions(latex: str, speech: str) -> None:
    assert say(latex) == speech


# --------------------------------------------------------- arrows in table cells


def test_equilibrium_arrow_cell() -> None:
    latex = (
        r"\begin{array}{ccc} \mathrm{H_2O(l)} & \rightleftharpoons &"
        r" \mathrm{H^+(aq)} + \mathrm{OH^-(aq)} \end{array}"
    )
    assert (
        say(latex) == "H 2 O liquid, is in equilibrium with H plus aqueous, plus O H minus aqueous"
    )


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

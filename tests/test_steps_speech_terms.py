"""Speech for matrices, cases, nuclide notation and unit tokens (T2-23), with the exact
expected strings. The rules are in `pipeline.speech`, `speech_nuclides` and `speech_units`."""

from __future__ import annotations

import pytest

from readablestem.pipeline.speech import mathml_to_speech
from readablestem.pipeline.speech_units import unit_words
from readablestem.pipeline.validate import safe_latex_to_mathml

NS = 'xmlns="http://www.w3.org/1998/Math/MathML"'


def say(latex: str) -> str:
    return mathml_to_speech(safe_latex_to_mathml(latex))


@pytest.mark.parametrize(
    ("latex", "expected"),
    [
        (
            r"\begin{bmatrix} 1 & 2 \\ 3 & 4 \end{bmatrix}",
            "the 2 by 2 matrix; row 1: 1, 2; row 2: 3, 4; end matrix",
        ),
        # a fenced single cell is not a matrix
        (r"\begin{pmatrix} a \end{pmatrix}", "open parenthesis a close parenthesis"),
    ],
)
def test_matrices_read_with_their_size(latex, expected):
    assert say(latex) == expected


@pytest.mark.parametrize(
    ("latex", "expected"),
    [
        (
            r"f(x) = \begin{cases} x^2 & x > 0 \\ 0 & \text{otherwise} \end{cases}",
            "f open parenthesis x close parenthesis equals cases: case 1: x squared, "
            "if x greater than 0; case 2: 0, otherwise; end cases",
        ),
        (
            r"|x| = \begin{cases} x & \text{if } x \geq 0 \\ -x & \text{if } x < 0 \end{cases}",
            "the absolute value of x equals cases: case 1: x, if x greater than or equal "
            "to 0; case 2: minus x, if x less than 0; end cases",
        ),
    ],
)
def test_cases_read_as_a_piecewise_definition(latex, expected):
    assert say(latex) == expected


@pytest.mark.parametrize(
    ("latex", "expected"),
    [
        (r"{}^{14}_{6}\mathrm{C}", "carbon 14, atomic number 6"),
        # not an element or a particle: the scripts before the symbol, as written
        (r"{}^{a}_{b}X", "superscript a subscript b cap X"),
    ],
)
def test_nuclide_notation_reads_as_the_element(latex, expected):
    assert say(latex) == expected


@pytest.mark.parametrize(
    ("latex", "expected"),
    [
        (r"5\,\text{m/s}", "5 meters per second"),
        (r"5\,\mathrm{J/(kg\cdot K)}", "5 joules per kilogram kelvin"),
        (r"3\ \text{apples}", "3 apples"),
    ],
)
def test_units_after_a_number_read_as_unit_names(latex, expected):
    assert say(latex) == expected


@pytest.mark.parametrize(
    ("text", "count", "expected"),
    [
        ("m", "1", "meter"),
        ("m/", "2", None),
    ],
)
def test_unit_words(text, count, expected):
    assert unit_words(text, count) == expected

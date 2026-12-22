"""Letter styles that live in the font, not the text layer (layout `_LETTER_STYLE_FONTS`).

pdfTeX draws \\mathbb{R} with MSBM's "R", \\mathcal{L} with CMSY's "L", \\mathscr{H}
with RSFS's "H" and \\mathfrak{g} with EUFM's "g": the text layer has plain letters. The
layout step writes them as Unicode maths letters (ℝ, ℒ, ℋ, 𝔤), so the equation step
can tell the reals read as a variable R (meaning-level) from a right answer, which it
used to call a cosmetic difference.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from latex2mathml.converter import convert

from readablestem.core.types import Kind
from readablestem.pipeline.equation_step import text_layer_style_check
from readablestem.pipeline.layout import analyze

PDF = Path(__file__).parent / "fixtures" / "layout" / "latex" / "letter_styles.pdf"
RIGHT = (
    r"f:\mathbb{R}^n \to \mathbb{C}, \quad \mathcal{L} = T - V, \quad "
    r"\mathscr{H} \in \mathfrak{g}, \quad \mathbf{F} = m\mathbf{a}, \quad R = 5"
)


@pytest.fixture(scope="module")
def display():
    elements = analyze(PDF.read_bytes()).elements
    (equation,) = [e for e in elements if e.kind is Kind.EQUATION and e.display == "block"]
    return equation


@pytest.mark.parametrize(
    ("latex", "code"),
    [
        (RIGHT, None),
        (RIGHT.replace(r"\mathbb{R}", "R"), "style_mismatch"),  # the reals read as a variable
        (
            RIGHT.replace("R = 5", r"\mathbb{R} = 5"),
            "style_mismatch",
        ),  # a variable read as the reals
    ],
    ids=["right", "reals-lost", "var-as-reals"],
)
def test_style_verdicts_on_the_real_text_layer(display, latex, code):
    check = text_layer_style_check(
        display.text, convert(latex), regular_letters=display.regular_letters
    )
    assert check is not None and (check.passed, check.code) == (code is None, code)

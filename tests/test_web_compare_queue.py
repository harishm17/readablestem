"""What the review screen says differs in an equation (web.compare), where it crops the
page, and the queue of decisions it walks through (web.queue)."""

from __future__ import annotations

import pytest

from readablestem.core.types import (
    Element,
    EquationFix,
    Fix,
    Kind,
    Status,
)
from readablestem.pipeline.validate import safe_latex_to_mathml
from readablestem.web.compare import (
    compare_equation,
    suggest_fix,
)

BOLD_D, BOLD_ZERO = "\U0001d41d", "\U0001d7ce"  # MATHEMATICAL BOLD SMALL D, DIGIT ZERO
ITALIC_V, ITALIC_D, ITALIC_T = "\U0001d463", "\U0001d451", "\U0001d461"  # math italic
BOLD_V, BOLD_X, BOLD_Y = "\U0001d42f", "\U0001d431", "\U0001d432"  # MATHEMATICAL BOLD SMALL
DOUBLE_R = "\u211d"  # DOUBLE-STRUCK CAPITAL R, the reals


def equation(text: str | None, latex: str, *, regular: str | None = None, display="inline"):
    element = Element(
        id="p1-e1", kind=Kind.EQUATION, page=0, bbox=(100, 100, 130, 112), order=1,
        text=text, font_size=10, display=display, regular_letters=regular,
    )  # fmt: skip
    fix = Fix(
        element_id="p1-e1",
        kind=Kind.EQUATION,
        status=Status.NEEDS_REVIEW,
        equation=EquationFix(latex=latex, mathml=safe_latex_to_mathml(latex, display), speech=""),
    )
    return element, fix


# --------------------------------------------------------------------------- compare


@pytest.mark.parametrize(
    ("text", "latex", "regular", "label", "fixed"),
    [
        ("𝛚", r"\omega", None, "Use bold ω", r"\boldsymbol{\omega}"),
        (f"{BOLD_V} = 3", r"v = 3", None, "Use bold v", r"\mathbf{v} = 3"),
        (DOUBLE_R, "R", None, "Use double-struck R", r"\mathbb{R}"),
    ],
)
def test_a_meaning_level_style_difference_gets_a_one_click_fix(text, latex, regular, label, fixed):
    element, fix = equation(text, latex, regular=regular)
    c = compare_equation(element, fix)
    assert c.meaning
    suggestion = suggest_fix(element, fix, c)
    assert suggestion is not None
    assert (suggestion.label, suggestion.latex) == (label, fixed)
    # What it saves compares clean: no meaning-level difference left.
    after = Fix(
        element_id=fix.element_id,
        kind=Kind.EQUATION,
        status=Status.NEEDS_REVIEW,
        equation=EquationFix(latex=fixed, mathml=safe_latex_to_mathml(fixed, "inline"), speech=""),
    )
    assert not compare_equation(element, after).meaning


@pytest.mark.parametrize(
    ("text", "latex"),
    [
        ("g = 9.80", r"g = 9.30"),  # a symbol, not a style: no rewrite can be sure
        (f"{BOLD_V} + v", r"v + v"),  # bold in one place, plain in another: which one?
    ],
)
def test_no_one_click_fix_unless_it_is_one_style_and_it_checks_out(text, latex):
    element, fix = equation(text, latex)
    assert suggest_fix(element, fix, compare_equation(element, fix)) is None

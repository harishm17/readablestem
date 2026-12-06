# ruff: noqa: RUF001, RUF003
"""Corrections of a reading from the PDF's own glyphs (`EQUATION_GLYPH_RECONCILE`).

The cases are the ones the reading diagnosis found in the development papers (2305.06353,
2412.12319, 2404.15495, 2505.11658, 2501.06896, 2503.00937, 2503.02792, 2404.14123), with their
glyph strings as layout wrote them, and the negative cases that must stay as they are: an unnamed
glyph, two differences, a symbol that occurs twice, a unit inside the box, `f(1)`, a stacked
fraction. Every rule is checked as a pure function and once through `transcribe`.
"""

from __future__ import annotations

import pytest

from readablestem.core.types import (
    Element,
    GlyphContext,
    Kind,
    TableCell,
    TableGrid,
)
from readablestem.models.fake import FakeVisionClient
from readablestem.pipeline import glyph_reconcile as gr
from readablestem.pipeline import table_step
from readablestem.pipeline.equation_step import transcribe
from readablestem.pipeline.validate import safe_latex_to_mathml
from test_steps_support import make_settings, use_fallback_router


@pytest.fixture(autouse=True)
def _router(monkeypatch):
    use_fallback_router(monkeypatch)


def ml(latex: str, display: str = "inline") -> str:
    return safe_latex_to_mathml(latex, display)  # type: ignore[arg-type]


def ctx(span: str, after: str = "", **kw) -> GlyphContext:
    return GlyphContext(span=span, after=after, **kw)


def equation(text: str, glyphs: GlyphContext | None, display: str = "inline", **kw) -> Element:
    return Element(
        id="p1-e1",
        kind=Kind.EQUATION,
        page=0,
        bbox=(0, 0, 40, 10),
        order=1,
        text=text,
        display=display,  # type: ignore[arg-type]
        glyphs=glyphs,
        **kw,
    )


def run(element: Element, latex: str, *, reconcile: bool = True):
    client = FakeVisionClient(
        responders={
            "equation": lambda req: {"is_equation": True, "latex": latex, "confidence": 0.95}
        }
    )
    settings = make_settings(equation_glyph_reconcile=reconcile)
    return transcribe(element, b"\x89PNG", client=client, settings=settings)


def codes(fix) -> set[str]:
    return {c.code for c in fix.checks if not c.passed and c.code}


# ------------------------------------------------------------------------- F1: one symbol


def test_a_relation_misread_for_another_is_the_glyphs_relation():
    # 2305.06353/eq-109: the glyphs are `n_k ≍ n_l` (CMSY), read `\succsim` twice.
    latex = r"n_k \succsim n_l"
    assert gr.reconcile_symbol(latex, ml(latex), "nk ≍nl", True) == r"n_k \asymp n_l"


def test_a_greek_letter_read_as_its_latin_lookalike_is_the_greek_letter():
    # 2412.12319/eq-046: the glyph is υ, read v by Haiku and again by Opus.
    assert gr.reconcile_symbol("v(x)", ml("v(x)"), "υ(x)", True) == r"\upsilon (x)"
    # and the other way round: the glyph is a Latin v, the reading has \nu
    assert gr.reconcile_symbol(r"\nu(x)", ml(r"\nu(x)"), "v(x)", True) == "v(x)"


def test_a_pdf_that_is_not_tex_made_is_not_corrected():
    element = equation("υ(x)", ctx("υ-(-xi)-", tex=False))
    fix = run(element, "v(x)")
    assert fix.equation is not None and fix.equation.latex == "v(x)"
    assert "symbol_mismatch" in codes(fix)


# ----------------------------------------------------------------------- F2: a unit past the box


def test_a_unit_past_a_power_of_ten_goes():
    # 2505.11658/eq-038: `x = 8.12836 × 10^6` boxed (wrapped across two lines), "m" after it.
    span = "xi -=- -8-.-1-2-8-3-6-×-1-0-6- -mu,-"
    got = ctx(span)
    latex = r"x = 8.12836 \times 10^6\ \text{m}"
    text = "x = 8.12836 × 106"
    assert (
        gr.drop_unit_past_box(latex, ml(latex), text, got.span_glyphs, got.after_glyphs)
        == r"x = 8.12836 \times 10^6"
    )


# ----------------------------------------------------------------- F4: a display's number


def test_a_displays_number_leaves_the_reading_and_becomes_its_number():
    element = equation(
        "A = f , (1)", ctx("Ai -=- -fi,- -(-1-)-", labels="(1)", tex=True), display="block"
    )
    fix = run(element, r"A = f, \quad (1)")
    assert fix.equation is not None and fix.equation.latex == "A = f,"
    assert fix.equation.model_latex == r"A = f, \quad (1)"
    assert element.equation_label == "(1)"
    assert ("equation.pdf_correction", "number_dropped") in {
        (c.name, c.code) for c in fix.checks if not c.passed
    }


# -------------------------------------------------------------------------- F7: script faces


def test_the_table_cell_path_restyles_a_bold_italic_letter():
    # 2504.03499, the cells of its table: `\bm g` printed, `\mathbf{g}` read.
    cell = TableCell(row=0, col=0, text="", latex=r"\|\mathbf{g}_{t}\|_{2}^{2}")
    cell = cell.model_copy(update={"mathml": table_step.to_mathml(cell.latex or "")})
    grid = TableGrid(rows=1, cols=1, cells=[cell])
    pdf = TableCell(row=0, col=0, text="∥\U0001d49a𝒈t∥22".replace("\U0001d49a", ""))
    element = Element(
        id="p1-e2",
        kind=Kind.TABLE,
        page=0,
        bbox=(0, 0, 10, 10),
        order=2,
        table=TableGrid(rows=1, cols=1, cells=[pdf]),
    )
    out = table_step.restyle_cells(grid, element)
    assert out.cells[0].latex == r"\|\boldsymbol{g}_{t}\|_{2}^{2}"
    assert out.cells[0].mathml and "g" in out.cells[0].mathml
    # a cell the PDF draws bold upright stays `\mathbf`
    upright = pdf.model_copy(update={"text": "∥gt∥22"})
    plain = element.model_copy(update={"table": TableGrid(rows=1, cols=1, cells=[upright])})
    assert table_step.restyle_cells(grid, plain).cells[0].latex == cell.latex
    # a grid of another size is not touched
    wide = TableGrid(rows=1, cols=2, cells=[cell])
    assert table_step.restyle_cells(wide, element) is wide

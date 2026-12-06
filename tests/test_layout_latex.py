"""layout.analyze on real LaTeX output: tests/fixtures/layout/latex/*.pdf.

Four lecture-note documents written for these tests and compiled with Tectonic
(`make_pdfs.py` in that folder): article-class notes, a physics problem set, beamer
slides and a two-column handout, in Computer Modern (CMR, CMMI, CMSY, CMEX, CMBX) and
beamer's Latin Modern Sans. They cover what TeX does differently from the Chromium
fixtures: equation numbers at the right margin, align environments, inline integrals
set on a baseline of their own, limits under a sum, matrices, bold vectors, the
negation slash of \\neq, a cases brace, absolute-value bars, nested itemize/enumerate
with TeX's bullets and dashes, beamer's triangle bullets and sans-serif maths, a
two-column page and a TikZ figure. A fifth page, vectors_relations, holds signs TeX
draws from pieces (arrows over points, \\cong, \\models) for tests/test_sign_check.py.
A sixth, sum_limits, holds sums and a product with limits over and under the sign, and
pdftex/sum_limits_pdftex holds five more as pdfTeX sets them (built with pdfTeX: its header
says why and how).
"""

from __future__ import annotations

import unicodedata
from functools import cache
from pathlib import Path

import pymupdf

from readablestem.core.types import Element, Kind
from readablestem.pipeline.layout import Layout, analyze, heading_levels

LATEX = Path(__file__).parent / "fixtures" / "layout" / "latex"


@cache
def load(name: str) -> Layout:
    return analyze((LATEX / f"{name}.pdf").read_bytes())


def plain(text: str | None) -> str:
    """NFKC (bold maths letters become plain ones) with all whitespace removed."""
    return "".join(unicodedata.normalize("NFKC", text or "").split())


def outline(layout: Layout) -> list[tuple[int, str]]:
    levels = heading_levels(layout.elements)
    return [(levels[e.id], e.text or "") for e in layout.elements if e.kind == Kind.HEADING]


def blocks(layout: Layout) -> list[Element]:
    return [e for e in layout.elements if e.kind == Kind.EQUATION and e.display == "block"]


def items(layout: Layout) -> list[tuple[str | None, bool | None, int | None]]:
    return [
        (e.list_marker, e.list_ordered, e.list_level)
        for e in layout.elements
        if e.kind == Kind.LIST_ITEM
    ]


def number_rect(name: str, equation: Element) -> pymupdf.Rect:
    """Where the equation's number is printed: the occurrence of its text level with the
    equation (not a reference to it in the running text)."""
    with pymupdf.open(LATEX / f"{name}.pdf") as doc:
        found = doc[equation.page].search_for(equation.equation_label or "")
    middle = (equation.bbox[1] + equation.bbox[3]) / 2
    assert found, equation.equation_label
    return min(found, key=lambda r: abs((r.y0 + r.y1) / 2 - middle))


# ---------------------------------------------------------------- calculus notes (article)


def test_calculus_notes_outline():
    assert outline(load("calculus_notes")) == [
        (1, "1 Derivatives"),
        (2, "1.1 Rules for derivatives"),
        (1, "2 Integrals"),
        (2, "2.1 The fundamental theorem"),
        (2, "2.2 Exercises"),
        (1, "3 Continuity"),
    ]


def test_calculus_notes_numbered_equations_keep_their_numbers_out_of_the_crop():
    layout = load("calculus_notes")
    equations = blocks(layout)
    assert [e.equation_label for e in equations] == ["(1)", "(2)", "(3)", None, "(4)", None]
    for equation in equations:
        if equation.equation_label:
            number = number_rect("calculus_notes", equation)
            assert equation.bbox[2] < number.x0  # crop = bbox + 2 pt padding
            assert equation.equation_label not in (equation.text or "")
    definition, product, chain, theorem, riemann, _ = equations
    assert "fraction bar" in definition.reasons and "lim" in (definition.text or "")
    # Each row of the numbered align is its own equation; both rows are whole equations.
    assert "uv" in plain(product.text) and "g(x)" in plain(chain.text)
    assert plain(theorem.text).startswith("\u222bab")
    # The sum's lower limit "i = 1" is part of the equation, not a stray equation.
    assert "\u2211" in (riemann.text or "") and "i=1" in plain(riemann.text)
    assert "\u222b" in (riemann.text or "")


def test_calculus_notes_nested_itemize_and_enumerate():
    layout = load("calculus_notes")
    assert items(layout) == [
        ("\u2022", False, 1),
        ("\u2022", False, 1),
        ("\u2013", False, 2),
        ("\u2013", False, 2),
        ("\u2022", False, 1),
        ("1.", True, 1),
        ("2.", True, 1),
        ("(a)", True, 2),
        ("(b)", True, 2),
        ("3.", True, 1),
    ]
    texts = [e.text for e in layout.elements if e.kind == Kind.LIST_ITEM]
    assert texts[1] == "the product rule, which also works"
    assert texts[2] == "for three factors at once, and"


# ---------------------------------------------------------------- problem set (article)


def test_problem_set_headings_lists_and_equations():
    layout = load("problem_set")
    assert [t for _, t in outline(layout)] == [
        "Problem Set 2: Kinematics",
        "Problem 1",
        "Problem 2",
        "Problem 3",
    ]
    assert [e.list_marker for e in layout.elements if e.kind == Kind.LIST_ITEM] == [
        *("(a)", "(b)", "(c)"),
        *("A.", "B.", "C.", "D."),
        *("(i)", "(ii)"),
    ]
    assert {(o, lv) for _, o, lv in items(layout)} == {(True, 1)}
    equations = blocks(layout)
    assert [e.equation_label for e in equations] == ["(2.1)", None, "(2.2)", "(2.3)"]
    derivation = equations[1]  # align*: three rows, one equation
    assert any(r.endswith("lines merged") for r in derivation.reasons)
    assert plain(derivation.text).startswith("v2=") and "72m2/s2" in plain(derivation.text)
    assert "radical sign" in equations[3].reasons
    for equation in (equations[0], equations[2], equations[3]):
        number = number_rect("problem_set", equation)
        assert equation.bbox[2] < number.x0


# ---------------------------------------------------------------- slides (beamer)


def test_beamer_slides_titles_triangle_bullets_and_levels():
    layout = load("kinematics_slides")
    assert [t for _, t in outline(layout)] == [
        "Motion in One Dimension",
        "Constant Acceleration",
        "Velocity Graph",
    ]
    assert items(layout) == [
        ("\u25b6", False, 1),
        ("\u25b6", False, 1),
        ("\u25b6", False, 2),
        ("\u25b6", False, 2),
        ("\u25b6", False, 1),
    ]


# ---------------------------------------------------------------- two-column handout


def test_two_column_handout_reads_the_left_column_first():
    layout = load("linear_algebra_twocol")
    assert [t for _, t in outline(layout)] == [
        "1 Vectors",
        "2 Matrices",
        "3 Eigenvalues",
        "4 Projections",
    ]
    projections = next(e for e in layout.elements if e.text == "4 Projections")
    left = [e for e in layout.elements if e.order < projections.order and e.parent_id is None]
    assert all(e.bbox[2] < 306 for e in left)  # nothing from the right column before it
    right = [e for e in layout.elements if e.order > projections.order and e.parent_id is None]
    assert right and all(e.bbox[0] > 306 for e in right)


def test_two_column_handout_equations_matrices_and_numbers():
    layout = load("linear_algebra_twocol")
    equations = blocks(layout)
    assert [e.equation_label for e in equations] == [
        *("(1.1)", "(1.2)", "(2.1)", "(2.2)", "(3.1)", "(4.1)"),
    ]
    dot, cross, matrix, system, polynomial, projection = equations
    assert plain(polynomial.text).startswith("\u03bb2\u22125\u03bb\u22122=0")
    assert "\U0001d42e" in (dot.text or "") and "\u2211" in (dot.text or "")  # bold u, sum
    assert "\U0001d6da" in (cross.text or "")  # bold omega (\bm, CMMIB)
    assert "1 2" in (matrix.text or "") and "3 4" in (matrix.text or "")
    assert all(n in plain(system.text) for n in "213135")
    # both rows of the system's matrix: the second lies inside the box of the first row's
    # tall bracket, and was left beside the equation as a paragraph of its own
    assert "2 1 1 3" in (system.text or "")
    assert "proj" in (projection.text or "") and "fraction bar" in projection.reasons
    for equation in equations:
        number = number_rect("linear_algebra_twocol", equation)
        assert equation.bbox[2] < number.x0

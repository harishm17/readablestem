"""The page witness against layout's elements (`pipeline/witness_reconcile.py`): which
formulas match an element within one glyph, which only overlap it, which the witness found
alone (and need glyph evidence and clear space), and how two readings are adjudicated. Rows
and characters are built by hand so the geometry and the fonts are exact."""

from __future__ import annotations

from types import SimpleNamespace

from readablestem.core.types import Element, Kind
from readablestem.pipeline import layout, witness_reconcile
from readablestem.pipeline.page_math import PageRow, Segment, Span
from readablestem.pipeline.page_witness import Formula, PageWitness, WitnessPlan

MATH = "CMMI10"
TEXT = "Times-Roman"
W, H = 6.0, 10.0  # one glyph


def drawn(
    row_id: str, text: str, x: float, y: float, *, font: str = MATH
) -> tuple[PageRow, SimpleNamespace]:
    """A row of `text` starting at (x, y), one glyph W by H per character."""
    chars = [
        layout._Char(c, x + i * W, y, x + (i + 1) * W, y + H, y + 8, 10.0, font, 0)
        for i, c in enumerate(text)
    ]
    return PageRow(row_id, text, tuple(range(len(text)))), SimpleNamespace(chars=chars)


def formula(
    row_id: str,
    start: int,
    end: int,
    latex: str = "x",
    *,
    display="inline",
    where="text",
    model="served",
) -> Formula:
    # `model` answered the formula's window: the element it lands on carries it
    return Formula(Span((Segment(row_id, start, end),), display, "math", latex), where, model)


def plan(formulas: list[Formula]) -> WitnessPlan:
    return WitnessPlan({0: PageWitness([], formulas)})


def equation(box, *, element_id="p1-e1", order=1, display="block", text="x = 5") -> Element:
    return Element(
        id=element_id, kind=Kind.EQUATION, page=0, bbox=box, order=order, display=display, text=text
    )


def paragraph(box, *, element_id="p1-e0", order=0) -> Element:
    return Element(
        id=element_id, kind=Kind.PARAGRAPH, page=0, bbox=box, order=order, text="Some prose here."
    )


def reconcile(elements, formulas, *rows):
    by_id = {r.id: r for r, _ in rows}
    objects = {r.id: o for r, o in rows}
    return witness_reconcile.reconcile(
        elements, plan(formulas), {0: list(by_id.values())}, {0: objects}
    )


# ------------------------------------------------------------------------------- matching


def test_an_equation_whose_edges_are_within_one_glyph_of_the_witness_matches():
    row = drawn("L0", "x = 5", 100, 200)
    el = equation((100 + W * 0.9, 200 - H * 0.5, 100 + 5 * W - W * 0.9, 200 + H * 1.4))
    out = reconcile([el], [formula("L0", 0, 5, "x=5")], row)
    (done,) = out.elements
    assert (done.witness_status, done.witness_latex) == ("match", "x=5")
    assert done.witness_model == "served"
    assert out.stats.matched == 1 and out.stats.added == 0
    assert witness_reconcile.reading(done) == "x=5"


def test_the_witness_formula_goes_to_the_equation_it_overlaps_most_one_to_one():
    row = drawn("L0", "x = 5", 100, 200)
    near = equation((100, 200, 130, 210), element_id="p1-e1", order=1)
    wide = equation((100, 200, 160, 230), element_id="p1-e2", order=2)
    out = reconcile([near, wide], [formula("L0", 0, 5)], row)
    by_id = {e.id: e for e in out.elements}
    assert by_id["p1-e1"].witness_status == "match"
    assert by_id["p1-e2"].witness_status is None


# ---------------------------------------------------------------------------- witness-only


def test_a_formula_only_the_witness_read_becomes_a_new_element_when_its_glyphs_are_maths():
    above = paragraph((72, 100, 400, 150), element_id="p1-e0", order=0)
    below = paragraph((72, 300, 400, 350), element_id="p1-e1", order=1)
    row = drawn("L0", "E = m c", 150, 200)
    out = reconcile([above, below], [formula("L0", 0, 7, "E=mc", display="block")], row)
    assert out.stats.added == 1
    assert [e.id for e in out.elements] == ["p1-e0", "p1-e2", "p1-e1"]  # in reading order
    assert [e.order for e in out.elements] == [0, 1, 2]
    new = out.elements[1]
    assert new.kind is Kind.EQUATION and new.display == "block"
    assert new.witness_status == "added" and new.witness_latex == "E=mc"
    assert new.witness_model == "served"
    assert witness_reconcile.WITNESS_ADDED_REASON in new.reasons
    assert new.text == "E = m c" and new.bbox == (150, 200, 150 + 7 * W, 200 + H)


def test_a_formula_without_maths_glyphs_is_left_out():
    """A page number and a year are digits in a text font: no evidence they are maths."""
    row = drawn("L0", "2026", 100, 700, font=TEXT)
    out = reconcile([], [formula("L0", 0, 4, "2026")], row)
    assert out.elements == [] and out.stats.no_glyph_evidence == 1 and out.stats.added == 0


# ------------------------------------------------------------------------- agree / tie


def mathml(*tokens: str) -> str:
    return "<math>" + "".join(f"<mi>{t}</mi>" for t in tokens) + "</math>"


def test_the_reading_whose_symbols_are_closer_to_the_glyphs_wins_and_a_near_tie_is_a_tie():
    # the glyphs say "a b c d"
    assert (
        witness_reconcile.adjudicate(
            "a b c d", mathml("a", "b", "x", "d"), mathml("a", "b", "c", "d")
        )
        == "witness"
    )
    assert (
        witness_reconcile.adjudicate(
            "a b c d", mathml("a", "b", "c", "d"), mathml("a", "b", "x", "d")
        )
        == "crop"
    )
    assert witness_reconcile.adjudicate("a b", mathml("a", "c"), mathml("a", "d")) == "tie"
    assert witness_reconcile.adjudicate(None, mathml("a"), mathml("b")) == "tie"
    assert witness_reconcile.adjudicate("  ", mathml("a"), mathml("b")) == "tie"

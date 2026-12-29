"""A table cell that is also an equation (`TableCell.equation_id`): one reading, not two.

A reviewer who types a cell's LaTeX on the table card changes the equation behind it too (same
checks, recorded as its own change, taken back with it by Undo), and one who edits the equation
changes the cell. The page, every re-render of the review screen and the files made from the page
show the person's reading. Offline: a result built by hand, the real apply_review, undo_last and
renderer (docs/tables.md, "Math cells from glyphs").
"""

from __future__ import annotations

import pytest

from readablestem.core.types import (
    CellPart,
    DocumentResult,
    DocumentStats,
    Element,
    EquationFix,
    Fix,
    Kind,
    ScriptRun,
    Status,
    TableCell,
    TableFix,
    TableGrid,
)
from readablestem.pipeline import table_math
from readablestem.web.review import apply_review, rerender_html, undo_last

MATHML = '<math xmlns="http://www.w3.org/1998/Math/MathML" display="inline"><mi>{}</mi></math>'


def result() -> DocumentResult:
    local = TableGrid(
        rows=2,
        cols=2,
        source="local",
        cells=[
            TableCell(row=0, col=0, text="Symbol", header="col"),
            TableCell(row=0, col=1, text="Value", header="col"),
            TableCell(row=1, col=0, text="m", equation_id="p1-e2"),
            TableCell(row=1, col=1, text="0.5"),
        ],
    )
    model = local.model_copy(
        update={
            "source": "model",
            "header_rows": 1,
            "cells": [c.model_copy(update={"equation_id": None}) for c in local.cells],
        }
    )
    table = Element(
        id="p1-e1", kind=Kind.TABLE, page=0, bbox=(72, 100, 300, 200), order=1, table=local
    )
    cell = Element(
        id="p1-e2", kind=Kind.EQUATION, page=0, bbox=(80, 130, 90, 140), order=2, text="m",
        display="inline", parent_id="p1-e1",
    )  # fmt: skip
    fixes = [
        Fix(
            element_id="p1-e1", kind=Kind.TABLE, status=Status.ACCEPTED,
            table=TableFix(grid=model),
        ),
        Fix(
            element_id="p1-e2", kind=Kind.EQUATION, status=Status.ACCEPTED,
            equation=EquationFix(
                latex="m", mathml=MATHML.format("m"), speech="m", display="inline"
            ),
        ),
    ]  # fmt: skip
    elements = [table, cell]
    settled = table_math.with_cell_readings(elements, {f.element_id: f for f in fixes})
    return DocumentResult(
        pipeline_version="test",
        elements=elements,
        fixes=list(settled.values()),
        stats=DocumentStats(pages=1, cost_usd=0, latency_ms=0, model_calls=0),
        html="",
    )


def page(r: DocumentResult) -> str:
    return rerender_html(r, {})


def test_a_cell_typed_on_the_table_card_is_written_to_its_equation_and_shown_everywhere():
    r = result()
    change = apply_review(
        r, "p1-e1", "edit", {"change": "cell", "row": "1", "col": "0", "cell": "m_{0}"}, anyway=True
    )
    assert [c.element_id for c in change.every] == ["p1-e1", "p1-e2"]
    assert r.fix_for("p1-e2").equation.latex == "m_{0}"
    assert r.fix_for("p1-e2").status is Status.EDITED
    assert r.fix_for("p1-e1").table.grid.cells[2].latex == "m_{0}"
    html = page(r)  # the page, and every file made from it: Word, EPUB, Canvas, the record
    assert "<msub>" in html and html.index("<msub>") < html.index("</table>")
    assert html.count("<math") == 1


def test_undo_takes_back_the_cell_and_the_equation_together():
    r = result()
    before_html = page(r)
    change = apply_review(
        r, "p1-e1", "edit", {"change": "cell", "row": "1", "col": "0", "cell": "m_{0}"}, anyway=True
    )
    undo_last(r, [(c.element_id, c.before) for c in change.every])
    assert r.fix_for("p1-e2").equation.latex == "m"
    assert r.fix_for("p1-e1").table.grid.cells[2].latex == "m"
    assert page(r) == before_html


@pytest.mark.parametrize(
    ("typed", "kept", "off"),
    [
        (r"\text{old } x^3", [["deleted"], []], ""),  # the formula beside the struck words
        (r"\text{older } x^2", [["deleted"], []], ""),  # the struck words themselves
        (r"y", [], " It is no longer marked as struck out."),
        (r"x^2 + 1", [], " It is no longer marked as struck out."),  # which of the two it was
    ],
)
def test_a_retyped_cell_keeps_the_marks_of_what_stays_and_says_which_came_off(typed, kept, off):
    r = result()
    [value] = [c for c in r.fix_for("p1-e1").table.grid.cells if c.text == "0.5"]
    struck, live = ("x^2", "x^2 + 1") if typed == "x^2 + 1" else (r"\text{old }", "x^2")
    value.latex, value.mathml = f"{struck} {live}", MATHML.format("x")
    value.parts = [CellPart(latex=struck, marks=["deleted"]), CellPart(latex=live)]
    form = {"change": "cell", "row": "1", "col": "1", "cell": typed}
    change = apply_review(r, "p1-e1", "edit", form, anyway=True)
    cells = r.fix_for("p1-e1").table.grid.cells
    assert [p.marks for p in cells[3].parts] == kept
    assert f"changed.{off}" in change.note


def test_a_raised_mark_goes_with_the_words_it_stood_in():
    r = result()
    value = r.fix_for("p1-e1").table.grid.cells[3]
    value.text, value.script_runs = "21 2", [ScriptRun(start=3, end=4, kind="sup")]
    form = {"change": "cell", "row": "1", "col": "1", "cell": "25.5 trillion"}
    apply_review(r, "p1-e1", "edit", form, anyway=True)
    assert "25.5 trillion" in page(r)

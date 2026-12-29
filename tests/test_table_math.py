"""The maths of a table cell (`pipeline.table_math`): what an equation of the document says is put
into the cell it belongs to when the page is written."""

from __future__ import annotations

from readablestem.core.types import (
    Element,
    EquationFix,
    Fix,
    Kind,
    Status,
    TableCell,
    TableFix,
    TableGrid,
)
from readablestem.pipeline import table_math

MATHML = '<math xmlns="http://www.w3.org/1998/Math/MathML" display="inline"><mi>m</mi></math>'


def table(local_cells: list[TableCell]) -> Element:
    return Element(
        id="p1-e1",
        kind=Kind.TABLE,
        page=0,
        bbox=(72, 100, 300, 200),
        order=1,
        table=TableGrid(rows=2, cols=2, cells=local_cells, source="local"),
    )


def cell_equation(eid: str = "p1-e2") -> Element:
    return Element(
        id=eid,
        kind=Kind.EQUATION,
        page=0,
        bbox=(130, 130, 140, 140),
        order=2,
        text="m",
        display="inline",
        parent_id="p1-e1",
        owned_glyphs=[(0, 4, 6)],
    )


def local_cells(equation_id: str | None = "p1-e2") -> list[TableCell]:
    return [
        TableCell(row=0, col=0, text="Symbol", header="col"),
        TableCell(row=0, col=1, text="Value", header="col"),
        TableCell(row=1, col=0, text="m", equation_id=equation_id),
        TableCell(row=1, col=1, text="0.5"),
    ]


def model_grid(first: TableCell | None = None) -> TableGrid:
    cells = [
        TableCell(row=0, col=0, text="Symbol", header="col"),
        TableCell(row=0, col=1, text="Value", header="col"),
        first or TableCell(row=1, col=0, text="m"),
        TableCell(row=1, col=1, text="0.5"),
    ]
    return TableGrid(rows=2, cols=2, cells=cells, header_rows=1, source="model")


def table_fix(grid: TableGrid) -> Fix:
    return Fix(
        element_id="p1-e1", kind=Kind.TABLE, status=Status.ACCEPTED, table=TableFix(grid=grid)
    )


def equation_fix(status: Status = Status.ACCEPTED, *, latex: str = "m") -> Fix:
    return Fix(
        element_id="p1-e2",
        kind=Kind.EQUATION,
        status=status,
        equation=EquationFix(latex=latex, mathml=MATHML, speech="m", display="inline"),
    )


def merged(fixes: list[Fix], elements: list[Element] | None = None) -> dict[str, Fix]:
    elements = elements or [table(local_cells()), cell_equation()]
    return table_math.with_cell_readings(elements, {f.element_id: f for f in fixes})


def test_a_failed_or_rejected_reading_leaves_the_cell_as_it_is():
    for status in (Status.FAILED, Status.ABSTAINED, Status.REJECTED):
        out = merged([table_fix(model_grid()), equation_fix(status)])
        assert out["p1-e1"].table.grid.cells[2].latex is None

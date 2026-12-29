"""The maths of a table cell that is an equation of its own.

A document converted before 2027 can have tables whose cells name an inline equation of the table
(`TableCell.equation_id` in the grid read from the PDF, `Element.table`): the equation step read
that cell, with its own fix and its own place in the review. A new conversion makes none; the page
reader writes a cell's maths into the cell.

Rules, all on the grids and fixes (no model, no text layer):

- only a table with a rebuilt grid (`fix.table`), and only when its grid stands on the grid read
  from the PDF, so a cell has its counterpart (`table_step.cells_behind`);
- the equation of a cell is the one source of the cell's maths: when it has LaTeX and MathML the
  cell shows them (a reading flagged for review is still the reading: the equation has its own
  decision, as an inline formula of a paragraph does, and a reviewer's edit of it is the cell's);
  a failed, abstained or rejected equation leaves the cell as the table step wrote it;
- nothing else of the cell changes: its text, its header, its span.

The element of a cell is never written on its own (`assemble._placed_equations`).
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping

from readablestem.core.types import (
    KEPT_ORIGINAL_STATUSES,
    Element,
    Fix,
    Kind,
    TableCell,
    TableFix,
    TableGrid,
)
from readablestem.pipeline import table_step


def cell_equation_ids(elements: Iterable[Element]) -> set[str]:
    """The ids of the equations that stand for a table cell (their cell names them)."""
    return {
        cell.equation_id
        for element in elements
        if element.kind is Kind.TABLE and element.table is not None
        for cell in element.table.cells
        if cell.equation_id
    }


def _with_readings(grid: TableGrid, local: TableGrid, fixes: Mapping[str, Fix]) -> TableGrid | None:
    """`grid` with the equation step's reading in each cell that has one (the equation is the one
    source of a cell's maths: a reviewer's edit of it is the cell's), or None when none changes."""
    cells: list[TableCell] = []
    changed = False
    for cell, behind in table_step.cells_behind(grid, local):
        reading = _reading(behind, fixes)
        if reading is None or (cell.latex, cell.mathml) == reading:
            cells.append(cell)
            continue
        latex, mathml = reading
        cells.append(cell.model_copy(update={"latex": latex, "mathml": mathml}))
        changed = True
    return grid.model_copy(update={"cells": cells}) if changed else None


def _equation_behind(behind: list[TableCell]) -> str | None:
    """The id of the one equation in the local cells behind a cell of the table step: None with
    no equation, or when the cell spans several local cells with something in them."""
    ids = [c.equation_id for c in behind if c.equation_id]
    if len(ids) != 1 or len([c for c in behind if c.text.strip()]) != 1:
        return None
    return ids[0]


def _reading(behind: list[TableCell], fixes: Mapping[str, Fix]) -> tuple[str, str] | None:
    """The (LaTeX, MathML) the equation step read for the local cell behind a cell."""
    fix = fixes.get(_equation_behind(behind) or "")
    if fix is None or fix.status in KEPT_ORIGINAL_STATUSES or fix.equation is None:
        return None
    equation = fix.equation
    if not equation.latex.strip() or not equation.mathml.strip():
        return None
    return equation.latex, equation.mathml


def with_cell_readings(elements: Iterable[Element], fixes: Mapping[str, Fix]) -> dict[str, Fix]:
    """`fixes` with each rebuilt table's cells filled from the equations of its cells. The fixes
    of the tables are copies; no other fix is touched, and none is when no table has a cell
    equation."""
    out = dict(fixes)
    for element in elements:
        if element.kind is not Kind.TABLE or element.table is None:
            continue
        if not any(c.equation_id for c in element.table.cells):
            continue
        fix = fixes.get(element.id)
        if fix is None or fix.table is None:
            continue
        grid = _with_readings(fix.table.grid, element.table, fixes)
        if grid is not None:
            out[element.id] = fix.model_copy(update={"table": TableFix(grid=grid)})
    return out


def cell_equations(grid: TableGrid, local: TableGrid) -> dict[tuple[int, int], str]:
    """The equation behind each cell of the table step's `grid` that has one, by the cell's
    row and column."""
    return {
        (cell.row, cell.col): eq_id
        for cell, behind in table_step.cells_behind(grid, local)
        if (eq_id := _equation_behind(behind)) is not None
    }


def tie_of(elements: Iterable[Element], equation_id: str) -> tuple[Element, TableCell] | None:
    """The table element and its local cell that name `equation_id`, or None."""
    for element in elements:
        if element.kind is Kind.TABLE and element.table is not None:
            for cell in element.table.cells:
                if cell.equation_id == equation_id:
                    return element, cell
    return None


def tied_ids(elements: Iterable[Element]) -> frozenset[str]:
    """The ids of the equations that are a table's cells (`tie_of` for all of them)."""
    return frozenset(
        cell.equation_id
        for element in elements
        if element.kind is Kind.TABLE and element.table is not None
        for cell in element.table.cells
        if cell.equation_id
    )


def cell_for(grid: TableGrid, local: TableGrid, local_cell: TableCell) -> TableCell | None:
    """The table step's cell that stands where the local `local_cell` does (and only there)."""
    for cell, behind in table_step.cells_behind(grid, local):
        if len(behind) == 1 and behind[0] is local_cell:
            return cell
    return None

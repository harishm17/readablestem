"""The table card of the review screens (`templates/_table_card.html`).

A table fix is shown as the student would get it: the proposal (`Fix.table`) written by
`pipeline.table_html.render_table`, the same serialiser the output uses, so the card
cannot show a table the document would not have. Beside it: the grid read from the
PDF's own words and lines (`Element.table`) when it could be used instead, whether the
first row and column are headers, the cells for "Change a cell", and the structural
problems of the proposal in plain English (`web.review.GRID_PROBLEM_SENTENCES`; the
step's own failed checks are explained by `web.messages`, beside them).

The rules for what an edit may do are in `web.review` ("tables"); this module only says
what the card shows.
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace

from markupsafe import Markup

from readablestem.core.types import Element, Fix, TableCell, TableGrid, grid_problems
from readablestem.pipeline import table_math
from readablestem.pipeline.assemble_tables import (
    flattened_cells,
    id_prefix,
    rebuilt_grid,
    text_grid,
    text_html,
)
from readablestem.pipeline.table_html import render_table
from readablestem.pipeline.table_step import (
    STRUCTURE_PROBLEMS,
    CellDifference,
    maths_differences,
    text_differences,
)
from readablestem.web.messages import explain_check
from readablestem.web.review import (
    cell_label,
    cell_region,
    find_cell,
    first_col_is_header,
    first_row_is_header,
    grid_as_text,
    grid_problem_sentence,
    headers_required,
    is_maths_cell,
    usable_local_grid,
)

CELL_PREVIEW_CHARS = 40  # of a cell's text in the "Change a cell" list
DIFFERENCES_SHOWN = 8  # cells listed under one failed check; the rest are counted
HEADER_PREVIEW_CHARS = 30  # of a header's text in the place of a cell that differs
VALUE_CHARS = 120  # of a cell's value, in the proposal or the PDF, in that list


@dataclass(frozen=True)
class CellChoice:
    """One cell in the "Change a cell" list."""

    ref: str  # "r1c2": its anchor, 0-based, as the list sends it
    row: int
    col: int
    position: str  # "Row 2, column 3"
    label: str  # "Row 2, column 3: Speed (m/s)"
    maths: bool  # edited as LaTeX
    value: str  # its text, or its LaTeX for a maths cell
    flat: str = ""  # the PDF's flattened text of a cell to be written as LaTeX
    readable: bool = False  # a maths cell the equation step can read from the page (T3-11)
    # The cell is also an equation of the document (`TableCell.equation_id`): the two are one
    # reading, and a change to one is made to the other.
    tied: bool = False


@dataclass(frozen=True)
class Difference:
    """One cell where the proposal and the PDF's text differ, as the card lists it."""

    place: str  # "Row 2 (Cart), column 3 (Time (s))"
    proposal: str  # the cell in the proposal ("(empty)" when it has no text)
    pdf: str  # the PDF's text where the cell stands ("(nothing)" when it has none)


@dataclass(frozen=True)
class Finding:
    """One thing wrong with the table, in a sentence that names the row, header, cell or grid
    it is about, and the one correction the card can make for it (`fix`). A failed check of
    the words or of a math cell also lists the cells that differ (`differences`, at most
    `DIFFERENCES_SHOWN`, then `more` counts the rest)."""

    text: str
    # "headers" (one click), "grid" (one click), "not_table" (one click: written as text),
    # "edit" (the place below), or none
    fix: str = ""
    label: str = ""  # the correction's words ("Use the first row as headers")
    differences: tuple[Difference, ...] = ()
    more: int = 0


# What each failed check or structural problem asks for. A one-click correction is only
# offered when the card can make it (`_finding`).
FINDING_FIXES = {
    "no_headers": "headers",
    "none_printed": "headers",
    "header_problem": "edit",
    "header_irregular": "edit",
    "headers_cover_table": "edit",
    "header_span_into_body": "edit",
    "header_below_body": "edit",
    "data_in_header_rows": "edit",
    "data_in_header_cols": "edit",
    "grid_invalid": "grid",
    "no_cells": "grid",
    "cell_out_of_bounds": "grid",
    "cells_overlap": "grid",
    "grid_hole": "grid",
    "grid_size_differs": "grid",
    "spans_differ": "grid",
    "written_as_text": "grid",
    # the tool judged it not a table of data, and the grid is the PDF's numbers: its answer is
    # "This grid is not a table" (the instructor's matching exercise, ux-instructor row 1)
    "numbers_not_a_table": "not_table",
}


@dataclass
class TableCard:
    proposal: Markup | None  # the proposal as the student would get it; None without one
    is_data: bool  # False: not a table of data, written as its cells' text in reading order
    in_document: bool  # the document has the rebuilt table now (else the image)
    local: Markup | None  # the grid read from the PDF, when it can be used instead
    header_row: bool  # the first row is a header row
    header_col: bool  # the first column holds row headers
    cells: list[CellChoice] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)  # structural, in plain English
    editing: CellChoice | None = None  # the cell whose form is open ("Change a cell")
    local_flat: bool = False  # the grid read from the PDF gives maths flat: not the main action
    # No cell is a header (T1-19, WS5.2): a person chooses the first row, the first column,
    # both, or "not a table"; there is no Accept, whatever else the checks found.
    needs_headers: bool = False
    # The first column can be the header too (a table of one column has none to offer).
    can_header_col: bool = False
    # "This grid is not a table" (T3-11): its words can be written one after another.
    can_text: bool = False
    # The tool judged it not a table of data, though its grid was built from the PDF's
    # numbers (`table.kind` numbers_not_a_table): "This grid is not a table" is the main
    # choice, and the header choices come after it.
    judged_not_data: bool = False
    # What is wrong with the proposal, each with the correction that answers it (the failed
    # checks and the structural problems, in sentences that name the row, header or grid).
    findings: list[Finding] = field(default_factory=list)

    def pick(self, ref: str) -> None:
        """Open the form of the cell `ref` ("r1c2"); an unknown ref opens nothing."""
        self.editing = next((c for c in self.cells if c.ref == ref), None)

    def pick_at(self, row: str, col: str) -> None:
        """Open the form of the cell at (row, col) as a refused form sent them."""
        self.pick(f"r{row}c{col}")


def _preview(cell: TableCell) -> str:
    shown = " ".join((cell.text or cell.latex or "").split())
    if not shown:
        return "(empty)"
    if len(shown) > CELL_PREVIEW_CHARS:
        shown = shown[: CELL_PREVIEW_CHARS - 1].rstrip() + "…"
    return shown


def cell_choices(
    grid: TableGrid, fix: Fix | None = None, element: Element | None = None
) -> list[CellChoice]:
    """Every cell, in reading order (row, then column). With the fix and its element, a
    maths cell with a place on the page is marked readable by the equation step."""
    out = []
    flat = {id(c) for c in flattened_cells(grid)}
    local = element.table if element is not None else None
    equations = table_math.cell_equations(grid, local) if local is not None else {}
    for cell in sorted(grid.cells, key=lambda c: (c.row, c.col)):
        if find_cell(grid, cell.row, cell.col) is not cell:
            continue  # a second cell at the same place (a broken grid): never reachable
        position = cell_label(cell)
        maths = is_maths_cell(grid, cell)
        tied = (cell.row, cell.col) in equations
        out.append(
            CellChoice(
                ref=f"r{cell.row}c{cell.col}",
                row=cell.row,
                col=cell.col,
                position=position,
                label=f"{position}: {_preview(cell)}{' (also an equation)' if tied else ''}",
                maths=maths,
                tied=tied,
                value=(cell.latex or "") if maths else cell.text,
                flat=cell.text if id(cell) in flat else "",
                readable=maths
                and fix is not None
                and element is not None
                and not isinstance(cell_region(fix, element, str(cell.row), str(cell.col)), str),
            )
        )
    return out


def _rendered(
    grid: TableGrid, prefix: str, marked: frozenset[tuple[int, int]] = frozenset()
) -> Markup:
    # Escaped and sanitised by the serialiser (cell text escaped, MathML rebuilt from an
    # allowlisted tree): the same HTML the student gets, with the cells that differ marked.
    return Markup(render_table(grid, id_prefix=prefix, math_display="inline", marked=marked))


# The failed checks that name cells, by (check, code): which comparison finds them. The notes
# (`whitespace_differs`, `style_cosmetic`) are left out: they are differences the check does
# not count.
_DIFFERENCE_CHECKS = {
    ("table.cell_text", "text_mismatch"): "words",
    ("table.cell_text", "cell_mismatch"): "words",
    ("table.cell_text", "row_mismatch"): "words",
    ("table.math_symbols", "symbol_mismatch"): "symbols",
    ("table.math_signs", "sign_mismatch"): "signs",
    ("table.math_style", "style_mismatch"): "style",
}


def _clip(text: str, chars: int) -> str:
    shown = " ".join(text.split())
    return shown if len(shown) <= chars else shown[: chars - 1].rstrip() + "…"


def _place(grid: TableGrid, cell: TableCell) -> str:
    """ "Row 2 (Cart), column 3 (Time (s))": the cell's row and column numbers, each with the
    nearest header of the proposal that names it, where the table has one."""

    def header(cells: list[TableCell], key) -> str:
        named = [h for h in cells if not h.is_empty]
        return _clip((max(named, key=key).text or "") if named else "", HEADER_PREVIEW_CHARS)

    above = [
        h
        for h in grid.cells
        if h.header == "col" and h.col <= cell.col < h.col + h.col_span and h.row < cell.row
    ]
    left = [
        h
        for h in grid.cells
        if h.header == "row" and h.row <= cell.row < h.row + h.row_span and h.col < cell.col
    ]
    row, col = cell_label(cell).split(", ")
    row_head, col_head = header(left, lambda h: h.col), header(above, lambda h: h.row)
    if row_head:
        row = f"{row} ({row_head})"
    if col_head:
        col = f"{col} ({col_head})"
    return f"{row}, {col}"


def _difference(grid: TableGrid, found: CellDifference) -> Difference:
    cell = found.cell
    return Difference(
        place=_place(grid, cell),
        proposal=_clip(cell.latex or cell.text, VALUE_CHARS) or "(empty)",
        pdf=_clip(found.pdf, VALUE_CHARS) or "(nothing)",
    )


def _differences(
    fix: Fix, grid: TableGrid, element: Element | None
) -> dict[str, list[CellDifference]]:
    """The cells that differ, by the kind of failed check that names them ("words",
    "symbols", "signs", "style"). Worked out from the proposal and the grid read from the
    PDF, with the table step's own comparison, so nothing is stored and a difference the
    check does not count is not listed. Empty when no such check failed or the two grids
    cannot be compared cell by cell."""
    kinds = {
        kind
        for c in fix.failed_checks
        if (kind := _DIFFERENCE_CHECKS.get((c.name, c.code or ""))) is not None
    }
    if element is None or not kinds or not grid.is_data:
        return {}
    found: dict[str, list[CellDifference]] = {}
    if "words" in kinds:
        found["words"] = text_differences(grid, element)
    if kinds - {"words"}:
        maths = maths_differences(grid, element)
        for kind in kinds - {"words"}:
            found[kind] = maths.get(kind, [])
    return {kind: cells for kind, cells in found.items() if cells}


def _same_table(one: TableGrid, other: TableGrid) -> bool:
    """The same table for a reader, whoever built it (`source`, the cells' boxes and
    their order in the list aside)."""

    def plain(grid: TableGrid) -> TableGrid:
        cells = sorted(
            (c.model_copy(update={"bbox": None}) for c in grid.cells),
            key=lambda c: (c.row, c.col),
        )
        return grid.model_copy(update={"source": "local", "cells": cells, "header_source": None})

    return plain(one) == plain(other)


BESIDE_CHARS = 34  # the widest table that stands beside its picture: its columns' longest cells
BESIDE_SOURCE_PT = 250.0  # ... and the widest picture still legible at half the panel's width


def fits_beside(fix: Fix, element: Element | None) -> bool:
    """A table small enough to be compared with its picture row by row, side by side. A wider
    one stands under its picture, each at the width of the panel."""
    proposal = fix.table.grid if fix.table is not None else None
    grid = proposal or usable_local_grid(element)
    if grid is None or element is None or element.bbox[2] - element.bbox[0] > BESIDE_SOURCE_PT:
        return False
    widest = [0] * grid.cols
    for cell in grid.cells:
        if cell.col_span == 1 and cell.col < grid.cols:
            widest[cell.col] = max(widest[cell.col], len(cell.text or cell.latex or ""))
    return sum(widest) <= BESIDE_CHARS


def table_card(fix: Fix, element: Element | None) -> TableCard:
    eid = id_prefix(fix.element_id)
    local = usable_local_grid(element)
    grid = fix.table.grid if fix.table is not None else None
    if local is not None and grid is not None and _same_table(local, grid):
        local = None  # the proposal is the grid read from the PDF: nothing else to offer
    differing = _differences(fix, grid, element) if grid is not None else {}
    marked = frozenset((d.cell.row, d.cell.col) for found in differing.values() for d in found)
    if grid is not None and not grid.is_data:
        # Written as text: the card shows the text as the student gets it.
        caption = grid.caption or (element.caption if element is not None else None)
        proposal: Markup | None = Markup(text_html(grid, caption))
    else:
        proposal = _rendered(grid, f"tp-{eid}", marked) if grid is not None else None
    card = TableCard(
        proposal=proposal,
        is_data=grid.is_data if grid is not None else True,
        in_document=rebuilt_grid(fix) is not None or text_grid(fix) is not None,
        local=_rendered(local, f"tl-{eid}") if local is not None else None,
        local_flat=local is not None and bool(flattened_cells(local)),
        header_row=grid is not None and first_row_is_header(grid),
        header_col=grid is not None and first_col_is_header(grid),
    )
    if grid is not None:
        card.cells = cell_choices(grid, fix, element)
        card.problems = [
            grid_problem_sentence(p) for p in grid_problems(grid) if not _reported(p, fix)
        ]
    card.can_text = grid_as_text(fix, element) is not None and not (
        card.in_document and not card.is_data
    )
    card.judged_not_data = card.can_text and any(
        c.code == "numbers_not_a_table" for c in fix.failed_checks
    )
    if grid is not None:
        card.needs_headers = _needs_headers(fix, grid, card)
        card.can_header_col = grid.cols >= 2
        card.findings = _findings(fix, grid, card, differing)
    return card


def _can_use_first_row(grid: TableGrid, card: TableCard) -> bool:
    """The first row can be made the header row: a data table of at least two rows in the
    document that has no header row yet."""
    return grid.is_data and card.in_document and not card.header_row and grid.rows >= 2


def _finding(code: str, text: str, grid: TableGrid, card: TableCard) -> Finding:
    """The sentence, and the correction for it that the card can make: the first row as
    headers, the grid read from the PDF, or the place below where headers and cells change."""
    fix = FINDING_FIXES.get(code, "edit")
    if fix == "not_table" and not card.can_text:
        fix = "edit"
    if fix == "headers" and not _can_use_first_row(grid, card):
        fix = "edit"
    if fix == "grid" and card.local is None:
        fix = "edit" if grid.is_data and card.cells else ""
    if fix == "edit" and not grid.is_data:
        fix = "grid" if card.local is not None else ""
    labels = {
        "headers": "Use the first row as headers",
        "grid": "Use the grid read from the PDF",
        "not_table": "This grid is not a table",
        "edit": "Change the table",
    }
    return Finding(text, fix, labels.get(fix, ""))


def _findings(
    fix: Fix, grid: TableGrid, card: TableCard, differing: dict[str, list[CellDifference]]
) -> list[Finding]:
    """What the checks and the grid found, named for the table: a failed check says so in
    its own words (`web.messages`; one with no sentence of its own is named by the part of the
    table it is about) and, for the words or a math cell, lists the cells that differ; a
    structural problem the checks did not report says which row, header or cell it is."""
    out = []
    for check in fix.failed_checks:
        finding = _finding(check.code or "", explain_check(check).text, grid, card)
        cells = differing.get(_DIFFERENCE_CHECKS.get((check.name, check.code or ""), ""), [])
        if cells:
            finding = replace(
                finding,
                differences=tuple(_difference(grid, c) for c in cells[:DIFFERENCES_SHOWN]),
                more=max(len(cells) - DIFFERENCES_SHOWN, 0),
            )
        out.append(finding)
    for problem in grid_problems(grid):
        if not _reported(problem, fix):
            out.append(_finding(problem, grid_problem_sentence(problem), grid, card))
    return out


def _needs_headers(fix: Fix, grid: TableGrid, card: TableCard) -> bool:
    """A table still waiting in which no cell is a header and whose first row can be one
    (`review.headers_required`, WS5.2): whatever else the checks found, it is not accepted as
    it is. The card offers the first row, the first column, both, or "not a table"."""
    return fix.pending and _can_use_first_row(grid, card) and headers_required(fix)


def _reported(problem: str, fix: Fix) -> bool:
    """A structural problem the step's failed checks already explain on the card: the
    problem's own code, or the table step's broader code for it (`table.grid`
    grid_invalid for a broken grid, `table.headers` header_problem for the headers), so
    the card does not say the same thing twice."""
    reported = {c.code for c in fix.failed_checks}
    if problem in reported:
        return True
    if problem in STRUCTURE_PROBLEMS:
        return "grid_invalid" in reported
    return bool(reported & {"header_problem", "header_irregular"})

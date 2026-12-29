"""Tables: a reader's rows become a grid (placement, maths cells, the header policy), and the
checks hold a grid against the PDF's words (the cell-text bijection, grid agreement).

The rows are in the shape a reader's table takes (`TableOutput`); the local grids stand for the
PDF's words that a stored table carries (`Element.table`), which a person's edit is held to.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

import pytest

from readablestem.core import triage
from readablestem.core.types import (
    Check,
    Element,
    Fix,
    Kind,
    Status,
    TableCell,
    TableFix,
    TableGrid,
)
from readablestem.pipeline.assemble import render_html
from readablestem.pipeline.html_checks import static_checks
from readablestem.pipeline.table_step import TableOutput, grid_from_output, table_checks
from readablestem.pipeline.tables import REASON_DRAWN_CELLS

CAPTION = "Table 1 Free fall from rest."
FREE_FALL = [
    ["Time (s)", "Speed (m/s)", "Distance (m)"],
    ["0", "0", "0"],
    ["1", "9.8", "4.9"],
    ["2", "19.6", "19.6"],
]


# --------------------------------------------------------------------------- builders


def cell(value: str | dict) -> dict:
    """One recorded cell: a plain string is a data cell."""
    base = {"text": "", "latex": "", "header": "none", "row_span": 1, "col_span": 1}
    return {**base, **(value if isinstance(value, dict) else {"text": value})}


def head(text: str, **kw) -> dict:
    return {"text": text, "header": "col", **kw}


def rowh(text: str, **kw) -> dict:
    return {"text": text, "header": "row", **kw}


def answer(rows: list[list], *, data: bool = True, caption: str = "") -> dict:
    """A recorded answer; the first row is a header row unless its cells say otherwise."""
    return {
        "is_data_table": data,
        "caption": caption,
        "rows": [{"cells": [cell(c) for c in row]} for row in rows],
    }


def with_header_row(rows: list[list]) -> list[list]:
    return [[head(t) if isinstance(t, str) else t for t in rows[0]], *rows[1:]]


def free_fall(**changes: str) -> dict:
    """The free-fall table as the model reads it; `changes` maps "r,c" to new text."""
    rows = [list(r) for r in FREE_FALL]
    for key, text in changes.items():
        r, c = (int(x) for x in key.split("_"))
        rows[r][c] = text
    return answer(with_header_row(rows))


def local(rows: list[list[str]], *, spans: dict | None = None) -> TableGrid:
    """A local grid as tables-detect builds it: the PDF's words in cells, first row
    flagged as headers. `spans` maps (row, col) to (row_span, col_span); slots a span
    covers are left out of `rows` by the caller (None)."""
    spans = spans or {}
    cells = []
    for r, row in enumerate(rows):
        for c, text in enumerate(row):
            if text is None:
                continue
            row_span, col_span = spans.get((r, c), (1, 1))
            cells.append(
                TableCell(
                    row=r,
                    col=c,
                    row_span=row_span,
                    col_span=col_span,
                    text=text,
                    header="col" if r == 0 and text else None,
                )
            )
    return TableGrid(rows=len(rows), cols=max(len(r) for r in rows), cells=cells, header_rows=1)


def element(grid: TableGrid | None = None, *, caption: str | None = CAPTION, text=None) -> Element:
    return Element(
        id="p1-e4",
        kind=Kind.TABLE,
        page=0,
        bbox=(72.0, 200.0, 400.0, 320.0),
        order=4,
        caption=caption,
        table=grid,
        text=text,
    )


@dataclass
class Read:
    grid: TableGrid
    checks: list[Check]

    @property
    def codes(self) -> set[str | None]:
        return {c.code for c in self.checks if not c.passed}

    @property
    def asks(self) -> bool:
        """A failed check a person has to decide, not only a note."""
        return any(triage.asks_check(Kind.TABLE, c) for c in self.checks if not c.passed)


def checked(rows: dict, el: Element | None = None) -> Read:
    """The grid of a reader's rows and its checks against the element's words."""
    target = el if el is not None else element(local(FREE_FALL))
    grid = grid_from_output(TableOutput.model_validate(rows), caption=target.caption)
    assert grid is not None
    return Read(grid, table_checks(grid, target))


# --------------------------------------------------------------------------- the PDF's words


def test_an_empty_row_left_out_is_asked_about_when_its_lines_are_drawn():
    el = element(local([*FREE_FALL, ["", "", ""]]))
    el.reasons = [REASON_DRAWN_CELLS]
    found = checked(free_fall(), el)
    assert found.codes == {"grid_size_differs"}


def test_numbers_swapped_between_rows_are_a_row_mismatch():
    swapped = free_fall(**{"2_1": "19.6", "3_1": "9.8"})
    found = checked(swapped)
    assert found.asks and found.codes == {"row_mismatch"}


def test_spacing_only_is_a_note():
    pdf = [["Mass (kg)", "Count"], ["12 345", "Red- dish"], ["7", "8"]]
    model = answer(with_header_row([["Mass (kg)", "Count"], ["12345", "Reddish"], ["7", "8"]]))
    found = checked(model, element(local(pdf)))
    assert not found.asks and found.codes == {"whitespace_differs"}


def test_a_symbol_that_carries_meaning_is_compared():
    printed, read = ("m/s", "m s")
    pdf = [["Quantity", "Value"], ["a", printed]]
    model = answer(with_header_row([["Quantity", "Value"], ["a", read]]))
    found = checked(model, element(local(pdf)))
    assert found.asks and found.codes == {"text_mismatch"}


def test_blank_cells_left_out_move_values_to_another_column():
    # OpenStax Statistics 3.4 (gold tab-002): blanks printed "___", which the model leaves
    # out, so 14 lands under "The Coastline" although every row keeps its words.
    pdf = [
        ["Sex", "The Coastline", "Near Lakes and Streams", "On Mountain Peaks", "Total"],
        ["Female", "18", "16", "___", "45"],
        ["Male", "___", "___", "14", "55"],
        ["Total", "___", "41", "___", "___"],
    ]
    model = answer(
        [
            [head(t) for t in pdf[0]],
            ["Female", "18", "16", "45"],
            ["Male", "14", "55"],
            ["Total", "41"],
        ]
    )
    found = checked(model, element(local(pdf)))
    assert found.asks and found.codes == {"cell_mismatch"}


def test_merged_cells_that_disagree_need_review():
    pdf = local(
        [["Quantity", "Values", None], ["a", "1", "2"]],
        spans={(0, 1): (1, 2)},
    )
    model = answer([[head("Quantity"), head("Values")], [rowh("a"), "1", "2"]])
    found = checked(model, element(pdf))
    assert found.codes == {"spans_differ"}
    agreed = answer([[head("Quantity"), head("Values", col_span=2)], [rowh("a"), "1", "2"]])
    assert checked(agreed, element(pdf)).codes == set()


def test_only_a_word_in_the_wrong_place_is_asked_about():
    # The PDF's grid has two rows nothing is written in and a merged empty corner; the model
    # leaves the rows out and writes the corner as two cells. Every word shares its row and its
    # column with the same words in both, so nobody is asked.
    pdf = local(
        [
            ["", None, "Speed", "Distance"],
            ["", "", "", ""],
            ["", "", "", ""],
            ["Run", "1", "9.8", "4.9"],
            ["Run", "2", "19.6", "19.6"],
        ],
        spans={(0, 0): (1, 2)},
    )
    rows = [["", "", "Speed", "Distance"], ["Run", "1", "9.8", "4.9"], ["Run", "2", "19.6", "19.6"]]
    found = checked(answer(with_header_row(rows)), element(pdf))
    assert found.codes == set()
    # The same reading with two values of a row in each other's column.
    rows[1] = ["Run", "1", "4.9", "9.8"]
    found = checked(answer(with_header_row(rows)), element(pdf))
    assert found.codes == {"cell_mismatch"}


# --------------------------------------------------------------------------- maths cells


def maths_table(latex: str, text: str = "", label: str = "g") -> dict:
    return answer(
        with_header_row([["Quantity", "Value"], [label, cell({"text": text, "latex": latex})]])
    )


def test_a_maths_cell_becomes_mathml_and_is_checked_against_its_pdf_glyphs():
    pdf = [["Quantity", "Value"], ["g", "9.8 m/s2"]]
    found = checked(maths_table(r"9.8\ \text{m/s}^{2}", "9.8 m/s^2"), element(local(pdf)))
    assert found.codes == set()
    maths = found.grid.cells[3]
    assert maths.latex == r"9.8\ \text{m/s}^{2}" and maths.text == "9.8 m/s^2"
    assert maths.mathml is not None and 'display="inline"' in maths.mathml
    assert {"table.math", "table.math_symbols", "table.math_signs"} <= {
        c.name for c in found.checks
    }


def test_a_cell_whose_latex_is_only_text_keeps_every_printed_character():
    # The reader writes a cell of words and a number as `\text{words } number` with the words
    # alone as its text; a number or a percent sign has no text at all.
    def cell_of(text: str, latex: str) -> dict:
        return {"text": text, "latex": latex, "header": "none", "row_span": 1, "col_span": 1}

    head = {**cell_of("Item", ""), "header": "col"}
    cells = [
        cell_of("about", r"\text{about } 0.5"),
        cell_of("", r"12\%"),
        cell_of("", r"\text{n/a}"),
        cell_of("", r"3\,000"),
        cell_of("", "1{,}000~kg"),
        # The model's own text is kept when it is not a part of the LaTeX's: the printed minus,
        # a subscript, words the LaTeX left out.
        cell_of("6.0e\u22124", "6.0e-4"),
        cell_of("H\u2082O", "H2O"),
        cell_of("about 0.5 g", "0.5"),
        cell_of("Total cost", r"\text{Total}"),
        cell_of("12", "1.2"),
        # A sign without a command makes maths (`< 0.17`); `-`, `/` and `%` do not (`10-20`).
        cell_of("", "< 0.17"),
        cell_of("", "10-20"),
        # A number's plus is its sign, as a minus is (`+0.3`, `1.2e+03`).
        cell_of("", "+0.3"),
        cell_of("", "1.2e+03"),
        # A trailing `*` or `+` is a mark (a footnote star, a grade), not an operator.
        cell_of("", "0.03*"),
        cell_of("A", "A+"),
        # A formula between words is not lost: the words alone are a part of what is printed.
        cell_of("w w", r"\text{w } a < b \text{ w}"),
        cell_of("w w", r"\text{w } a \text{ w}"),
    ]
    output = TableOutput.model_validate(
        {
            "is_data_table": True,
            "caption": "",
            "rows": [{"cells": [head] * len(cells)}, {"cells": cells}],
        }
    )
    grid = grid_from_output(output, caption=None)
    assert grid is not None
    body = [c for c in grid.cells if c.row == 1]
    assert [c.text for c in body] == [
        "about 0.5",
        "12%",
        "n/a",
        "3 000",
        "1,000 kg",
        "6.0e\u22124",
        "H\u2082O",
        "about 0.5 g",
        "Total cost",
        "12",
        "",
        "10-20",
        "+0.3",
        "1.2e+03",
        "0.03*",
        "A+",
        "w w",
        "w a w",
    ]
    maths = [c.mathml is not None for c in body]
    assert maths[-8:] == [True, False, False, False, False, False, True, False]
    assert all(c.latex is None or "text" not in c.latex for c in body[:-2])


def test_a_ce_formula_in_a_cell_is_written_out_and_converted():
    pdf = [["Quantity", "Value"], ["water", "H2O"]]
    found = checked(maths_table(r"\ce{H2O}", "H2O", "water"), element(local(pdf)))
    chem = found.grid.cells[3]
    assert chem.latex == r"\text{H}_2\text{O}" and chem.mathml is not None
    assert found.codes == set()


# --------------------------------------------------------------------------- headers


def test_a_numeric_first_column_is_never_row_headers():
    rows = [[head("Time (s)"), head("Speed (m/s)")], [rowh("1"), "9.8"], [rowh("2"), "19.6"]]
    pdf = [["Time (s)", "Speed (m/s)"], ["1", "9.8"], ["2", "19.6"]]
    found = checked(answer(rows), element(local(pdf)))
    grid = found.grid
    assert found.codes == set()
    assert grid.header_cols == 0 and {c.header for c in grid.cells if c.row > 0} == {None}


SIDE_BY_SIDE = [
    ["Planet", "Mass", "Planet", "Mass"],
    ["Mercury", "0.33", "Jupiter", "1898"],
    ["Venus", "4.87", "Saturn", "568"],
]


def side_by_side(second: list[str]) -> dict:
    rows = [[head(t) for t in SIDE_BY_SIDE[0]]]
    for row, label in zip(SIDE_BY_SIDE[1:], second, strict=True):
        rows.append([rowh(row[0]), row[1], rowh(label), row[3]])
    return answer(rows)


def test_side_by_side_tables_keep_both_label_columns_with_headers_and_ids():
    # Two tables printed side by side: Jupiter, not Mercury, labels 1898.
    found = checked(side_by_side(["Jupiter", "Saturn"]), element(local(SIDE_BY_SIDE)))
    grid = found.grid
    assert found.codes == set()
    assert grid.header_cols == 1
    assert [c.header for c in grid.cells if c.row == 1] == ["row", None, "row", None]
    html = render(element(local(SIDE_BY_SIDE)), found)
    assert '<td headers="p1-e4-r0c3 p1-e4-r1c2">1898</td>' in html
    assert '<th id="p1-e4-r1c2" scope="row">Jupiter</th>' in html


def test_a_full_width_header_in_the_body_is_a_section_heading():
    rows = [
        [head("Metal"), head("Density")],
        [head("Light metals", col_span=2)],
        [rowh("Aluminium"), "2.70"],
    ]
    grid = grid_from_output(TableOutput.model_validate(answer(rows)), caption=None)
    assert grid is not None
    section = next(c for c in grid.cells if c.row == 1)
    assert (section.header, section.col_span, grid.header_rows, grid.header_cols) == (
        "row",
        2,
        1,
        1,
    )


@pytest.mark.parametrize(
    ("first", "last", "code"),
    [
        (["1", "9.8"], ["2", "19.6"], "no_headers"),
        # a column header among the values, which would name the ones under it
        ([head("t"), head("v")], ["2", head("19.6")], "header_problem"),
    ],
)
def test_a_table_whose_headers_are_missing_or_name_other_values_needs_review(first, last, code):
    rows = [first, ["1", "4.9"], last, ["3", "29.4"]]
    printed = [[c if isinstance(c, str) else c["text"] for c in row] for row in rows]
    found = checked(answer(rows), element(local(printed)))
    assert found.asks and found.codes == {code}


@pytest.mark.parametrize(
    ("rows", "codes"),
    [
        (with_header_row(FREE_FALL), set()),
        # a header cell that reaches down into the values
        ([[head("t", row_span=2), head("v")], ["4.9"], ["2", "19.6"]], {"header_irregular"}),
    ],
)
def test_a_table_the_pdf_gives_no_grid_for_is_kept_for_a_person(rows, codes):
    found = checked(answer(rows), element())
    assert found.asks and found.codes == {"no_pdf_text"} | codes
    assert found.grid.source == "model"


# --------------------------------------------------------------------------- the grid


def test_cells_are_placed_as_html_places_them():
    rows = [
        [head("Quantity", row_span=2), head("Trial", col_span=2)],
        [head("1"), head("2")],
        [rowh("g"), "9.7", "9.9"],
    ]
    grid = grid_from_output(TableOutput.model_validate(answer(rows)), caption=None)
    assert grid is not None and (grid.rows, grid.cols, grid.header_rows) == (3, 3, 2)
    placed = {(c.row, c.col): (c.text, c.row_span, c.col_span) for c in grid.cells}
    assert placed[(0, 0)] == ("Quantity", 2, 1)
    assert placed[(0, 1)] == ("Trial", 1, 2)
    assert placed[(1, 1)] == ("1", 1, 1) and placed[(1, 2)] == ("2", 1, 1)
    assert placed[(2, 0)] == ("g", 1, 1)


# --------------------------------------------------------------------------- output


def render(el: Element, found: Read) -> str:
    status = Status.NEEDS_REVIEW if found.asks else Status.ACCEPTED
    fix = Fix(
        element_id=el.id, kind=Kind.TABLE, status=status, table=TableFix(grid=found.grid),
        checks=found.checks,
    )  # fmt: skip
    return render_html(title="Tables", lang="en", elements=[el], fixes=[fix], crops={})


def test_model_html_and_script_in_cells_are_escaped():
    hostile_cells = [
        ["<b>Name</b>", "Value"],
        ["<script>alert(1)</script>", '"><svg onload=alert(1)>'],
        ["x</td></tr></table><p>", "<img src=x onerror=alert(1)>"],
    ]
    hostile = answer(
        with_header_row(
            [
                *hostile_cells[:2],
                [
                    hostile_cells[2][0],
                    cell({"text": hostile_cells[2][1], "latex": r"\href{javascript:alert(1)}{x}"}),
                ],
            ]
        ),
        caption="<script>caption()</script>",
    )
    el = element(local(hostile_cells), caption="Table 1 <i>Speeds</i> & more")
    found = checked(hostile, el)
    assert found.asks  # the maths cell
    html = render(el, found)
    body = html[html.index("<main") :]
    for raw in ("<script", "<svg", "<img src=x", "<b>", "<i>", "</table><p>", "caption()",
                "javascript"):  # fmt: skip
        assert raw not in body, raw
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in body
    assert "&lt;img src=x onerror=alert(1)&gt;" in body  # the maths cell shows its text
    assert "Table 1 &lt;i&gt;Speeds&lt;/i&gt; &amp; more</caption>" in body
    failed = [c for c in static_checks(html) if not c.passed]
    assert failed == []


# --------------------------------------------------------------------------- recorded answers


RECORDED = sorted((Path(__file__).parent / "fixtures" / "tables").glob("*.json"))


@pytest.mark.parametrize("path", RECORDED, ids=lambda p: p.stem)
def test_recorded_answers(path):
    """Real rows of two models (2026-10-09) on crops of the authored LaTeX tables of the table
    benchmark, with a grid of the same PDF's words (each fixture says where it comes from): the
    checks find what they found then."""
    case = json.loads(path.read_text(encoding="utf-8"))
    answers = case["answers"]
    el = element(TableGrid.model_validate(case["local"]), caption=case["caption"])
    found = checked(answers.get("gpt-6.1-sol", answers.get("gpt-6-luna")), el)
    assert sorted(c.code or "" for c in found.checks if not c.passed) == case["expected"]["failed"]
    assert [c for c in static_checks(render(el, found)) if not c.passed] == []

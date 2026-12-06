"""Tables eval scorer: TEDS with the relabel hook, matching, headers, maths cells, text
fidelity, page assignment and the cluster bootstrap (offline, small hand-made tables)."""

from __future__ import annotations

from readablestem.core.types import TableCell, TableGrid
from readablestem.eval import tables as T

SPEEDS = (
    "<table><thead><tr><th scope='col'>Medium</th><th scope='col'>v (m/s)</th></tr></thead>"
    "<tbody><tr><td>Air</td><td>343</td></tr><tr><td>Water</td><td>1480</td></tr>"
    "<tr><td>Steel</td><td>5960</td></tr></tbody></table>"
)


def grid_cells(rows: list[list[str]], header_rows: int = 1) -> list[T.Cell]:
    return [
        T.Cell(row=r, col=c, text=text, header="col" if r < header_rows else None)
        for r, row in enumerate(rows)
        for c, text in enumerate(row)
    ]


GOLD = T.cells_from_html(SPEEDS)
SAME = grid_cells([["Medium", "v (m/s)"], ["Air", "343"], ["Water", "1480"], ["Steel", "5960"]])


# ---------------------------------------------------------------------------- cells


def test_a_pipeline_grid_becomes_cells_with_maths_text_from_mathml():
    grid = TableGrid(
        rows=2,
        cols=2,
        header_rows=1,
        cells=[
            TableCell(row=0, col=0, text="Quantity", header="col"),
            TableCell(row=0, col=1, text="Value", header="col"),
            TableCell(row=1, col=0, text="g", header="row"),
            TableCell(row=1, col=1, latex="9.8", mathml="<math><mn>9.8</mn></math>"),
        ],
    )
    cells = T.cells_from_grid(grid)
    assert [c.header for c in cells] == ["col", "col", "row", None]
    assert cells[3].text == "9.8" and cells[3].math


# ------------------------------------------------------------------------- matching


def gold(id_: str, cells: list[T.Cell], page: int = 0, layout: bool = False) -> T.GoldTable:
    return T.GoldTable(id=id_, doc="d", style="grid", page=page, cells=cells, is_layout=layout)


def pred(cells: list[T.Cell], page: int = 0, **kw) -> T.PredTable:
    return T.PredTable(doc="d", page=page, cells=cells, **kw)


KEY_TERMS = grid_cells([["accuracy", "ampere", "constant"], ["meter", "second", "slope"]], 0)


def test_a_missed_table_scores_zero_and_keeps_its_header_and_maths_denominators():
    rows, _, _ = T.score_documents([gold("g", GOLD)], [])
    (row,) = rows
    assert (row["teds"], row["header_exact"], row["column_header_exact"]) == (0.0, False, False)


# ------------------------------------------------------------- maths and fidelity


def test_text_fidelity_counts_misreads_drops_inventions_and_merges_once_each():
    assert T.cell_fidelity(SAME, GOLD)["errors"] == 0
    misread = [T.Cell(c.row, c.col, text="1430" if c.text == "1480" else c.text) for c in SAME]
    assert T.cell_fidelity(misread, GOLD)["errors"] == 1
    dropped = [c for c in SAME if c.text != "5960"]
    assert T.cell_fidelity(dropped, GOLD)["errors"] == 1
    merged = [c for c in SAME if c.text not in {"Water", "1480"}] + [
        T.Cell(2, 0, text="Water 1480")
    ]
    assert T.cell_fidelity(merged, GOLD)["errors"] == 2
    spaced = [T.Cell(c.row, c.col, text=c.text.replace("(m/s)", "( m / s )")) for c in SAME]
    assert T.cell_fidelity(spaced, GOLD)["errors"] == 0  # spaces are not text


def test_wrong_cells_in_a_table_nobody_is_asked_about_are_the_gate_number():
    misread = [
        T.Cell(c.row, c.col, text="1430" if c.text == "1480" else c.text, header=c.header)
        for c in SAME
    ]
    golds = [gold("g", GOLD)]
    accepted = T.summarize(
        *T.score_documents(golds, [pred(misread, review="none")])[:2], boot=False
    )
    asked = T.summarize(
        *T.score_documents(golds, [pred(misread, review="required")])[:2], boot=False
    )
    assert accepted["text_fidelity"]["wrong_cells_not_flagged"] == 1
    assert asked["text_fidelity"]["wrong_cells_not_flagged"] == 0
    assert asked["text_fidelity"]["wrong_cells"] == 1


# ------------------------------------------------------------------ notation in gold


def gold_of(html: str) -> list[T.Cell]:
    return T.cells_from_html(html)


def pred_of(texts: list[list[str]]) -> list[T.Cell]:
    return [T.Cell(row=r, col=c, text=t) for r, row in enumerate(texts) for c, t in enumerate(row)]

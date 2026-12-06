"""A table cell of words with formulas in it is written as its words and a `<math>` for each
formula.

`pipeline.table_cells` cuts the LaTeX the table step gives for a cell at its `\\text{}` runs;
`table_html` writes the pieces. Found on the real-world development set
(docs/eval-equation-round2.md):
"Muon (mu)", "Array of the Transverse Momenta (p_T) of the muons" were one `<math>` holding a "
"sentence.
"""

from __future__ import annotations

from latex2mathml.converter import convert

from readablestem.core.types import TableCell, TableGrid
from readablestem.pipeline.table_cells import Piece, cell_pieces
from readablestem.pipeline.table_html import render_table


def test_a_symbol_in_brackets_after_a_word_is_text_math_text():
    assert cell_pieces(r"\text{Muon (}\mu\text{)}") == [
        Piece("text", "Muon ("),
        Piece("math", r"\mu"),
        Piece("text", ")"),
    ]


def _cell(latex: str, text: str = "") -> TableCell:
    mathml = convert(latex, display="inline")
    return TableCell(row=1, col=0, text=text, latex=latex, mathml=mathml)


def _grid(cell: TableCell, header: bool = False) -> TableGrid:
    head = TableCell(row=0, col=0, text="Particle", header="col")
    if header:
        cell = cell.model_copy(update={"row": 0, "header": "col"})
        return TableGrid(
            rows=2, cols=1, cells=[cell, TableCell(row=1, col=0, text="x")], header_rows=1
        )
    return TableGrid(rows=2, cols=1, cells=[head, cell], header_rows=1)


def test_the_html_has_the_words_as_text_and_each_formula_as_math():
    html = render_table(_grid(_cell(r"\text{Muon (}\mu\text{)}", "Muon (μ)")), id_prefix="t")
    td = html.split("<td")[1]
    assert td.count("<math") == 1
    assert ">Muon (<math" in td and "</math>)</td>" in td
    assert "mtext" not in td

"""The maths of a table cell: layout finds it, the equation step reads it, the page writes it.

`layout._cell_maths` makes a cell that is one formula (by the glyphs, TeX-made PDFs only) an
inline equation of its table; `pipeline.table_math` puts what the equation step read into the
table step's cells that have no maths of their own when the page is written
(docs/tables.md, "Maths cells from glyphs"). Everything here is offline: small PDFs built in the
test, grids and fixes written by hand.
"""

from __future__ import annotations

import pymupdf
import pytest

from glyph_support import assert_every_glyph_accounted_for
from readablestem.config import Settings
from readablestem.core.budget import InMemorySpendGuard, JobBudget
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
from readablestem.models.fake import FakeVisionClient
from readablestem.pipeline import equation_step, figure_step, layout, run, table_math, table_step
from readablestem.pipeline.layout import (
    Layout,
    analyze,
)

# ------------------------------------------------------------------ the layout side


def cell_page(producer: str, *, italic_font: str = "heit") -> bytes:
    """A ruled table of three rows and two columns: words, a variable and a formula."""
    doc = pymupdf.open()
    doc.set_metadata({"producer": producer})
    page = doc.new_page(width=612, height=792)
    x = [100, 220, 340]
    y = [100, 130, 160, 190]
    for k in x:
        page.draw_line((k, y[0]), (k, y[-1]))
    for k in y:
        page.draw_line((x[0], k), (x[-1], k))
    rows = [("Quantity", "Symbol"), ("Mass", None), ("Period", None)]
    for r, (left, right) in enumerate(rows):
        page.insert_text((106, y[r] + 19), left, fontsize=11, fontname="helv")
        if right:
            page.insert_text((226, y[r] + 19), right, fontsize=11, fontname="helv")
    page.insert_text((226, y[1] + 19), "m", fontsize=11, fontname=italic_font)
    x0 = 226
    for text, font in (("T", "heit"), (" = 2", "helv"), ("p", "heit"), ("/", "helv")):
        page.insert_text((x0, y[2] + 19), text, fontsize=11, fontname=font)
        x0 += pymupdf.get_text_length(text, fontname=font, fontsize=11)
    page.insert_text((x0, y[2] + 19), "w", fontsize=11, fontname="heit")
    return doc.tobytes()


def tables_of(data: bytes):
    layout = analyze(data)
    return layout, [e for e in layout.elements if e.kind == Kind.TABLE and e.table]


def test_a_table_cell_that_is_a_formula_is_an_equation_of_the_table():
    layout, found = tables_of(cell_page("pdfTeX-1.40.25"))
    assert len(found) == 1
    table = found[0]
    by_id = {e.id: e for e in layout.elements}
    cells = {c.text: c for c in table.table.cells}
    ids = {text: c.equation_id for text, c in cells.items() if c.equation_id}
    assert set(ids) == {"m", "T = 2p/w"}  # the variable and the formula; words are not maths
    for equation_id in ids.values():
        child = by_id[equation_id]
        assert child.kind == Kind.EQUATION and child.display == "inline"
        assert child.parent_id == table.id
        assert child.owned_glyphs  # the formula's glyphs are the equation's...
        held = {(p, g) for p, a, z in child.owned_glyphs for g in range(a, z)}
        assert not held & {(p, g) for p, a, z in table.owned_glyphs for g in range(a, z)}  # ...only


def symbol_page(producer: str, marks: list[tuple[str, str]]) -> bytes:
    """A ruled table, a word column and a column of one glyph each: `marks` are (text, font)."""
    doc = pymupdf.open()
    doc.set_metadata({"producer": producer})
    page = doc.new_page(width=612, height=792)
    x = [100, 220, 340]
    y = [100 + 30 * k for k in range(len(marks) + 2)]
    for k in x:
        page.draw_line((k, y[0]), (k, y[-1]))
    for k in y:
        page.draw_line((x[0], k), (x[-1], k))
    page.insert_text((106, y[0] + 19), "Method", fontsize=11, fontname="helv")
    page.insert_text((226, y[0] + 19), "Seen", fontsize=11, fontname="helv")
    for r, (text, font) in enumerate(marks, start=1):
        page.insert_text((106, y[r] + 19), f"Row {r}", fontsize=11, fontname="helv")
        page.insert_text((226, y[r] + 19), text, fontsize=11, fontname=font)
    page.insert_text((106, y[-2] + 19), "Last", fontsize=11, fontname="helv")
    return doc.tobytes()


def cell_equation_texts(data: bytes) -> list[str]:
    layout, found = tables_of(data)
    by_id = {e.id: e for e in layout.elements}
    return [
        by_id[c.equation_id].text for t in found for c in t.table.cells if c.equation_id is not None
    ]


def test_a_cell_of_only_a_maths_symbol_glyph_is_an_equation():
    """A lone `\\checkmark` or `\\times` (a maths symbol font) has no run of its own: the cell
    is the formula. "Symbol" is the PDF base-14 maths symbol face."""
    texts = cell_equation_texts(
        symbol_page("pdfTeX-1.40.25", [("\N{MULTIPLICATION SIGN}", "symb"), ("±", "symb")])
    )
    assert sorted(texts) == ["±", "\N{MULTIPLICATION SIGN}"]


# ------------------------------------------------------------------ the page side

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


# ------------------------------------------------------------------ in the run


def png() -> bytes:
    pixmap = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 40, 20), False)
    pixmap.set_rect(pixmap.irect, (30, 30, 30))
    return pixmap.tobytes("png")


@pytest.fixture
def steps(monkeypatch) -> list[str]:
    """The ids the equation step is asked about; layout hands over a table with a cell formula."""
    asked: list[str] = []

    def transcribe(element, png, *, client, settings, context_text=None, **_) -> Fix:
        asked.append(element.id)
        return equation_fix().model_copy(update={"element_id": element.id})

    def rebuild(element, png, *, client, settings, context_text=None) -> Fix:
        return table_fix(model_grid())

    document = Layout(
        elements=[table(local_cells()), cell_equation()],
        page_count=1,
        pages=[0],
        title="T",
        lang="en",
    )
    monkeypatch.setattr(layout, "analyze", lambda pdf, *, pages=None, max_pages=None, **_: document)
    monkeypatch.setattr(layout, "crop", lambda pdf, element, **kw: png())
    monkeypatch.setattr(equation_step, "transcribe", transcribe)
    monkeypatch.setattr(figure_step, "describe", lambda *a, **k: None)
    monkeypatch.setattr(table_step, "rebuild", rebuild)
    return asked


def convert(pdf: bytes = b"%PDF-", **flags):
    budget = JobBudget(guard=InMemorySpendGuard(cap_usd=1.0), max_usd=1.0, max_calls=100)
    return run.convert_pdf(
        pdf,
        settings=Settings(_env_file=None, **flags),  # type: ignore[call-arg]
        client=FakeVisionClient(budget=budget),
    )


def test_a_table_kept_as_its_picture_holds_the_glyphs_of_its_cell_formulas():
    """With the tables feature off a table is its picture and nothing writes its cell equations:
    they are dropped, and the table holds their glyphs, so no glyph is on no record."""
    pdf = cell_page("pdfTeX-1.40.25")
    assert any(e.parent_id for e in analyze(pdf).elements)  # (layout makes the cell equations)
    result = convert(pdf, feature_tables=False).result
    assert not any(e.parent_id for e in result.elements)
    assert_every_glyph_accounted_for(result.elements, result.page_glyphs)
    [table] = [e for e in result.elements if e.kind == Kind.TABLE]
    assert sum(stop - first for _, first, stop in table.owned_glyphs) == 31


# ------------------------------------------------------------------ settle


def settled(fixes: list[Fix], elements: list[Element] | None = None):
    elements = elements or [table(local_cells()), cell_equation()]
    return table_math.settle(elements, {f.element_id: f for f in fixes})


def test_a_table_reading_that_differs_from_the_equations_makes_the_equation_a_decision():
    own = TableCell(row=1, col=0, text="m", latex="\\mu", mathml=MATHML)
    _, fixes = settled([table_fix(model_grid(own)), equation_fix(latex="m")])
    flagged = fixes["p1-e2"]
    assert flagged.review == "required" and flagged.status is Status.NEEDS_REVIEW
    assert any(c.code == "differs_from_table_reading" and not c.passed for c in flagged.checks)

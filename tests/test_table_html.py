"""pipeline.table_html: accessible <table> markup from a TableGrid (W3C WAI tables tutorial).

Covers the patterns the tutorial names (one header row, two-level headers, row headers,
irregular headers with row groups, multi-level headers with headers/id), maths cells,
escaping of untrusted text and MathML, best-effort output for broken grids (always a
rectangular table), and axe-core on the result in Chromium (browser marker).
"""

from __future__ import annotations

from html.parser import HTMLParser

import pytest
from latex2mathml.converter import convert

from readablestem.core.types import (
    TableCell,
    TableGrid,
)
from readablestem.pipeline import html_checks
from readablestem.pipeline.table_html import needs_header_ids, render_table


def c(row: int, col: int, text: str = "", **kw) -> TableCell:
    return TableCell(row=row, col=col, text=text, **kw)


def simple_grid(caption: str | None = "Table 1 Free fall.") -> TableGrid:
    return TableGrid(
        rows=3,
        cols=2,
        cells=[
            c(0, 0, "Time (s)", header="col"),
            c(0, 1, "Speed (m/s)", header="col"),
            c(1, 0, "0"),
            c(1, 1, "0.0"),
            c(2, 0, "1"),
            c(2, 1, "9.8"),
        ],
        header_rows=1,
        caption=caption,
    )


def two_level_grid() -> TableGrid:
    """The tutorial's two-tier headers: groups over sub-columns, an empty corner."""
    return TableGrid(
        rows=4,
        cols=5,
        cells=[
            c(0, 0, row_span=2),
            c(0, 1, "Mars", header="col", col_span=2),
            c(0, 3, "Venus", header="col", col_span=2),
            c(1, 1, "Produced", header="col"),
            c(1, 2, "Sold", header="col"),
            c(1, 3, "Produced", header="col"),
            c(1, 4, "Sold", header="col"),
            c(2, 0, "Teddy bears", header="row"),
            c(2, 1, "50,000"),
            c(2, 2, "30,000"),
            c(2, 3, "100,000"),
            c(2, 4, "80,000"),
            c(3, 0, "Board games", header="row"),
            c(3, 1, "10,000"),
            c(3, 2, "5,000"),
            c(3, 3, "12,000"),
            c(3, 4, "9,000"),
        ],
        header_rows=2,
        header_cols=1,
        caption="Table 2 Toy sales.",
    )


def row_header_grid() -> TableGrid:
    """Column headers and row headers (the tutorial's "two headers")."""
    return TableGrid(
        rows=3,
        cols=3,
        cells=[
            c(0, 0),
            c(0, 1, "Mass (kg)", header="col"),
            c(0, 2, "Speed (m/s)", header="col"),
            c(1, 0, "Cart A", header="row"),
            c(1, 1, "2"),
            c(1, 2, "3"),
            c(2, 0, "Cart B", header="row"),
            c(2, 1, "4"),
            c(2, 2, "1.5"),
        ],
        header_rows=1,
        header_cols=1,
    )


def label_value_grid() -> TableGrid:
    """Row headers only, no header row: a label/value table."""
    return TableGrid(
        rows=3,
        cols=2,
        cells=[
            c(0, 0, "Mass", header="row"),
            c(0, 1, "2 kg"),
            c(1, 0, "Speed", header="row"),
            c(1, 1, "3 m/s"),
            c(2, 0, "Energy", header="row"),
            c(2, 1, "9 J"),
        ],
        header_cols=1,
    )


def spans_grid() -> TableGrid:
    """A row header spanning two rows, and a data cell spanning two columns."""
    return TableGrid(
        rows=4,
        cols=3,
        cells=[
            c(0, 0, "Planet", header="col"),
            c(0, 1, "Quantity", header="col"),
            c(0, 2, "Value", header="col"),
            c(1, 0, "Earth", header="row", row_span=2),
            c(1, 1, "g", header="row"),
            c(1, 2, "9.8 m/s\u00b2"),
            c(2, 1, "Radius", header="row"),
            c(2, 2, "6371 km"),
            c(3, 0, "Unknown", header="row"),
            c(3, 1, "not measured", col_span=2),
        ],
        header_rows=1,
        header_cols=2,
    )


def maths_cell(row: int, col: int, text: str, latex: str) -> TableCell:
    return c(row, col, text, latex=latex, mathml=convert(latex))


def maths_grid() -> TableGrid:
    return TableGrid(
        rows=3,
        cols=2,
        cells=[
            c(0, 0, "Quantity", header="col"),
            c(0, 1, "Formula", header="col"),
            c(1, 0, "Kinetic energy", header="row"),
            maths_cell(1, 1, "KE = 1/2 mv2", r"\frac{1}{2}mv^2"),
            c(2, 0, "Momentum", header="row"),
            maths_cell(2, 1, "p = mv", r"\mathbf{p}=m\mathbf{v}"),
        ],
        header_rows=1,
        header_cols=1,
    )


def side_by_side_grid() -> TableGrid:
    """Two label/value tables next to each other: the second labels sit after data."""
    return TableGrid(
        rows=3,
        cols=4,
        cells=[
            c(0, 0, "Quantity", header="col"),
            c(0, 1, "Value", header="col"),
            c(0, 2, "Quantity", header="col"),
            c(0, 3, "Value", header="col"),
            c(1, 0, "Mass", header="row"),
            c(1, 1, "2 kg"),
            c(1, 2, "Speed", header="row"),
            c(1, 3, "3 m/s"),
            c(2, 0, "Force", header="row"),
            c(2, 1, "6 N"),
            c(2, 2, "Time", header="row"),
            c(2, 3, "2 s"),
        ],
        header_rows=1,
        header_cols=1,
    )


def sections_grid() -> TableGrid:
    """Section headings across the full width split the body (irregular headers)."""
    return TableGrid(
        rows=5,
        cols=2,
        cells=[
            c(0, 0, "Quantity", header="col"),
            c(0, 1, "Unit", header="col"),
            c(1, 0, "Base units", header="row", col_span=2),
            c(2, 0, "length"),
            c(2, 1, "m"),
            c(3, 0, "Derived units", header="row", col_span=2),
            c(4, 0, "force"),
            c(4, 1, "N"),
        ],
        header_rows=1,
    )


def mismatched_grid() -> TableGrid:
    """Two header rows whose spans do not nest: the second-level header straddles the
    first level's groups, so scope cannot say which group a column belongs to."""
    return TableGrid(
        rows=3,
        cols=4,
        cells=[
            c(0, 0, "Before", header="col", col_span=2),
            c(0, 2, "After", header="col", col_span=2),
            c(1, 0, "x", header="col"),
            c(1, 1, "y (both)", header="col", col_span=2),
            c(1, 3, "z", header="col"),
            c(2, 0, "1"),
            c(2, 1, "2"),
            c(2, 2, "3"),
            c(2, 3, "4"),
        ],
        header_rows=2,
    )


def maths_header_grid() -> TableGrid:
    """A column header that is only maths (g in m/s^2), as the model writes it."""
    return TableGrid(
        rows=2,
        cols=2,
        cells=[
            c(0, 0, "Time (s)", header="col"),
            maths_cell(0, 1, "g (m/s^2)", r"g\ (\text{m/s}^2)").model_copy(
                update={"header": "col"}
            ),
            c(1, 0, "0.319"),
            c(1, 1, "9.83"),
        ],
        header_rows=1,
    )


ALL_GRIDS = {
    "simple": simple_grid,
    "maths_header": maths_header_grid,
    "two_level": two_level_grid,
    "row_headers": row_header_grid,
    "label_value": label_value_grid,
    "spans": spans_grid,
    "maths": maths_grid,
    "side_by_side": side_by_side_grid,
    "sections": sections_grid,
    "mismatched": mismatched_grid,
}


# --------------------------------------------------------------------------- a minimal HTML model


class _Table(HTMLParser):
    """Rows of (tag, attrs, text) per row group, as a browser's table model sees them."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.groups: list[tuple[str, list[list[dict]]]] = []
        self.caption: str | None = None
        self.colgroups: list[int] = []
        self.tags: list[str] = []
        self._cell: dict | None = None
        self._in_caption = False

    def handle_starttag(self, tag, attrs):
        self.tags.append(tag)
        attrs = dict(attrs)
        if tag in ("thead", "tbody"):
            self.groups.append((tag, []))
        elif tag == "tr":
            if not self.groups:
                self.groups.append(("tbody", []))
            self.groups[-1][1].append([])
        elif tag in ("td", "th"):
            self._cell = {"tag": tag, "attrs": attrs, "text": ""}
            self.groups[-1][1][-1].append(self._cell)
        elif tag == "caption":
            self._in_caption, self.caption = True, ""
        elif tag == "colgroup":
            self.colgroups.append(int(attrs.get("span") or 1))

    def handle_endtag(self, tag):
        if tag in ("td", "th"):
            self._cell = None
        elif tag == "caption":
            self._in_caption = False

    def handle_data(self, data):
        if self._cell is not None:
            self._cell["text"] += data
        elif self._in_caption:
            self.caption = (self.caption or "") + data

    def slots(self) -> list[list[dict]]:
        """The grid every row group makes (rowspans stay inside their group); asserts no
        slot is covered twice and every row has the same width."""
        grid: list[list[dict]] = []
        for _, rows in self.groups:
            taken: dict[tuple[int, int], dict] = {}
            for r, row in enumerate(rows):
                col = 0
                for cell in row:
                    while (r, col) in taken:
                        col += 1
                    rowspan = int(cell["attrs"].get("rowspan", 1))
                    colspan = int(cell["attrs"].get("colspan", 1))
                    assert r + rowspan <= len(rows), "rowspan leaves its row group"
                    for dr in range(rowspan):
                        for dc in range(colspan):
                            assert (r + dr, col + dc) not in taken, "slot covered twice"
                            taken[(r + dr, col + dc)] = cell
                    col += colspan
            width = max((cc for _, cc in taken), default=-1) + 1
            for r in range(len(rows)):
                grid.append([taken.get((r, cc), {}) for cc in range(width)])
        return grid


def parse(html: str) -> _Table:
    table = _Table()
    table.feed(html)
    return table


def cells_named(table: _Table) -> dict[str, dict]:
    return {cell["text"]: cell for _, rows in table.groups for row in rows for cell in row}


def assert_rectangular(html: str, rows: int, cols: int) -> None:
    grid = parse(html).slots()
    assert len(grid) == rows
    assert all(len(row) == cols and all(row) for row in grid), grid


# --------------------------------------------------------------------------- the patterns


def test_one_header_row_is_a_thead_with_column_scopes():
    html = render_table(simple_grid(), id_prefix="p1-e3")
    assert html.startswith('<table><caption id="p1-e3-caption">Table 1 Free fall.</caption>')
    assert '<thead><tr><th scope="col">Time (s)</th><th scope="col">Speed (m/s)</th>' in html
    assert "<tbody><tr><td>0</td><td>0.0</td></tr>" in html
    assert "headers=" not in html and " id=" not in html.removeprefix("<table><caption id")
    assert_rectangular(html, 3, 2)


def test_two_level_headers_use_column_groups():
    html = render_table(two_level_grid(), id_prefix="p1-e3")
    table = parse(html)
    assert table.colgroups == [1, 2, 2]
    named = cells_named(table)
    assert named["Mars"]["attrs"] == {"scope": "colgroup", "colspan": "2"}
    assert named["Produced"]["attrs"] == {"scope": "col"}
    assert named["Teddy bears"]["attrs"] == {"scope": "row"}
    assert '<td rowspan="2"></td>' in html  # the empty corner is not a header
    assert [tag for tag, _ in table.groups] == ["thead", "tbody"]
    assert len(table.groups[0][1]) == 2  # both header rows in <thead>
    assert not needs_header_ids(two_level_grid())
    assert_rectangular(html, 4, 5)


def test_row_headers_have_row_scope():
    html = render_table(row_header_grid(), id_prefix="t1")
    named = cells_named(parse(html))
    assert named["Cart A"]["tag"] == "th" and named["Cart A"]["attrs"] == {"scope": "row"}
    assert named["Mass (kg)"]["attrs"] == {"scope": "col"}
    assert named["2"]["tag"] == "td"
    assert html.count("<td></td>") == 1  # the corner
    assert_rectangular(html, 3, 3)


def test_spans_are_written_and_cover_the_grid():
    html = render_table(spans_grid(), id_prefix="t1")
    named = cells_named(parse(html))
    assert named["Earth"]["attrs"] == {"scope": "row", "rowspan": "2"}
    assert named["not measured"]["attrs"] == {"colspan": "2"}
    assert "9.8 m/s\u00b2" in html
    assert not needs_header_ids(spans_grid())
    assert_rectangular(html, 4, 3)


def test_maths_cells_are_sanitised_mathml():
    html = render_table(maths_grid(), id_prefix="t1")
    assert html.count('<math display="inline">') == 2
    assert "<mfrac><mrow><mn>1</mn></mrow><mrow><mn>2</mn></mrow></mfrac>" in html
    assert "<mi>\U0001d429</mi>" in html  # bold p, as latex2mathml writes it
    assert "KE = 1/2 mv2" not in html  # the text layer is only the fallback
    block = render_table(maths_grid(), id_prefix="t1", math_display="block")
    assert block.count('<math display="block">') == 2


def test_mathml_attributes_outside_the_allowlist_are_dropped():
    mathml = (
        '<math xmlns="http://www.w3.org/1998/Math/MathML"><mi href="javascript:alert(1)" '
        'onclick="alert(1)" style="color:red" mathvariant="bold">v</mi></math>'
    )
    html = render_table(TableGrid(rows=1, cols=1, cells=[c(0, 0, mathml=mathml)]), id_prefix="t")
    # The one allowed attribute, mathvariant, is written as the bold code point (Chromium
    # does not draw the attribute); every other attribute is dropped.
    assert "<mi>\U0001d42f</mi>" in html and "mathvariant" not in html
    for bad in ("href", "onclick", "style", "javascript"):
        assert bad not in html


@pytest.mark.parametrize(
    "text",
    [
        "<script>alert(1)</script>",
        '"><img src=x onerror=alert(1)>',
        "a & b < c > d",
        "<math><mi>x</mi></math>",
        "\x00\x08control",
    ],
)
def test_cell_and_caption_text_is_escaped(text):
    grid = TableGrid(
        rows=2,
        cols=1,
        cells=[c(0, 0, text, header="col"), c(1, 0, text)],
        header_rows=1,
        caption=text,
    )
    html = render_table(grid, id_prefix="t1")
    assert "<script" not in html and "<img" not in html and "<mi>" not in html
    assert "\x00" not in html and "\x08" not in html
    table = parse(html)
    expected = " ".join(text.replace("\x00", "").replace("\x08", "").split())
    assert table.caption == expected
    assert [cell["text"] for _, rows in table.groups for row in rows for cell in row] == [
        text.replace("\x00", "").replace("\x08", "")
    ] * 2


# --------------------------------------------------------------------------- browser


def page(tables: list[str]) -> str:
    body = "\n".join(f"<h2>Example {i}</h2>\n{t}" for i, t in enumerate(tables, start=1))
    return (
        '<!doctype html>\n<html lang="en"><head><meta charset="utf-8">'
        "<title>Tables</title></head><body><main><h1>Tables</h1>\n"
        f"{body}\n</main></body></html>"
    )


@pytest.mark.browser
def test_axe_finds_no_problems_in_any_pattern():
    pytest.importorskip("playwright.sync_api")
    tables = [render_table(make(), id_prefix=f"t-{name}") for name, make in ALL_GRIDS.items()]
    checks = html_checks.axe_checks(page(tables))
    if checks == [html_checks.AXE_SKIPPED]:
        pytest.skip("Chromium for Playwright is not installed")
    assert checks == [html_checks.Check(name="axe", passed=True)]


def test_a_reader_tables_caption_keeps_its_maths_as_mathml_and_its_speech_as_the_name():
    """A formula in the page reader's table caption is written as MathML in the `<caption>`
    (not as its spoken letters), and the spoken caption names the table for a screen reader.
    Words printing a character a maths caption cannot carry (`~5 kg`) keep the spoken caption."""
    from readablestem.pipeline import page_reader_build
    from readablestem.pipeline.page_reader_answer import parse_answer

    def caption_of(caption: str) -> tuple[str, str]:
        answer = parse_answer(
            f"<page_html><table><caption>{caption}</caption>"
            "<tr><th>a</th><th>b</th></tr><tr><td>1</td><td>2</td></tr></table>"
            "</page_html><page_report>{}</page_report>"
        )
        built = page_reader_build.build_page(
            0,
            [page_reader_build.Piece(answer, None)],  # type: ignore[arg-type]
            box=(0.0, 0.0, 612.0, 792.0),
            png=None,
            model="m",
        )
        assert built is not None
        grid = next(f.table.grid for f in built.fixes.values() if f.table)
        html = render_table(grid, id_prefix="t1")
        return html, html.split("<caption", 1)[1].split("</caption>", 1)[0]

    html, caption = caption_of("Table 1: mass in \\(\\mathrm{GeV}/c^2\\)")
    assert "<math" in caption and "Table 1: mass in" in caption
    assert 'aria-label="Table 1: mass in G e V' in html.replace("  ", " ")
    assert "~5 kg" in caption_of("Table 2: \\(k\\) for ~5 kg")[1]


def test_a_reader_tables_spans_are_kept_and_a_note_after_a_rowspan_lands_on_its_own_cell():
    """A header colspan and a rowspan reach the grid; the cell after the rowspan is in the
    column the grid gives it, so its note is on it and not on the table."""
    from readablestem.pipeline import page_reader_build
    from readablestem.pipeline.page_reader_answer import parse_answer

    answer = parse_answer(
        "<page_html><table>"
        '<tr><th colspan="2">Group</th><th>C</th></tr>'
        '<tr><td rowspan="2">a</td><td>b</td><td>c</td></tr>'
        '<tr><td>d <span class="tn" data-kind="look">circled</span></td><td>e</td></tr>'
        "</table></page_html><page_report>{}</page_report>"
    )
    built = page_reader_build.build_page(
        0,
        [page_reader_build.Piece(answer, None)],  # type: ignore[arg-type]
        box=(0.0, 0.0, 612.0, 792.0),
        png=None,
        model="m",
    )
    assert built is not None
    element = next(e for e in built.elements if e.kind.value == "table")
    grid = built.fixes[element.id].table.grid
    assert (grid.rows, grid.cols) == (3, 3)
    by_place = {(c.row, c.col): c for c in grid.cells}
    assert (by_place[0, 0].col_span, by_place[1, 0].row_span) == (2, 2)
    assert by_place[2, 1].text == "d" and [n.text for n in by_place[2, 1].notes] == ["circled"]
    assert not element.notes  # (none of the cell's notes fell to the table)
    html = render_table(grid, id_prefix="t1")
    assert 'colspan="2"' in html and 'rowspan="2"' in html

    # A span that overshoots is cut to the table's own width and rows: a huge one builds at
    # once, and `colspan="100"` (a habit for "all the way across") spans the table's columns,
    # keeping the table and adding no empty ones.
    wide = parse_answer(
        "<page_html><table>"
        '<tr><th colspan="100">Group</th></tr>'
        "<tr><td>a</td><td>b</td></tr>"
        '<tr><td rowspan="1000">c</td><td>d</td></tr>'
        "</table></page_html><page_report>{}</page_report>"
    )
    built = page_reader_build.build_page(
        0,
        [page_reader_build.Piece(wide, None)],  # type: ignore[arg-type]
        box=(0.0, 0.0, 612.0, 792.0),
        png=None,
        model="m",
    )
    assert built is not None
    element = next(e for e in built.elements if e.kind.value == "table")
    grid = built.fixes[element.id].table.grid
    assert grid is not None and (grid.rows, grid.cols) == (3, 2)
    by_place = {(c.row, c.col): c for c in grid.cells}
    assert by_place[0, 0].col_span == 2 and by_place[2, 0].row_span == 1
    assert by_place[2, 0].col_span == 1 and by_place[2, 1].text == "d"

    # With no row of single cells, two rows whose stated spans agree give the width: two headers
    # three wide over three cells two wide is six columns, and each cell keeps its header.
    paired = parse_answer(
        "<page_html><table>"
        '<tr><th colspan="3">P</th><th colspan="3">Q</th></tr>'
        '<tr><td colspan="2">a</td><td colspan="2">b</td><td colspan="2">c</td></tr>'
        "</table></page_html><page_report>{}</page_report>"
    )
    built = page_reader_build.build_page(
        0,
        [page_reader_build.Piece(paired, None)],  # type: ignore[arg-type]
        box=(0.0, 0.0, 612.0, 792.0),
        png=None,
        model="m",
    )
    assert built is not None
    grid = next(f.table.grid for f in built.fixes.values() if f.table)
    assert grid is not None and (grid.rows, grid.cols) == (2, 6)
    by_place = {(c.row, c.col): c for c in grid.cells}
    assert by_place[0, 3].col_span == 3 and by_place[1, 4].text == "c"

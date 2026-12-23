"""pipeline.tables, structure fixes (docs/tables.md, "Known misses"): the rest of an unruled
table on the next page, a sparse table with text in one column, booktabs columns without the
model file, and maths in cells.

Pages are generated with PyMuPDF, like tests/test_tables_detect.py.
"""

from __future__ import annotations

import pymupdf
import pytest

from readablestem.core.types import Kind
from readablestem.pipeline import tables
from readablestem.pipeline.layout import analyze
from test_tables_detect import no_model, pdf, write  # noqa: F401

# ------------------------------------------------- the rest of an unruled table, next page


UNRULED_X = [72, 140, 310, 380]
UNRULED_HEAD = ["Length (m)", "Phenomenon", "Mass (kg)", "Phenomenon"]


def unruled_row(page: pymupdf.Page, y: float, cells: list[str]) -> None:
    for x, text in zip(UNRULED_X, cells, strict=True):
        if text:
            write(page, x, y, text)


def unruled_first_page(page: pymupdf.Page) -> None:
    write(page, 72, 650, "Table 1.3 Orders of magnitude")
    unruled_row(page, 680, UNRULED_HEAD)
    unruled_row(page, 700, ["10^-9", "Diameter of a proton", "10^-30", "Mass of an electron"])
    unruled_row(page, 720, ["10^-2", "Size of a bacterium", "10^-3", "Mass of a mosquito"])
    last = ["10^26", "Distance to the edge of the known", "10^53"]
    unruled_row(page, 740, [*last, "Mass of known universe (current upper"])


def table_texts(element) -> list[list[str]]:
    rows: dict[int, list[str]] = {}
    for c in sorted(element.table.cells, key=lambda c: (c.row, c.col)):
        rows.setdefault(c.row, []).append(c.text)
    return list(rows.values())


def test_the_split_row_of_an_unruled_table_is_joined_across_the_page_break():
    def second(page):
        unruled_row(page, 90, UNRULED_HEAD)  # the header repeated
        unruled_row(page, 110, ["", "universe", "", "limit)"])
        write(page, 72, 170, "The next paragraph goes on with the discussion of the values above.")

    result = analyze(pdf(unruled_first_page, second))
    found = [e for e in result.elements if e.kind == Kind.TABLE]
    assert [e.page for e in found] == [0]  # nothing is left of the second page's part
    assert table_texts(found[0])[-1] == [
        "10^26", "Distance to the edge of the known universe", "10^53",
        "Mass of known universe (current upper limit)",
    ]  # fmt: skip
    assert tables.REASON_ROW_SPLIT in found[0].reasons
    paragraphs = [e.text for e in result.elements if e.page == 1 and e.kind == Kind.PARAGRAPH]
    assert paragraphs == ["The next paragraph goes on with the discussion of the values above."]


def test_a_line_that_only_looks_like_the_header_is_not_a_continued_table():
    def second(page):
        unruled_row(page, 90, ["Length (m)", "Phenomenon", "Mass (kg)", "Notes"])  # not repeated
        unruled_row(page, 110, ["", "universe", "", "limit)"])

    result = analyze(pdf(unruled_first_page, second))
    assert [e.page for e in result.elements if e.kind == Kind.TABLE] == [0]
    assert not any(tables.REASON_ROW_SPLIT in e.reasons for e in result.elements)


# ------------------------------------------------------ a sparse table, text in one column


def rule(page: pymupdf.Page, y: float, width: float = 0.8) -> None:
    page.draw_line((72, y), (480, y), width=width)


def sparse_page(body_x: float, items: list[str], *, caption: bool = False):
    def fill(page):
        if caption:
            write(page, 72, 90, "Table 2 Planned exercises")
        rule(page, 100, 1.2)
        for x, text in zip([80, 220, 360], ["Exercise", "Hours", "Notes"], strict=True):
            write(page, x, 116, text)
        rule(page, 124)
        for i, text in enumerate(items):
            write(page, body_x, 142 + 18 * i, text)
        rule(page, 142 + 18 * (len(items) - 1) + 10, 1.2)
        write(page, 72, 300, "The exercises above are done in order.")

    return fill


ITEMS = ["Measure the period", "Plot the data", "Fit a line", "Report the result"]


@pytest.fixture
def no_detector(monkeypatch):
    """The layout model proposes nothing: the page's own rules are the only evidence."""
    monkeypatch.setattr(tables, "propose", lambda page, budget=None: [])


def grid_rows(element) -> list[list[str]]:
    return table_texts(element)


@pytest.mark.parametrize(("body_x", "filled"), [(80, 0), (220, 1), (360, 2)])
def test_a_booktabs_table_with_text_in_one_column_is_kept(no_detector, body_x, filled):
    result = analyze(pdf(sparse_page(body_x, ITEMS)))
    found = [e for e in result.elements if e.kind == Kind.TABLE]
    assert len(found) == 1
    rows = grid_rows(found[0])
    assert rows[0] == ["Exercise", "Hours", "Notes"]
    assert [row[filled] for row in rows[1:]] == ITEMS
    assert found[0].table.header_rows == 1
    assert [e.text for e in result.elements if e.kind == Kind.PARAGRAPH] == [
        "The exercises above are done in order."
    ]


def test_the_row_over_a_tables_only_inner_rule_is_its_header_even_when_it_holds_numbers():
    # Years, as any value, kept the first row from being read as a header; the rule says it is.
    def fill(page):
        rows = [["Region", "2019", "2020"], ["North", "14", "15"], ["South", "21", "19"]]
        for r, cells in enumerate([*rows, ["East", "8", "11"], ["West", "12", "13"]]):
            for c, text in enumerate(cells):
                write(page, 90 + 130 * c, 142 + 18 * r + (4 if r else 0), text)
        for y, width in ((128, 1.2), (149, 0.6), (225, 1.2)):
            rule(page, y, width)

    [table] = [e for e in analyze(pdf(fill)).elements if e.kind == Kind.TABLE]
    assert table.table.header_rows == 1


def test_an_unruled_table_whose_header_label_runs_over_several_columns_is_kept():
    # The label crosses the white strips between the columns; the rows under it show them.
    def fill(page):
        write(page, 90, 120, "Station and mean, spread, low")
        write(page, 330, 120, "High")
        for r in range(8):
            for c in range(5):
                write(page, 90 + 60 * c, 135 + 15 * r, f"{r}.{c}{r}" if c else f"s{r + 1}")
        write(page, 72, 320, "The values above agree with those of the earlier study.")

    [table] = [e for e in analyze(pdf(fill)).elements if e.kind == Kind.TABLE]
    assert (table.table.rows, table.table.cols, table.table.header_rows) == (9, 5, 1)


def test_a_framed_note_with_a_title_and_text_is_not_a_sparse_table(no_detector):
    def note(page):
        rule(page, 100, 1.2)
        write(page, 80, 116, "Note")
        rule(page, 124)
        write(page, 80, 142, "Keep the cart on the track while it rolls down the ramp so")
        write(page, 80, 160, "that the photogate sees it pass at its full speed each time.")
        rule(page, 172, 1.2)

    result = analyze(pdf(note))
    assert not [e for e in result.elements if e.kind == Kind.TABLE]

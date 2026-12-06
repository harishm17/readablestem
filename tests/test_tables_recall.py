"""pipeline.tables, recall on real documents (docs/tables.md, "Recall on real documents"):
what a detector tuned on lab manuals missed in lecture notes, papers and tutorials.

Pages are generated with PyMuPDF, like tests/test_tables_detect.py; the real-document
pages are extracts of the CC BY set in data/real-tables.
"""

from __future__ import annotations

from pathlib import Path

import pymupdf

from readablestem.core.types import Kind
from readablestem.pipeline.layout import analyze
from test_tables_detect import PENDULUM, PROSE, grid_table, no_model, pdf, write  # noqa: F401

REAL = Path(__file__).parent.parent / "data" / "real-tables"


def data_tables(data: bytes):
    return [
        e
        for e in analyze(data).elements
        if e.kind == Kind.TABLE and (e.table is None or e.table.is_data)
    ]


# ------------------------------------------------- the real-document set, table by table


def one_page(file: str, page: int) -> bytes:
    with pymupdf.open(REAL / file) as source:
        one = pymupdf.open()
        one.insert_pdf(source, from_page=page, to_page=page)
        return one.tobytes()


# ------------------------------------------- text set in columns, with no rules and no proposal


def rows_of(element) -> list[list[str]]:
    grid = element.table
    out: list[list[str]] = [[""] * grid.cols for _ in range(grid.rows)]
    for cell in grid.cells:
        out[cell.row][cell.col] = cell.text
    return out


COLUMN_PROSE = (
    "The cart rolls down the ramp and the photogate records the time it takes to pass, "
    "so that each group has a list of times for every release height they try. After "
    "the first session the groups compare their times with the ones the model predicts "
    "and they write down how large the difference is and what could have caused it. "
    "Some groups noticed that the wheels slipped on the ramp and repeated the whole run, "
    "which gave them times that agreed with the model much better than the first set."
)


def two_text_columns(page):
    import textwrap

    for x in (72.0, 320.0):
        lines = textwrap.wrap(COLUMN_PROSE, 44)
        for k, text in enumerate(lines):
            page.insert_text((x, 120 + 13 * k), text, fontsize=10)


def test_two_columns_of_running_text_are_not_a_table():
    assert data_tables(pdf(two_text_columns)) == []


def test_numbered_equations_a_bibliography_and_algorithm_lines_are_not_tables():
    def equations(page):
        for k, eq in enumerate(["f(x) = a x + b", "g(x) = c x^2 + d", "h(x) = e x^3 + f"]):
            write(page, 150, 200 + 24 * k, eq)
            write(page, 520, 200 + 24 * k, f"({k + 1}.{k + 2})")

    def references(page):
        for k, ref in enumerate(
            [
                "A. Author, A first paper about a subject, Journal of Things 4 (2010).",
                "B. Writer, A second paper about another subject, Annals of Stuff 9 (2012).",
                "C. Person, A third paper on the same subject, Review of Matters 2 (2015).",
            ]
        ):
            write(page, 72, 200 + 24 * k, f"[{k + 1}]")
            write(page, 110, 200 + 24 * k, ref)

    def algorithm(page):
        for k, step in enumerate(["initialise the table", "for each row do", "stop when full"]):
            write(page, 72, 200 + 14 * k, f"{k + 1}:")
            write(page, 100, 200 + 14 * k, step)

    assert data_tables(pdf(equations, references, algorithm)) == []


def test_a_block_of_bare_numbers_is_a_matrix_not_a_table():
    def matrix(page):
        for r, row in enumerate([("1", "0", "3"), ("4", "5", "6"), ("7", "8", "9")]):
            for c, value in enumerate(row):
                write(page, 150 + 40 * c, 200 + 18 * r, value)

    assert data_tables(pdf(matrix)) == []


def test_an_unruled_table_with_a_header_of_words_over_numbers_is_a_table():
    def fill(page):
        for c, label in enumerate(["Height (m)", "Time (s)", "Speed (m/s)"]):
            write(page, 100 + 110 * c, 200, label)
        for r in range(1, 5):
            for c, value in enumerate([0.25 * r, 0.31 * r, 1.97 * r]):
                write(page, 100 + 110 * c, 200 + 16 * r, f"{value:.2f}")

    found = data_tables(pdf(fill))
    assert len(found) == 1 and len(rows_of(found[0])) == 5


# ------------------------------------------------------------ a table set sideways on a page


def test_a_table_set_sideways_on_an_upright_page_is_read_upright():
    # A `sidewaystable` printed without /Rotate: every line of the page is vertical, so the
    # detector, the rows and the columns all saw nothing (the page was never looked at).
    from readablestem.pipeline import layout

    data = one_page("2505.03022.pdf", 24)
    with pymupdf.open(stream=data) as check:
        assert check[0].rotation == 0
    [table] = data_tables(data)
    grid = table.table
    assert grid.caption == "Table 4: Summary of Balls"
    first = {c.text for c in grid.cells if c.row == 0}
    assert {"Dataset", "Ball", "Variable: X1", "Obs"} <= first
    assert "0.772" in {c.text for c in grid.cells}
    # The page is read turned: the box is in the turned frame (wide and short), as on a
    # page with /Rotate, and the picture of the table is upright.
    x0, y0, x1, y1 = table.bbox
    assert x1 - x0 > 2 * (y1 - y0)
    png = layout.crop(data, table)
    pixmap = pymupdf.Pixmap(png)
    assert pixmap.width > 2 * pixmap.height
    layout.release(data)


# ------------------------------------- captions in Roman numerals, and a caption's word for it


def test_a_long_caption_is_measured_from_its_nearest_line_and_stays_with_its_table():
    long = [
        "Table 1. Source parameters of the measured runs, with the mass of the ball",
        "and the length of the string that held it, the release angle and the",
        "number of swings that were timed for each of the three trials that",
        "were made on the first day of the session.",
    ]
    second = [
        "Table 2. Second run of the series, with a caption",
        "that goes on for a second line.",
    ]

    def fill(page):
        for i, line in enumerate(long):  # the first line is 41 pt from the table, the last 5
            write(page, 100, 207 + 12 * i, line, 10)
        grid_table(page, PENDULUM, y0=250)
        for i, line in enumerate(second):  # nearer the table above, whose caption is taken
            write(page, 100, 365 + 12 * i, line, 10)
        grid_table(page, PENDULUM, y0=392)

    first, other = data_tables(pdf(fill))
    assert first.caption == " ".join(long)
    assert other.caption == " ".join(second)

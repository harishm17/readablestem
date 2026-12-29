"""pipeline.tables: the detector's thread pin and quiet stdout, arbitration of proposed
boxes, the structure choice, filling cells with the PDF's words, and how layout claims
the tables it keeps (TABLE elements, captions, reading order, continued tables, rotated
pages, the probe in front of the detector).

Pages are generated with PyMuPDF. Arbitration is tested on proposals made here (no
detector); the layout tests run the real detector. The SLANet-plus model file is hidden
from this module (`no_model`) so results do not depend on whether a developer fetched
it; the tests that need it skip without it.
"""

from __future__ import annotations

import logging
from types import SimpleNamespace

import pymupdf
import pytest

from _table_models import reset_models
from readablestem.core.types import Kind, TableCell, TableGrid
from readablestem.pipeline import layout, table_model, tables
from readablestem.pipeline.layout import analyze, release
from readablestem.pipeline.layout.shared import REASON_CONTINUED
from readablestem.pipeline.tables import Proposal

BODY = 11.0


@pytest.fixture(autouse=True)
def no_model(tmp_path, monkeypatch):
    """No SLANet-plus file: grids come from the drawn rules or PyMuPDF (as in CI)."""
    monkeypatch.setenv(table_model.MODEL_DIR_ENV, str(tmp_path / "models"))
    reset_models()
    release()
    yield
    reset_models()
    release()


def pdf(*fills, width: float = 612, height: float = 792) -> bytes:
    doc = pymupdf.open()
    for fill in fills:
        fill(doc.new_page(width=width, height=height))
    return doc.tobytes()


def write(page: pymupdf.Page, x: float, y: float, text: str, size: float = BODY) -> None:
    page.insert_text((x, y), text, fontsize=size)


def grid_table(page: pymupdf.Page, rows: list[list[str]], *, x0=100.0, y0=150.0, widths=None,
               height=20.0, blank_rows: int = 0) -> tuple[float, float, float, float]:  # fmt: skip
    """A table ruled on every side of every cell, in display coordinates (on a page with
    /Rotate, drawn turned so that it reads upright); returns its box."""
    widths = widths or [90.0] * len(rows[0])
    turn = page.derotation_matrix
    xs = [x0]
    for w in widths:
        xs.append(xs[-1] + w)
    n = len(rows) + blank_rows
    ys = [y0 + i * height for i in range(n + 1)]
    for y in ys:
        page.draw_line(pymupdf.Point(xs[0], y) * turn, pymupdf.Point(xs[-1], y) * turn, width=0.6)
    for x in xs:
        page.draw_line(pymupdf.Point(x, ys[0]) * turn, pymupdf.Point(x, ys[-1]) * turn, width=0.6)
    for r, row in enumerate(rows):
        for c, text in enumerate(row):
            point = pymupdf.Point(xs[c] + 5, ys[r] + 14) * turn
            page.insert_text(point, text, fontsize=BODY, rotate=page.rotation)
    return xs[0], ys[0], xs[-1], ys[-1]


def view_of(data: bytes, number: int = 0) -> tables._PageView:
    doc = pymupdf.open(stream=data, filetype="pdf")
    page = doc[number]
    return tables._PageView.of(page, layout._page_rows(page), layout._page_paths(page))


def proposal(box) -> Proposal:
    return Proposal(tuple(float(v) for v in box), [])  # ty: ignore[invalid-argument-type]


PENDULUM = [
    ["Length", "Time", "Period"],
    ["0.20", "8.98", "0.898"],
    ["0.40", "12.69", "1.269"],
    ["0.60", "15.55", "1.555"],
]
PROSE = (
    "A cart rolls down a ramp and the photogate records the time it takes to pass.",
    "The table below lists what each group measured during the first session.",
)


# ---------------------------------------------------------------- arbitration


OUTLINES = "(outlines)"  # a cell whose formula is drawn, with no characters in the file


@pytest.mark.parametrize(
    "rows",
    [
        pytest.param(PENDULUM, id="plain"),
        pytest.param([*PENDULUM, ["", "", ""], ["", "", ""]], id="shaded blank rows"),
        pytest.param([[*row, ""] for row in [*PENDULUM, *PENDULUM[1:]]], id="shaded blank column"),
        pytest.param([[*PENDULUM[0][:2], OUTLINES], *PENDULUM[1:]], id="formula drawn as outlines"),
    ],
)
def test_a_ruled_numeric_table_is_kept(rows):
    # A schedule's or a form's shaded blank cells, as Word exports them: each is painted
    # whole and again, smaller, behind its paragraph. They were counted as a chart's bars, and
    # the glyphs of a formula with no text in the file (a book's header cell) as its marks.
    box = None

    def fill(page):
        nonlocal box
        for r, row in enumerate(rows):
            for c in (c for c, text in enumerate(row) if not text):
                x, y = 100 + 90 * c, 150 + 20 * r
                for shade in ((x, y, x + 90, y + 20), (x + 2.5, y + 1.5, x + 87.5, y + 12)):
                    page.draw_rect(pymupdf.Rect(shade), fill=(0.8, 0.85, 0.9), color=None)
            for c in (c for c, text in enumerate(row) if text == OUTLINES):
                for k in range(tables.CHART_MARKS + 1):
                    center = (106 + 90 * c + 6 * k, 160 + 20 * r)
                    page.draw_circle(center, 2.5, fill=(0, 0, 0), color=None)
        box = grid_table(page, [[text.replace(OUTLINES, "") for text in row] for row in rows])

    view = view_of(pdf(fill))
    judgement = tables.judge(proposal(box), view)
    assert judgement.verdict == tables.TABLE
    assert tables.REASON_RULED in judgement.reasons
    assert judgement.columns == 3 and judgement.column_rules == len(rows[0]) + 1


def test_a_table_drawn_with_filled_border_boxes_is_a_table_and_a_chart_stays_a_figure():
    # Word draws cell borders as thin filled rectangles, and a Word page paints them as one
    # drawing: it was read as the bars of a chart (SW37).
    def bordered(page):
        shape = page.new_shape()
        for r in range(5):
            shape.draw_rect(pymupdf.Rect(100, 150 + 22 * r - 0.5, 340, 150 + 22 * r + 0.5))
        for c in range(4):
            shape.draw_rect(pymupdf.Rect(100 + 80 * c - 0.5, 150, 100 + 80 * c + 0.5, 238))
        for r in range(5):  # and a small square at every crossing, which is not a bar
            for c in range(4):
                shape.draw_rect(
                    pymupdf.Rect(
                        100 + 80 * c - 0.25,
                        150 + 22 * r - 0.25,
                        100 + 80 * c + 0.25,
                        150 + 22 * r + 0.25,
                    )
                )
        shape.finish(fill=(0, 0, 0), color=None)
        shape.commit()
        for r in range(4):
            for c in range(3):
                write(page, 106 + 80 * c, 165 + 22 * r, f"R{r}C{c} {r * 3 + c}")

    def chart(page):
        write(page, 72, 100, "Rainfall by month, in millimetres.")
        for k, height in enumerate((40, 90, 65, 120)):
            page.draw_rect(
                pymupdf.Rect(120 + 50 * k, 400 - height, 150 + 50 * k, 400), fill=(0.2, 0.3, 0.8)
            )
        page.draw_line((110, 400), (330, 400), width=0.8)
        page.draw_line((110, 270), (110, 400), width=0.8)

    def scatter(page):
        # Square markers of the same size, none on a rule: still a plot.
        write(page, 72, 100, "Rainfall by month, in millimetres.")
        page.draw_line((110, 400), (330, 400), width=0.8)
        page.draw_line((110, 270), (110, 400), width=0.8)
        for k in range(14):
            x, y = 130 + 14 * k, 380 - 7 * ((k * 5) % 9)
            page.draw_rect(pymupdf.Rect(x, y, x + 0.5, y + 0.5), fill=(0, 0, 0), color=None)

    def gridlines(page):
        # Bars shorter than a step of the grid stand on a rule and between two rules, like the
        # shade of a cell, and the ticks and names round the plot keep to rows and columns.
        for k in range(5):
            page.draw_line((110, 400 - 30 * k), (350, 400 - 30 * k), width=0.5)
            page.draw_line((110 + 60 * k, 280), (110 + 60 * k, 400), width=0.5)
            write(page, 84, 404 - 30 * k, str(25 * k))
        for k in range(16):
            x, height = 113 + 15 * k, 8 + (k * 7) % 20
            page.draw_rect(pymupdf.Rect(x, 400 - height, x + 9, 400), fill=(0.2, 0.3, 0.8))
        for k, name in enumerate(("North", "South", "East", "West")):
            write(page, 125 + 60 * k, 414, name)

    def kinds(fill):
        return [e.kind for e in analyze(pdf(fill)).elements]

    plot = tables.judge(proposal((80, 276, 354, 418)), view_of(pdf(gridlines)))
    assert plot.verdict == "figure"
    assert kinds(bordered).count(Kind.TABLE) == 1
    assert Kind.FIGURE not in kinds(bordered)
    assert Kind.FIGURE in kinds(chart) and Kind.TABLE not in kinds(chart)
    assert Kind.TABLE not in kinds(scatter)


def test_an_unruled_aligned_grid_is_kept_on_text_alone():
    def fill(page):
        for r, row in enumerate(PENDULUM):
            for c, text in enumerate(row):
                write(page, 120 + 100 * c + (12 if r and c else 0), 160 + 16 * r, text)

    judgement = tables.judge(proposal((115, 148, 420, 215)), view_of(pdf(fill)))
    assert judgement.verdict == tables.TABLE
    assert judgement.reasons == [tables.REASON_TEXT_GRID]


def test_a_table_of_contents_with_dot_leaders_is_dropped():
    def fill(page):
        for i, title in enumerate(["Motion", "Forces", "Energy", "Momentum", "Waves"]):
            write(page, 100, 160 + 16 * i, f"{i + 1}  {title} " + ". " * 30)
            write(page, 480, 160 + 16 * i, str(3 + 12 * i))

    judgement = tables.judge(proposal((95, 148, 500, 230)), view_of(pdf(fill)))
    assert judgement.verdict == "toc"


def test_bullet_columns_are_a_list_not_a_table():
    def fill(page):
        for i in range(4):
            write(page, 100, 160 + 16 * i, f"• Step {i + 1} of the setup")
            write(page, 330, 160 + 16 * i, f"• Check {i + 1} before you start")

    judgement = tables.judge(proposal((95, 148, 520, 215)), view_of(pdf(fill)))
    assert judgement.verdict == "list"


def test_a_diagram_with_short_labels_is_not_a_table():
    def fill(page):
        page.draw_circle((200, 250), 60, width=1)
        page.draw_circle((340, 250), 40, width=1)
        page.draw_line((200, 250), (340, 250), width=1)
        for x, label in ((195, "A"), (335, "B"), (265, "r"), (190, "O"), (330, "C")):
            write(page, x, 240 if label in "AB" else 270, label)

    judgement = tables.judge(proposal((140, 190, 380, 310)), view_of(pdf(fill)))
    assert judgement.verdict in {"labels", "figure"}


# ---------------------------------------------------------------- structure and fill


def words(*items: tuple[float, float, float, float, str, int]) -> list[tables._Word]:
    return [tables._Word(*item) for item in items]


def test_without_the_model_file_tables_still_get_a_grid_and_one_warning(caplog):
    def fill(page):
        grid_table(page, PENDULUM)

    data = pdf(fill)
    with caplog.at_level(logging.WARNING, logger="readablestem.pipeline.tables"):
        first = analyze(data)
        release()
        analyze(data)
    warnings = [r.getMessage() for r in caplog.records if r.levelno >= logging.WARNING]
    assert warnings == [
        "table structure model not found; tables use PyMuPDF's grid "
        "(fetch it with: make table-model)"
    ]
    table = next(e for e in first.elements if e.kind == Kind.TABLE)
    assert table.table is not None and (table.table.rows, table.table.cols) == (4, 3)
    assert tables.REASON_SLANET not in table.reasons


def test_a_model_file_with_the_wrong_checksum_is_not_loaded(caplog):
    path = table_model.model_path()
    path.parent.mkdir(parents=True)
    path.write_bytes(b"not the model")
    with caplog.at_level(logging.WARNING, logger="readablestem.pipeline.tables"):
        assert tables._structurer() is None
    assert any("wrong checksum" in r.getMessage() for r in caplog.records)


# ---------------------------------------------------------------- layout claims tables


def captioned_page(page: pymupdf.Page) -> None:
    write(page, 72, 100, PROSE[0])
    write(page, 72, 115, PROSE[1])
    write(page, 100, 140, "Table 1. Pendulum measurements")
    grid_table(page, [["Length", "Ten swings", "Period"], *PENDULUM[1:]], y0=150)
    write(page, 72, 260, "The values agree within one per cent.")
    grid_table(page, [["Trial", "Length (m)", "Time (s)"]], y0=300, blank_rows=4)
    write(page, 100, 415, "Table 2: Record your data here.")
    write(page, 72, 450, "Then work out the period of each trial.")


@pytest.mark.parametrize(
    ("x", "grow"),
    [(105, 0), (340, 0), (163, 0), (60, 0), (163, 4)],
    ids=[
        "a line that runs across and past the box",
        "a line that starts in it from beside",
        "a box edge that falls inside a word",
        "a line that runs past both sides of the box",
        "a box a few points wider than its border rules",
    ],
)
def test_a_table_takes_the_glyphs_its_cells_say_and_no_others(monkeypatch, x, grow):
    """The detector's box is narrower than the line: the part of the line inside the box is the
    table's, the rest is the page's, every letter of the page is said once and no word is cut
    between the table and the page; a line that runs past both sides is the page's whole."""
    note = "a long note running on past the right border of the table and further"
    box = None

    def fill(page):
        nonlocal box
        x0, y0, x1, y1 = grid_table(page, [*PENDULUM, ["", "", ""]])
        box = (x0 - grow, y0, x1 + grow, y1)
        write(page, x, 244, note)

    data = pdf(fill)
    monkeypatch.setattr(tables, "_detected", lambda *a, **k: [proposal(box)])
    result = analyze(data)
    assert [e.kind for e in result.elements].count(Kind.TABLE) == 1
    said = sorted(c for e in result.elements for c in (e.text or "") if c.isalnum())
    text = pymupdf.open(stream=data)[0].get_text()
    assert said == sorted(c for c in text if c.isalnum())
    words = {w for e in result.elements for w in (e.text or "").split()}
    assert {w for w in text.split() if w in note.split()} <= words  # each said whole
    if x == 60:
        assert any(note in " ".join((e.text or "").split()) for e in result.elements)


def test_one_box_over_two_captioned_tables_is_cut_at_the_second_caption(monkeypatch):
    towns = [["Town", "Rain", "Sun"], ["Aton", "31", "47"], ["Beck", "28", "52"]]

    def fill(page):
        write(page, 72, 100, PROSE[0])
        write(page, 100, 140, "Table 1. Pendulum")
        write(page, 100, 262, "Table 2. Towns")
        page.draw_rect((100, 80, 540, 345), width=0.6)  # the frame of a worked example
        for y0, rows in ((150, PENDULUM), (272, towns)):
            for y in (y0, y0 + 20, y0 + 20 * len(rows)):
                page.draw_line((100, y), (370, y), width=0.6)
            for r, row in enumerate(rows):
                for c, text in enumerate(row):
                    write(page, 105 + 90 * c, y0 + 14 + 20 * r, text)

    monkeypatch.setattr(tables, "_detected", lambda *a, **k: [proposal((100, 150, 370, 332))])
    found = [e for e in analyze(pdf(fill)).elements if e.kind is Kind.TABLE]
    assert [(e.caption, e.table and e.table.rows) for e in found] == [
        ("Table 1. Pendulum", 4),
        ("Table 2. Towns", 3),
    ]


def test_a_table_at_the_top_of_the_next_page_with_the_same_columns_is_marked_continued():
    def first(page):
        write(page, 72, 100, PROSE[0])
        grid_table(page, PENDULUM, y0=600)

    def second(page):
        grid_table(page, [["0.80", "17.94", "1.794"], ["1.00", "20.06", "2.006"]], y0=72)
        write(page, 72, 140, PROSE[1])

    result = analyze(pdf(first, second))
    found = [e for e in result.elements if e.kind == Kind.TABLE]
    assert [e.page for e in found] == [0, 1]
    assert REASON_CONTINUED not in found[0].reasons
    assert REASON_CONTINUED in found[1].reasons


def test_a_table_on_a_rotated_page_is_found_in_display_space():
    def fill(page):
        page.set_rotation(90)  # a landscape page: 792 x 612 on the screen
        write_turned(page, 72, 100, PROSE[0])
        grid_table(page, PENDULUM, y0=150)

    result = analyze(pdf(fill))
    assert result.page_sizes == [(792.0, 612.0)]
    table = next(e for e in result.elements if e.kind == Kind.TABLE)
    assert table.table is not None and (table.table.rows, table.table.cols) == (4, 3)
    assert "12.69" in {c.text for c in table.table.cells}
    assert table.bbox == pytest.approx((100, 150, 370, 230), abs=3.0)


def write_turned(page: pymupdf.Page, x: float, y: float, text: str) -> None:
    point = pymupdf.Point(x, y) * page.derotation_matrix
    page.insert_text(point, text, fontsize=BODY, rotate=page.rotation)


def test_table_detection_logs_no_document_text(caplog):
    with caplog.at_level(logging.DEBUG):
        analyze(pdf(captioned_page))
    logged = " ".join(r.getMessage() for r in caplog.records)
    for text in ("Pendulum", "12.69", "Length", "Record your data"):
        assert text not in logged


def test_a_failure_in_table_detection_leaves_the_page_as_it_was(monkeypatch, caplog):
    def broken(proposal, view):
        raise ZeroDivisionError

    monkeypatch.setattr(tables, "judge", broken)
    with caplog.at_level(logging.WARNING, logger="readablestem.pipeline.tables"):
        result = analyze(pdf(captioned_page))
    assert Kind.TABLE not in {e.kind for e in result.elements}
    assert "12.69" in " ".join(e.text or "" for e in result.elements)
    assert [r.getMessage() for r in caplog.records] == [
        "table detection failed on a page: ZeroDivisionError"
    ]


# --------------------------------------------------------------------------- split rows


def page_table(rows: list[list[str]], *, header_rows: int = 1, caption=None) -> tables.PageTable:
    cells = [
        TableCell(
            row=r,
            col=c,
            text=t,
            header="col" if r < header_rows and t else None,
            bbox=(50 + 125 * c, 50 + 20 * r, 175 + 125 * c, 70 + 20 * r),
        )
        for r, row in enumerate(rows)
        for c, t in enumerate(row)
    ]
    grid = TableGrid(rows=len(rows), cols=len(rows[0]), cells=cells, header_rows=header_rows)
    return tables.PageTable(
        bbox=(50, 50, 550, 700), grid=grid, caption=caption, lines=set(), paths=set(), reasons=[]
    )


HEAD = ["Length (m)", "Phenomenon", "Mass (kg)", "Phenomenon"]


def texts(table: tables.PageTable) -> list[list[str]]:
    rows: dict[int, list[str]] = {}
    for c in sorted(table.grid.cells, key=lambda c: (c.row, c.col)):
        rows.setdefault(c.row, []).append(c.text)
    return list(rows.values())


@pytest.mark.parametrize("earlier_caption", [None, "Table 1.3 Values"], ids=["said", "again"])
def test_a_row_the_page_break_split_is_joined_and_an_empty_rest_dropped(earlier_caption):
    # The physics orders-of-magnitude table: its last row breaks across the page, and
    # the next page holds the repeated header, "universe" and "limit)", then the caption.
    before = page_table(
        [HEAD, ["1026", "Distance from Earth to the edges of the known", "1053",
                "Mass of the known universe (current upper"]],
        caption=earlier_caption,
    )  # fmt: skip
    after = page_table([HEAD, ["", "universe", "", "limit)"]], caption="Table 1.3 Values")
    # The glyphs the next page's table claimed: a header cell, the end of the row, a mark
    # outside every cell, and the caption.
    head, end, mark, caption = (
        SimpleNamespace(x0=x, y0=y, x1=x + 5, y1=y + 5)
        for x, y in ((60, 55), (180, 75), (900, 900), (60, 30))
    )
    after.claimed = [head, end, mark, caption]
    after.caption_chars = {id(caption)}
    after.page = 1
    join = tables.join_split_row(before, after)
    assert join.absorbed  # nothing left: layout drops it
    # Each glyph is in one set: the end of the row moves, the header is printed again, the
    # caption is said by the table before or is printed again, and a mark no cell holds is not
    # a repeat of anything.
    assert join.moved == [end]
    assert join.repeated == ([head] if earlier_caption is None else [head, caption])
    assert join.kept == ([mark, caption] if earlier_caption is None else [mark])
    assert before.claimed_later == [(1, [end]), (1, join.kept)]
    assert texts(before)[-1] == [
        "1026", "Distance from Earth to the edges of the known universe", "1053",
        "Mass of the known universe (current upper limit)",
    ]  # fmt: skip
    assert before.caption == "Table 1.3 Values"
    assert tables.REASON_ROW_SPLIT in before.reasons
    assert tables.REASON_ROW_CONTINUED in after.reasons

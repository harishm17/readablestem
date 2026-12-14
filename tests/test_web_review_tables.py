"""Tables on the review screens: the table card, its decisions and edits, and the guard
against a stale tab.

Uses fixtures.web.table_doc (a PDF with ruled tables and a result with a table fix in
every review tier) and the real serialiser, assembler and page renderer. Decisions:
1 table p1-e1 (a model proposal a check doubts), 2 table p1-e3 (kept as an image, a grid
read from the PDF to use instead), 3 table p2-e0 (kept as an image, nothing else); an
optional note, table p2-e1; accepted, the wide table p2-e2.

The rules of an edit (headers, cells, the grid read from the PDF) are tested on their
own at the end; axe, reflow and the keyboard in a browser are in
test_web_review_tables_browser.py.
"""

from __future__ import annotations

import logging
import re
from html import unescape

import pytest
from sqlalchemy import select

from fixtures.web.support import ALICE, WebEnv, fetch, job_id_from, login, token, upload, with_file
from fixtures.web.table_doc import (
    TABLE_4,
    grid_of,
    table_1_proposal,
    table_output,
    table_pdf,
)
from readablestem.core.types import (
    Check,
    DocumentResult,
    DocumentStats,
    Element,
    Fix,
    Kind,
    Status,
    TableCell,
    TableFix,
    TableGrid,
    grid_problems,
)
from readablestem.observability.logging import FIELDS_ATTR
from readablestem.web import queue
from readablestem.web.db import ReviewEdit, session_scope
from readablestem.web.review import (
    NO_TABLE_TO_ACCEPT,
    ReviewInvalid,
    apply_review,
)


@pytest.fixture
def tables(tmp_path):
    env = WebEnv(tmp_path)
    env.converter.output = table_output()
    with env.running() as client:
        env.allow(ALICE)
        login(client, ALICE)
        env.browser = client
        env.job_id = job_id_from(upload(client, table_pdf()))
        env.run_worker()
        yield env


def screen(env, query: str = "", status: int = 200) -> str:
    response = env.browser.get(f"/jobs/{env.job_id}/review{query}")
    assert response.status_code == status, response.status_code
    return response.text


def version(env) -> int:
    return env.job(env.job_id).result_version


def post(env, target: str, *, sent_version: str | None = "current", **fields):
    """A decision as the table card sends it: with the job's current `result_version`,
    an older one (`sent_version="0"`), or none (`sent_version=None`)."""
    data = {"csrf_token": token(env.browser, f"/jobs/{env.job_id}/review")} | fields
    if sent_version == "current":
        data["version"] = str(version(env))
    elif sent_version is not None:
        data["version"] = sent_version
    return env.browser.post(f"/jobs/{env.job_id}/review/{target}", data=data)


def follow(env, response) -> str:
    assert response.status_code == 303, response.status_code
    return env.browser.get(response.headers["location"]).text


def text_of(html: str) -> str:
    return re.sub(r"\s+", " ", unescape(re.sub(r"<[^>]+>", " ", html))).strip()


def section(html: str, start: str, end: str) -> str:
    begin = html.index(start)
    return html[begin : html.index(end, begin)]


def panel(html: str) -> str:
    return section(html, 'id="decision"', 'class="optional-area"')


def stored(env) -> DocumentResult:
    return DocumentResult.model_validate(env.job(env.job_id).result_json)


def fix_of(env, element_id: str) -> Fix:
    fix = stored(env).fix_for(element_id)
    assert fix is not None
    return fix


def grid(env, element_id: str) -> TableGrid:
    fix = fix_of(env, element_id)
    assert fix.table is not None
    return fix.table.grid


def edits(env) -> list[ReviewEdit]:
    with session_scope(env.ctx.factory) as session:
        rows = session.scalars(
            select(ReviewEdit).where(ReviewEdit.job_id == env.job_id).order_by(ReviewEdit.id)
        ).all()
        session.expunge_all()
        return list(rows)


# --------------------------------------------------------------------------- decisions


def test_accept_moves_on_and_the_document_has_the_table(tables):
    page = follow(tables, post(tables, "p1-e1", action="accept"))
    assert "Decision 1 of 3" in panel(page)
    assert "Table 1: Accepted. 2 decisions left." in page
    fix = fix_of(tables, "p1-e1")
    assert (fix.status, fix.reviewed) == (Status.ACCEPTED, True)
    html = with_file(tables).html
    assert '<div class="table-scroll" id="p1-e1" role="group"' in html
    (edit,) = edits(tables)
    assert edit.action == "accept"
    assert edit.before["table"] == edit.after["table"]  # the proposal, in both snapshots
    assert edit.before["status"] == "needs_review" and edit.after["status"] == "accepted"
    assert version(tables) == 1


# --------------------------------------------------------------------------- headers


def test_the_first_row_made_a_header_and_back(tables):
    response = post(tables, "p1-e1", action="edit", change="headers", header_row="on")
    assert response.headers["location"] == f"/jobs/{tables.job_id}/review?item=p1-e1"
    page = follow(tables, response)
    assert (
        "Table 1: The first row is a header, and the first column is not a header. Your edit "
        "passed the required checks and was saved." in page
    )
    edited = grid(tables, "p1-e1")
    assert (edited.header_rows, edited.header_source) == (1, "reviewer")
    assert {c.header for c in edited.cells if c.row == 0} == {"col"}
    assert {c.header for c in edited.cells if c.row > 0} == {None}
    body = panel(page)
    assert '<thead><tr><th scope="col">Object</th>' in body  # re-rendered
    assert re.search(r'id="header-row-p1-e1"[^>]*checked', body)
    # Both: the first column's body cells become row headers.
    post(tables, "p1-e1", action="edit", change="headers", header_row="on", header_col="on")
    both = grid(tables, "p1-e1")
    assert both.header_cols == 1
    assert {c.text: c.header for c in both.cells if c.col == 0} == {
        "Object": "col", "Cart": "row", "Ball": "row", "Speed": "row",
    }  # fmt: skip
    assert '<th scope="row">Cart</th>' in panel(screen(tables, "?item=p1-e1"))
    assert fix_of(tables, "p1-e1").status is Status.EDITED
    # Neither: back to the proposal's grid, which has no header cell at all, so the
    # decision is open again (a required check fails).
    page = follow(tables, post(tables, "p1-e1", action="edit", change="headers"))
    assert grid(tables, "p1-e1") == table_1_proposal().model_copy(update={"header_source": "none"})
    fix = fix_of(tables, "p1-e1")
    assert (fix.status, fix.reviewed) == (Status.NEEDS_REVIEW, False)
    assert "a required check still fails, so the table still waits for your decision" in page
    assert [e.action for e in edits(tables)] == ["edit", "edit", "edit"]
    assert version(tables) == 3


# --------------------------------------------------------------------------- cells


def test_a_cell_changed_is_checked_escaped_and_shown_again(tables):
    typed = "<b>12</b> & up\u200b"  # markup is text; an invisible character is dropped
    response = post(tables, "p1-e1", action="edit", change="cell", row="1", col="1", cell=typed)
    assert response.headers["location"] == f"/jobs/{tables.job_id}/review?item=p1-e1"
    page = follow(tables, response)
    # The cell no longer matches the PDF (10): saved, and the decision stays open.
    assert "Table 1: Row 2, column 2 changed. Saved, but a required check still fails" in page
    assert fix_of(tables, "p1-e1").status is Status.NEEDS_REVIEW
    cell = next(c for c in grid(tables, "p1-e1").cells if (c.row, c.col) == (1, 1))
    assert cell.text == "<b>12</b> & up"
    assert "&lt;b&gt;12&lt;/b&gt; &amp; up</td>" in panel(page)  # marked: it differs
    assert "&lt;b&gt;12&lt;/b&gt; &amp; up" in with_file(tables).html
    assert "<b>12</b>" not in with_file(tables).html
    # The same text again changes nothing.
    again = post(
        tables, "p1-e1", action="edit", change="cell", row="1", col="1", cell="<b>12</b> & up"
    )
    assert again.status_code == 422
    assert "This is the text the cell has already." in again.text
    # The card names the cell that differs with both values (the table has no headers yet).
    shown = text_of(section(panel(page), 'class="difference-list"', "</ul>"))
    assert shown.count("Row 2, column 2") == 1 and shown.count("PDF text") == 1
    assert "rebuilt table <b>12</b> & up" in shown and "PDF text 10" in shown
    # With headers it names them. A cell that differs only in spacing ("1 0" for "10") is not
    # listed beside the one that really differs; with nothing else wrong, nothing is listed.
    post(tables, "p1-e1", action="edit", change="headers", header_row="on", header_col="on")
    post(tables, "p1-e1", action="edit", change="cell", row="1", col="1", cell="1 0")
    post(tables, "p1-e1", action="edit", change="cell", row="2", col="1", cell="7")
    page = panel(screen(tables, "?item=p1-e1"))
    shown = text_of(section(page, 'class="difference-list"', "</ul>"))
    assert "Row 3 (Ball), column 2 (Distance (m))" in shown and "Row 2" not in shown
    assert "rebuilt table 7" in shown and "PDF text 6" in shown
    post(tables, "p1-e1", action="edit", change="cell", row="2", col="1", cell="6")
    assert "Cells that differ" not in screen(tables, "?item=p1-e1")


def test_no_document_text_reaches_the_logs(tables, caplog):
    caplog.set_level(logging.DEBUG)
    post(tables, "p1-e1", action="edit", change="cell", row="1", col="1", cell="SECRET-CELL 12")
    post(tables, "p1-e1", action="edit", change="cell", row="3", col="1", cell=r"\SECRETLATEX")
    post(tables, "p1-e1", action="edit", change="headers", header_row="on")
    assert "SECRET" not in caplog.text
    events = [r for r in caplog.records if r.getMessage() == "review"]
    assert [getattr(r, FIELDS_ATTR)["change"] for r in events] == ["cell", "headers"]


# --------------------------------------------------------------------------- the rules


def plain(rows: list[list[str]], **kw) -> TableGrid:
    cells = [
        TableCell(row=r, col=c, text=t) for r, row in enumerate(rows) for c, t in enumerate(row)
    ]
    return TableGrid(rows=len(rows), cols=len(rows[0]), cells=cells, **kw)


def result_with(grid: TableGrid, local: TableGrid | None = None) -> DocumentResult:
    element = Element(id="p1-e0", kind=Kind.TABLE, page=0, bbox=(0, 0, 10, 10), order=0,
                      table=local)  # fmt: skip
    fix = Fix(element_id="p1-e0", kind=Kind.TABLE, status=Status.NEEDS_REVIEW,
              table=TableFix(grid=grid), review="required")  # fmt: skip
    return DocumentResult(pipeline_version="test", title="t", elements=[element], fixes=[fix],
                          stats=DocumentStats(pages=1, cost_usd=0, latency_ms=0, model_calls=0),
                          html="")  # fmt: skip


@pytest.mark.parametrize(
    ("rows", "spans", "form", "problem"),
    [
        ([["Only", "row"]], {}, {"header_row": "on"}, "headers_cover_table"),
        ([["One"], ["column"]], {}, {"header_col": "on"}, "headers_cover_table"),
        ([["Tall", "a"], ["", "b"]], {(0, 0): 2}, {"header_row": "on"}, "header_span_into_body"),
    ],
)
def test_headers_that_would_break_the_grid_are_refused(rows, spans, form, problem):
    g = plain(rows)
    cells = [c for c in g.cells if not any(c.row == r + 1 and c.col == col for r, col in spans)]
    for cell in cells:
        if (cell.row, cell.col) in spans:
            cell.row_span = spans[(cell.row, cell.col)]
    g = g.model_copy(update={"cells": cells})
    assert grid_problems(g) == []
    result = result_with(g)
    with pytest.raises(ReviewInvalid) as caught:
        apply_review(result, "p1-e0", "edit", {"change": "headers", **form})
    (error,) = caught.value.errors
    assert error.field_id == "header-row-p1-e0"
    assert error.message.startswith("The headers were not saved.")
    assert f"({problem})" in error.message
    fix = result.fix_for("p1-e0")
    assert fix is not None and fix.status is Status.NEEDS_REVIEW and fix.table is not None
    assert fix.table.grid == g


def test_a_table_kept_as_an_image_cannot_be_accepted_or_changed():
    result = result_with(plain([["x"]]))
    fix = result.fix_for("p1-e0")
    assert fix is not None
    fix.table, fix.status, fix.reason = None, Status.FAILED, "table_not_rebuilt"
    with pytest.raises(ReviewInvalid) as caught:
        apply_review(result, "p1-e0", "accept", {})
    assert caught.value.errors[0].message == NO_TABLE_TO_ACCEPT
    for change in ("cell", "headers"):
        with pytest.raises(ReviewInvalid):
            apply_review(result, "p1-e0", "edit", {"change": change})
    change = apply_review(result, "p1-e0", "reject", {})
    assert change.fix.status is Status.REJECTED


# --------------------------------------------------------------------------- written as text


def text_output():
    """Table p2-e1 judged not a table of data by the model (table_step: its words in
    reading order, the note `written_as_text`), as the step now stores it."""
    output = table_output()
    fix = output.result.fix_for("p2-e1")
    assert fix is not None
    fix.table = TableFix(grid=grid_of(TABLE_4).model_copy(update={"is_data": False}))
    fix.checks = [
        Check(name="table.kind", passed=False, severity="warning", code="written_as_text")
    ]
    return output


def job_of(tmp_path, output):
    env = WebEnv(tmp_path)
    env.converter.output = output
    with env.running() as client:
        env.allow(ALICE)
        login(client, ALICE)
        env.browser = client
        env.job_id = job_id_from(upload(client, table_pdf()))
        env.run_worker()
        yield env


@pytest.fixture
def as_text(tmp_path):
    yield from job_of(tmp_path, text_output())


@pytest.fixture
def not_data(tmp_path):
    """Table p2-e1 with no header cell that the check judged not a table of data (a
    matching exercise set out in two columns: `table.kind` numbers_not_a_table)."""
    output = table_output()
    fix = output.result.fix_for("p2-e1")
    assert fix is not None
    fix.table = TableFix(grid=grid_of(TABLE_4, header_rows=0))
    fix.status, fix.review = Status.NEEDS_REVIEW, "required"
    fix.checks = [
        Check(name="table.headers", passed=False, severity="warning", code="no_headers"),
        Check(name="table.kind", passed=False, severity="warning", code="numbers_not_a_table"),
    ]
    yield from job_of(tmp_path, output)


def test_a_table_written_as_text_is_shown_as_students_get_it(as_text):
    page = screen(as_text, "?item=p2-e1")
    assert "As students get it: text, not a table" in page
    assert "students get its text in reading order" in text_of(page)
    assert "Change the table" not in page  # no cells or headers to change in text
    assert "Use this grid instead" in page  # the way back to a table
    # ... and the finding says so with that one correction, not a link to cells there are not.
    assert 'data-role="finding-grid"' in page and 'data-role="finding-edit"' not in page
    assert queue.first_open(queue.decisions(stored(as_text))) is not None  # others wait
    assert "p2-e1" not in {d.key for d in queue.decisions(stored(as_text))}  # not a decision
    assert post(as_text, "p2-e1", action="accept").status_code == 303  # re-renders
    html = fetch(as_text.browser, f"/jobs/{as_text.job_id}/download").text
    assert '<div id="p2-e1"><p>Table 4 Constants</p><dl><dt>Constant</dt>' in html
    response = post(as_text, "p2-e1", action="edit", change="cell", row="1", col="1", cell="9.8")
    assert response.status_code == 422
    assert "written as text, not as a table" in text_of(response.text)
    back = post(as_text, "p2-e1", action="edit", change="use_local")
    assert back.status_code == 303
    fix = stored(as_text).fix_for("p2-e1")
    assert fix is not None and fix.table is not None and fix.table.grid.is_data


def test_a_grid_judged_not_data_offers_not_a_table_first(not_data):
    """When the check says the grid is not a table of data, "not a table" is the card's one
    filled choice and the header choices are secondary; choosing it writes the words."""
    page = panel(screen(not_data, "?item=p2-e1"))
    filled = re.findall(r'<button type="submit" class="button" data-role="([^"]+)"', page)
    assert filled == ["not-a-table"]
    assert re.search(r'class="button-secondary" data-role="headers"', page)
    response = post(not_data, "p2-e1", action="edit", change="not_a_table")
    assert response.status_code == 303
    html = fetch(not_data.browser, f"/jobs/{not_data.job_id}/download").text
    assert re.search(r'<div id="p2-e1">.*?<dl>', html, re.S)
    assert "<table" not in html.split('id="p2-e1"')[1].split("</div>")[0]

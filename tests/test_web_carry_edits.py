"""T3-1, T3-2 with T3-5 and T3-16, the whole path: edits made by hand on the review screen
(words, a heading, a picture added, an image described, a page left out) come back on a
revised upload and on a document tried again, only onto what is unchanged.

The converter is the offline fake; the PDFs are real (`fixtures.web.review_doc`), so the
page and region comparisons of the revised file are real renders.
"""

from __future__ import annotations

import re
from html import unescape

import pymupdf
import pytest
from sqlalchemy import select
from sqlalchemy.exc import OperationalError

from fixtures.web.review_doc import review_output, review_pdf
from fixtures.web.support import ALICE, WebEnv, job_id_from, login, token, upload
from readablestem.core.types import (
    Check,
    DocumentResult,
    Element,
    Fix,
    Kind,
    ReaderDoubt,
    Status,
)
from readablestem.pipeline.image_page import IMAGE_PAGE_REASON
from readablestem.pipeline.notices import NOT_ON_PAGE_REASON
from readablestem.web import carry, carry_snapshot
from readablestem.web import worker as worker_module
from readablestem.web.db import Job, JobStatus, ReviewEdit, session_scope
from readablestem.web.worker import Worker

PLAIN = "p1-e4"  # "Discuss vectors and scalars with the class."
LATER = "p2-e1"  # "Average speed is distance over time." (page 2)
EQUATION = "p2-e2"
REGION = {"left": "10", "top": "75", "right": "60", "bottom": "90"}  # empty on page 1
ALT = "A sketch of a cart on a ramp."


def text_of(html: str) -> str:
    return re.sub(r"\s+", " ", unescape(re.sub(r"<[^>]+>", " ", html))).strip()


@pytest.fixture
def web(tmp_path):
    env = WebEnv(tmp_path)
    env.converter.output = review_output()
    with env.running() as client:
        env.allow(ALICE)
        login(client, ALICE)
        env.browser = client
        env.first = job_id_from(upload(client, review_pdf()))
        env.run_worker()
        yield env


def version(env, job_id: str) -> str:
    return str(env.job(job_id).result_version or 0)


def stored(env, job_id: str) -> DocumentResult:
    return DocumentResult.model_validate(env.job(job_id).result_json)


def edit(env, job_id: str, element_id: str, **fields):
    path = f"/jobs/{job_id}/review"
    data = {"csrf_token": token(env.browser, path), "version": version(env, job_id)} | fields
    response = env.browser.post(f"/jobs/{job_id}/edit/{element_id}", data=data)
    assert response.status_code == 303, response.text[:300]


def decide(env, job_id: str, element_id: str, **fields):
    path = f"/jobs/{job_id}/review"
    data = {"csrf_token": token(env.browser, path)} | fields
    response = env.browser.post(f"{path}/{element_id}", data=data)
    assert response.status_code == 303, response.text[:300]


def page_post(env, job_id: str, number: int, what: str, **fields):
    path = f"/jobs/{job_id}/review"
    data = {"csrf_token": token(env.browser, path), "version": version(env, job_id)} | fields
    response = env.browser.post(f"/jobs/{job_id}/pages/{number}/{what}", data=data)
    assert response.status_code == 303, response.text[:300]


def make_edits(env, job_id: str) -> None:
    """One of each edit that no fix covers, except a page left out."""
    edit(env, job_id, PLAIN, action="text", text="Discuss vectors and scalars with your class.")
    edit(env, job_id, LATER, action="heading", level="2")
    page_post(env, job_id, 1, "add", kind="picture", alt=ALT, **REGION)
    decide(env, job_id, EQUATION, action="reject")
    decide(env, job_id, EQUATION, action="describe", description="v equals d over t")


def pdf_with(change) -> bytes:
    """The review document with something done to it: bytes differ, the page may or not."""
    doc = pymupdf.open(stream=review_pdf(), filetype="pdf")
    change(doc)
    doc.set_metadata({"title": "Second version"})
    data = doc.tobytes(garbage=3, deflate=True)
    doc.close()
    return data


def revise(env, first: str, data: bytes, delete_first: bool = False, output=None) -> str:
    response = env.browser.post(
        "/jobs",
        data={"csrf_token": token(env.browser), "revises": first},
        files={"pdf": ("notes-v2.pdf", data, "application/pdf")},
    )
    second = job_id_from(response)
    if delete_first:  # while the revised one waits to be converted
        env.browser.post(
            f"/jobs/{first}/delete",
            data={"csrf_token": token(env.browser, "/app"), "confirm": "yes"},
        )
    env.converter.output = output or review_output()
    env.run_worker()
    return second


def element(result: DocumentResult, element_id: str):
    return next((e for e in result.elements if e.id == element_id), None)


def carried_rows(env, job_id: str) -> dict[str, dict]:
    with session_scope(env.ctx.factory) as session:
        rows = session.scalars(
            select(ReviewEdit).where(
                ReviewEdit.job_id == job_id, ReviewEdit.action == carry.CARRIED_ACTION
            )
        )
        return {r.element_id: {"carried_edit": (r.after or {}).get("carried_edit")} for r in rows}


# --------------------------------------------------------------------------- a revised PDF


def test_edits_by_hand_come_back_on_a_revised_pdf_where_nothing_changed(web):
    """Also when the earlier document is deleted after the upload and before the revised one
    is converted: the picture added by hand is put back by what was kept at the upload."""
    make_edits(web, web.first)
    second = revise(web, web.first, pdf_with(lambda doc: None), delete_first=True)  # other bytes
    result = stored(web, second)
    assert element(result, PLAIN).text == "Discuss vectors and scalars with your class."
    heading = element(result, LATER)
    fix = result.fix_for(LATER)
    assert heading and heading.kind is Kind.HEADING
    assert fix and fix.heading and fix.heading.level == 2
    added = element(result, "p1-x1")
    figure = result.fix_for("p1-x1")
    assert added and added.kind is Kind.FIGURE and figure and figure.figure
    assert figure.figure.alt == ALT
    described = result.fix_for(EQUATION)
    assert described and described.described == "v equals d over t"
    assert described.status is Status.REJECTED

    report = carry.CarryReport.from_json(env_job(web, second).carried_json)
    assert report.edits == [PLAIN, LATER, "p1-x1"] and report.edits_dropped == 0
    rows = carried_rows(web, second)
    assert rows[PLAIN] == {"carried_edit": "text"}
    assert rows[LATER] == {"carried_edit": "heading"}
    assert rows["p1-x1"] == {"carried_edit": "picture"}
    html = env_job(web, second).html or ""
    assert "with your class." in html and f'alt="{ALT}"' in html

    page = text_of(web.browser.get(f"/jobs/{second}").text)
    assert "3 changes you made by hand were carried over" in page
    assert "not made again" not in page


def env_job(env, job_id: str) -> Job:
    return env.job(job_id)


# --------------------------------------------------------------------------- tried again


def stop(env, job_id: str) -> None:
    """The conversion stopped part way (the day's budget ran out): "Convert the missing parts".
    As a real stop leaves it, one equation was never converted; a budget stop with nothing
    left out offers no try (F-319)."""
    with session_scope(env.ctx.factory) as session:
        job = session.get(Job, job_id)
        assert job is not None
        result = dict(job.result_json or {})
        result["fixes"] = [
            {**f, "status": "failed", "reason": "budget_daily"}
            if f.get("element_id") == "p1-e5"
            else f
            for f in result.get("fixes") or []
        ]
        job.result_json = result
        job.error_code = "budget_daily"
        job.status = JobStatus.DONE


def try_again(env, job_id: str, output=None) -> None:
    response = env.browser.post(
        f"/jobs/{job_id}/retry", data={"csrf_token": token(env.browser, f"/jobs/{job_id}")}
    )
    assert response.status_code == 303, response.text[:300]
    env.converter.output = output or review_output()
    env.run_worker()


def by_newer_converter(env, output) -> DocumentResult:
    """Convert it again, after a new release each time."""
    with session_scope(env.ctx.factory) as session:
        job = session.get(Job, env.first)
        job.result_json = {**job.result_json, "pipeline_version": "0.0.1"}
        job.rerun_version = None
    try_again(env, env.first, output)
    return stored(env, env.first)


def lower(output, by: int):
    """The output with `by` lines more read at the head of page 1: every id on it moves."""

    def moved(match) -> str:
        return f"p1-e{int(match[1]) + by}"

    ids = re.compile(r"\bp1-e(\d+)\b")
    html = output.result.html
    output.result = DocumentResult.model_validate_json(
        ids.sub(moved, output.result.model_dump_json())
    )
    output.result.html = html
    output.crops = {ids.sub(moved, i): png for i, png in output.crops.items()}
    for block in output.result.elements:
        block.order += by
    output.result.elements += [
        Element(
            id=f"p1-e{n}",
            kind=Kind.PARAGRAPH,
            page=0,
            bbox=(72.0, 20.0 + 14 * n, 300.0, 32.0 + 14 * n),
            order=n,
            text=f"Line {n} of the page's head.",
        )
        for n in range(by)
    ]
    return output


@pytest.mark.parametrize("turned", [False, True])
def test_edits_by_hand_survive_trying_a_document_again(web, turned):
    """When the new run turned the scanned pages upright (`ConversionOutput.turned_pdf`), only the
    picture cut from a box on the page as it lay is not put back."""
    make_edits(web, web.first)
    page_post(web, web.first, 2, "omit")
    stop(web, web.first)
    output = review_output()
    if turned:
        output.turned_pdf = pdf_with(lambda doc: [page.set_rotation(180) for page in doc])
    try_again(web, web.first, output)
    result = stored(web, web.first)
    assert element(result, PLAIN).text == "Discuss vectors and scalars with your class."
    assert element(result, LATER) is None  # on the page left out: held back with it
    assert result.omitted_pages == [1]
    held = next(o for o in result.omitted if o.page == 1)
    kept = next(e for e in held.elements if e.id == LATER)
    assert kept.kind is Kind.HEADING  # made a heading before the page was left out
    figure = result.fix_for("p1-x1")
    assert figure is None if turned else figure and figure.figure and figure.figure.alt == ALT
    described = result.fix_for(EQUATION) or next(f for f in held.fixes if f.element_id == EQUATION)
    assert described.described == "v equals d over t"
    # A try-again keeps its own review edits and adds none (carried rows are for revisions).
    assert carried_rows(web, web.first) == {}


def test_edits_by_hand_follow_their_items_when_the_ids_move(web, monkeypatch):
    """Converted again and again, with more or fewer blocks above an edited one: the edits stay
    on their items, and the review record names those. The rows are the same ones, so nothing
    is counted twice, and Undo of a write from before the ids moved is refused. The database
    goes away once at the end of each store, which is then done again."""
    facts, away = Worker._facts, []

    def lost_once(self, *args):
        away.append(len(away) % 2 == 0)
        if away[-1]:
            raise OperationalError("COMMIT", {}, Exception("connection lost"))
        return facts(self, *args)

    monkeypatch.setattr(worker_module, "STORE_RETRY_DELAY_S", 0.0)

    def rows() -> list[tuple]:
        with session_scope(web.ctx.factory) as session:
            query = select(ReviewEdit).where(ReviewEdit.job_id == web.first)
            return sorted((r.id, r.action, r.created_at) for r in session.scalars(query))

    make_edits(web, web.first)
    decide(web, web.first, "p1-e2", action="edit_anyway", latex=r"\Omega")
    made = rows()
    monkeypatch.setattr(Worker, "_facts", lost_once)
    for by in (2, 1, 0):
        old_tab = version(web, web.first)
        result = by_newer_converter(web, lower(review_output(), by))
        assert element(result, f"p1-e{4 + by}").text == (
            "Discuss vectors and scalars with your class."
        )
        kept = {f.element_id for f in result.fixes if f.reviewed}
        assert kept == {f"p1-e{2 + by}", LATER, EQUATION, "p1-x1"}
        assert result.fix_for(f"p1-e{2 + by}").equation.latex == r"\Omega"
        record = web.browser.get(f"/jobs/{web.first}/record.csv").text
        words = next(line for line in record.splitlines() if "Changed the words" in line)
        assert "with your class" in words
        undo = {"csrf_token": token(web.browser), "version": old_tab}
        web.browser.post(f"/jobs/{web.first}/undo", data=undo)
        assert stored(web, web.first) == result and rows() == made
    assert web.job(web.first).carried_json is None  # nothing was lost, so nothing is listed
    assert away == [True, False] * 3


def test_an_equation_in_a_line_has_no_picture_and_keeps_its_correction(web, monkeypatch):
    """A page read whole has no crop for the equations in its lines. Converted again, the
    correction of one and the changed words around it are kept, as often as it is done. Where the
    tool now reads another formula, nothing is put on it: it asks, and the job page says so."""

    def read_whole(latex=r"\omega", doubt=""):
        output = review_output()
        del output.crops["p1-e2"]
        element(output.result, "p1-e2").text = None
        fix = output.result.fix_for("p1-e2")
        fix.status, fix.review = Status.ACCEPTED, "none"
        fix.equation = fix.equation.model_copy(update={"latex": latex})
        if doubt:
            element(output.result, "p1-e2").doubts = [ReaderDoubt(reading=latex, alt=doubt)]
            fix.status, fix.review = Status.NEEDS_REVIEW, "required"
        return output

    def convert_again(output):
        result = by_newer_converter(web, output)
        return result.fix_for("p1-e2"), element(result, "p1-e1").text

    convert_again(read_whole())
    decide(web, web.first, "p1-e2", action="edit", latex=r"\Omega")
    words = "A body that turns with angular velocity [equation 1] moves a point."
    edit(web, web.first, "p1-e1", action="text", text=words)
    for _ in range(2):
        fix, text = convert_again(read_whole())
        assert (fix.status, fix.equation.latex) == (Status.EDITED, r"\Omega")
        assert text.startswith("A body that turns")
        assert "Compared with the earlier version" not in web.browser.get(f"/jobs/{web.first}").text
    fix, text = convert_again(read_whole(r"\alpha"))
    assert (fix.status, fix.equation.latex) == (Status.NEEDS_REVIEW, r"\alpha")
    assert text.startswith("A rigid body")
    page = text_of(web.browser.get(f"/jobs/{web.first}").text)
    assert "1 item changed since the earlier version" in page
    assert "Page 1: words you changed" in page
    # A reading the person confirmed is not replaced by another one without a question.
    decide(web, web.first, "p1-e2", action="accept")
    fix, _ = convert_again(read_whole(r"\beta"))
    assert (fix.status, fix.equation.latex) == (Status.NEEDS_REVIEW, r"\beta")
    # Nor does it answer a doubt the person was not shown.
    convert_again(read_whole(r"\beta", doubt="B"))
    decide(web, web.first, "p1-e2", action="accept")
    for doubt, status in (("B", Status.ACCEPTED), ("8", Status.NEEDS_REVIEW)):
        assert convert_again(read_whole(r"\beta", doubt=doubt))[0].status is status
        page = text_of(web.browser.get(f"/jobs/{web.first}").text)
        assert ("1 item changed" in page) == (status is Status.NEEDS_REVIEW)
    # In a new version the correction stays where the page looks the same, and only there.
    decide(web, web.first, "p1-e2", action="edit", latex=r"\Omega")
    for changed, latex in ((2, r"\Omega"), (0, r"\beta")):
        drawn = pdf_with(lambda doc, page=changed: doc[page].insert_text((72, 700), "."))
        second = revise(web, web.first, drawn, output=read_whole(r"\beta"))
        assert stored(web, second).fix_for("p1-e2").equation.latex == latex
    # Also where the server is replaced while the pages are compared: the next one does it all.
    old, new, looks = web.worker(), web.worker(), carry_snapshot.looks_of

    def told_to_stop(pdf, regions):
        old.stop()
        return looks(pdf, regions)

    monkeypatch.setattr(carry_snapshot, "looks_of", told_to_stop)
    monkeypatch.setattr(web, "run_worker", lambda: [old.run_once(), new.run_once()])
    drawn = pdf_with(lambda doc: doc[2].insert_text((72, 720), "."))
    second = revise(web, web.first, drawn, output=read_whole(r"\beta"))
    assert stored(web, second).fix_for("p1-e2").equation.latex == r"\Omega"


def test_an_answered_doubt_of_the_reader_is_not_asked_again(web):
    """A paragraph whose words the page reader doubted, answered once: converted again with its id
    moved, and in a new version, the answer stays on it. Another doubt or another question about
    the same words, or the same reading of a picture that changed, asks again, and the document
    page says so."""

    def doubted(*alts, picture="p1-e6", reason=None):
        output = review_output()
        block = element(output.result, PLAIN)
        block.reasons = [IMAGE_PAGE_REASON]
        block.doubts = [ReaderDoubt(reading="class", alt=alt) for alt in alts]
        asks = Check(name="doubt", passed=False, severity="warning", code="reader_doubt")
        output.result.fixes.append(
            Fix(
                element_id=PLAIN,
                kind=block.kind,
                status=Status.NEEDS_REVIEW,
                review="required",
                checks=[asks],
                reason=reason,
            )
        )
        output.crops[PLAIN] = output.crops[picture]
        return output

    def status(result, element_id=PLAIN):
        return result.fix_for(element_id).status

    by_newer_converter(web, doubted("glass"))
    decide(web, web.first, PLAIN, action="accept")
    assert status(by_newer_converter(web, lower(doubted("glass"), 2)), "p1-e6") is Status.ACCEPTED
    assert status(by_newer_converter(web, doubted("glass"))) is Status.ACCEPTED
    drawn = pdf_with(lambda doc: doc[2].insert_text((72, 700), "One more line"))
    other = revise(web, web.first, drawn, output=doubted("glass", reason=NOT_ON_PAGE_REASON))
    assert status(stored(web, other)) is Status.NEEDS_REVIEW
    second = revise(web, web.first, drawn, output=doubted("glass"))
    assert status(stored(web, second)) is Status.ACCEPTED
    third = revise(web, second, drawn, output=doubted("glass", picture="p1-e5"))
    assert status(stored(web, third)) is Status.NEEDS_REVIEW
    assert status(by_newer_converter(web, doubted("glass", "clash"))) is Status.NEEDS_REVIEW
    for job_id in (third, web.first):
        page = text_of(web.browser.get(f"/jobs/{job_id}").text)
        assert "1 item changed since the earlier version" in page


def test_a_revision_lists_each_change_it_could_not_make_again_by_name_and_page(web):
    """A page left out and a paragraph edited come back; a picture added where the page
    now looks different does not, and the job page names it with its page."""
    edit(web, web.first, PLAIN, action="text", text="Discuss vectors and scalars with your class.")
    page_post(web, web.first, 1, "add", kind="picture", alt=ALT, **REGION)
    page_post(web, web.first, 2, "omit")

    def draw_in_the_region(doc):
        page = doc[0]
        page.insert_text((page.rect.width * 0.2, page.rect.height * 0.83), "A new line of text")

    second = revise(web, web.first, pdf_with(draw_in_the_region))
    result = stored(web, second)
    assert element(result, PLAIN).text == "Discuss vectors and scalars with your class."
    assert element(result, "p1-x1") is None and result.omitted_pages == [1]
    report = carry.CarryReport.from_json(env_job(web, second).carried_json)
    assert report.edits_not_applied == [("picture", 1)]
    page = text_of(web.browser.get(f"/jobs/{second}").text)
    assert "1 change you made by hand was not made again" in page
    assert "Page 1: picture you added" in page

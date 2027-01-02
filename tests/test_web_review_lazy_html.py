"""A review click changes the stored result and only marks the HTML file out of date; the
file is made again when somebody asks for it (download, view, Canvas, the job page), once
for a run of clicks. The real pipeline and the offline client, as test_web_pipeline.py."""

from __future__ import annotations

import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import date
from types import SimpleNamespace
from typing import Any

import pytest
from sqlalchemy import event, select

from fixtures.web.support import fetch, job_id_from, statement_values, upload
from readablestem.core.types import Check, DocumentResult, Status
from readablestem.ops import retention
from readablestem.pipeline import assemble, figure_images
from readablestem.web import drafts, finished_page, output, page_cut, page_images, read_results
from readablestem.web.db import Blob, Job, session_scope
from readablestem.web.messages import explain_check
from readablestem.web.worker import Worker
from test_assemble_figures import png
from test_web_pipeline import PDF, Site, csrf_from, paragraph, review, site  # noqa: F401


def accept(site: Site, element_id: str):
    return review(site, element_id, action="accept")


def decisions(site: Site) -> list[str]:
    result = DocumentResult.model_validate(site.job(site.job_id).result_json)
    return [f.element_id for f in result.fixes if f.pending]


@pytest.mark.parametrize("path", ["/download/canvas", ""])
def test_every_way_to_get_the_file_or_its_checks_refreshes_it(site, path):
    review(site, decisions(site)[0], action="reject")
    assert site.job(site.job_id).html_stale is True
    response = fetch(site.browser, f"/jobs/{site.job_id}{path}")
    assert response.status_code == 200, path
    assert site.job(site.job_id).html_stale is False, path


MISSING_LANG = {"name": "html.lang", "passed": False, "severity": "error", "code": "missing_lang"}


def test_while_questions_are_open_the_job_page_keeps_a_failed_check_and_says_it_is_older(site):
    """The page of a long document does not wait for the student file after each answer. What a
    check found before it stays listed, with the way to run the checks now."""
    job, run = f"/jobs/{site.job_id}", f"/jobs/{site.job_id}?checks=1"
    fault = explain_check(Check.model_validate(MISSING_LANG)).text

    def shown() -> tuple[bool, bool]:
        """Is the fault listed, and are the checks said to be older, with a way to run them?"""
        page = site.browser.get(job).text
        return fault in page, run in page

    with session_scope(site.ctx.factory) as session:
        row = session.get(Job, site.job_id)
        assert row is not None and row.result_json is not None
        row.result_json = {**row.result_json, "html_checks": [MISSING_LANG]}
    assert shown() == (True, False)
    review(site, "p1-e4", action="reject")  # a heading: questions stay open
    assert shown() == (True, True)
    assert site.job(site.job_id).html_stale is True
    assert site.browser.get(run).status_code == 200
    assert shown() == (False, False)
    assert site.job(site.job_id).html_stale is False


def test_the_page_after_a_change_to_a_finished_document_comes_before_its_file(site):
    """The file is made once that page is sent: nobody waits for it, and nobody has to ask. The
    page waits when a check that must pass did not, as the change may have been its cure, and when
    the file was out of date before the change: its checks say nothing of the answer or edit."""
    accept(site, decisions(site)[0])
    assert decisions(site) == [] and site.job(site.job_id).html_stale is True
    assert site.browser.get(f"/jobs/{site.job_id}/review").status_code == 200
    assert site.job(site.job_id).html_stale is False

    def titled(title: str) -> str:
        """The page after it. The file then stored has the title."""
        page = f"/jobs/{site.job_id}"
        data = {"csrf_token": csrf_from(site.browser.get(page).text), "title": title}
        saved = site.browser.post(f"{page}/title", data=data)
        assert site.job(site.job_id).html_stale is True
        shown = site.browser.get(saved.headers["location"]).text
        job = site.job(site.job_id)
        assert job.html_stale is False and f"<title>{title}</title>" in job.html
        return shown

    assert "Before the latest changes" in titled("Week 3")
    with session_scope(site.ctx.factory) as session:
        row = session.get(Job, site.job_id)
        assert row is not None and row.result_json is not None
        row.result_json = {**row.result_json, "html_checks": [MISSING_LANG]}
    assert explain_check(Check.model_validate(MISSING_LANG)).text not in titled("Week 4")
    token = csrf_from(site.browser.get(f"/jobs/{site.job_id}").text)  # a tab left open
    with session_scope(site.ctx.factory) as session:
        row = session.get(Job, site.job_id)
        assert row is not None
        output.output_changed(row, output.PAGE_EDIT)
    data = {"csrf_token": token, "title": "Week 5"}
    saved = site.browser.post(f"/jobs/{site.job_id}/title", data=data)
    shown = site.browser.get(saved.headers["location"]).text
    assert "Before the latest changes" not in shown and "Week 5" in shown


def test_a_document_whose_questions_a_release_dropped_can_be_downloaded(site):
    """The stored count of an earlier release says that a question is open and this release finds
    none: the job page shows a finished document, so its download is not sent back to it."""
    accept(site, decisions(site)[0])
    assert decisions(site) == []
    with session_scope(site.ctx.factory) as session:
        row = session.get(Job, site.job_id)
        assert row is not None
        row.open_decisions = 1
    assert site.browser.get(f"/jobs/{site.job_id}").status_code == 200
    assert site.browser.get(f"/jobs/{site.job_id}/download").status_code == 200


def convert_again(site: Site) -> str:
    """Another conversion of the same file. Its job's id."""
    job_id = job_id_from(upload(site.browser, PDF.read_bytes(), filename="again.pdf"))
    worker = Worker(
        site.ctx.settings,
        site.ctx.factory,
        converter=site.ctx.converter,
        client_factory=site.ctx.client_factory,
    )
    assert worker.run_once() == job_id
    return job_id


@pytest.mark.parametrize("where", ["in a child", "small, so in the worker"])
def test_a_converted_document_is_stored_as_its_first_view_would_make_it(site, monkeypatch, where):
    """Nobody waits for it: the conversion ends with the file a view would make, and with what
    is stored beside it."""
    name, value = ("QUICK_S", 0) if where == "in a child" else ("make_isolated", None)
    monkeypatch.setattr(finished_page, name, value)
    job_id = convert_again(site)
    stored = site.job(job_id)
    assert stored.status == "done" and stored.html_stale is False
    with session_scope(site.ctx.factory) as session:
        job = session.get(Job, job_id)
        assert job is not None
        job.html_stale = True
    assert site.browser.get(f"/jobs/{job_id}").status_code == 200
    made = site.job(job_id)
    for name in ("html", "html_version", "result_json", "open_decisions", "state_facts"):
        assert getattr(made, name) == getattr(stored, name), name


def test_only_a_page_that_is_soon_made_is_made_in_the_worker(site):
    """Nothing stops it there: a short document that takes long to write goes to a child."""

    def quick(text: str = "", texts: int = 1, side: int = 1, last_page: int = 0) -> bool:
        result = {**(site.job(site.job_id).result_json or {}), "more": [text] * texts}
        result["elements"][0]["last_page"] = last_page
        crops = {"p1-e1": png(side, side)}
        stamp = assemble.Stamp("a-1", date(2026, 12, 27))
        inputs = finished_page.PageInputs(result, crops, None, None, "a.pdf", stamp, None)
        return finished_page.quick(inputs)

    assert quick()
    assert not quick(text="<mi>x</mi><mo>+</mo>" * 2000)
    assert not quick(text="<mi>x</mi>", texts=100_000)
    assert not quick(side=2500)
    assert not quick(last_page=100_000)


def test_a_title_set_after_the_page_was_made_is_not_lost(site, monkeypatch):
    """The page is made before the result is stored: a write in between is in the file."""
    real = finished_page.make_isolated

    def then_titled(*args, **kwargs):
        page = real(*args, **kwargs)
        with session_scope(site.ctx.factory) as session:
            job = session.scalar(select(Job).where(Job.status == "running"))
            assert job is not None
            job.title_override = "Set at the last moment"
        return page

    monkeypatch.setattr(finished_page, "QUICK_S", 0)
    monkeypatch.setattr(finished_page, "make_isolated", then_titled)
    job_id = convert_again(site)
    with monkeypatch.context() as broken:  # a page that cannot be drawn is still shown
        broken.setattr(assemble, "render_html", lambda **kwargs: 1 / 0)
        assert site.browser.get(f"/jobs/{job_id}/view").status_code == 200
    assert fetch(site.browser, f"/jobs/{job_id}/download").status_code == 200
    assert "<title>Set at the last moment</title>" in (site.job(job_id).html or "")


def test_a_file_made_again_encodes_only_the_pictures_that_changed(site, monkeypatch):
    """Also in a process that never saw them: after a restart, or another document's deletion."""
    encoded, real = [], figure_images._student_image
    monkeypatch.setattr(
        figure_images, "_student_image", lambda *args: encoded.append(1) or real(*args)
    )
    pictures = site.crops(site.job_id)
    before = site.job(site.job_id).html or ""
    assert before.count("data:image/") >= 1

    figure_images.clear_cache()
    review(site, "p1-e4", action="reject")  # a heading
    assert site.browser.get(f"/jobs/{site.job_id}/record").status_code == 200
    assert encoded == []
    assert (site.job(site.job_id).html or "") != before

    shown = next(e for e in pictures if f'<figure id="{e}"' in before)
    figure_images.clear_cache()
    with session_scope(site.ctx.factory) as session:
        crop = session.scalar(
            select(Blob).where(Blob.job_id == site.job_id, Blob.element_id == shown)
        )
        job = session.get(Job, site.job_id)
        assert crop is not None and job is not None
        crop.content, job.html_stale = png(90, 60), True
    assert site.browser.get(f"/jobs/{site.job_id}/record").status_code == 200
    assert encoded == [1]


def test_a_draft_is_made_once_for_each_version_and_goes_with_its_document(site, monkeypatch):
    """The frame beside each PDF page asks for the draft again; a write is in the next one."""
    made, real = [], assemble.render_html

    def render_html(**kwargs):
        made.append(kwargs.get("audience"))
        return real(**kwargs)

    monkeypatch.setattr(assemble, "render_html", render_html)
    kept = page_images.RenderCache(drafts.CACHE_BYTES)  # holds this test's drafts only
    monkeypatch.setattr(drafts, "CACHE", kept)
    equations = page_images.RenderCache(drafts.EQUATIONS_BYTES)
    monkeypatch.setattr(drafts, "EQUATIONS", equations)
    job = f"/jobs/{site.job_id}"
    first = site.browser.get(f"{job}/view").text
    assert "Draft" in first
    for path in ("view", "preview", "preview?page=1", "preview?page=2"):
        assert site.browser.get(f"{job}/{path}").status_code == 200
    assert site.browser.get(f"{job}/view").text == first
    assert made.count(assemble.CHECKER) == 1

    token = csrf_from(site.browser.get(job).text)
    site.browser.post(f"{job}/title", data={"csrf_token": token, "title": "Named later"})
    titled = site.browser.get(f"{job}/view").text
    assert "<title>Named later</title>" in titled
    review(site, "p1-e4", action="reject")  # a heading
    decided = site.browser.get(f"{job}/view").text
    assert decided != titled
    assert site.job(site.job_id).html_stale  # nobody asked for the student file yet
    assert made.count(assemble.CHECKER) == 3
    assert kept.size()[0] == equations.size()[0] == 1
    kept.drop_job(site.job_id)
    equations.drop_job(site.job_id)
    assert site.browser.get(f"{job}/view").text == decided

    with session_scope(site.ctx.factory) as session:
        retention.delete_jobs(session, [site.job_id])
    assert site.browser.get(f"{job}/view").status_code == 404
    assert kept.size() == equations.size() == (0, 0)
    assert "Named later" not in statement_values(site.ctx)


def test_the_next_question_reads_no_result_again_and_is_never_from_before_a_write(
    site, monkeypatch
):
    """Two web processes, each with the result it read last. An answer given in one of them, and a
    result stored with a file made again, which no count tells of, are in the next page of both."""
    kept = [page_images.RenderCache[Any](read_results.KEEP_BYTES) for _ in range(2)]
    read: list[str] = []
    event.listen(site.ctx.engine, "before_cursor_execute", lambda *args: read.append(args[2]))

    def items(process: int) -> str:
        monkeypatch.setattr(read_results, "CACHE", kept[process])
        read.clear()
        page = site.browser.get(f"/jobs/{site.job_id}/review?list=1").text
        return page[page.index('id="all-items"') :]

    def was_read() -> bool:
        return any("jobs.result_json " in sql for sql in read)

    first = items(0)
    assert items(1) == first and was_read()
    assert items(1) == first and not was_read()
    assert review(site, "p1-e4", action="reject").status_code == 303  # a heading, in process 1
    answered = items(1)
    assert answered != first and not was_read()
    assert items(0) == answered and was_read()

    with session_scope(site.ctx.factory) as session:
        row = session.get(Job, site.job_id)
        before = DocumentResult.model_validate(row.result_json)
        before.fix_for("p1-e4").status = Status.NEEDS_REVIEW
        stored = before.model_dump(mode="json", exclude={"html"})
        assert output.store_file(session, row, output.moves(row), row.html, {}, stored)
    made_again = items(0)
    assert made_again != answered
    assert items(1) == made_again

    with session_scope(site.ctx.factory) as session:
        retention.delete_jobs(session, [site.job_id])
    assert kept[1].size() == (0, 0)


def test_a_draft_that_cannot_be_drawn_does_not_show_the_version_before_it(site, monkeypatch):
    """The stored file is not made again for a draft, so it does not have the last answer."""
    real = assemble.render_html

    def render_html(**kwargs):
        if kwargs.get("audience") == assemble.CHECKER:
            raise RuntimeError("cannot be drawn")
        return real(**kwargs)

    job = f"/jobs/{site.job_id}"
    monkeypatch.setattr(assemble, "render_html", render_html)
    before = site.browser.get(f"{job}/view").text
    review(site, "p1-e4", action="reject")  # a heading
    after = site.browser.get(f"{job}/view").text
    assert output.version_id(site.job(site.job_id)) in after
    assert after != before and assemble.DRAFT_STATE_META in after


@pytest.mark.parametrize("finished", [False, True])
def test_the_pages_of_a_version_are_looked_for_once(site, monkeypatch, finished):
    """A page turned reads neither the document nor its result again; a write is in the next one."""
    if finished:
        while waiting := decisions(site):
            review(site, waiting[0], action="reject")
    parsed, read = [], []

    class Cutter(page_cut._Cutter):
        def __init__(self, document: str, *args) -> None:
            parsed.append(document)
            super().__init__(document, *args)

    monkeypatch.setattr(page_cut, "_Cutter", Cutter)
    kept = page_images.RenderCache(drafts.CACHE_BYTES)  # holds this test's pages only
    monkeypatch.setattr(drafts, "CACHE", kept)
    engine = site.ctx.engine
    event.listen(engine, "before_cursor_execute", lambda *args: read.append(args[2]))
    job = f"/jobs/{site.job_id}"

    def turned(page: int) -> str:
        response = site.browser.get(f"{job}/preview?page={page}")
        assert response.status_code == 200
        return response.text

    pages = [turned(page) for page in (1, 99)]
    assert "Nothing on this page" in pages[1] and "Nothing on this page" not in pages[0]
    read.clear()
    assert [turned(page) for page in (1, 99)] == pages
    assert len(parsed) == 1
    assert not [sql for sql in read if "jobs.html " in sql or "jobs.result_json " in sql]

    token = csrf_from(site.browser.get(job).text)
    site.browser.post(f"{job}/title", data={"csrf_token": token, "title": "Much, much longer é"})
    titled = turned(1)
    assert "<title>Much, much longer é</title>" in titled
    assert "down a smooth ramp.</p>\n" in titled  # cut in bytes
    kept.drop_job(site.job_id)
    assert turned(1) == titled

    with session_scope(site.ctx.factory) as session:
        retention.delete_jobs(session, [site.job_id])
    assert site.browser.get(f"{job}/preview?page=1").status_code == 404
    assert kept.size() == (0, 0)


def test_a_draft_is_kept_while_it_is_looked_at_and_not_for_long_after(site, monkeypatch):
    """Turning pages keeps it; five minutes without a turn and it is made again."""
    made, real, now = [], assemble.render_html, [1000.0]
    monkeypatch.setattr(page_images, "time", SimpleNamespace(monotonic=lambda: now[0]))
    monkeypatch.setattr(assemble, "render_html", lambda **kw: made.append(1) or real(**kw))

    def asked_after(share: float) -> int:
        now[0] += share * drafts.KEEP_S
        assert site.browser.get(f"/jobs/{site.job_id}/view").status_code == 200
        return len(made)

    assert [asked_after(share) for share in (0, 0.9, 0.9, 1.0)] == [1, 1, 1, 2]


def test_a_page_made_by_an_older_renderer_is_made_again_once(site, monkeypatch):
    """A stored page with no render version (made before pages carried one, or by an older
    release) is made again from the stored result when it is next opened, once, and the
    stored checks become those of the new page. Its pictures are those of the page before."""
    import re

    from readablestem.pipeline import checked_words, html_checks

    site.browser.get(f"/jobs/{site.job_id}")  # the first view makes the stored page
    with session_scope(site.ctx.factory) as session:
        job = session.get(Job, site.job_id)
        assert job is not None and not job.html_stale
        job.html = re.sub(r'<meta name="readablestem-render"[^>]*>\n', "", job.html or "")
        assert assemble.render_version(job.html) == 0
        job.result_json = {
            **(job.result_json or {}),
            "html_checks": [],
            "pipeline_version": "0.4.0",  # converted by an older pipeline than this code
        }
    figure_images.clear_cache()  # the release started a new process
    encoded, encode = [], figure_images._student_image
    monkeypatch.setattr(
        figure_images, "_student_image", lambda *args: encoded.append(1) or encode(*args)
    )
    first = site.browser.get(f"/jobs/{site.job_id}/view").text
    assert assemble.render_version(first) == assemble.RENDER_VERSION
    assert "data:image/" in first and encoded == []
    stored = site.job(site.job_id)
    # The view of a draft carries the draft banner as it leaves, and is made fresh in the
    # checker's words (`audience="checker"`); the stored page has neither.
    assert assemble.DRAFT_STATE_META not in (stored.html or "")
    assert assemble.DRAFT_STATE_META in first
    assert checked_words.CHECK_BEFORE_USE in first
    assert checked_words.CHECK_BEFORE_USE not in (stored.html or "")
    checks = DocumentResult.model_validate(stored.result_json).html_checks
    assert checks == html_checks.static_checks(stored.html or "")
    # The file names the pipeline that converted it, not the one that made the page again.
    assert "ReadableSTEM, pipeline 0.4.0" in (stored.html or "")

    # A page at the current version is not made again for the stored file (a draft is made
    # beside it, and never stored).
    with session_scope(site.ctx.factory) as session:
        job = session.get(Job, site.job_id)
        assert job is not None
        job.html = (stored.html or "").replace("</main>", "<p>Stored as it was.</p></main>")
    assert site.browser.get(f"/jobs/{site.job_id}/view").status_code == 200
    assert "Stored as it was." in (site.job(site.job_id).html or "")


def written_during_renders(site, monkeypatch) -> list:
    """The changes to commit, one from inside each next render, as a write that lands while a
    file is being made does: a list to fill, each entry taking the job's row."""
    from readablestem.web import review as rules

    real, waiting = rules.rerender_job_html, []

    def render(*args, **kwargs):
        if waiting:
            with session_scope(site.ctx.factory) as session:
                job = session.get(Job, site.job_id)
                assert job is not None
                waiting.pop(0)(job)
        return real(*args, **kwargs)

    monkeypatch.setattr(rules, "rerender_job_html", render)
    return waiting


def store(site, result: dict) -> None:
    """Store `result` as a review write does: the file is to be made again."""
    with session_scope(site.ctx.factory) as session:
        job = session.get(Job, site.job_id)
        assert job is not None
        written(job, result)


def written(job, result: dict) -> None:
    from readablestem.web import output
    from readablestem.web.review import bump_result_version

    job.result_json = result
    output.output_changed(job, output.DECISION)
    bump_result_version(job)


def decided(result: dict) -> dict:
    """`result` with every decision made."""
    from readablestem.core.types import Status

    made = DocumentResult.model_validate(result)
    for fix in made.fixes:
        fix.status, fix.reviewed = Status.ACCEPTED, True
    return made.model_dump(mode="json", exclude={"html"})


def made_by_the_release_before(site: Site) -> None:
    """The stored file as the renderer before this one left it."""
    with session_scope(site.ctx.factory) as session:
        job = session.get(Job, site.job_id)
        assert job is not None and job.html
        older = f'content="{assemble.RENDER_VERSION - 1}"'
        job.html = job.html.replace(f'content="{assemble.RENDER_VERSION}"', older)
        assert job.html_version == assemble.RENDER_VERSION - 1


def test_a_title_set_while_the_file_is_made_is_in_the_file(site, monkeypatch):
    """The title is not part of the result, so only the output's own count says it changed."""
    from readablestem.web import output

    store(site, decided(site.job(site.job_id).result_json))

    def titled(words):
        def change(job):
            job.title_override = words
            output.output_changed(job, output.TITLE)

        return change

    # A write lands in every render that does not hold the row: the last one does.
    waiting = written_during_renders(site, monkeypatch)
    waiting += [titled("First"), titled("Second")]
    served = site.browser.get(f"/jobs/{site.job_id}/download")
    assert served.status_code == 200 and not waiting
    assert "Second" in served.text
    stored = site.job(site.job_id)
    assert stored.html == served.text and stored.html_stale is False
    assert output.version_id(stored) in served.text


def test_a_decision_opened_while_the_file_is_made_makes_it_a_draft(site, monkeypatch):
    """Ready when asked for, a draft once the file is made: what leaves is held to the state
    of the file, by every way out and for a person who may only read."""
    from fastapi.testclient import TestClient

    from fixtures.web.support import login
    from readablestem.web.auth import set_allowed
    from readablestem.web.db import JobShare

    with session_scope(site.ctx.factory) as session:
        set_allowed(session, "reader@example.edu", allowed=True)
        session.add(JobShare(job_id=site.job_id, email="reader@example.edu", role="view"))
    reader = TestClient(site.app, follow_redirects=False)
    login(reader, "reader@example.edu")
    still_open = site.job(site.job_id).result_json
    ready = decided(still_open)
    waiting = written_during_renders(site, monkeypatch)

    def get(browser, path):
        store(site, ready)
        waiting.append(lambda job: written(job, still_open))
        response = browser.get(path)
        assert not waiting, path  # the write did land in this render
        return response

    job = f"/jobs/{site.job_id}"
    files = ["/download", "/download/canvas", "/download/cartridge"]
    files += ["/download.docx", "/download.epub"]
    for path in files:
        response = get(site.browser, job + path)
        assert response.status_code == 303, path
        assert response.headers["location"].startswith(f"{job}/draft"), path
    for path in [*files, "/view", "/listen"]:
        assert get(reader, job + path).status_code == 403, path
    assert assemble.DRAFT_STATE_META in get(site.browser, f"{job}/view").text
    assert get(site.browser, "/app/download").status_code == 409  # its one document is held back


@pytest.mark.parametrize("when", ["while it waits", "while it is drawn"])
@pytest.mark.parametrize("gone", ["document", "share"])
def test_a_page_whose_document_or_share_goes_meanwhile_is_not_served(site, monkeypatch, gone, when):
    from fastapi.testclient import TestClient

    from fixtures.web.support import login
    from readablestem.web import drawing
    from readablestem.web import review as review_rules
    from readablestem.web.auth import set_allowed
    from readablestem.web.db import JobShare

    with session_scope(site.ctx.factory) as session:
        set_allowed(session, "reviewer@example.edu", allowed=True)
        session.add(JobShare(job_id=site.job_id, email="reviewer@example.edu", role="review"))
    reviewer = TestClient(site.app, follow_redirects=False)
    login(reviewer, "reviewer@example.edu")
    took = []

    def take_away():
        if not took:
            took.append(gone)
            with session_scope(site.ctx.factory) as session:
                if gone == "document":
                    retention.delete_jobs(session, [site.job_id])
                else:
                    session.delete(session.scalars(select(JobShare)).one())

    place, name = (drawing, "wait_for") if "waits" in when else (review_rules, "rerender_job_html")
    act = getattr(place, name)

    def meanwhile(first, *args, **kwargs):
        if place is drawing:
            drawing.give_back(first)
        take_away()
        return act(first, *args, **kwargs)

    monkeypatch.setattr(place, name, meanwhile)
    assert reviewer.get(f"/jobs/{site.job_id}/preview").status_code == 404
    assert took


def test_a_page_that_would_wait_behind_too_many_is_refused_at_once(site, monkeypatch):
    """Each one that waits keeps a server thread, and every other page needs one."""
    from readablestem.web import drawing

    nobody_else_may = threading.BoundedSemaphore(1)
    nobody_else_may.acquire()
    monkeypatch.setattr(drawing, "_waiting", nobody_else_may)
    drawn_by_another, free = threading.Lock(), threading.Lock()
    drawn_by_another.acquire()
    with session_scope(site.ctx.factory) as session:
        with pytest.raises(drawing.NoTurn):
            drawing.wait_for(session, drawn_by_another)
        drawing.wait_for(session, free)
        # Those behind long documents take no place of a short one's.
        with pytest.raises(drawing.NoTurn) as waited:
            session.info[drawing._WAIT_LEFT] = 0.01
            drawing.wait_for(session, drawn_by_another, short=True)
    assert free.locked()
    assert session.info[drawing._WAIT_LEFT] < 0.01, waited


@pytest.mark.parametrize("work", ["made again after a release", "cut for its pictures"])
def test_people_who_open_a_document_together_all_get_it_and_the_work_is_done_once(
    site, monkeypatch, work
):
    """More of them than may wait: while one request does the work, the rest are not refused."""
    from readablestem.web import drawing, view_pictures
    from readablestem.web import review as review_rules

    store(site, decided(site.job(site.job_id).result_json))
    current = site.browser.get(f"/jobs/{site.job_id}/view")
    assert current.status_code == 200
    place, name = view_pictures, "_cut"
    if "release" in work:
        place, name = review_rules, "rerender_job_html"
        made_by_the_release_before(site)
    real, times, others_answered = getattr(place, name), [], threading.Event()

    def slow(*args, **kwargs):
        times.append(name)
        assert others_answered.wait(30)
        return real(*args, **kwargs)

    monkeypatch.setattr(place, name, slow)
    monkeypatch.setattr(drawing, "_waiting", threading.BoundedSemaphore(2))
    with ThreadPoolExecutor(6) as people:
        answers = [people.submit(site.browser.get, f"/jobs/{site.job_id}/view") for _ in range(6)]
        early = [
            answer.result() for _, answer in zip(range(3), as_completed(answers, 20), strict=False)
        ]
        others_answered.set()
        later = [answer.result() for answer in answers]
    assert len(early) == 3 and {answer.status_code for answer in later} == {200}
    if "release" in work:
        assert len(times) == 1
        assert sum(answer.text == current.text for answer in later) == 3


def everything(site: Site) -> dict:
    """The document's whole row."""
    with session_scope(site.ctx.factory) as session:
        table = Job.__table__
        return dict(session.execute(select(table).where(table.c.id == site.job_id)).one()._mapping)


def idle_worker(site: Site) -> Worker:
    return Worker(
        site.ctx.settings,
        site.ctx.factory,
        converter=site.ctx.converter,
        client_factory=site.ctx.client_factory,
        free_memory=lambda: 10**12,
        purge=True,
    )


def test_an_idle_worker_makes_the_files_of_the_release_before_again(site):
    """The file is the one the first view after the release would make, and nothing else of the
    document moves. A job that waits comes first."""
    store(site, decided(site.job(site.job_id).result_json))
    assert site.browser.get(f"/jobs/{site.job_id}/view").status_code == 200
    current = everything(site)
    made_by_the_release_before(site)
    waits = job_id_from(upload(site.browser, PDF.read_bytes(), filename="waits.pdf"))
    worker = idle_worker(site)
    assert not worker.remake_older()
    assert worker.run_once() == waits
    assert worker.remake_older() and everything(site) == current
    assert not worker.remake_older()


@pytest.mark.parametrize("meanwhile", ["an answer", "deleted", "it fails"])
def test_a_file_that_cannot_be_made_ahead_is_left_as_it_is(site, monkeypatch, meanwhile):
    """An answer given while it is made stays, a deleted document stays deleted, and none is tried
    twice. Whoever opens the document has it made, as without the worker."""
    ready = decided(site.job(site.job_id).result_json)
    store(site, ready)
    assert site.browser.get(f"/jobs/{site.job_id}/view").status_code == 200
    made_by_the_release_before(site)
    real, tries = finished_page.make_isolated, []

    def make(*args, **kwargs):
        tries.append(meanwhile)
        if meanwhile == "it fails":
            raise finished_page.PageFailed("exit status 1")
        with session_scope(site.ctx.factory) as session:
            if meanwhile == "deleted":
                retention.delete_jobs(session, [site.job_id])
            else:
                job = session.get(Job, site.job_id)
                assert job is not None
                job.title_override = "Set meanwhile"
                written(job, ready)
        return real(*args, **kwargs)

    monkeypatch.setattr(finished_page, "make_isolated", make)
    worker = idle_worker(site)
    assert worker.remake_older()
    assert not worker.remake_older() and len(tries) == 1
    view = site.browser.get(f"/jobs/{site.job_id}/view")
    assert view.status_code == (404 if meanwhile == "deleted" else 200)
    if meanwhile != "deleted":
        assert ("Set meanwhile" in view.text) == (meanwhile == "an answer")
        assert site.job(site.job_id).html_version == assemble.RENDER_VERSION


def facts_made_by(site: Site, stamp: str, **said) -> None:
    """The facts the lists read, as another release left them."""
    with session_scope(site.ctx.factory) as session:
        job = session.get(Job, site.job_id)
        assert job is not None and job.state_facts
        # An earlier release kept no language.
        kept = {k: v for k, v in job.state_facts.items() if k[:4] != "lang"}
        job.state_facts = {**kept, "by": stamp, **said}


@pytest.mark.parametrize("where", ["in a child", "small, so in the worker"])
def test_an_idle_worker_makes_what_the_lists_read_current_after_a_release(site, monkeypatch, where):
    """The first list then reads no stored result. Only what an earlier release made is renewed,
    and only while the document would be shown the same and nobody has changed it; the next view
    of the list does the rest."""
    from readablestem.web import older_facts

    if where == "in a child":
        monkeypatch.setattr(older_facts, "SMALL", 0)
    ready = decided(site.job(site.job_id).result_json)
    store(site, ready)
    current = everything(site)
    waits = job_id_from(upload(site.browser, PDF.read_bytes(), filename="waits.pdf"))
    facts_made_by(site, "0.5.9/1")
    worker = idle_worker(site)
    assert not worker.renew_older_facts()
    assert worker.run_once() == waits
    assert worker.renew_older_facts() and everything(site) == current
    assert not worker.renew_older_facts()

    for stamp, said in (("999.0.0/1", {}), ("0.5.9/1", {"remains": "Said otherwise before."})):
        facts_made_by(site, stamp, **said)
        left = everything(site)
        worker = idle_worker(site)
        while worker.renew_older_facts():
            pass
        assert everything(site) == left
        assert site.browser.get("/app").status_code == 200
        assert everything(site) == current

    real = older_facts.renewed

    def answered():
        store(site, ready)
        facts_made_by(site, "0.5.9/1")

    def file_made_by_the_release_before():  # still running: no version moves, nor its stamp
        facts_made_by(site, "0.5.9/1", remains="Said by the file it made.")

    for change in (answered, file_made_by_the_release_before):
        after: list[dict] = []

        def meanwhile(*args, change=change, after=after, **kwargs):
            made = real(*args, **kwargs)
            change()
            after.append(everything(site))
            return made

        facts_made_by(site, "0.5.9/1")
        monkeypatch.setattr(older_facts, "renewed", meanwhile)
        assert idle_worker(site).renew_older_facts()
        assert after == [everything(site)]


def test_a_title_set_while_many_wait_for_the_file_costs_one_more_render(site, monkeypatch):
    from readablestem.web import output
    from readablestem.web import review as review_rules

    store(site, decided(site.job(site.job_id).result_json))

    def titled(job):
        time.sleep(0.5)  # the others have asked too
        job.title_override = "Second"
        output.output_changed(job, output.TITLE)

    written_during_renders(site, monkeypatch).append(titled)
    render, renders = review_rules.rerender_job_html, []
    monkeypatch.setattr(
        review_rules, "rerender_job_html", lambda *a, **k: renders.append(1) or render(*a, **k)
    )
    with ThreadPoolExecutor(6) as people:
        answers = list(people.map(site.browser.get, [f"/jobs/{site.job_id}/view"] * 6))
    assert all(a.status_code == 200 and "Second" in a.text for a in answers)
    assert len(renders) == 2

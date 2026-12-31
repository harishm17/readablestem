"""LaTeX source uploads through the web app (`FEATURE_LATEX_SOURCE`): the form, every refusal and
what it costs (nothing), the stored job, a failed conversion, and (where LaTeXML and a working
sandbox exist) a real conversion through the worker, the job page, the review and the file.

The archive and sandbox layers have their own tests (test_archive_intake.py, test_source_*.py);
here the web routes are the subject."""

from __future__ import annotations

import html
import io
import re
import stat
import zipfile

import pytest
from sqlalchemy import select

from fixtures import office
from fixtures.web.support import ALICE, WebEnv, csrf_from, job_id_from, login, make_pdf
from readablestem.core import sandbox
from readablestem.core.types import DocumentResult, Kind, Status
from readablestem.pipeline.checked_words import READY_ALL
from readablestem.pipeline.run import convert_pdf
from readablestem.source import envelope, latexml
from readablestem.source import pandoc as pandoc_step
from readablestem.source.convert import SourceFailed
from readablestem.web.db import Blob, Job, JobStatus, QuotaDay, session_scope
from readablestem.web.isolated_convert import ConversionFailed
from source_support import LOSSES, fixture, loss_upload, make_zip, needs_latexml, png_bytes

ARTICLE = "\\documentclass{article}\n\\begin{document}\nHello $x^2$.\n\\end{document}\n"


@pytest.fixture
def available(monkeypatch):
    """LaTeXML and the sandbox are there (not run): for the tests about the web side only."""
    monkeypatch.setattr(latexml, "installed", lambda: True)
    monkeypatch.setattr(sandbox, "available", lambda: True)


@pytest.fixture
def web(tmp_path, available):
    env = WebEnv(tmp_path, feature_latex_source=True)
    with env.running() as client:
        env.allow(ALICE)
        login(client, ALICE)
        env.browser = client
        yield env


def send(client, data: bytes, filename: str, **fields):
    token = csrf_from(client.get("/app").text)
    return client.post(
        "/jobs",
        data={"csrf_token": token, **fields},
        files={"pdf": (filename, data, "application/octet-stream")},
    )


def jobs(env) -> list[Job]:
    with session_scope(env.ctx.factory) as session:
        return list(session.scalars(select(Job)))


def pages_used(env) -> int:
    with session_scope(env.ctx.factory) as session:
        return sum(row.pages for row in session.scalars(select(QuotaDay)))


def stored(env, job_id: str) -> Blob:
    with session_scope(env.ctx.factory) as session:
        blob = session.scalar(select(Blob).where(Blob.job_id == job_id, Blob.kind == "upload"))
        assert blob is not None
        session.expunge(blob)
        return blob


def blob_count(env) -> int:
    with session_scope(env.ctx.factory) as session:
        return len(list(session.scalars(select(Blob))))


def refused(env, data: bytes, filename: str, **fields) -> str:
    """Upload and expect a refusal that cost nothing; the page's text."""
    response = send(env.browser, data, filename, **fields)
    assert response.status_code in {400, 413, 415, 422, 429, 503}, response.status_code
    assert jobs(env) == [] and pages_used(env) == 0
    return response.text


# ------------------------------------------------------------------ the form and the switch


def test_with_the_switch_off_a_tex_file_is_not_a_pdf(tmp_path):
    env = WebEnv(tmp_path)  # FEATURE_LATEX_SOURCE is off by default
    with env.running() as client:
        env.allow(ALICE)
        login(client, ALICE)
        page = client.get("/app").text
        assert "data-latex" not in page and "main_file" not in page and ".zip" not in page
        assert "LaTeX file" not in page
        env.browser = client
        assert "is not a PDF" in refused(env, ARTICLE.encode(), "paper.tex")
        assert "is not a PDF" in refused(env, make_zip({"main.tex": ARTICLE}), "paper.zip")


# ------------------------------------------------------------------ accepted


def test_a_zip_is_stored_with_its_main_file_and_a_longer_one_costs_more(web):
    body = "word " * 1500  # 7,500 characters: three pages
    long = f"\\documentclass{{article}}\\begin{{document}}{body}\\end{{document}}"
    data = make_zip({"paper.tex": long, "fig.png": png_bytes()})
    response = send(web.browser, data, "project.zip")
    assert response.status_code == 303
    [job] = jobs(web)
    assert job.page_count == 3 and pages_used(web) == 3
    assert "counts as 3 pages" in web.browser.get("/app").text  # an estimate, not a count
    blob = stored(web, job.id)
    assert blob.media_type == "application/x-readablestem-zip"
    assert envelope.unwrap(bytes(blob.content))[:2] == ("zip", "paper.tex")


def test_several_files_each_become_a_document_or_say_why(web):
    from fixtures.web.support import make_pdf

    token = csrf_from(web.browser.get("/app").text)
    response = web.browser.post(
        "/jobs",
        data={"csrf_token": token},
        files=[
            ("pdf", ("notes.pdf", make_pdf(1), "application/pdf")),
            ("pdf", ("paper.tex", ARTICLE.encode(), "text/plain")),
            ("pdf", ("bad.zip", make_zip({"a.tex": "\\section{x}"}), "application/zip")),
        ],
    )
    assert response.status_code == 303
    page = web.browser.get(response.headers["location"]).text
    assert "paper.tex" in page and "notes.pdf" in page and "No main file" in page
    assert len(jobs(web)) == 2


# ------------------------------------------------------------------ refused, at no cost


def test_a_plain_escape_is_refused_with_the_pdf_advice(web):
    snippet, words = ("\\immediate\\write18{id}", "not allowed")
    source = f"\\documentclass{{article}}\\begin{{document}}{snippet}\\end{{document}}"
    for upload in ((source.encode(), "a.tex"), (make_zip({"main.tex": source}), "a.zip")):
        text = refused(web, *upload)
        assert words in text and "upload the PDF instead" in text
        assert "root:" not in text and snippet not in text  # the source is never echoed


def zip_with_attr(name: str, data: bytes, attr: int) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        info = zipfile.ZipInfo(name)
        info.external_attr = attr
        archive.writestr(info, data)
    return buffer.getvalue()


def test_a_bad_zip_is_refused_with_a_plain_message(web):
    data = zip_with_attr("main.tex", b"/etc/passwd", (stat.S_IFLNK | 0o777) << 16)
    text = refused(web, data, "project.zip")
    assert "unsafe path or link" in text and "project.zip" in text
    assert "upload the PDF instead" in text or "Zip the project again" in text
    assert 'href="/help/latex"' in text  # the page that says what each message means


def test_a_source_over_the_page_limit_is_refused(web):
    assert web.settings.max_pages_per_job == 5
    long = "\\documentclass{article}\\begin{document}" + "word " * 3200 + "\\end{document}"
    text = refused(web, long.encode(), "long.tex")
    assert "longer than one conversion takes" in text


def test_without_latexml_or_a_sandbox_the_answer_is_upload_the_pdf(web, monkeypatch):
    monkeypatch.setattr(latexml, "installed", lambda: False)
    response = send(web.browser, ARTICLE.encode(), "a.tex")
    assert response.status_code == 503 and "not available on this server" in response.text
    assert "Compile it to a PDF and choose that here instead" in response.text
    assert response.headers["retry-after"] == "3600"
    assert jobs(web) == [] and pages_used(web) == 0
    monkeypatch.setattr(latexml, "installed", lambda: True)
    monkeypatch.setattr(sandbox, "available", lambda: False)
    assert send(web.browser, ARTICLE.encode(), "a.tex").status_code == 503


def test_a_refused_source_is_not_logged_with_its_content(web, caplog):
    import logging

    caplog.set_level(logging.INFO)
    secret = "\\documentclass{article}\\begin{document}SECRET-DOC-TEXT\\immediate\\write18{id}"
    send(web.browser, secret.encode(), "SECRET-FILENAME.tex")
    assert "SECRET-DOC-TEXT" not in caplog.text and "SECRET-FILENAME" not in caplog.text


def test_the_quota_is_enforced_for_a_source_like_for_a_pdf(tmp_path, available):
    env = WebEnv(tmp_path, feature_latex_source=True, per_user_daily_page_quota=1)
    with env.running() as client:
        env.allow(ALICE)
        login(client, ALICE)
        env.browser = client
        long = "\\documentclass{article}\\begin{document}" + "word " * 1500 + "\\end{document}"
        text = refused(env, long.encode(), "long.tex")
        # 7,500 characters is an estimate of pages, not a count of them
        assert (
            "long.tex counts as 3 pages" in text and "today" in text and "long.tex has" not in text
        )


def test_deleting_a_source_job_leaves_no_row_and_no_stored_file(web):
    job_id = queue_source(web, "paper.zip", make_zip({"main.tex": ARTICLE}))
    assert stored(web, job_id).content  # the file as uploaded is the job's one stored copy
    token = csrf_from(web.browser.get("/app").text)
    gone = web.browser.post(f"/jobs/{job_id}/delete", data={"csrf_token": token, "confirm": "yes"})
    assert gone.status_code == 303
    assert jobs(web) == [] and blob_count(web) == 0


# ------------------------------------------------------------------ the job


def queue_source(web, filename: str = "paper.tex", data: bytes | None = None) -> str:
    response = send(web.browser, data or ARTICLE.encode(), filename)
    assert response.status_code == 303
    return job_id_from(response)


def test_a_failed_source_conversion_fails_the_job_cleanly(web):
    job_id = queue_source(web)
    web.converter.raises = SourceFailed("source_timeout")
    web.run_worker()
    job = web.job(job_id)
    assert job.status == JobStatus.FAILED and job.error_code == "source_timeout"
    page = web.browser.get(f"/jobs/{job_id}")
    assert page.status_code == 200 and "Trying again will not" in page.text
    assert "Try again" not in page.text and "splitting the PDF" not in page.text
    assert 'href="/help/latex"' in page.text
    assert job.result_json is None  # nothing half-made is kept
    # One that used up its time stays counted; any other stop comes before a page is converted
    # and gives its pages back, once: "Try again" is not offered.
    counted = pages_used(web)
    assert counted == job.page_count
    job_id = queue_source(web)
    assert pages_used(web) == 2 * counted
    web.converter.raises = SourceFailed("source_unsupported_package")
    web.run_worker()
    assert web.job(job_id).status == JobStatus.FAILED and pages_used(web) == counted
    assert "Try again" not in web.browser.get(f"/jobs/{job_id}").text


def test_a_source_out_of_time_beside_another_document_converts_again_alone(web):
    """Once. Out of time with the machine to itself, it has failed."""
    first = job_id_from(send(web.browser, make_pdf(1), "first.pdf"))
    worker = web.worker()
    assert worker.claim().job_id == first
    source = queue_source(web)
    web.converter.raises = SourceFailed("source_timeout")
    assert web.run_worker() == source
    assert web.job(source).status == JobStatus.QUEUED
    assert worker.claim() is None  # not beside the first
    web.finish(first)
    again = worker.claim()
    assert again.job_id == source
    last = job_id_from(send(web.browser, make_pdf(2), "last.pdf"))
    assert worker.claim() is None  # nor another beside it
    worker.process(again)
    assert web.job(source).error_code == "source_timeout"
    assert worker.claim().job_id == last


def test_a_source_stop_after_paid_model_calls_keeps_its_pages(web):
    job_id = queue_source(web)
    web.converter.raises = ConversionFailed("timeout")
    web.run_worker()
    with session_scope(web.ctx.factory) as session:
        session.get_one(Job, job_id).model_calls = 9  # what the first try asked, and paid for
    token = csrf_from(web.browser.get("/app").text)
    web.browser.post(f"/jobs/{job_id}/retry", data={"csrf_token": token})
    web.converter.raises = SourceFailed("source_failed")
    web.run_worker()
    assert web.job(job_id).error_code == "source_failed" and pages_used(web) == 1


# ------------------------------------------------------------------ a real conversion


@needs_latexml
@pytest.mark.parametrize("name", ["missing_input", "tikz_figure", "figure_text"])
def test_a_source_that_loses_content_never_ends_as_converted(name, tmp_path, caplog):
    """A source that would lose content stops and names why, or its file holds what it would
    have lost and the page never claims more than it converted (SW42.2, SW42.4)."""
    import logging

    caplog.set_level(logging.INFO)
    row = LOSSES[name]
    env = WebEnv(tmp_path, feature_latex_source=True)
    env.converter = convert_pdf  # ty: ignore[invalid-assignment]
    with env.running() as client:
        env.allow(ALICE)
        login(client, ALICE)
        data, filename = loss_upload(name)
        response = send(client, data, filename)
        assert response.status_code == 303
        job_id = job_id_from(response)
        env.run_worker()
        job = env.job(job_id)
        page = client.get(f"/jobs/{job_id}").text
        # What the page tells the person to do is something they can do: each link answers.
        for link in re.findall(r'<a [^>]*href="(/[^"#]*)"', page.split("<main", 1)[-1]):
            assert client.get(html.unescape(link)).status_code < 400, link
        if row.code is None:
            assert job.status == JobStatus.DONE and job.result_json is not None
            assert row.shown in (job.html or "")
            kinds = [e["kind"] for e in job.result_json["elements"]]
            assert kinds.count("figure") == row.figures
            if row.decision is not None:  # the item that shows it waits for the instructor
                assert READY_ALL not in page  # SW7: never claims the whole file
                fixes = job.result_json["fixes"]
                codes = [c.get("code") for f in fixes for c in f.get("checks") or []]
                assert row.decision in [*codes, *(f.get("reason") for f in fixes)]
            return
        assert job.status == JobStatus.FAILED and job.error_code == row.code
        assert job.result_json is None  # nothing a student could be given
        assert READY_ALL not in page and "Try again" not in page
        assert html.escape(row.shown, quote=False) in page  # the file or command is named
    assert row.shown not in caplog.text  # names stay out of the logs


@needs_latexml
class TestRealConversion:
    @pytest.fixture
    def done(self, tmp_path, monkeypatch):
        monkeypatch.undo()  # the real checks, not the stand-ins above
        env = WebEnv(tmp_path, feature_latex_source=True, max_pages_per_job=30, max_source_pages=30)
        env.converter = convert_pdf  # ty: ignore[invalid-assignment]
        with env.running() as client:
            env.allow(ALICE)
            login(client, ALICE)
            env.browser = client
            data = make_zip({"main.tex": fixture("rich.tex"), "fig1.png": png_bytes()})
            response = send(client, data, "rich.zip")
            assert response.status_code == 303
            job_id = job_id_from(response)
            assert env.run_worker() == job_id
            yield env, job_id

    def test_the_job_page_and_the_review_work_without_a_page_to_show(self, done):
        env, job_id = done
        page = env.browser.get(f"/jobs/{job_id}")
        assert page.status_code == 200 and "LaTeX source" in page.text
        assert "revised version" not in page.text and "?revises=" not in page.text
        review = env.browser.get(f"/jobs/{job_id}/review?list=1")
        assert review.status_code == 200 and "LaTeX source" in review.text
        shown = review.text.partition("<main")[2]
        assert "in the PDF" not in shown and "your pdf" not in shown.lower()
        assert f"/jobs/{job_id}/review?page=" not in shown  # no link to a page there is not
        result = DocumentResult.model_validate(env.job(job_id).result_json)
        report = result.source_report  # the fixture is read whole (SW42.4)
        assert report is not None and (report.unread_words, report.unread_pictures) == (0, 0)
        formula = next(f for f in result.fixes if f.kind is Kind.EQUATION and f.pending)
        table = next(f for f in result.fixes if f.kind is Kind.TABLE)
        # A kept link to the list of before leads to the item in the one screen.
        old = f"/jobs/{job_id}/review/list?at=item-{formula.element_id}"
        moved = env.browser.get(old, follow_redirects=True)
        assert (
            moved.status_code == 200
            and f'action="/jobs/{job_id}/review/{formula.element_id}"' in moved.text
        )
        # "Reject" keeps a formula as written; a table with nothing to keep is refused.
        token = csrf_from(review.text)
        for fix in (table, formula):
            env.browser.post(
                f"/jobs/{job_id}/review/{fix.element_id}",
                data={"csrf_token": token, "action": "reject"},
            )
        after = DocumentResult.model_validate(env.job(job_id).result_json)
        assert after.fix_for(table.element_id).status is Status.ACCEPTED  # ty: ignore[possibly-missing-attribute]
        assert after.fix_for(formula.element_id).status is Status.REJECTED  # ty: ignore[possibly-missing-attribute]
        # No picture, so no alt text: a description would be in no file, and is refused.
        described = env.browser.post(
            f"/jobs/{job_id}/review/{formula.element_id}",
            data={"csrf_token": token, "action": "describe", "description": "Speed over time."},
        )
        assert described.status_code == 422
        student = env.browser.get(f"/jobs/{job_id}/view").text
        assert "not available" not in student and "\\badmacro" in student
        assert "web version of a LaTeX source from your course" in student


# ------------------------------------------------------- Word read from the file (WS18.14, 18.15)


@pytest.mark.skipif(
    not (pandoc_step.installed() and sandbox.available()),
    reason="needs pandoc and a working sandbox (bubblewrap or Landlock)",
)
def test_with_the_word_switch_on_a_docx_is_read_from_the_file_and_not_made_into_a_pdf(tmp_path):
    env = WebEnv(tmp_path, feature_word_source=True)
    env.converter = convert_pdf  # ty: ignore[invalid-assignment]
    with env.running() as client:
        env.allow(ALICE)
        login(client, ALICE)
        response = send(client, office.docx_with_equation(), "notes.docx")
        assert response.status_code == 303
        job_id = job_id_from(response)
        [job] = jobs(env)
        blob = stored(env, job_id)
        assert blob.media_type == "application/x-readablestem-docx"
        assert envelope.unwrap(bytes(blob.content))[0] == "docx" and job.office_json is not None
        assert env.run_worker() == job_id
        done = env.job(job_id)
        assert done.status == JobStatus.DONE and done.result_json is not None
        result = DocumentResult.model_validate(done.result_json)
        # no model call: the maths and the picture's description are the file's own
        assert result.origin == "docx" and result.stats.model_calls == 0
        equation = next(f for f in result.fixes if f.kind is Kind.EQUATION)
        assert equation.status is Status.ACCEPTED and equation.equation is not None
        assert "web version of a Word file" in (done.html or "")
        assert f'id="cmp-{job_id}"' not in client.get("/app").text  # no PDF to compare it with
        page = client.get(f"/jobs/{job_id}").text
        assert "was read from the file itself" in page and "turned into a tagged PDF" not in page
        # No compile witness ran for a source: the page says so beside how the file was read,
        # the record says it was not checked, and it holds nothing back.
        said = " ".join(page.split())
        assert "not compared with its printed pages" in said
        assert READY_ALL in said
        sheet = client.get(f"/jobs/{job_id}/record.csv").text
        assert "not compared with its printed pages" in sheet
        # a file has no pages: the record does not count its reading's one as a page
        assert "document,Pages" not in sheet
        assert "<dt>Pages</dt>" not in client.get(f"/jobs/{job_id}/record").text
        assert client.get(f"/jobs/{job_id}/review").status_code == 200
        # the notice says the Word file is kept as uploaded, and deleting removes every copy
        assert "the Word .docx file" in " ".join(client.get("/privacy").text.split())
        token = csrf_from(client.get("/app").text)
        gone = client.post(f"/jobs/{job_id}/delete", data={"csrf_token": token, "confirm": "yes"})
        assert gone.status_code == 303 and jobs(env) == [] and blob_count(env) == 0

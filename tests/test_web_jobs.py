"""Uploads, quotas, the spend-cap page, job status, results and ownership."""

from __future__ import annotations

import asyncio
import re
from datetime import UTC, datetime, timedelta

import pymupdf
import pytest
from sqlalchemy import event, func, select
from starlette.requests import Request

from fixtures.web.support import (
    ALICE,
    BOB,
    WebEnv,
    csrf_from,
    encrypted_pdf,
    fetch,
    job_id_from,
    login,
    make_pdf,
    token,
    upload,
)
from readablestem.core import structure_move
from readablestem.pipeline import source_facts, tagged
from readablestem.web.database import as_utc, utc_today
from readablestem.web.db import Blob, Job, QuotaDay, SpendDay, User, session_scope, upload_of
from readablestem.web.routes.jobs import content_disposition, download_filename
from readablestem.web.security import VIEW_CSP
from readablestem.web.uploads import (
    UploadRejected,
    inspect_pdf,
    inspect_pdf_isolated,
    read_upload_form,
)
from tagged_support import alternating, walled_file


@pytest.fixture
def web(tmp_path):
    env = WebEnv(tmp_path)
    with env.running() as client:
        env.allow(ALICE)
        env.allow(BOB)
        login(client, ALICE)
        env.browser = client
        yield env


def count(env, model) -> int:
    with session_scope(env.ctx.factory) as session:
        return int(session.scalar(select(func.count()).select_from(model)) or 0)


def finished_job(env) -> str:
    job_id = job_id_from(upload(env.browser, make_pdf(2)))
    assert env.run_worker() == job_id
    return job_id


# --------------------------------------------------------------------------- upload


def test_upload_queues_a_job_with_the_pdf_and_24_hour_retention(web):
    pdf = make_pdf(2)
    response = upload(web.browser, pdf, filename="Week 3 notes.pdf")
    assert response.status_code == 303
    job = web.job(job_id_from(response))
    assert job.status == "queued" and job.page_count == 2
    assert job.filename == "Week 3 notes.pdf"
    assert job.opt_in_retention is False
    keep = as_utc(job.retain_until) - as_utc(job.created_at)
    assert keep == timedelta(hours=24)
    with session_scope(web.ctx.factory) as session:
        blob = session.scalar(select(Blob).where(Blob.job_id == job.id))
        assert blob is not None and blob.kind == "upload"
        assert not structure_move.has_tree(pymupdf.open(stream=blob.content))  # as it is run
        assert (
            pymupdf.open(stream=blob.content)[1].get_text()
            == pymupdf.open(stream=pdf)[1].get_text()
        )
        # The server keeps the digest of the bytes the move wrote with the job: a child is told to
        # skip the move only for stored bytes that still have it (never for bytes that say so).
        assert blob.moved_sha256 == structure_move.digest(blob.content)
        assert isinstance(upload_of(session, job.id), structure_move.Moved)
        blob.moved_sha256 = "0" * 64  # not what was stored: moved again, by whoever opens it
        session.flush()
        assert not isinstance(upload_of(session, job.id), structure_move.Moved)
        session.rollback()
    # A tagged file is stored with its structure tree moved off the catalog (MuPDF never runs a
    # page of a file that has one), and its conversion is handed those bytes: the tree is still
    # read.
    hostile = walled_file(alternating(4_000))
    job = web.job(job_id_from(upload(web.browser, hostile, filename="tagged.pdf")))
    with session_scope(web.ctx.factory) as session:
        blob = session.scalar(select(Blob).where(Blob.job_id == job.id))
        assert blob is not None and blob.content != hostile
        stored = pymupdf.open(stream=blob.content)
        assert stored.xref_get_key(stored.pdf_catalog(), "StructTreeRoot")[0] == "null"
        assert stored.xref_get_key(stored.pdf_catalog(), "RSStructTreeRoot")[0] == "xref"
    web.run_worker()  # the first upload
    assert web.run_worker() == job.id
    read = web.converter.calls[-1]["pdf"]  # what the conversion is handed
    assert read == blob.content and isinstance(read, structure_move.Moved)
    assert tagged.read(read, [0]).alt_count == 2
    assert source_facts.structure_notices(read) == []


def test_an_upload_sent_twice_with_its_request_token_makes_one_document(web):
    """The one submit rule (SW43): the upload form's token rides in its action (the
    handler reads the body itself); sent again, the first answer comes back and nothing
    is uploaded twice."""

    action = re.search(r'action="(/jobs\?request_token=[^"]+)"', web.browser.get("/app").text)
    assert action, "the upload form carries a request token"
    pdf = {"pdf": ("notes.pdf", make_pdf(2), "application/pdf")}
    sent = [
        web.browser.post(action.group(1), data={"csrf_token": token(web.browser)}, files=pdf)
        for _ in range(2)
    ]
    assert [r.status_code for r in sent] == [303, 303]
    assert sent[0].headers["location"] == sent[1].headers["location"]
    assert count(web, Job) == 1


def test_sharing_with_the_developer_keeps_the_job_for_30_days(web):
    job = web.job(job_id_from(upload(web.browser, make_pdf(1), share=True)))
    assert job.opt_in_retention is True and job.retention_mode == "dev"
    assert as_utc(job.retain_until) - as_utc(job.created_at) == timedelta(days=30)


def test_keeping_alone_is_seven_days_and_nobody_else_looks(web):
    job = web.job(job_id_from(upload(web.browser, make_pdf(1), keep=True)))
    assert job.opt_in_retention is False and job.retention_mode == "week"
    assert as_utc(job.retain_until) - as_utc(job.created_at) == timedelta(days=7)


def test_the_keep_checkboxes_are_off_by_default(web):
    page = web.browser.get("/app").text
    for box in ("keep", "share"):
        assert f'id="{box}"' in page
        checkbox = page[page.index(f'id="{box}"') - 60 : page.index(f'id="{box}"') + 120]
        assert "checked" not in checkbox
    assert "Keep for 7 days" in page
    assert "Also let ReadableSTEM look at the results (30 days)" in page


@pytest.mark.parametrize(
    ("data", "status", "message"),
    [
        (b"PK\x03\x04 a zip file pretending", 415, "not a PDF"),
        (b"", 400, "notes.pdf is empty"),
        (b"%PDF-1.7\nnot really a pdf at all", 422, "could not be opened"),
    ],
)
def test_upload_rejects_files_that_are_not_readable_pdfs(web, data, status, message):
    response = upload(web.browser, data, filename="notes.pdf")
    assert response.status_code == status
    assert message in response.text
    assert 'href="#pdf"' in response.text  # error summary linked to the file input
    assert 'aria-invalid="true"' in response.text
    assert count(web, Job) == 0


def test_upload_rejects_encrypted_pdfs(web):
    response = upload(web.browser, encrypted_pdf())
    assert response.status_code == 422
    assert "password-protected" in response.text
    assert count(web, Job) == 0


def test_upload_rejects_too_many_pages(web):
    response = upload(web.browser, make_pdf(6))  # max_pages_per_job=5 in tests
    assert response.status_code == 422
    assert "notes.pdf has 6 pages; one file is up to 5 pages" in response.text
    assert count(web, Job) == 0


def test_upload_rejects_files_over_the_size_limit(web):
    big = make_pdf(1) + b"%" + b"x" * (1024 * 1024)  # max_upload_mb=1 in tests
    response = upload(web.browser, big)
    assert response.status_code == 413
    assert "larger than 1 MB" in response.text
    assert count(web, Job) == 0


def test_upload_with_a_forged_csrf_token_is_refused(web):
    response = upload(web.browser, make_pdf(1), csrf="forged")
    assert response.status_code == 403
    assert count(web, Job) == 0


def test_size_limit_is_enforced_while_streaming():
    """A body that never ends is cut off just after the limit, not buffered."""
    received = 0
    head = (
        b'--b\r\nContent-Disposition: form-data; name="pdf"; filename="a.pdf"\r\n'
        b"Content-Type: application/pdf\r\n\r\n%PDF-1.7\n"
    )

    async def receive():
        nonlocal received
        received += 1
        body = head if received == 1 else b"x" * 65536
        return {"type": "http.request", "body": body, "more_body": True}

    scope = {
        "type": "http",
        "method": "POST",
        "path": "/jobs",
        "headers": [(b"content-type", b"multipart/form-data; boundary=b")],
    }

    async def run():
        with pytest.raises(UploadRejected) as exc:
            await read_upload_form(Request(scope, receive), max_bytes=100_000)
        return exc.value

    error = asyncio.run(run())
    assert error.code == "too_large"
    assert received <= 4  # 100 kB + 64 kB of form room = 3 chunks of 64 kB


def test_isolated_and_in_process_inspection_agree():
    for data, expected in [(make_pdf(3), 3), (encrypted_pdf(), "encrypted"), (b"nope", "not_pdf")]:
        results = []
        for inspect in (inspect_pdf, inspect_pdf_isolated):
            try:
                results.append(inspect(data, max_pages=10))
            except UploadRejected as exc:
                results.append(exc.code)
        assert results == [expected, expected]


# --------------------------------------------------------------------------- limits


def test_uploads_in_progress_are_bounded_in_total_and_per_user(web):
    """Each upload costs about three times its size in memory and nothing limited how
    many ran at once: ten 19 MB uploads took the web process from 225 MB to 802 MB."""
    gate = web.ctx.uploads
    assert gate.limit == web.settings.max_concurrent_uploads
    with session_scope(web.ctx.factory) as session:
        alice_id = session.scalar(select(User.id).where(User.email == ALICE))
    assert alice_id is not None

    assert gate.enter(alice_id) is None  # an upload of Alice's is still in progress
    try:
        response = upload(web.browser, make_pdf(1))
        assert response.status_code == 429 and response.headers["retry-after"] == "10"
        assert "Another upload of yours is still being checked" in response.text
    finally:
        gate.leave(alice_id)

    others = [f"someone-{i}" for i in range(gate.limit)]
    for other in others:
        assert gate.enter(other) is None
    try:
        response = upload(web.browser, make_pdf(1))
        assert response.status_code == 503 and "Too many uploads right now" in response.text
    finally:
        for other in others:
            gate.leave(other)
    assert count(web, Job) == 0

    assert upload(web.browser, make_pdf(1)).status_code == 303
    assert gate.in_progress == 0  # released after a success ...
    assert upload(web.browser, b"not a pdf").status_code == 415
    assert gate.in_progress == 0  # ... and after a rejection


def test_daily_page_quota_returns_429_and_changes_nothing(web):
    for _ in range(4):  # quota 20 pages; 4 x 5 pages fits exactly
        assert upload(web.browser, make_pdf(5)).status_code == 303
    response = upload(web.browser, make_pdf(1), filename="week5.pdf")
    assert response.status_code == 429
    # The upload page again, naming the file; no form that can only fail (UX review MF20).
    assert "week5.pdf has 1 page, and you have used all 20 pages" in response.text
    assert 'href="#upload-closed"' in response.text and 'id="upload-closed"' in response.text
    assert 'id="pdf"' not in response.text
    assert response.headers.get("retry-after")
    assert count(web, Job) == 4
    with session_scope(web.ctx.factory) as session:
        assert session.scalar(select(QuotaDay.pages)) == 20
    page = web.browser.get("/app")
    assert "You have converted all 20 pages you can today" in page.text
    assert 'action="/jobs"' not in page.text


@pytest.mark.parametrize("hour", [3, 22])
def test_a_refusal_that_says_to_come_back_sends_the_time_it_says(web, monkeypatch, hour):
    """The daily allowance and the day's spend pause both start again at midnight UTC: the
    words say so and `Retry-After` is the time left to it, whatever the time of day (it
    was an hour, always)."""
    from readablestem.web import quota

    class At(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime(2026, 11, 18, hour, 30, tzinfo=UTC)

    monkeypatch.setattr(quota, "datetime", At)
    left = int(timedelta(hours=24 - hour, minutes=-30).total_seconds())
    for _ in range(4):
        assert upload(web.browser, make_pdf(5)).status_code == 303
    response = upload(web.browser, make_pdf(1))
    assert response.status_code == 429 and "starts again at midnight UTC" in response.text
    assert int(response.headers["retry-after"]) == left
    with session_scope(web.ctx.factory) as session:
        session.add(SpendDay(day=utc_today(), spent_usd=5.0, held_usd=0.0))  # cap is $5
    paused = upload(web.browser, make_pdf(1))
    assert paused.status_code == 503 and "open again at midnight UTC" in paused.text
    assert int(paused.headers["retry-after"]) == left


def test_quota_is_per_user(web):
    for _ in range(4):
        upload(web.browser, make_pdf(5))
    other = web.client()
    login(other, BOB)
    assert upload(other, make_pdf(5)).status_code == 303


def test_when_the_daily_spend_cap_is_reached_uploads_get_a_friendly_503(web):
    with session_scope(web.ctx.factory) as session:
        session.add(SpendDay(day=utc_today(), spent_usd=5.0, held_usd=0.0))  # cap is $5
    page = web.browser.get("/app")
    assert "Conversions are paused for today" in page.text
    response = upload(web.browser, make_pdf(1))
    assert response.status_code == 503
    assert "Conversions are paused for today" in response.text
    assert "Nothing was uploaded" in response.text
    assert count(web, Job) == 0


@pytest.mark.parametrize("offline", [False, True])
def test_a_tiny_spend_cap_refuses_live_uploads_but_not_offline_replay(tmp_path, offline):
    """Offline replay bills nothing, so it needs no headroom under the cap (a live upload
    needs room for one model call)."""
    env = WebEnv(
        tmp_path,
        daily_spend_cap_usd=0.01,
        model_answers_file=tmp_path / "answers.jsonl" if offline else None,
        model_answers_offline=offline,
    )
    with env.running() as client:
        env.allow(ALICE)
        login(client, ALICE)
        response = upload(client, make_pdf(1))
        if not offline:
            assert response.status_code == 503
            return
        job_id = job_id_from(response)
        assert env.run_worker() == job_id
        assert env.job(job_id).status == "done"


# --------------------------------------------------------------------------- status


def test_status_poll_after_the_session_ends_sends_the_page_to_sign_in(web):
    job_id = job_id_from(upload(web.browser, make_pdf(1)))
    web.browser.cookies.clear()
    response = web.browser.get(f"/jobs/{job_id}/status?v=x", headers={"HX-Request": "true"})
    assert response.status_code == 401
    assert response.headers["hx-redirect"] == "/login"  # not a sign-in page swapped in


@pytest.mark.parametrize("poll", ["status", "progress"])
def test_a_poll_of_a_job_still_converting_does_not_read_its_stored_result(web, poll):
    """A retried job is converting again but still holds its earlier result and page, which
    are megabytes for a long document. A poll runs every few seconds and needs neither."""
    job_id = finished_job(web)
    with session_scope(web.ctx.factory) as session:
        session.get(Job, job_id).status = "running"
    read: list[str] = []

    def spy(conn, cursor, statement, parameters, context, executemany):
        head = statement.split(" FROM ")[0]
        if "jobs.result_json" in head or "jobs.html," in head or head.endswith("jobs.html"):
            read.append(statement)

    engine = web.ctx.factory.kw["bind"]
    event.listen(engine, "before_cursor_execute", spy)
    try:
        response = web.browser.get(f"/jobs/{job_id}/{poll}", headers={"HX-Request": "true"})
    finally:
        event.remove(engine, "before_cursor_execute", spy)
    assert response.status_code == 200
    assert read == []


@pytest.mark.parametrize(
    ("fragment", "page"),
    [
        ("/jobs/{id}/status", "/jobs/{id}"),
        ("/jobs/{id}/progress", "/jobs/{id}"),
        ("/app/documents", "/app"),
    ],
)
def test_a_fragment_opened_directly_leads_to_the_page_that_holds_it(web, fragment, page):
    job_id = job_id_from(upload(web.browser, make_pdf(1)))
    direct = web.browser.get(fragment.format(id=job_id))
    assert direct.status_code == 303 and direct.headers["location"] == page.format(id=job_id)
    polled = web.browser.get(fragment.format(id=job_id), headers={"HX-Request": "true"})
    assert polled.status_code == 200 and "<html" not in polled.text


def test_the_status_answer_of_a_job_that_finishes_carries_the_finished_page(web):
    """A waiting page that polls gets, once the job is done, its heading and body for the
    finished page (out of band), so it needs no reload."""
    job_id = job_id_from(upload(web.browser, make_pdf(1)))
    waiting = web.browser.get(f"/jobs/{job_id}").text
    assert 'id="job-body"' in waiting and "Refresh the status" in waiting
    web.run_worker()
    done = web.browser.get(f"/jobs/{job_id}/status?v=x", headers={"HX-Request": "true"}).text
    assert 'id="job-body" hx-swap-oob="true"' in done
    assert 'id="job-heading" hx-swap-oob="true"' in done
    assert "Refresh the status" not in done and "Download" in done


def test_status_poll_for_a_deleted_job_reloads_the_page(web):
    job_id = job_id_from(upload(web.browser, make_pdf(1)))
    web.browser.post(
        f"/jobs/{job_id}/delete", data={"csrf_token": token(web.browser), "confirm": "yes"}
    )
    response = web.browser.get(f"/jobs/{job_id}/status?v=x", headers={"HX-Request": "true"})
    assert response.status_code == 404 and response.headers["hx-refresh"] == "true"


# --------------------------------------------------------------------------- results


def test_download_view_and_crops_of_a_finished_job(web):
    job_id = finished_job(web)
    download = fetch(web.browser, f"/jobs/{job_id}/download")
    assert download.status_code == 200
    assert download.headers["content-disposition"].startswith(
        f'attachment; filename="secret-heading-kinematics-{job_id[:6]}-draft.html"'
    )
    assert download.headers["content-security-policy"] == VIEW_CSP
    assert "SECRET-DOC-TEXT" in download.text

    view = web.browser.get(f"/jobs/{job_id}/view")
    assert view.status_code == 200
    assert view.headers["content-type"].startswith("text/html")
    assert view.headers["content-security-policy"] == (
        "sandbox; default-src 'none'; img-src data:; style-src 'unsafe-inline'"
    )
    assert "content-disposition" not in view.headers

    crop = web.browser.get(f"/jobs/{job_id}/crops/p1-e3.png")
    assert crop.status_code == 200 and crop.headers["content-type"] == "image/png"
    assert crop.content.startswith(b"\x89PNG")
    assert web.browser.get(f"/jobs/{job_id}/crops/p9-e9.png").status_code == 404
    assert web.browser.get(f"/jobs/{job_id}/crops/..%2Fx.png").status_code == 404


def test_results_are_not_available_before_the_job_finishes(web):
    job_id = job_id_from(upload(web.browser, make_pdf(1)))
    for suffix in ("download", "view", "review"):
        response = web.browser.get(f"/jobs/{job_id}/{suffix}")
        assert response.status_code == 409, suffix
        assert "Not ready yet" in response.text


def test_download_filename_is_the_title_and_the_start_of_the_id():
    """Two versions of a handout, or two uploads called source.pdf, used to download
    under the same name and overwrite each other (UX review MF24)."""
    job = "3f9a2b" + "0" * 26
    assert download_filename("Problem Set 2: Kinematics", job) == (
        "problem-set-2-kinematics-3f9a2b.html"
    )
    assert download_filename("Ünïcode Δ-Titel", job) == "ünïcode-δ-titel-3f9a2b.html"
    assert download_filename("???", job) == "document-3f9a2b.html"
    long = download_filename("word " * 40, job)
    assert len(long) <= 60 + len("-3f9a2b.html") and long.startswith("word-word")
    assert not long.startswith("-") and "--" not in long
    header = content_disposition('Ünïcode "quotes"; x.html')
    assert header.startswith('attachment; filename="_n_code _quotes__ x.html"')
    assert "filename*=UTF-8''%C3%9Cn%C3%AFcode%20%22quotes%22%3B%20x.html" in header


# --------------------------------------------------------------------------- ownership


def test_other_users_get_404_on_every_job_route(web):
    job_id = finished_job(web)
    bob = web.client()
    login(bob, BOB)
    for path in (
        f"/jobs/{job_id}",
        f"/jobs/{job_id}/status",
        f"/jobs/{job_id}/download",
        f"/jobs/{job_id}/view",
        f"/jobs/{job_id}/crops/p1-e3.png",
        f"/jobs/{job_id}/review",
    ):
        response = bob.get(path)
        assert response.status_code == 404, path
        assert "SECRET" not in response.text
    bob_token = csrf_from(bob.get("/app").text)
    assert bob.post(f"/jobs/{job_id}/delete", data={"csrf_token": bob_token}).status_code == 404
    review = bob.post(
        f"/jobs/{job_id}/review/p1-e3", data={"csrf_token": bob_token, "action": "reject"}
    )
    assert review.status_code == 404
    assert web.job(job_id).status == "done"  # untouched
    assert "notes.pdf" not in bob.get("/app").text


def test_admins_cannot_see_other_peoples_documents_either(web):
    from fixtures.web.support import ADMIN

    job_id = finished_job(web)
    admin = web.client()
    login(admin, ADMIN)
    assert admin.get(f"/jobs/{job_id}").status_code == 404
    assert "notes.pdf" not in admin.get("/admin").text


def test_delete_asks_first_and_one_post_without_confirmation_deletes_nothing(web):
    """WCAG 3.3.4: deleting stored user data must be confirmed, reversible or checked."""
    job_id = finished_job(web)
    blobs = count(web, Blob)
    page = web.browser.post(f"/jobs/{job_id}/delete", data={"csrf_token": token(web.browser)})
    assert page.status_code == 200
    text = " ".join(page.text.split())
    assert "Delete “SECRET-HEADING Kinematics”?" in text and "cannot be undone" in text
    assert "notes.pdf, uploaded <time" in text  # the title first, the file name under it
    assert 'name="confirm" value="yes"' in page.text
    assert f'<a class="button-secondary" href="/jobs/{job_id}">No, keep it</a>' in page.text
    assert count(web, Job) == 1 and count(web, Blob) == blobs
    assert web.browser.get(f"/jobs/{job_id}/delete").status_code == 200  # the same page


def test_delete_now_removes_the_job_and_everything_derived(web):
    job_id = finished_job(web)
    assert count(web, Blob) > 1  # upload + crops
    response = web.browser.post(
        f"/jobs/{job_id}/delete", data={"csrf_token": token(web.browser), "confirm": "yes"}
    )
    assert response.status_code == 303 and response.headers["location"] == "/app"
    assert count(web, Job) == 0 and count(web, Blob) == 0
    page = web.browser.get("/app").text
    # The notice takes focus: a live region present at page load is not announced.
    box = re.search(r"<div[^>]*>\s*<p>[^<]*have been deleted", page)
    assert box and 'role="status"' in box.group(0) and " autofocus>" in box.group(0)
    assert web.browser.get(f"/jobs/{job_id}").status_code == 404
    # The upload's usage event stays for the counts, without the file's fingerprint.
    from readablestem.web.db import Event

    with session_scope(web.ctx.factory) as session:
        uploads = session.scalars(select(Event).where(Event.job_ref == job_id)).all()
        assert [(e.name, e.code) for e in uploads if e.name == "uploaded"] == [("uploaded", None)]


def test_a_delete_sent_twice_with_its_request_token_gets_the_first_answer(web):
    """The one submit rule (SW43): the question's button, clicked again, is answered as the
    first click was (a second delete would be 'Page not found')."""
    job_id = finished_job(web)
    asked = web.browser.get(f"/jobs/{job_id}/delete").text
    sent = re.search(r'name="request_token" value="([^"]+)"', asked)
    assert sent, "the question's form carries a request token"
    data = {"csrf_token": token(web.browser), "confirm": "yes", "request_token": sent.group(1)}
    answers = [web.browser.post(f"/jobs/{job_id}/delete", data=data) for _ in range(2)]
    assert [r.status_code for r in answers] == [303, 303]
    assert answers[0].headers["location"] == answers[1].headers["location"] == "/app"
    assert count(web, Job) == 0


def test_a_job_past_its_retention_time_is_gone_before_the_purge_runs(web):
    """retain_until was only checked by the hourly purge: if the scheduler stopped, an
    expired document stayed viewable and downloadable."""
    job_id = finished_job(web)
    with session_scope(web.ctx.factory) as session:
        job = session.get(Job, job_id)
        assert job is not None
        job.retain_until = datetime.now(UTC) - timedelta(minutes=1)
    for path in ("", "/status", "/view", "/download", "/review", "/crops/p1-e3.png"):
        assert web.browser.get(f"/jobs/{job_id}{path}").status_code == 404, path
    assert job_id not in web.browser.get("/app").text
    assert count(web, Job) == 1  # still in the database until the purge


def test_the_worker_purges_expired_jobs_if_the_scheduler_does_not(web, caplog, monkeypatch):
    import logging

    from readablestem.web import worker as worker_module

    caplog.set_level(logging.INFO)
    job_id = finished_job(web)
    with session_scope(web.ctx.factory) as session:
        job = session.get(Job, job_id)
        assert job is not None
        job.retain_until = datetime.now(UTC) - timedelta(hours=2)
    monkeypatch.setattr(worker_module, "PURGE_FIRST_S", 0.0)
    worker = web.worker()
    assert worker.purge_backstop() == 1
    assert count(web, Job) == 0 and count(web, Blob) == 0
    assert "purge_backstop_deleted" in caplog.messages
    assert worker.purge_backstop() is None  # not due again for an hour

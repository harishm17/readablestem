"""Uploads, quotas, the spend-cap page, job status, results and ownership."""

from __future__ import annotations

import asyncio
import json
import re
import secrets
import time
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import anyio
import httpx
import pymupdf
import pytest
from sqlalchemy import event, func, select
from sqlalchemy.exc import OperationalError

from fixtures.web.support import (
    ALICE,
    BOB,
    WebEnv,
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
from readablestem.web.database import as_utc
from readablestem.web.db import Blob, Job, QuotaDay, User, session_scope, upload_of
from readablestem.web.security import VIEW_CSP
from readablestem.web.uploads import (
    UploadGate,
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


def test_the_repeat_of_an_upload_cut_off_after_it_saved_stores_nothing_twice(web):
    """The database went away while the second of two files was stored: the first was stored
    again by the repeat, or the repeat waited five minutes to be told "Still saving"."""
    lost: list[str] = []

    def lose(_conn, _cursor, statement, *_):
        if lost and lost[0] in statement and lost.pop(0) and not lost:
            raise OperationalError(statement, {}, Exception("the connection is lost"))

    event.listen(web.ctx.factory.kw["bind"], "before_cursor_execute", lose)
    csrf = token(web.browser)

    def send(form, names):
        files = [("pdf", (n, make_pdf(1, n), "application/pdf")) for n in names]
        # As from the page that answered a refused upload, which cannot be opened again.
        at = {"referer": "http://testserver/jobs"}
        return web.browser.post(form, data={"csrf_token": csrf}, files=files, headers=at)

    # What was saved stays, and the repeat goes back to where it can be seen.
    lost += ["INSERT INTO jobs", "INSERT INTO jobs"]
    form = f"/jobs?request_token={secrets.token_urlsafe(24)}"
    assert send(form, ["a.pdf", "b.pdf"]).status_code == 503 and count(web, Job) == 1
    again = send(form, ["a.pdf", "b.pdf"])
    assert (again.status_code, again.headers["location"]) == (303, "/app")
    assert "Check here whether this was saved" in web.browser.get("/app").text
    assert count(web, Job) == 1

    # Lost only after everything was saved: the person gets the answer, and a repeat is quick.
    lost += ["UPDATE request_tokens"]
    form = f"/jobs?request_token={secrets.token_urlsafe(24)}"
    assert job_id_from(send(form, ["c.pdf"])) and count(web, Job) == 2
    assert send(form, ["c.pdf"]).headers["location"] == "/app" and count(web, Job) == 2


def test_sharing_with_the_developer_keeps_the_job_for_30_days(web):
    job = web.job(job_id_from(upload(web.browser, make_pdf(1), share=True)))
    assert job.opt_in_retention is True and job.retention_mode == "dev"
    assert as_utc(job.retain_until) - as_utc(job.created_at) == timedelta(days=30)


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


def test_a_file_too_slow_to_check_is_told_so_and_not_called_damaged(web, monkeypatch):
    monkeypatch.setattr("readablestem.web.routes.uploads.INSPECT_TIMEOUT_S", 0.01)
    response = upload(web.browser, make_pdf(1), filename="notes.pdf")
    assert response.status_code == 422
    assert "notes.pdf was not converted: checking it took too long" in response.text
    assert "could not be opened" not in response.text
    assert count(web, Job) == 0


def test_upload_rejects_encrypted_pdfs(web):
    response = upload(web.browser, encrypted_pdf())
    assert response.status_code == 422
    assert "password-protected" in response.text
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


# --------------------------------------------------------------------------- limits


def test_uploads_in_progress_are_bounded_in_total_and_per_user(web, monkeypatch):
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
    for other in others:  # three small files on their way leave room for a fourth person's
        assert gate.enter(other, 1000) is None
    assert upload(web.browser, make_pdf(1)).status_code == 303
    assert all(gate.take_place(other) for other in others)  # ... but not to be checked with them
    monkeypatch.setattr("readablestem.web.uploads.PLACE_WAIT_S", 0.1)
    assert upload(web.browser, make_pdf(1)).status_code == 503
    for other in others:
        gate.leave(other)
    for other in others:
        assert gate.enter(other) is None  # as large as an upload may be
    assert upload(web.browser, make_pdf(1)).status_code == 303  # small files have room beside them
    others.append("someone-else")
    assert gate.enter("someone-else", gate.largest // 4) is None  # ... until that is used up too
    monkeypatch.setattr("readablestem.web.uploads.ROOM_WAIT_S", 0.1)
    try:
        response = upload(web.browser, make_pdf(1))
        assert response.status_code == 503 and "Too many uploads right now" in response.text
    finally:
        for other in others:
            gate.leave(other)
    assert count(web, Job) == 2

    # The place is free again after a success and after a rejection: no 429 follows either.
    assert upload(web.browser, make_pdf(1)).status_code == 303
    assert upload(web.browser, b"not a pdf").status_code == 415
    assert upload(web.browser, make_pdf(2)).status_code == 303


def test_an_upload_that_stops_arriving_keeps_nobody_out(web, monkeypatch):
    """Three people on slow or lost lines closed uploading for everybody, and the person whose
    line was lost waited five minutes to be told "Still saving"."""
    head = b'--b\r\nContent-Disposition: form-data; name="pdf"; filename="a.pdf"\r\n\r\n%PDF-1.7\n'
    gate = web.ctx.uploads
    bob = web.client()
    login(bob, BOB)

    async def cut_off():
        yield head
        await asyncio.sleep(60)

    def browser(client):
        cookies = dict(client.cookies)
        app = httpx.ASGITransport(app=web.app)
        return httpx.AsyncClient(transport=app, base_url="http://testserver", cookies=cookies)

    async def run():
        async with browser(web.browser) as alices, browser(bob) as bobs:

            async def send(client, csrf, form):
                files = {"pdf": ("a.pdf", make_pdf(1), "application/pdf")}
                return await client.post(form, data={"csrf_token": csrf}, files=files)

            async def lose_one(form):
                kind = {"content-type": "multipart/form-data; boundary=b"}
                lost = asyncio.create_task(alices.post(form, content=cut_off(), headers=kind))
                while not any(body.received for body in gate.bodies.values()):
                    await asyncio.sleep(0.01)
                return lost

            # Nobody needs its room: it is ended once nothing has come for BODY_IDLE_S.
            monkeypatch.setattr("readablestem.web.uploads.BODY_IDLE_S", 0.3)
            form = f"/jobs?request_token={secrets.token_urlsafe(24)}"
            lost = await lose_one(form)
            again = await send(alices, alice_csrf, form)
            assert (await lost).status_code == 400 and "stopped arriving" in (await lost).text
            assert again.status_code == 303

            # With no room left beside it, it is ended for the next person's upload.
            monkeypatch.setattr("readablestem.web.uploads.BODY_IDLE_S", 30.0)
            monkeypatch.setattr("readablestem.web.uploads.PACE_KNOWN_S", 0.1)
            assert [gate.enter(f"someone-{i}") for i in range(gate.limit - 1)] == [None, None]
            lost = await lose_one("/jobs")
            assert gate.enter("someone-small", gate.largest // 4) is None  # the small files' room
            assert (await send(bobs, bob_csrf, "/jobs")).status_code == 303
            assert (await lost).status_code == 400

    alice_csrf, bob_csrf = token(web.browser), token(bob)
    asyncio.run(asyncio.wait_for(run(), 30))
    assert count(web, Job) == 2


def test_a_large_upload_arrives_in_pieces_and_is_dropped_when_it_is_done(web, monkeypatch):
    """The host ends a request after five minutes: at 1.6 Mbit/s an 80 MB file never arrived, and
    a line that broke began the file again."""
    alice, bob = web.browser, web.client()
    login(bob, BOB)
    csrf, bobs = token(alice), token(bob)
    held = web.ctx.pieces
    doc = pymupdf.open()
    doc.new_page().insert_text((72, 72), "Kinematics")
    doc.embfile_add("noise.bin", secrets.token_bytes(520_000))
    data = doc.tobytes()

    def begin(client, csrf_token, *sizes, **more):
        files = json.dumps([[f"notes{n}.pdf", size] for n, size in enumerate(sizes)])
        fields = {"csrf_token": csrf_token, "files": files}
        return client.post("/jobs/pieces", data=fields | more)

    def put(client, csrf_token, sent, at, piece, file=0):
        where = {"file": file, "at": at}
        head = {"x-csrf-token": csrf_token}
        return client.post(f"/jobs/pieces/{sent}", params=where, content=piece, headers=head)

    def finish(sent):
        fields = {"csrf_token": csrf, "sent": sent}
        return alice.post("/jobs", data=fields, files={"pdf": ("", b"")})

    left = begin(alice, csrf, len(data)).json()["sent"]  # its page was reloaded
    given = begin(alice, csrf, len(data), len(data)).json()
    sent, size = given["sent"], given["piece"]
    first = data[:size]
    assert put(alice, csrf, left, 0, first).status_code == 404
    assert begin(alice, csrf, 10, again="1").status_code == 409  # another tab's still arrives
    assert put(bob, bobs, sent, 0, first).status_code == 404  # not Bob's
    assert put(alice, "forged", sent, 0, first).status_code == 403
    for at, piece, file in ((1, first, 0), (0, first[:-1], 0), (0, first, 2), (len(data), b"", 0)):
        assert put(alice, csrf, sent, at, piece, file).status_code == 400
    # In any order, and one again whose answer was lost.
    order = [(file, at) for file in (0, 1) for at in range(0, len(data), size)]
    for file, at in [*reversed(order), order[0]]:
        assert put(alice, csrf, sent, at, data[at : at + size], file).status_code == 200
    assert finish(sent).headers["location"].startswith("/app/batch/")  # the second is the same file
    whole = job_id_from(upload(bob, data))  # the same file, sent as one
    with session_scope(web.ctx.factory) as session:
        [job] = session.scalars(select(Job).where(Job.id != whole))
        assert job.filename == "notes0.pdf"
        assert upload_of(session, job.id) == upload_of(session, whole)

    # One that is not whole is no upload, and one that is left is dropped in its time.
    sent = begin(alice, csrf, len(data)).json()["sent"]
    assert "stopped arriving" in finish(sent).text
    monkeypatch.setattr("readablestem.web.pieces.KEEP_S", 0.1)
    assert put(alice, csrf, sent, 0, first).status_code == 200
    time.sleep(0.3)
    assert put(alice, csrf, sent, size, first).status_code == 404

    # Whoever fills the room for pieces keeps nobody from uploading.
    monkeypatch.setattr("readablestem.web.pieces.KEEP_S", 600)
    monkeypatch.setattr(held, "room", 1000)
    assert "sent" in begin(bob, bobs, 1000).json()
    assert begin(alice, csrf, 1).status_code == 409
    assert upload(alice, make_pdf(1)).status_code == 303


def test_an_upload_is_ended_for_its_pace_only_when_it_will_not_be_whole_in_time(monkeypatch):
    """A 100 MB upload that began slowly was ended after 5.7 s for somebody else's, although it
    would have been whole after 24 s."""
    ahead = 0.0
    clock = SimpleNamespace(monotonic=lambda: time.monotonic() + ahead)
    monkeypatch.setattr("readablestem.web.uploads.time", clock)
    gate = UploadGate(limit=3)
    assert [gate.enter(f"someone-{i}") for i in range(3)] == [None, None, None]
    late, percent = gate.bodies["someone-0"], gate.largest // 100

    def ended_at(second: float, percent_since: int = 0) -> bool:
        nonlocal ahead
        ahead = second
        if percent_since:
            late.arrived(percent_since * percent)
        with anyio.CancelScope() as late.waiting:
            assert gate.enter("the next person") == "busy"
        return late.waiting.cancel_called

    async def run():
        assert not ended_at(8)  # too early to know
        assert not ended_at(12, 19)  # it made up for its start
        nonlocal ahead
        ahead = 100
        late.arrived(percent)
        assert not ended_at(112, 8)  # 28 % after 112 of 300 s, but fast enough lately
        assert ended_at(160)
        late.arrived(60 * percent)
        ahead = 180
        late.arrived(1)
        ahead = 195
        late.arrived(1)
        assert not ended_at(200)  # hardly anything for 40 s, but well ahead: 88 % after 200 s

    asyncio.run(run())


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
    assert 'name="pdf"' not in page.text


# --------------------------------------------------------------------------- status


def test_status_poll_after_the_session_ends_sends_the_page_to_sign_in(web):
    job_id = job_id_from(upload(web.browser, make_pdf(1)))
    web.browser.cookies.clear()
    page = f"http://testserver/jobs/{job_id}"
    headers = {"HX-Request": "true", "HX-Current-URL": page}
    response = web.browser.get(f"/jobs/{job_id}/status?v=x", headers=headers)
    assert response.status_code == 401
    assert response.headers["hx-redirect"] == "/login"  # not a sign-in page swapped in
    # The sign-in page says why it is shown, and signing in comes back to the job page.
    assert "Your session ended." in web.browser.get("/login").text
    assert login(web.browser, ALICE).headers["location"] == f"/jobs/{job_id}"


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


# --------------------------------------------------------------------------- results


def test_download_view_and_crops_of_a_finished_job(web):
    job_id = finished_job(web)
    download = fetch(web.browser, f"/jobs/{job_id}/download")
    assert download.status_code == 200
    assert download.headers["content-disposition"].startswith(
        f'attachment; filename="notes-{job_id[:6]}-draft.html"'  # the uploaded file's name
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


# --------------------------------------------------------------------------- ownership


def test_delete_asks_first_and_one_post_without_confirmation_deletes_nothing(web):
    """WCAG 3.3.4: deleting stored user data must be confirmed, reversible or checked."""
    job_id = finished_job(web)
    blobs = count(web, Blob)
    page = web.browser.post(f"/jobs/{job_id}/delete", data={"csrf_token": token(web.browser)})
    assert page.status_code == 200
    assert 'name="confirm" value="yes"' in page.text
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
    # The notice does not name the document: it lives in the session cookie, which holds no
    # content.
    assert "SECRET-HEADING" not in page
    assert web.browser.get(f"/jobs/{job_id}").status_code == 404
    # The upload's usage event stays for the counts, without the file's fingerprint.
    from readablestem.web.db import Event

    with session_scope(web.ctx.factory) as session:
        uploads = session.scalars(select(Event).where(Event.job_ref == job_id)).all()
        assert [(e.name, e.code) for e in uploads if e.name == "uploaded"] == [("uploaded", None)]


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


@pytest.mark.parametrize(
    ("fragment", "page"),
    [("/jobs/{id}/progress", "/jobs/{id}"), ("/app/documents", "/app")],
)
def test_a_fragment_opened_directly_leads_to_the_page_that_holds_it(web, fragment, page):
    job_id = job_id_from(upload(web.browser, make_pdf(1)))
    direct = web.browser.get(fragment.format(id=job_id))
    assert direct.status_code == 303 and direct.headers["location"] == page.format(id=job_id)
    polled = web.browser.get(fragment.format(id=job_id), headers={"HX-Request": "true"})
    assert polled.status_code == 200 and "<html" not in polled.text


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


def test_the_keep_checkboxes_are_off_by_default(web):
    page = web.browser.get("/app").text
    for box in ("keep", "share"):
        assert f'id="{box}"' in page
        checkbox = page[page.index(f'id="{box}"') - 60 : page.index(f'id="{box}"') + 120]
        assert "checked" not in checkbox
    assert "Also let ReadableSTEM look at the results (30 days)" in page

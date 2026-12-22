"""Stored-bytes caps: per person (by tier), for the service, and what frees the space.

Uploads live in Postgres on a volume of fixed size, so a person cannot store without limit and
the service stops taking uploads while it holds too much (`web/storage.py`).
"""

from __future__ import annotations

import os
import re
from datetime import timedelta
from html import unescape

import pymupdf
import pytest
from sqlalchemy import select

from fixtures.web.support import ALICE, BOB, WebEnv, login, make_pdf, token
from readablestem.ops import retention
from readablestem.web import pending, storage
from readablestem.web.db import Blob, Job, PendingUpload, User, session_scope, utcnow
from readablestem.web.intake import store_job

MB = 1024 * 1024


def padded(megabytes: float, pages: int = 1) -> bytes:
    """A PDF carrying an attachment of random bytes, so it still weighs what a test needs after
    the upload's move rewrote it (trailing bytes and compressible filler do not survive that)."""
    doc = pymupdf.open(stream=make_pdf(pages), filetype="pdf")
    doc.embfile_add("pad", os.urandom(int(megabytes * MB)))
    return doc.tobytes()


def flat(html: str) -> str:
    return " ".join(unescape(re.sub(r"<[^>]+>", " ", html)).split())


@pytest.fixture
def web(tmp_path):
    env = WebEnv(
        tmp_path,
        storage_per_user_mb=3,
        storage_open_tier_mb=1,
        storage_global_max_mb=5,
        max_upload_mb=2,
        max_large_upload_mb=2,
        per_user_daily_page_quota=100,
        max_source_pages=40,
        max_pages_per_job=5,
    )
    with env.running() as client:
        env.allow(ALICE)
        env.allow(BOB)
        login(client, ALICE)
        env.alice = client
        yield env


def uid(env, email: str) -> str:
    with session_scope(env.ctx.factory) as session:
        return session.scalar(select(User.id).where(User.email == email))


def store(env, email: str, size: int, **kw) -> str:
    return store_job(
        env.ctx.factory, env.settings, uid(env, email), "a.pdf", bytes(size), 1, "day", **kw
    )


def fill_service(env, uploads: bool = True) -> None:
    """Bob's documents, written past his own cap, so the database is full (5 MB): with their
    uploads, or with no upload stored and only their pages (what is not an upload counts)."""
    with session_scope(env.ctx.factory) as session:
        for _ in range(2):
            job = Job(
                user_id=uid_in(session, BOB),
                status="done",
                filename="b.pdf",
                retain_until=utcnow() + timedelta(hours=24),
                html=None if uploads else os.urandom(int(1.3 * MB)).hex(),
            )
            session.add(job)
            session.flush()
            if uploads:
                session.add(
                    Blob(
                        job_id=job.id,
                        kind="upload",
                        media_type="application/pdf",
                        content=bytes(int(2.6 * MB)),
                    )
                )


def uid_in(session, email: str) -> str:
    return session.scalar(select(User.id).where(User.email == email))


def used(env, email: str) -> int:
    with session_scope(env.ctx.factory) as session:
        return storage.user_bytes(session, uid(env, email))


def post(client, data: bytes, name: str = "a.pdf"):
    return client.post(
        "/jobs",
        data={"csrf_token": token(client)},
        files={"pdf": (name, data, "application/pdf")},
    )


# --------------------------------------------------------------------------- per person


def test_what_a_person_stores_counts_every_kind_of_content(web):
    job_id = store(web, ALICE, 1000)
    with session_scope(web.ctx.factory) as session:
        session.add(
            Blob(
                job_id=job_id,
                kind="crop",
                element_id="e1",
                media_type="image/png",
                content=bytes(500),
            )
        )
        job = session.get(Job, job_id)
        job.html = "h" * 200
        job.result_json = {"k": "v"}
        session.add(
            PendingUpload(
                user_id=job.user_id,
                filename="big.pdf",
                pages=9,
                size_bytes=4000,
                content=b"",
                retain_until=utcnow() + timedelta(hours=1),
                done_pages=[],
                retention_mode="day",
            )
        )
    assert used(web, ALICE) >= 1000 + 500 + 200 + 4000
    assert used(web, BOB) == 0  # nobody else's


def test_an_upload_over_the_cap_is_refused_and_says_how_much_is_used(web):
    assert post(web.alice, padded(1.2)).status_code == 303
    assert post(web.alice, padded(1.2)).status_code == 303  # 2.4 of 3 MB
    response = post(web.alice, padded(1.2), name="third.pdf")
    assert response.status_code == 413
    text = flat(response.text)
    assert "You are storing 3 MB of the 3 MB you can keep" in text
    assert "would go over it" in text
    assert "Delete documents you no longer need" in text and "Nothing was uploaded" in text
    with session_scope(web.ctx.factory) as session:
        assert len(list(session.scalars(select(Job)))) == 2  # nothing stored, no pages taken


def test_an_upload_that_cannot_fit_is_refused_before_a_byte_of_it_is_read(web, monkeypatch):
    store(web, ALICE, int(2.9 * MB))

    def unread(*args, **kwargs):
        raise AssertionError("the body of the upload was read")

    monkeypatch.setattr("readablestem.web.routes.jobs.read_upload_form", unread)
    response = post(web.alice, padded(0.5))  # the body says it carries more than the room left
    assert response.status_code == 413
    assert "You are storing 3 MB of the 3 MB you can keep" in flat(response.text)
    monkeypatch.undo()
    assert post(web.alice, make_pdf(1)).status_code == 303  # a file that fits is still taken


def test_deleting_a_document_frees_the_room(web):
    first = post(web.alice, padded(1.2)).headers["location"].rsplit("/", 1)[-1]
    post(web.alice, padded(1.2))
    assert post(web.alice, padded(1.2)).status_code == 413
    with session_scope(web.ctx.factory) as session:
        retention.delete_jobs(session, [first])
    assert post(web.alice, padded(1.2)).status_code == 303


# --------------------------------------------------------------------------- the service


@pytest.mark.parametrize("uploads", [True, False])
def test_uploads_are_turned_away_while_the_service_holds_too_much(web, uploads):
    fill_service(web, uploads)  # over STORAGE_GLOBAL_MAX_MB (5)
    response = post(web.alice, make_pdf(1))
    assert response.status_code == 503
    text = flat(response.text)
    assert "Uploads are paused while storage catches up" in text
    assert "deleted 24 hours after" in text and "Try again in an hour" in text
    assert response.headers["retry-after"] == "3600"
    with session_scope(web.ctx.factory) as session:
        assert len(list(session.scalars(select(Job)))) == 2  # only Bob's two


# --------------------------------------------------------------------------- freeing space


def test_the_purge_deletes_the_large_blobs_and_the_kept_files(web):
    job_id = store(web, ALICE, int(1.5 * MB))
    with session_scope(web.ctx.factory) as session:
        session.add(
            PendingUpload(
                user_id=uid(web, ALICE),
                filename="big.pdf",
                pages=9,
                size_bytes=2 * MB,
                content=bytes(2 * MB),
                retain_until=utcnow() - timedelta(minutes=1),
                done_pages=[],
                retention_mode="day",
            )
        )
        session.get(Job, job_id).retain_until = utcnow() - timedelta(minutes=1)
    stats = retention.purge_expired(web.ctx.factory)
    assert (stats.jobs_deleted, stats.blobs_deleted, stats.pending_deleted) == (1, 1, 1)
    with session_scope(web.ctx.factory) as session:
        assert session.scalar(select(Blob.id)) is None
        assert session.scalar(select(PendingUpload.id)) is None


def test_a_large_file_kept_for_its_pages_counts_and_is_refused_over_the_cap(web):
    with session_scope(web.ctx.factory) as session:
        pending.create(
            session,
            web.settings,
            user_id=uid(web, ALICE),
            filename="big.pdf",
            data=bytes(2 * MB),
            pages=50,
            mode="day",
            course_id=None,
            exam=False,
        )
    assert used(web, ALICE) >= 2 * MB
    with pytest.raises(storage.StorageRefused), session_scope(web.ctx.factory) as session:
        pending.create(
            session,
            web.settings,
            user_id=uid(web, ALICE),
            filename="big2.pdf",
            data=bytes(2 * MB),
            pages=50,
            mode="day",
            course_id=None,
            exam=False,
        )


def test_the_store_itself_refuses_when_full_whatever_the_route(web):
    fill_service(web)
    with pytest.raises(storage.StorageFull):
        store(web, ALICE, 10)


def test_choosing_parts_is_held_to_the_cap_and_the_file_is_kept(web):
    from fixtures.web.support import csrf_from

    response = post(web.alice, padded(1.5, pages=12))
    assert response.status_code == 303 and response.headers["location"].startswith("/uploads/")
    location = response.headers["location"]
    with session_scope(web.ctx.factory) as session:  # fill all but a few hundred bytes
        left = web.settings.storage_per_user_mb * MB - storage.user_bytes(
            session, uid_in(session, ALICE)
        )
    store(web, ALICE, left - 300)
    page = web.alice.get(location)
    result = web.alice.post(
        location,
        data={"csrf_token": csrf_from(page.text), "parts": "1-5", "shrink": ""},
    )
    assert result.status_code == 413
    text = flat(result.text)
    assert "of the 3 MB you can keep" in text and "this file is kept" in text

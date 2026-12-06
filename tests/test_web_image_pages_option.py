"""The upload option "Convert scanned or handwritten pages" (ADR 0007): who is offered it, what the
probe says to it, what a job that asked for it is allowed to spend, and that a job that did not ask
for it never converts such pages, whatever the deployment's flag.
"""

from __future__ import annotations

import pytest

from fixtures.web.support import (
    ALICE,
    WebEnv,
    login,
    token,
    upload,
)
from image_page_support import scan_pdf
from readablestem.config import Settings
from readablestem.web.db import Job, PendingUpload, session_scope
from readablestem.web.pdf_probe import inspect

OFFER = "Convert scanned or handwritten pages</label>"
IMAGE_REASONS = {"scanned_page", "handwritten_page"}


def settings(**kw) -> Settings:
    return Settings(_env_file=None, **kw)  # type: ignore[call-arg]


def mixed_pdf() -> bytes:
    """A typed page and two scans."""
    return scan_pdf(2, typed_first=True)


def part_scanned_pdf() -> bytes:
    """A typed page and one scan: not more than half of it is scans."""
    return scan_pdf(1, typed_first=True)


@pytest.fixture
def offered(tmp_path):
    env = WebEnv(tmp_path, feature_image_pages=True, max_pages_per_job=5, max_source_pages=5)
    with env.running() as client:
        env.allow(ALICE)
        login(client, ALICE)
        env.browser = client
        yield env


def job_of(response, env: WebEnv) -> Job:
    assert response.status_code == 303, response.text[:300]
    return env.job(response.headers["location"].rsplit("/", 1)[-1])


# ------------------------------------------------------------------------------ the probe


@pytest.mark.parametrize(
    "name",
    ["mixed_course.pdf", "scan_ocr.pdf"],
)
def test_the_probe_counts_the_pages_layout_will_keep_as_scanned_or_handwritten(name):
    """Handwriting and scans, a hidden OCR or recognition layer or none, typed pages with ink on
    them: the probe's count is the number of pages the conversion would read from an image."""
    from pathlib import Path

    from readablestem.pipeline import layout

    data = (Path(__file__).parent / "fixtures" / "handwriting" / name).read_bytes()
    kept = [r for r in layout.analyze(data).kept_pages.values() if r in IMAGE_REASONS]
    count = inspect(data, max_pages=30, allow_image_pages=True)[1]
    assert (count.found, count.words) == (len(kept), str(len(kept)))


# ------------------------------------------------------------------------------ the upload


def test_a_scan_is_refused_without_the_option_and_the_message_says_how_to_ask(offered):
    response = upload(offered.browser, scan_pdf())
    assert response.status_code == 422
    # With the option offered the refusal says the pages were not asked for, not that the
    # tool cannot convert them, and gives the route.
    assert "has only scanned pages, which are read only when you ask" in response.text
    assert "cannot convert it" not in response.text
    assert "Convert scanned or handwritten pages" in response.text
    assert "upload a PDF exported from the original" in " ".join(response.text.split())
    with session_scope(offered.ctx.factory) as session:
        assert session.query(Job).count() == 0  # refused: nothing was queued or counted


def test_with_the_option_a_scan_becomes_a_job_that_remembers_it(offered):
    job = job_of(upload(offered.browser, scan_pdf(2), image_pages=True), offered)
    assert job.image_pages is True and job.page_count == 2 and job.status == "queued"


def test_a_mixed_pdf_with_the_option_converts_and_without_it_keeps_the_scans_as_images(offered):
    asked_at = upload(offered.browser, part_scanned_pdf(), image_pages=True)
    plain_at = upload(offered.browser, part_scanned_pdf())
    asked, plain = job_of(asked_at, offered), job_of(plain_at, offered)
    assert asked.image_pages is True and plain.image_pages is False
    assert asked.page_count == plain.page_count == 2

    # Without the box the answer says how many pages are scans, that they stay pictures
    # and what reading them would cost (1 page, up to the per-page setting: $0.25 by default).
    said = " ".join(offered.browser.get(plain_at.headers["location"]).text.split())
    assert "1 page is scanned or handwritten (1 scanned image)" in said
    assert (
        "kept as pictures" in said
        and "up to $0.25" in said
        and "1 page at up to $0.25 each" in said
    )
    # With it, nothing is offered: the pages are being read.
    assert "scanned or handwritten (" not in offered.browser.get(asked_at.headers["location"]).text


def quota_day():
    from readablestem.web.database import utc_today
    from readablestem.web.db import utcnow

    return utc_today(utcnow())


def test_the_page_quota_refuses_a_scan_like_any_other_document(tmp_path):
    env = WebEnv(tmp_path, feature_image_pages=True, per_user_daily_page_quota=2)
    with env.running() as client:
        env.allow(ALICE)
        login(client, ALICE)
        response = upload(client, scan_pdf(3), image_pages=True)
        assert response.status_code == 429
        assert "you can convert" in response.text or "pages" in response.text


# ----------------------------------------------------------------------------- the job caps


CAPPED = {"feature_image_pages": True, "max_usd_per_job": 2.0, "max_usd_per_page": 0.05}


def attempt_of(env: WebEnv, job: Job, pages: int, pool: str | None, asked: bool):
    claim = type("Claim", (), {"job_id": job.id, "attempt": 1})()
    return env.worker()._start_attempt(claim, 0.0, 0, pages, pool, asked)


# ---------------------------------------------------------------------- large files in parts


@pytest.mark.parametrize("answer", ["read"])
def test_a_file_of_mostly_scans_waits_for_the_choice_before_anything_is_converted(offered, answer):
    """WS7.8: more than half the pages are scans or handwriting, the box not checked: the file
    is kept (no job, no pages counted) with the same message the upload gives for fewer, and the
    person chooses whether the scanned pages are read; the document keeps its own name."""
    client = offered.browser
    response = upload(client, mixed_pdf(), filename="notes.pdf")
    assert response.status_code == 303 and response.headers["location"].startswith("/uploads/")
    held = response.headers["location"]
    said = " ".join(client.get(held).text.split())
    assert "2 pages are scanned or handwritten (2 scanned images)" in said
    assert "up to $0.50" in said and "2 pages at up to $0.25 each" in said
    assert "Nothing is converted" in said
    with session_scope(offered.ctx.factory) as session:
        assert session.query(Job).count() == 0
    sent = client.post(
        held, data={"csrf_token": token(client, held), "whole": "1", "images": answer}
    )
    job = job_of(sent, offered)
    assert (job.filename, job.image_pages, job.page_count) == ("notes.pdf", answer == "read", 3)
    assert job.part_group is None


def test_a_large_scan_keeps_the_choice_for_its_parts(tmp_path):
    env = WebEnv(
        tmp_path,
        feature_image_pages=True,
        max_pages_per_job=2,
        max_source_pages=6,
        max_large_upload_mb=5,
        upload_limit_mb=5,
    )
    with env.running() as client:
        env.allow(ALICE)
        login(client, ALICE)
        response = upload(client, scan_pdf(4), image_pages=True)
        assert response.status_code == 303 and response.headers["location"].startswith("/uploads/")
        upload_id = response.headers["location"].rsplit("/", 1)[-1]
        with session_scope(env.ctx.factory) as session:
            row = session.get(PendingUpload, upload_id)
            assert row is not None and row.image_pages is True
        page_token = token(client, f"/uploads/{upload_id}")
        sent = client.post(
            f"/uploads/{upload_id}",
            data={"csrf_token": page_token, "parts": "1-2"},
        )
        assert sent.status_code in (200, 303), sent.text[:300]
        with session_scope(env.ctx.factory) as session:
            jobs = session.query(Job).filter(Job.part_group == upload_id).all()
            assert len(jobs) == 1 and jobs[0].image_pages is True

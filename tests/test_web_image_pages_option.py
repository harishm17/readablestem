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
from readablestem.models import make_vision_client
from readablestem.pipeline.run import convert_pdf
from readablestem.web.database import utc_today
from readablestem.web.db import Job, JobStatus, PendingUpload, session_scope
from readablestem.web.pdf_probe import inspect
from readablestem.web.quota import give_back_pages, pages_used
from readablestem.web.worker import Worker

IMAGE_REASONS = {"scanned_page", "handwritten_page"}


def mixed_pdf() -> bytes:
    """A typed page and two scans."""
    return scan_pdf(2, typed_first=True)


def part_scanned_pdf() -> bytes:
    """A typed page and one scan: not more than half of it is scans."""
    return scan_pdf(1, typed_first=True)


@pytest.fixture
def offered(tmp_path):
    env = WebEnv(
        tmp_path,
        feature_page_reader=False,
        feature_image_pages=True,
        max_pages_per_job=5,
        max_source_pages=5,
    )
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


def test_a_scan_without_the_option_waits_for_one_button_that_reads_it(offered):
    """ux-instructor row 7: a PDF of only scans sent without the box is held, not refused, and
    its page converts it with the pages read: the file is never asked for again. Nothing is
    converted or counted until then."""
    client = offered.browser
    response = upload(client, scan_pdf(2), filename="scan.pdf")
    assert response.status_code == 303 and response.headers["location"].startswith("/uploads/")
    held = response.headers["location"]
    said = " ".join(client.get(held).text.split())
    assert "has only scanned pages" in said and "Nothing is converted" in said
    assert 'name="images" value="read"' in client.get(held).text
    with session_scope(offered.ctx.factory) as session:
        assert session.query(Job).count() == 0
    sent = client.post(
        held, data={"csrf_token": token(client, held), "whole": "1", "images": "read"}
    )
    job = job_of(sent, offered)
    assert (job.filename, job.image_pages, job.page_count) == ("scan.pdf", True, 2)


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


def convert(env: WebEnv) -> str | None:
    """Run the next job through the real pipeline with the offline model client."""
    return Worker(
        env.settings,
        env.ctx.factory,
        converter=convert_pdf,
        client_factory=lambda s, b: make_vision_client(s, b, fake=True),
    ).run_once()


def test_pages_asked_for_and_not_read_say_so_and_offer_reading_them_again(offered):
    """ux-instructor row 6: a page the job asked to be read that the model did not answer for
    (the offline client refuses) is said to be not read this time, never "this tool does not
    convert scans", and the review card and the job page offer reading it again."""
    client = offered.browser
    job = job_of(upload(client, scan_pdf(2), image_pages=True), offered)
    assert convert(offered) == job.id
    assert offered.job(job.id).error_code == "pages_not_converted"
    for path in (f"/jobs/{job.id}", f"/jobs/{job.id}/review"):
        page = client.get(path, follow_redirects=True).text
        said = " ".join(page.split())
        assert "could not be read this time" in said and "does not convert" not in said, path
        assert f'action="/jobs/{job.id}/retry"' in page, path
    sent = client.post(
        f"/jobs/{job.id}/retry", data={"csrf_token": token(client, f"/jobs/{job.id}")}
    )
    assert sent.status_code == 303 and offered.job(job.id).status == "queued"


@pytest.mark.parametrize("ended", ["finished", "stopped"])
def test_a_document_reads_its_scanned_pages_with_one_button_counting_as_the_quota_says(
    offered, ended
):
    """ux-instructor row 8: the pages a document kept as pictures, its box not checked, are read
    by a button on its job page that queues the same job with the box checked, never by a new
    upload. A finished one counts none of the day's pages (the file was counted at its upload
    and is not sent again); one that stopped because every page was a scan had its pages given
    back (`web.quota`), so they count again."""
    client = offered.browser
    job = job_of(upload(client, part_scanned_pdf()), offered)
    if ended == "finished":
        assert convert(offered) == job.id
        assert offered.job(job.id).error_code == "pages_not_converted"
    else:  # as the worker ends a file its probe could not tell was only scans
        with session_scope(offered.ctx.factory) as session:
            row = session.get(Job, job.id)
            assert row is not None
            row.status, row.error_code = JobStatus.FAILED, "scanned"
            give_back_pages(session, job.user_id, row.page_count, day=utc_today())
    button = f"/jobs/{job.id}/read-pages"
    page = client.get(f"/jobs/{job.id}").text
    assert f'action="{button}"' in page and "Upload it again with" not in page
    if ended == "finished":  # where the pages are decided too, in both views of the review
        for view in ("review", "review?view=list"):
            card = client.get(f"/jobs/{job.id}/{view}", follow_redirects=True).text
            assert f'action="{button}"' in card and "tool does not convert" not in card, view
    with session_scope(offered.ctx.factory) as session:
        counted = pages_used(session, job.user_id, utc_today())
    sent = client.post(button, data={"csrf_token": token(client, f"/jobs/{job.id}")})
    assert sent.status_code == 303
    again = offered.job(job.id)
    assert (again.status, again.image_pages) == ("queued", True)
    with session_scope(offered.ctx.factory) as session:
        now = pages_used(session, job.user_id, utc_today())
    assert now == counted + (again.page_count if ended == "stopped" else 0)
    page = client.get(f"/jobs/{job.id}").text
    assert f'action="{button}"' not in page
    if ended == "finished":  # canceled: the file it had is back, and so is the button
        client.post(f"/jobs/{job.id}/cancel", data={"csrf_token": token(client, f"/jobs/{job.id}")})
        back = offered.job(job.id)
        assert (back.status, back.error_code) == ("done", "pages_not_converted")
        assert f'action="{button}"' in client.get(f"/jobs/{job.id}").text


def test_the_page_quota_refuses_a_scan_like_any_other_document(tmp_path):
    env = WebEnv(
        tmp_path, feature_page_reader=False, feature_image_pages=True, per_user_daily_page_quota=2
    )
    with env.running() as client:
        env.allow(ALICE)
        login(client, ALICE)
        response = upload(client, scan_pdf(3), image_pages=True)
        assert response.status_code == 429
        assert "you can convert" in response.text or "pages" in response.text


# ---------------------------------------------------------------------- large files in parts


def test_a_file_of_mostly_scans_waits_for_the_choice_before_anything_is_converted(offered):
    """WS7.8: more than half the pages are scans or handwriting, the box not checked: the file
    is kept (no job, no pages counted) with the same message the upload gives for fewer, and the
    person chooses whether the scanned pages are read; the document keeps its own name."""
    answer = "read"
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

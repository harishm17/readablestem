"""Scanned and handwritten pages of an upload (ADR 0007): how the upload check counts them, that
they are read with nothing to choose, and what is said and offered when one could not be read.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from fixtures.web.support import ALICE, WebEnv, job_id_from, login, token, upload
from image_page_support import scan_pdf
from readablestem.models import make_vision_client
from readablestem.pipeline.pdf_pages import page_facts
from readablestem.pipeline.run import convert_pdf
from readablestem.web.db import Job, PendingUpload, session_scope
from readablestem.web.pdf_probe import inspect
from readablestem.web.routes import uploads
from readablestem.web.worker import Worker

IMAGE_REASONS = {"scanned_page", "handwritten_page"}


@pytest.fixture
def web(tmp_path):
    env = WebEnv(
        tmp_path,
        feature_image_pages=True,
        max_pages_per_job=5,
        max_source_pages=9,
        max_large_upload_mb=5,
        upload_limit_mb=5,
    )
    with env.running() as client:
        env.allow(ALICE)
        login(client, ALICE)
        env.browser = client
        yield env


@pytest.mark.parametrize("name", ["mixed_course.pdf", "scan_ocr.pdf"])
def test_the_probe_counts_the_pages_the_conversion_keeps_as_scanned_or_handwritten(name):
    """Handwriting and scans, a hidden OCR or recognition layer or none, typed pages with ink on
    them: the probe's count is the number of pages the conversion would read from an image."""
    data = (Path(__file__).parent / "fixtures" / "handwriting" / name).read_bytes()
    kept = [r for r in page_facts.read(data).kept_pages.values() if r in IMAGE_REASONS]
    assert inspect(data, max_pages=30, allow_image_pages=True)[1].found == len(kept)


def convert(env: WebEnv) -> str | None:
    """Run the next job through the real pipeline with the offline model client."""
    return Worker(
        env.settings,
        env.ctx.factory,
        converter=convert_pdf,
        client_factory=lambda s, b: make_vision_client(s, b, fake=True),
    ).run_once()


@pytest.mark.parametrize("typed_first", [False, True])
def test_scans_become_a_job_at_once_and_a_page_not_read_can_be_tried_again(web, typed_first):
    """A file of only scans, and one that is mostly scans, start like any other. A page the
    model did not answer for (the offline client refuses) is said to be not read this time, on
    the job page and in the review, and both offer reading it again."""
    client = web.browser
    job_id = job_id_from(upload(client, scan_pdf(2, typed_first=typed_first)))
    assert convert(web) == job_id
    assert web.job(job_id).error_code == "pages_not_converted"
    for path in (f"/jobs/{job_id}", f"/jobs/{job_id}/review"):
        page = client.get(path, follow_redirects=True).text
        said = " ".join(page.split())
        assert "could not be read this time" in said and "does not convert" not in said, path
        assert f'action="/jobs/{job_id}/retry"' in page, path
    sent = client.post(
        f"/jobs/{job_id}/retry", data={"csrf_token": token(client, f"/jobs/{job_id}")}
    )
    assert sent.status_code == 303 and web.job(job_id).status == "queued"


def test_a_file_held_for_the_old_choice_can_still_be_converted(web):
    """Until 2026-12-29 a file of mostly scans waited for a choice (`PendingUpload.scans_json`),
    also when it had few enough pages for one document. One that waits at the release is opened
    and converted from its own page, its scans read."""
    client = web.browser
    held = upload(client, scan_pdf(6)).headers["location"]
    upload_id = held.rsplit("/", 1)[-1]
    with session_scope(web.ctx.factory) as session:
        row = session.get(PendingUpload, upload_id)
        assert row is not None
        row.content, row.pages, row.scans_json = scan_pdf(2), 2, {"scanned": 2}
    assert client.get(held).status_code == 200
    sent = client.post(held, data={"csrf_token": token(client, held), "parts": "1-2"})
    assert sent.status_code in (200, 303), sent.text[:300]
    with session_scope(web.ctx.factory) as session:
        [job] = session.query(Job).filter(Job.part_group == upload_id).all()
        assert (job.page_count, job.image_pages) == (2, True)


def test_a_file_that_waits_for_its_pages_to_be_chosen_has_its_scans_counted_with_each_part(
    web, monkeypatch
):
    """Counting reads every page: of a whole textbook that took the 30 seconds an upload has."""
    client, data = web.browser, scan_pdf(6, typed_first=True)
    answers, check = [], uploads.inspect_upload
    monkeypatch.setattr(
        uploads, "inspect_upload", lambda *a, **k: answers.append(check(*a, **k)) or answers[-1]
    )
    held = upload(client, data).headers["location"]
    assert [found.found for _pages, found, _moved in answers] == [0]
    client.post(held, data={"csrf_token": token(client, held), "parts": "1\n2-4"})
    with session_scope(web.ctx.factory) as session:
        jobs = session.query(Job).filter(Job.part_group == held.rsplit("/", 1)[-1]).all()
        assert {(job.part_label, job.image_pages) for job in jobs} == {("1", False), ("2-4", True)}

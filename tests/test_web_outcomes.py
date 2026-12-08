"""Jobs that cannot finish normally: spend caps, scanned pages, removed users, no model.

These run the real pipeline (`pipeline.run.convert_pdf`) with the offline model client
wherever the outcome depends on what the pipeline does, because the fake converter of
the other web tests cannot produce a budget stop or a scanned page.
"""

from __future__ import annotations

import copy
import logging
import re
import subprocess
import sys
import threading
from datetime import timedelta
from html import unescape
from pathlib import Path

import pymupdf
import pytest
from sqlalchemy import select

from fixtures.web.support import (
    ALICE,
    BOB,
    WebEnv,
    fake_output,
    fetch,
    job_id_from,
    login,
    make_pdf,
    upload,
)
from readablestem.config import ConfigError, Settings
from readablestem.core.budget import BudgetExceeded, InMemorySpendGuard, JobBudget
from readablestem.core.types import (
    DocumentResult,
    DocumentStats,
    Element,
    Kind,
    PageStats,
    PageType,
)
from readablestem.models import OFFLINE_DEFAULTS, make_vision_client
from readablestem.models.fake import FakeVisionClient
from readablestem.models.pricing import estimate_max_cost_usd
from readablestem.pipeline import page_type
from readablestem.pipeline.run import convert_pdf
from readablestem.web import outcome, pdf_probe, quota, states
from readablestem.web.auth import set_allowed
from readablestem.web.database import as_utc, utc_today
from readablestem.web.db import Job, SpendDay, User, session_scope, utcnow
from readablestem.web.routes import jobs as jobs_routes
from readablestem.web.spend import largest_reservation_usd
from readablestem.web.uploads import UploadRejected
from readablestem.web.worker import (
    GIVE_BACKS_PER_TRY,
    MAX_ATTEMPTS,
    JobCancelled,
    Worker,
    default_client_factory,
    error_code_for,
    job_caps,
)

LAYOUT = Path(__file__).parent / "fixtures" / "layout"
CAP = 1.0


def costly_client(settings: Settings, budget: JobBudget) -> FakeVisionClient:
    """Offline answers whose calls really cost something: a main-model call settles at
    about $0.02, so a few of them use up a small remainder of the daily cap."""
    return FakeVisionClient(
        defaults=copy.deepcopy(OFFLINE_DEFAULTS), budget=budget, output_tokens=2000
    )


def offline_client(settings: Settings, budget: JobBudget):
    return make_vision_client(settings, budget, fake=True)


@pytest.fixture
def env(tmp_path):
    env = WebEnv(tmp_path, daily_spend_cap_usd=CAP, max_pages_per_job=30)
    with env.running() as client:
        env.allow(ALICE)
        login(client, ALICE)
        env.browser = client
        yield env


def real_worker(env, client_factory=offline_client, **kwargs) -> Worker:
    return Worker(
        env.settings,
        env.ctx.factory,
        converter=convert_pdf,
        client_factory=client_factory,
        **kwargs,
    )


def leave_under_cap(env, remaining: float) -> None:
    with session_scope(env.ctx.factory) as session:
        day = session.get(SpendDay, utc_today())
        if day is None:
            session.add(SpendDay(day=utc_today(), spent_usd=CAP - remaining, held_usd=0.0))
        else:
            day.spent_usd, day.held_usd = CAP - remaining, 0.0


def page_text(html: str) -> str:
    return re.sub(r"\s+", " ", unescape(re.sub(r"<[^>]+>", " ", html)))


def scanned_pdf(pages: int = 2, *, then_text: bool = False, text_pages: int = 1) -> bytes:
    """Pages that are one full-page image and no text (a scan), optionally then text pages."""
    picture = pymupdf.open()
    source = picture.new_page()
    source.insert_text((72, 72), "Scanned lecture notes", fontsize=24)
    png = source.get_pixmap(dpi=50).tobytes("png")
    doc = pymupdf.open()
    for _ in range(pages):
        page = doc.new_page()
        page.insert_image(page.rect, stream=png)
    for _ in range(text_pages if then_text else 0):
        doc.new_page().insert_text((72, 72), "Kinematics: velocity is the rate of change.")
    data = doc.tobytes()
    doc.close()
    picture.close()
    return data


def blank_pdf() -> bytes:
    doc = pymupdf.open()
    doc.new_page()
    data = doc.tobytes()
    doc.close()
    return data


def huge_page_pdf() -> bytes:
    doc = pymupdf.open()
    page = doc.new_page(width=200, height=200)
    page.insert_text((20, 40), "Big page")
    page.set_mediabox(pymupdf.Rect(0, 0, 18000, 18000))
    data = doc.tobytes()
    doc.close()
    return data


def huge_image_pdf() -> bytes:
    """A small file whose picture states 20,000 x 20,000 pixels: decoding it would take
    seconds and hundreds of megabytes, so the upload is refused before anything reads it."""
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((72, 72), "Kinematics")
    pixmap = pymupdf.Pixmap(pymupdf.csGRAY, pymupdf.IRect(0, 0, 100, 50), False)
    pixmap.set_rect(pixmap.irect, (200,))
    xref = page.insert_image(pymupdf.Rect(72, 100, 272, 200), pixmap=pixmap)
    doc.xref_set_key(xref, "Width", "20000")
    doc.xref_set_key(xref, "Height", "20000")
    data = doc.tobytes()
    doc.close()
    return data


# --------------------------------------------------------------------------- budget stops


def test_a_job_the_daily_cap_stops_part_way_is_not_shown_as_a_normal_success(env):
    """The audit's at-cap scenario: before, this ended "Finished. The accessible HTML is
    ready." with error_code None and no hint that most of it was not converted."""
    job_id = job_id_from(upload(env.browser, (LAYOUT / "lecture_notes.pdf").read_bytes()))
    leave_under_cap(env, 0.05)  # more than one call's worth, so the job is claimed
    assert real_worker(env, costly_client).run_once() == job_id

    job = env.job(job_id)
    assert job.status == "done" and job.error_code == "budget_daily"
    assert job.result_json is not None and job.result_json["stopped_by"] == "budget_daily"
    failed = [f for f in job.result_json["fixes"] if f.get("reason") == "budget_daily"]
    model_fixes = [f for f in job.result_json["fixes"] if f["kind"] in {"equation", "figure"}]
    assert failed

    text = page_text(env.browser.get(f"/jobs/{job_id}").text)
    assert "Stopped early" in text
    assert f"{len(failed)} of {len(model_fixes)} equations and figures were not converted" in text
    assert "After 00:00 UTC" in text and "Convert the missing items" in text
    assert "The accessible HTML is ready" not in text
    # The list says what is left to do, never that it is ready (F-033).
    listed = page_text(env.browser.get("/app").text)
    assert states.TABLE["ready"].label not in listed
    assert any(states.TABLE[k].label in listed for k in ("needs_decisions", "partly_converted"))
    # The partial result is still there to use.
    assert fetch(env.browser, f"/jobs/{job_id}/download").status_code == 200


def test_a_per_job_cap_stop_says_to_split_the_document(env):
    job_id = job_id_from(upload(env.browser, (LAYOUT / "lecture_notes.pdf").read_bytes()))
    tight = env.settings.model_copy(update={"max_usd_per_page": 0.02})  # 2 pages: $0.04
    worker = Worker(tight, env.ctx.factory, converter=convert_pdf, client_factory=costly_client)
    assert worker.run_once() == job_id
    job = env.job(job_id)
    assert job.status == "done" and job.error_code == "budget_job_usd"
    assert job.cost_usd <= 0.04 + 1e-9
    text = page_text(env.browser.get(f"/jobs/{job_id}").text)
    assert "Stopped early" in text and "Split the PDF into smaller parts" in text


def test_the_worker_claims_nothing_while_the_daily_budget_is_spent(env, caplog):
    caplog.set_level(logging.INFO)
    job_id = job_id_from(upload(env.browser, make_pdf(1)))
    headroom = largest_reservation_usd(env.settings)
    leave_under_cap(env, headroom / 2)
    worker = real_worker(env)
    assert worker.budget_closed()
    assert worker.run_once() is None
    assert worker.run_once() is None
    assert env.job(job_id).status == "queued"
    paused = [r for r in caplog.records if r.getMessage().startswith("claims_paused")]
    assert len(paused) == 1  # logged once per pause, not on every poll

    text = page_text(env.browser.get(f"/jobs/{job_id}").text)
    assert "Waiting" in text and "Today's conversion budget has been used up" in text
    status = env.browser.get(f"/jobs/{job_id}/status", headers={"HX-Request": "true"})
    assert "used up" in status.text and 'hx-get="/jobs/' in status.text

    leave_under_cap(env, CAP)  # a new day
    assert worker.run_once() == job_id
    assert env.job(job_id).status == "done"
    assert any(r.getMessage().startswith("claims_resumed") for r in caplog.records)


def test_uploads_close_when_less_than_the_largest_single_call_is_left(env):
    """The old threshold was one cheap call ($0.001); an equation's first reservation on
    the main model is about $0.031, so uploads were accepted that could convert nothing."""
    cheap_call = estimate_max_cost_usd(
        env.settings.cheap_model, n_images=1, text_chars=0, max_output_tokens=1024
    )
    largest = largest_reservation_usd(env.settings)
    assert largest > 0.03 > cheap_call
    leave_under_cap(env, 0.0015)  # one cheap call fits; no equation does
    response = upload(env.browser, make_pdf(1))
    assert response.status_code == 503
    assert "Conversions are paused" in env.browser.get("/app").text


# --------------------------------------------------------------------------- caps per job


def test_job_caps_scale_with_pages_up_to_the_per_job_caps():
    settings = Settings(_env_file=None)
    assert job_caps(settings, 1) == (settings.max_usd_per_page, settings.max_model_calls_per_page)
    assert job_caps(settings, 30) == (settings.max_usd_per_job, settings.max_model_calls_per_job)
    assert job_caps(settings, 0) == job_caps(settings, settings.max_pages_per_job)


def test_a_dense_one_page_pdf_cannot_spend_a_whole_job_allowance(env):
    """One page of many small figures (the audit's 96-figure page) used to reach the $2
    per-job cap; now a one-page job stops at the per-page allowance."""
    doc = pymupdf.open()
    page = doc.new_page()
    picture = pymupdf.open()
    tile = picture.new_page(width=60, height=60)
    tile.draw_rect(tile.rect, color=(0, 0, 0), fill=(0.2, 0.4, 0.8))
    png = tile.get_pixmap(dpi=144).tobytes("png")
    for row in range(6):
        for col in range(5):
            x, y = 50 + col * 100, 60 + row * 110
            page.insert_image(pymupdf.Rect(x, y, x + 70, y + 70), stream=png)
            page.insert_text((x, y + 90), f"Figure {row * 5 + col + 1}", fontsize=8)
    data = doc.tobytes()
    job_id = job_id_from(upload(env.browser, data))
    tight = env.settings.model_copy(update={"max_usd_per_page": 0.05})
    worker = Worker(tight, env.ctx.factory, converter=convert_pdf, client_factory=costly_client)
    assert worker.run_once() == job_id
    job = env.job(job_id)
    assert job.cost_usd <= 0.05 + 1e-9
    assert job.error_code == "budget_job_usd"


def test_the_job_cap_holds_when_an_attempt_dies_between_heartbeats(env):
    """The audit's requeue scenario: attempt 1 settles calls and dies without a beat; the
    retry used to get the full cap again because Job.cost_usd lagged behind."""
    job_id = job_id_from(upload(env.browser, make_pdf(1)))
    max_usd, _ = job_caps(env.settings, 1)
    call = 0.05
    clock = {"now": utcnow()}
    first = env.worker(lease_s=60, clock=lambda: clock["now"])
    claim = first.claim()
    assert claim is not None
    attempt = first._start_attempt(claim, 0.0, 0, 1)
    for _ in range(3):  # settled, but no heartbeat or progress callback afterwards
        attempt.budget.settle(attempt.budget.reserve(call), call)
    held = attempt.budget.reserve(call)  # in flight when the instance is killed
    assert env.job(job_id).cost_usd == pytest.approx(4 * call)  # current, without a beat

    clock["now"] += timedelta(minutes=5)
    second = env.worker(lease_s=60, clock=lambda: clock["now"])
    assert second.requeue_expired() == (1, 0)
    claim_b = second.claim()
    assert claim_b is not None
    job = env.job(job_id)
    retry = second._start_attempt(claim_b, job.cost_usd, job.model_calls, 1)
    spent = 0.0
    with pytest.raises(BudgetExceeded) as refused:
        while True:
            retry.budget.settle(retry.budget.reserve(call), call)
            spent += call
    assert refused.value.scope == "job_usd"
    # The dead attempt's in-flight hold still counts (erring on the side of less spend).
    assert 4 * call + spent <= max_usd + 1e-9
    assert env.job(job_id).cost_usd <= max_usd + 1e-9
    # A late settle from the dead attempt adjusts the job's total, never past the cap.
    attempt.budget.settle(held, 0.0)
    assert env.job(job_id).cost_usd == pytest.approx(3 * call + spent)


def test_a_refused_daily_reservation_is_taken_off_the_job_again(env):
    job_id = job_id_from(upload(env.browser, make_pdf(1)))
    worker = env.worker()
    claim = worker.claim()
    assert claim is not None
    attempt = worker._start_attempt(claim, 0.0, 0, 1)
    leave_under_cap(env, 0.01)
    with pytest.raises(BudgetExceeded) as refused:
        attempt.budget.reserve(0.02)
    assert refused.value.scope == "daily"
    job = env.job(job_id)
    assert job.cost_usd == 0.0 and job.model_calls == 0


# --------------------------------------------------------------------------- shutdown


def test_stopping_the_worker_cancels_the_running_job_and_ends_its_lease(env):
    job_id = job_id_from(upload(env.browser, make_pdf(1)))
    started, release = threading.Event(), threading.Event()
    seen: dict = {}

    def converter(pdf_bytes, /, *, settings, client, progress=None):
        started.set()
        release.wait(5)
        try:
            client.budget.reserve(0.001)
        except JobCancelled:
            seen["refused"] = True
        return fake_output()

    worker = env.worker(lease_s=60)
    worker.converter = converter
    runner = threading.Thread(target=worker.run_once)
    runner.start()
    assert started.wait(5)
    worker.stop(timeout=1)  # what the app's shutdown does (no loop thread to join here)
    lease = as_utc(env.job(job_id).lease_until)
    assert lease is not None and lease <= utcnow()  # ended now, not in 60 s
    release.set()
    runner.join(10)
    assert seen == {"refused": True}  # no model call after shutdown began
    assert env.job(job_id).status == "running"  # left for the next worker, which ...
    assert env.worker().requeue_expired() == (1, 0)  # ... requeues it at once


def stop_the_worker_mid_job(env) -> None:
    """One deploy: a worker claims the job, is stopped while converting, and the next worker
    requeues it."""
    started, release = threading.Event(), threading.Event()

    def converter(pdf_bytes, /, *, settings, client, progress=None):
        started.set()
        release.wait(5)
        return fake_output()

    worker = env.worker(lease_s=60)
    worker.converter = converter
    runner = threading.Thread(target=worker.run_once)
    runner.start()
    assert started.wait(5)
    worker.stop(timeout=1)
    release.set()
    runner.join(10)


def test_a_job_stopped_by_shutdown_keeps_its_attempts_and_reads_as_restarting(env):
    job_id = job_id_from(upload(env.browser, make_pdf(1)))
    assert states.TABLE["waiting"].label in page_text(env.browser.get(f"/jobs/{job_id}").text)
    for _ in range(GIVE_BACKS_PER_TRY):  # as many deploys as a job is given back for
        stop_the_worker_mid_job(env)
        assert env.worker().requeue_expired() == (1, 0)
    job = env.job(job_id)
    assert job.status == "queued"
    # Started and put back: the page says it is starting again, not that it waits its turn.
    shown = page_text(env.browser.get(f"/jobs/{job_id}").text)
    assert states.TABLE["restarting"].label in shown
    assert states.TABLE["waiting"].label not in shown
    claim = env.worker().claim()
    # The stopped attempts were given back, and each claim kept a number of its own.
    assert claim is not None and claim.attempt == GIVE_BACKS_PER_TRY + 1


def test_a_job_that_gets_every_worker_stopped_is_given_back_a_few_times_and_then_fails(env):
    job_id = job_id_from(upload(env.browser, make_pdf(1)))
    for _ in range(GIVE_BACKS_PER_TRY):
        stop_the_worker_mid_job(env)
        assert env.worker().requeue_expired() == (1, 0)
    for _ in range(MAX_ATTEMPTS - 1):  # after the cap a stop counts as a lost attempt
        stop_the_worker_mid_job(env)
        assert env.worker().requeue_expired() == (1, 0)
    stop_the_worker_mid_job(env)
    assert env.worker().requeue_expired() == (0, 1)
    assert env.job(job_id).status == "failed"


# --------------------------------------------------------------------------- scanned pages


@pytest.mark.parametrize(
    ("data", "code", "message"),
    [
        (scanned_pdf(2), "scanned", "is scanned, so this tool cannot convert it"),
        (blank_pdf(), "no_content", "Every page of notes.pdf is blank"),
        (huge_page_pdf(), "page_too_large", "too large to convert"),
        (huge_image_pdf(), "image_too_large", "has a picture that is too large to read"),
    ],
    ids=["scanned", "blank", "huge-page", "huge-image"],
)
def test_pdfs_with_nothing_to_convert_are_refused_at_upload(env, data, code, message):
    response = upload(env.browser, data)
    assert response.status_code == 422
    assert message in response.text
    assert "OCR" not in response.text or code != "scanned"  # never "run OCR first"
    with session_scope(env.ctx.factory) as session:
        assert session.scalar(select(Job.id)) is None  # nothing queued, no quota spent


def test_a_file_of_only_handwriting_the_probe_could_not_finish_gives_its_pages_back(
    env, monkeypatch
):
    """The upload refuses a file of nothing but handwriting without counting a page, when its
    probe can tell inside its allowance of path items. When it cannot, the file becomes a job and
    the conversion fails it with the same words: the pages come back, so what a person pays does
    not depend on whether the probe got to the end."""
    ink = (Path(__file__).parent / "fixtures" / "handwriting" / "ink_no_layer.pdf").read_bytes()

    def probe_here(data, *, max_pages, **_):
        # The probe runs in a child process, which a patched constant does not reach.
        try:
            pages = pdf_probe.probe(data, max_pages=max_pages)
        except pdf_probe.ProbeRejected as exc:
            raise UploadRejected(exc.code, exc.pages) from None
        return pages, page_type.ImagePageCount(), data

    monkeypatch.setattr(jobs_routes, "inspect_upload", probe_here)
    refused = upload(env.browser, ink)
    assert refused.status_code == 422  # the probe finished: refused, nothing counted
    with pytest.raises(pdf_probe.ProbeRejected) as said:
        pdf_probe.probe(ink, max_pages=30)
    assert pages_used_today(env) == 0

    monkeypatch.setattr(page_type, "PROBE_MAX_ITEMS", 1)  # the allowance runs out on this page
    job_id = job_id_from(upload(env.browser, ink))
    assert pages_used_today(env) == 1
    assert real_worker(env).run_once() == job_id
    job = env.job(job_id)
    assert job.status == "failed" and job.error_code == said.value.code
    assert page_text(outcome.failed_message(job.error_code)) in page_text(
        env.browser.get(f"/jobs/{job_id}").text
    )
    assert pages_used_today(env) == 0


def pages_used_today(env) -> int:
    with session_scope(env.ctx.factory) as session:
        user = session.scalar(select(User).where(User.email == ALICE))
        return quota.pages_used(session, user.id, utc_today())


def test_scanned_pages_in_a_mixed_pdf_are_kept_flagged_and_reported(env):
    job_id = job_id_from(upload(env.browser, scanned_pdf(2, then_text=True)))
    assert real_worker(env).run_once() == job_id
    job = env.job(job_id)
    assert job.status == "done" and job.error_code == "pages_not_converted"
    assert job.result_json is not None and job.result_json["image_only_pages"] == [0, 1]
    scans = [f for f in job.result_json["fixes"] if f.get("reason") == "scanned_page"]
    assert [f["element_id"] for f in scans] == ["p1-e0", "p2-e0"]
    # One decision for both: they share a group key.
    assert {f["group_key"] for f in scans} == {"pg-p1-e0"}
    assert [t["kind"] for t in job.result_json["page_types"]] == [
        "scan_no_text",
        "scan_no_text",
        "born_digital",
    ]
    assert job.html is not None and job.html.count('data-reason="scanned_page"') == 2
    for element_id in ("p1-e0", "p2-e0"):  # the page images are kept, not sent to a model
        crop = env.browser.get(f"/jobs/{job_id}/crops/{element_id}.png")
        assert crop.status_code == 200 and crop.content.startswith(b"\x89PNG")
    assert job.model_calls == 0

    text = page_text(env.browser.get(f"/jobs/{job_id}").text)
    assert "Pages 1 and 2 are scanned images, so they were not converted" in text
    assert "OCR" not in text  # the old advice made exactly these files


def test_the_pages_note_offers_to_read_them_with_the_price_and_the_form_filled_in(tmp_path):
    """With the option offered and its box not checked, the job page says what reading the pages
    would cost (the per-page setting) and the way to ask: the upload form with the box checked."""
    env = WebEnv(tmp_path, daily_spend_cap_usd=CAP, max_pages_per_job=30, feature_image_pages=True)
    with env.running() as client:
        env.allow(ALICE)
        login(client, ALICE)
        # Fewer than half are scans: a file of mostly scans waits for the choice first (WS7.8).
        mixed = scanned_pdf(2, then_text=True, text_pages=3)
        job_id = job_id_from(upload(client, mixed))
        assert real_worker(env).run_once() == job_id
        page = client.get(f"/jobs/{job_id}").text
        text = page_text(page)
        assert "Pages 1 and 2 are scanned images, so they were not converted" in text
        assert "up to $0.50" in text and "2 pages at up to $0.25 each" in text
        assert f"/app?revises={job_id}&amp;image_pages=on" in page
        form = client.get(f"/app?revises={job_id}&image_pages=on").text
        assert re.search(r'id="image_pages"[^>]*\schecked', form)


def test_a_pipeline_result_with_nothing_in_it_fails_instead_of_finishing_empty(env):
    def nothing(pdf_bytes, /, *, settings, client, progress=None):
        output = fake_output()
        output.result.elements, output.result.fixes = [], []
        return output

    job_id = job_id_from(upload(env.browser, make_pdf(1)))
    worker = env.worker()
    worker.converter = nothing
    assert worker.run_once() == job_id
    job = env.job(job_id)
    assert job.status == "failed" and job.error_code == "no_content" and job.html is None
    assert "no text, equations or figures" in page_text(env.browser.get(f"/jobs/{job_id}").text)


def _result(pages: list[int], image_only: list[int], elements: int = 1, **extra) -> DocumentResult:
    return DocumentResult(
        pipeline_version="t",
        elements=[
            Element(id=f"p1-e{i}", kind=Kind.FIGURE, page=0, bbox=(0, 0, 1, 1), order=i)
            for i in range(elements)
        ],
        stats=DocumentStats(
            pages=len(pages),
            cost_usd=0,
            latency_ms=0,
            model_calls=0,
            per_page=[
                PageStats(page=p, elements=0, fixes=0, cost_usd=0, latency_ms=0) for p in pages
            ],
        ),
        image_only_pages=image_only,
        **extra,
    )


def _typed(page: int, kind: str, visible: int = 0, invisible: int = 0) -> PageType:
    return PageType(page=page, kind=kind, visible_chars=visible, invisible_chars=invisible)


# --------------------------------------------------------------------------- allowlist


def test_removing_someone_stops_their_queued_jobs_and_spending(env):
    env.allow(BOB)
    other = env.client()
    login(other, BOB)
    queued = job_id_from(upload(other, make_pdf(1)))
    with session_scope(env.ctx.factory) as session:
        set_allowed(session, BOB, allowed=False)
    job = env.job(queued)
    assert job.status == "failed" and job.error_code == "access_removed"
    assert env.run_worker() is None  # nothing of theirs is claimed


def test_jobs_of_users_no_longer_allowed_are_not_claimed(env):
    job_id = job_id_from(upload(env.browser, make_pdf(1)))
    with session_scope(env.ctx.factory) as session:  # removed behind the app's back
        user = session.scalar(select(User).where(User.email == ALICE))
        assert user is not None
        user.is_allowed = False
    assert env.run_worker() is None
    assert env.job(job_id).status == "queued"


# --------------------------------------------------------------------------- model access


def test_fake_models_answer_offline_and_are_refused_in_production(tmp_path):
    settings = Settings(_env_file=None, fake_models=True)
    budget = JobBudget(guard=InMemorySpendGuard(1.0), max_usd=1, max_calls=10)
    assert isinstance(default_client_factory(settings, budget), FakeVisionClient)
    prod = Settings(
        _env_file=None,
        env="prod",
        fake_models=True,
        daily_spend_cap_usd=1,
        per_user_daily_page_quota=1,
        session_secret="s" * 40,
        google_client_id="id",
        google_client_secret="secret",
        cron_token="t" * 32,
        openai_api_key="k",
        contact_email="c@example.org",
        database_url="postgresql+psycopg://x@localhost/db",
        base_url="https://example.org",
    )
    with pytest.raises(ConfigError, match="FAKE_MODELS"):
        prod.check_production()
    answers = prod.model_copy(
        update={"fake_models": False, "model_answers_file": tmp_path / "answers.jsonl"}
    )
    with pytest.raises(ConfigError, match="MODEL_ANSWERS_FILE"):
        answers.check_production()


def test_recorded_answers_wrap_the_real_client_and_offline_refuses_a_miss(tmp_path):
    from readablestem.eval.answers import CachedClient
    from readablestem.models.base import VisionRequest
    from readablestem.models.openai_client import PNG_SIGNATURE
    from readablestem.pipeline.equation_step import EquationOutput

    budget = JobBudget(guard=InMemorySpendGuard(1.0), max_usd=1, max_calls=10)
    path = tmp_path / "answers.jsonl"
    common = {"model_provider": "anthropic", "anthropic_api_key": "sk-ant-test"}
    live = default_client_factory(
        Settings(_env_file=None, model_answers_file=path, **common), budget
    )
    assert isinstance(live, CachedClient) and live._inner is not None
    assert live.verifier is getattr(live._inner, "verifier", None)

    offline = default_client_factory(
        Settings(_env_file=None, model_answers_file=path, model_answers_offline=True, **common),
        budget,
    )
    request = VisionRequest(
        step="equation",
        model="claude-opus-5-5",
        prompt_version="equation-test",
        instructions="Transcribe.",
        images=[PNG_SIGNATURE + b"crop"],
    )
    parsed, call = offline.run(request, EquationOutput)
    assert parsed is None and call.outcome == "refused" and call.cost_usd == 0.0
    assert not path.exists()

    # FAKE_MODELS wins: the file is ignored and the offline client answers.
    fake = default_client_factory(
        Settings(_env_file=None, fake_models=True, model_answers_file=path), budget
    )
    assert isinstance(fake, FakeVisionClient)


def test_offline_replay_answers_the_second_check_from_the_same_file(tmp_path):
    from readablestem.core.types import ModelCall
    from readablestem.eval.answers import answer_key
    from readablestem.models.claude_verifier import FigureAudit, figure_request
    from readablestem.models.openai_client import PNG_SIGNATURE

    budget = JobBudget(guard=InMemorySpendGuard(1.0), max_usd=1, max_calls=10)
    path = tmp_path / "answers.jsonl"
    common = {
        "model_provider": "anthropic",
        "anthropic_api_key": "sk-ant-test",
        "claude_second_check": "shadow",
        "model_answers_file": path,
    }
    live_settings = Settings(_env_file=None, **common)
    live = default_client_factory(live_settings, budget)
    png = PNG_SIGNATURE + b"crop"
    request = figure_request(live_settings.claude_check_model, png, alt="A ramp.", caption=None)
    audit = FigureAudit(conveys_key_information=True, contradicts_image=False, problem="none")
    call = ModelCall(step="check", model=request.model, prompt_version=request.prompt_version)
    check = live.second_check  # the check keeps its own settings (its prompt notice differs)
    check.record(answer_key(check._settings, request, FigureAudit), "check", audit, call)

    offline = default_client_factory(
        Settings(_env_file=None, model_answers_offline=True, **common), budget
    )
    assert offline.verifier is not None
    recorded = offline.verifier.figure_alt(png, alt="A ramp.", caption=None)
    assert recorded.reason_code == "ok" and recorded.probabilities == {
        "ok": 1.0,
        "factual_error": 0.0,
    }
    size = path.stat().st_size
    missing = offline.verifier.figure_alt(png, alt="Another picture.", caption=None)
    assert missing.reason_code != "ok" and not missing.probabilities
    assert path.stat().st_size == size  # nothing was asked, nothing recorded


def test_a_missing_model_key_fails_with_its_own_code_and_message(env, monkeypatch):
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    assert error_code_for(ConfigError("no key")) == "model_not_configured"
    job_id = job_id_from(upload(env.browser, (LAYOUT / "worked_example.pdf").read_bytes()))
    worker = Worker(
        env.settings, env.ctx.factory, converter=convert_pdf, client_factory=default_client_factory
    )
    assert worker.run_once() == job_id
    job = env.job(job_id)
    assert job.status == "failed" and job.error_code == "model_not_configured"
    text = page_text(env.browser.get(f"/jobs/{job_id}").text)
    assert "Conversions are not set up on this server yet" in text


# --------------------------------------------------------------------------- page kinds


def test_the_upload_probe_child_caps_its_own_address_space():
    code = (
        "import resource\n"
        "from readablestem.web.pdf_probe import limit_memory\n"
        "limit_memory(512 * 1024 * 1024)\n"
        "print(resource.getrlimit(resource.RLIMIT_AS)[0])\n"
    )
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True)
    assert int(out.stdout) == 512 * 1024 * 1024

"""Jobs that cannot finish normally: spend caps, scanned pages, removed users, no model.

These run the real pipeline (`pipeline.run.convert_pdf`) with the offline model client
wherever the outcome depends on what the pipeline does, because the fake converter of
the other web tests cannot produce a budget stop or a scanned page.
"""

from __future__ import annotations

import copy
import logging
import re
import time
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
from readablestem.core.budget import InMemorySpendGuard, JobBudget
from readablestem.core.types import ModelCall
from readablestem.models import OFFLINE_DEFAULTS, base, make_vision_client
from readablestem.models.fake import FakeVisionClient
from readablestem.models.pricing import estimate_max_cost_usd
from readablestem.pipeline.run import convert_pdf
from readablestem.web import states
from readablestem.web.auth import set_allowed
from readablestem.web.database import utc_today
from readablestem.web.db import Job, SpendDay, User, session_scope
from readablestem.web.health import ops_freshness
from readablestem.web.spend import largest_reservation_usd
from readablestem.web.worker import (
    Worker,
    default_client_factory,
    error_code_for,
)

LAYOUT = Path(__file__).parent / "fixtures" / "layout"
CAP = 1.0


def costly_client(settings: Settings, budget: JobBudget) -> FakeVisionClient:
    """Offline answers whose calls really cost something: a main-model call settles at
    about $0.05, so a few of them use up a small remainder of the daily cap."""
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
    ready." with error_code None and no hint that most of it was not converted. With the page
    reader off: the job then has many small requests, so the cap falls among them."""
    env.settings.feature_page_reader = False
    job_id = job_id_from(upload(env.browser, (LAYOUT / "lecture_notes.pdf").read_bytes()))
    leave_under_cap(env, 0.2)  # more than one call's worth, so the job is claimed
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
    assert states.TABLE["not_finished"].label in listed
    # The partial result is still there to use.
    assert fetch(env.browser, f"/jobs/{job_id}/download").status_code == 200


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
    assert "Waiting" in text and "reached its daily limit" in text
    status = env.browser.get(f"/jobs/{job_id}/status", headers={"HX-Request": "true"})
    assert "daily limit" in status.text and 'hx-get="/jobs/' in status.text

    leave_under_cap(env, CAP)  # a new day
    assert worker.run_once() == job_id
    assert env.job(job_id).status == "done"
    assert any(r.getMessage().startswith("claims_resumed") for r in caplog.records)


@pytest.mark.parametrize("account", [True, False], ids=["no credit", "one model down"])
def test_documents_wait_while_the_model_service_refuses_and_start_when_it_answers(
    env, monkeypatch, account
):
    """An account with no credit, or the model that reads the pages down while the other one
    answers: before, every waiting document was claimed in turn and ended with nothing read."""
    service = {"up": False, "asked": 0}
    reader = env.settings.model_for("page_reader")
    assert reader != env.settings.main_model

    class Client:
        def __init__(self, inner):
            self.inner = inner

        def refused(self, request):
            service["asked"] += 1
            return None, ModelCall(
                step=request.step,
                model=request.model,
                prompt_version=request.prompt_version,
                outcome="api_error",
                account_refused=account,
            )

        def answers(self, request):
            return service["up"] or not (account or request.model == reader)

        def run(self, request, schema, *, is_fallback=False):
            if self.answers(request):
                return self.inner.run(request, schema, is_fallback=is_fallback)
            return self.refused(request)

        def run_text(self, request, *, is_fallback=False):
            if self.answers(request):
                call = ModelCall(
                    step=request.step, model=request.model, prompt_version=request.prompt_version
                )
                return "ready", call
            return self.refused(request)

    worker = real_worker(env, lambda settings, budget: Client(offline_client(settings, budget)))
    first = job_id_from(upload(env.browser, make_pdf(6)))
    second = job_id_from(upload(env.browser, make_pdf(1)))
    assert worker.run_once() == first and service["asked"]
    assert worker.run_once() is None and env.job(second).status == "queued"
    waiting = page_text(env.browser.get(f"/jobs/{second}").text)
    assert (
        "start automatically when service resumes" in waiting
        and "to go (an estimate)" not in waiting
    )
    assert "model_service" in ops_freshness(env.ctx)[1]

    asked = service["asked"]
    assert worker.run_once() is None and service["asked"] == asked  # once a minute, not each poll
    service["up"] = True
    later = time.monotonic() + 61
    monkeypatch.setattr("readablestem.web.worker.time.monotonic", lambda: later)
    assert worker.run_once() == second and env.job(second).status == "done"
    assert "model_service" not in ops_freshness(env.ctx)[1]


def test_a_document_waiting_for_the_model_service_says_so_and_no_other_starts(env, monkeypatch):
    """In an outage the requests wait and none ends, so nothing had failed yet to go by. The small
    question goes to the model that is out; its answer shows that it is not the service."""
    now = [0.0]
    gate = base.RateGate(clock=lambda: now[0])
    monkeypatch.setitem(base._GATES, "anthropic", gate)
    request = base.Sends(gate, model="the reader")
    asked: list[str] = []

    class Question:
        def run_text(self, question, *, is_fallback=False):
            asked.append(question.model)
            sends = base.Sends(gate, model=question.model)
            sends.sent()
            up = len(asked) == 2
            gate.answered(sends) if up else gate.refused(sends)
            return None, ModelCall(
                step="check",
                model=question.model,
                prompt_version="ready",
                outcome="ok" if up else "api_error",
            )

    worker = real_worker(env, lambda settings, budget: Question())
    first, second = (job_id_from(upload(env.browser, make_pdf(n))) for n in (2, 1))
    claim = worker.claim()
    assert claim is not None and claim.job_id == first
    slow = "responding slowly"
    for seconds, said in ((0, False), (30, True), (30, True), (30, True)):
        now[0] += seconds
        gate.refused(request)
        gate.pause(30.0)
        assert (slow in env.browser.get(f"/jobs/{first}").text) == said
    env.finish(first)  # (a person's documents are converted one at a time)
    assert worker.run_once() is None and env.job(second).status == "queued"
    later = time.monotonic() + 61
    monkeypatch.setattr("readablestem.web.worker.time.monotonic", lambda: later)
    worker.client_factory = lambda settings, budget: (
        Question() if budget.max_calls == 1 else offline_client(settings, budget)
    )
    assert worker.run_once() == second and asked == ["the reader"] * 2


def test_uploads_close_when_less_than_the_largest_single_call_is_left(env):
    """The old threshold was one cheap call; the largest first reservation on the main model
    is more, so uploads were accepted that could convert nothing."""
    cheap_call = estimate_max_cost_usd(
        env.settings.cheap_model, n_images=1, text_chars=0, max_output_tokens=1024
    )
    largest = largest_reservation_usd(env.settings)
    assert largest > cheap_call
    leave_under_cap(env, (cheap_call + largest) / 2)  # one cheap call fits, the largest does not
    response = upload(env.browser, make_pdf(1))
    assert response.status_code == 503
    assert "Conversions are paused" in env.browser.get("/app").text


# --------------------------------------------------------------------------- caps per job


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


# --------------------------------------------------------------------------- scanned pages


@pytest.mark.parametrize(
    ("data", "code", "message"),
    [
        (scanned_pdf(2), "scanned", "is scanned and has no text to convert"),
        (blank_pdf(), "no_content", "Every page of notes.pdf is blank"),
        (huge_page_pdf(), "page_too_large", "too large to convert"),
        (huge_image_pdf(), "image_too_large", "has a picture that is too large to read"),
    ],
    ids=["scanned", "blank", "huge-page", "huge-image"],
)
def test_pdfs_with_nothing_to_convert_are_refused_at_upload(env, data, code, message):
    response = upload(env.browser, data)
    assert response.status_code == 422
    said = re.search(r'<p class="error-message" id="pdf-error">.*?</p>', response.text, re.DOTALL)
    assert said and message in said[0]
    assert "OCR" not in said[0] or code != "scanned"  # never "run OCR first"
    with session_scope(env.ctx.factory) as session:
        assert session.scalar(select(Job.id)) is None  # nothing queued, no quota spent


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
    # the only request is the page reader's for the text page (the scans send nothing)
    read = job.result_json["image_pages"]
    assert [p["page"] for p in read["per_page"]] == [2] and job.model_calls == read["calls"] == 1

    text = page_text(env.browser.get(f"/jobs/{job_id}").text)
    assert "Pages 1 and 2 are scanned images, so they were not converted" in text
    assert "OCR" not in text  # the old advice made exactly these files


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
        anthropic_api_key="k",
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
    assert "Conversions are not set up on this server" in text


# --------------------------------------------------------------------------- page kinds


def test_jobs_of_users_no_longer_allowed_are_not_claimed(env):
    job_id = job_id_from(upload(env.browser, make_pdf(1)))
    with session_scope(env.ctx.factory) as session:  # removed behind the app's back
        user = session.scalar(select(User).where(User.email == ALICE))
        assert user is not None
        user.is_allowed = False
    assert env.run_worker() is None
    assert env.job(job_id).status == "queued"

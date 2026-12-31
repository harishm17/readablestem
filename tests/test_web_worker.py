"""Worker: claiming, leases and requeueing, failure codes, result storage, spend."""

from __future__ import annotations

import functools
import json
import logging
import threading
import time
from collections.abc import Callable
from datetime import timedelta

import pytest
from pydantic import BaseModel
from sqlalchemy import event, select
from sqlalchemy.exc import OperationalError

from fixtures.web.support import (
    ALICE,
    SECRETS,
    WebEnv,
    fake_output,
    job_id_from,
    login,
    make_pdf,
    output_with_nul,
    token,
    upload,
)
from readablestem.config import Settings
from readablestem.core.budget import BudgetExceeded
from readablestem.core.types import ConversionOutput, TagFacts
from readablestem.models.base import VisionRequest, send_timeout_s
from readablestem.pipeline import page_reader
from readablestem.pipeline.pdf_pages import PdfRefused
from readablestem.web import worker as worker_module
from readablestem.web.db import Blob, Job, User, session_scope, utcnow
from readablestem.web.worker import (
    MAX_ATTEMPTS,
    JobCancelled,
    Workers,
    error_code_for,
    job_caps,
)


@pytest.fixture
def env(tmp_path):
    env = WebEnv(tmp_path)
    with env.running():
        env.allow(ALICE)
        yield env


def queue_job(env, *, pdf: bytes | None = None, age_s: float = 0.0) -> str:
    with session_scope(env.ctx.factory) as session:
        user = session.scalar(select(User).where(User.email == ALICE))
        assert user is not None
        now = utcnow() - timedelta(seconds=age_s)
        job = Job(
            user_id=user.id,
            filename="SECRET-FILENAME.pdf",
            page_count=1,
            retain_until=now + timedelta(hours=24),
            created_at=now,
        )
        session.add(job)
        session.flush()
        session.add(
            Blob(
                job_id=job.id,
                kind="upload",
                media_type="application/pdf",
                content=pdf or make_pdf(1),
            )
        )
        return job.id


def blobs(env, job_id: str, kind: str) -> dict[str | None, bytes]:
    with session_scope(env.ctx.factory) as session:
        rows = session.scalars(select(Blob).where(Blob.job_id == job_id, Blob.kind == kind))
        return {b.element_id: b.content for b in rows}


def tag_lines(caplog) -> list[dict]:
    """The `job_tags` lines (what reading the file's tags left unsaid): one per attempt."""
    return [
        {k: v for k, v in r.a11y_fields.items() if k != "job_id"}
        for r in caplog.records
        if r.getMessage() == "job_tags"
    ]


def test_worker_converts_a_job_and_stores_everything(env, caplog):
    caplog.set_level(logging.INFO)
    pdf = make_pdf(1, text="unique bytes")
    job_id = queue_job(env, pdf=pdf)
    env.converter.tags = TagFacts(pages_not_read=1, headings_could_not_give=2)
    assert env.run_worker() == job_id
    assert tag_lines(caplog) == [
        {
            "attempt": 1,
            "pages_not_read": 1,
            "headings_nothing_to_say": 0,
            "headings_could_not_give": 2,
        }
    ]
    job = env.job(job_id)
    assert job.status == "done"
    assert job.finished_at is not None and job.lease_until is None
    assert job.pages_done == job.page_count == 1
    assert job.cost_usd == pytest.approx(0.012) and job.model_calls == 3
    assert job.result_json is not None and "html" not in job.result_json
    assert job.result_json["fixes"][2]["status"] == "needs_review"
    assert job.html is not None and "SECRET-DOC-TEXT" in job.html
    assert job.html_stale is False  # ready for its first view, with its version id
    assert f"Version {job_id[:6]}-1" in job.html
    assert set(blobs(env, job_id, "crop")) == {"p1-e3", "p1-e4", "p1-e5"}
    assert env.converter.calls[0]["pdf"] == pdf


class Out(BaseModel):
    latex: str


def test_concurrent_claims_on_sqlite_are_exclusive(env):
    ids = {queue_job(env) for _ in range(12)}
    claimed: list[str] = []
    lock = threading.Lock()

    def run():
        worker = env.worker()
        while (claim := worker.claim()) is not None:
            with lock:
                claimed.append(claim.job_id)
            env.finish(claim.job_id)

    threads = [threading.Thread(target=run) for _ in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert sorted(claimed) == sorted(ids)


def test_expired_leases_are_requeued_then_failed_after_three_attempts(env):
    job_id = queue_job(env)
    worker = env.worker(lease_s=60)
    now = utcnow()
    for attempt in range(1, MAX_ATTEMPTS + 1):
        claim = worker.claim(now=now)
        assert claim is not None and claim.attempt == attempt
        assert worker.requeue_expired(now=now + timedelta(seconds=30)) == (0, 0)  # still leased
        later = now + timedelta(seconds=61)
        expected = (1, 0) if attempt < MAX_ATTEMPTS else (0, 1)
        assert worker.requeue_expired(now=later) == expected
        now = later
    job = env.job(job_id)
    assert job.status == "failed" and job.error_code == "lease_expired"
    assert job.attempts == MAX_ATTEMPTS and job.lease_until is None


def test_a_worker_leaves_what_the_other_one_of_its_process_is_converting(env):
    """After the database was away for longer than a lease, the idle worker looked first and
    started the other one's document again."""
    job_id = queue_job(env)
    workers = []

    def make(first):
        workers.append(env.worker(purge=first))
        return workers[-1]

    Workers(make, 2)
    convert, seen = env.converter, []

    @functools.wraps(convert.__call__)
    def meanwhile(pdf, **kwargs):
        late = utcnow() + timedelta(hours=1)
        seen.extend([workers[1].pending(late), workers[1].requeue_expired(late)])
        # ... and it still counts as running: with no memory for two, the next one waits.
        queue_job(env)
        workers[1].free_memory = lambda: 1_000_000
        seen.append(workers[1].claim(late))
        return convert(pdf, **kwargs)

    workers[0].converter = meanwhile
    assert workers[0].run_once() == job_id
    assert seen == [(False, False), (0, 0), None]
    assert env.job(job_id).status == "done" and env.job(job_id).attempts == 1


@pytest.mark.parametrize(
    ("exc", "code"),
    [
        (PdfRefused("encrypted", "SECRET-DOC-TEXT cannot decrypt"), "encrypted"),
        (PdfRefused("Weird Code with SECRET-DOC-TEXT", "x"), "layout_error"),
        (BudgetExceeded("daily", "daily spend cap $5.00 reached"), "budget_daily"),
        (BudgetExceeded("daily_share", "the account's share is used"), "budget_daily_share"),
        (RuntimeError("SECRET-DOC-TEXT \\SECRETLATEX broke"), "internal_error"),
    ],
)
def test_failures_become_category_codes_and_logs_stay_content_free(env, caplog, exc, code):
    caplog.set_level(logging.DEBUG)
    job_id = queue_job(env)
    env.converter.raises = exc
    env.converter.tags = TagFacts(headings_nothing_to_say=3)  # read before the conversion failed
    env.run_worker()
    job = env.job(job_id)
    assert job.status == "failed" and job.error_code == code
    assert len(tag_lines(caplog)) == 1  # the job failed after its tags were read: still said
    assert job.finished_at is not None and job.lease_until is None
    assert error_code_for(exc) == code
    [failed] = [r for r in caplog.records if r.getMessage() == "job_failed"]
    assert failed.a11y_fields["error_code"] == code
    assert failed.a11y_fields["error_type"].endswith(type(exc).__name__)
    text = " ".join(f"{r.getMessage()} {r.__dict__}" for r in caplog.records)
    for secret in SECRETS:
        assert secret not in text


def test_a_job_deleted_while_converting_is_not_resurrected(env, caplog):
    caplog.set_level(logging.INFO)
    job_id = queue_job(env)
    env.converter.tags = TagFacts(pages_not_read=2)

    def delete_it() -> None:
        with session_scope(env.ctx.factory) as session:
            session.delete(session.get(Job, job_id))

    env.converter.before_return = delete_it
    worker = env.worker()
    claim = worker.claim()
    assert claim is not None
    assert worker.process(claim) == "discarded"
    assert len(tag_lines(caplog)) == 1  # said once, though nothing of the conversion is kept
    with session_scope(env.ctx.factory) as session:
        assert session.get(Job, job_id) is None
        assert session.scalar(select(Blob).where(Blob.job_id == job_id)) is None


def test_worker_loop_survives_errors(env, caplog):
    worker = env.worker()
    calls = {"n": 0}

    def flaky():
        calls["n"] += 1
        if calls["n"] == 1:
            raise RuntimeError("database went away")
        worker._stop.set()
        return None

    worker.run_once = flaky  # type: ignore[method-assign]
    worker.settings = env.settings.model_copy(update={"worker_poll_s": 0.01})
    worker._loop()
    assert calls["n"] == 2
    assert any("worker_loop_error" in r.getMessage() for r in caplog.records)


# --------------------------------------------------------------------------- cancellation


def paged_converter(pages: int, *, after_page: dict[int, Callable[[], None]], sent: list[int]):
    """Imitates `convert_pdf`: per page one model call, then progress. A BudgetExceeded
    from the client stops further model work (as WP4 does) but the pages still finish."""

    def convert(pdf_bytes, /, *, settings, client, progress=None) -> ConversionOutput:
        client.defaults["equation"] = {"latex": "x"}
        request = VisionRequest(
            step="equation", model=settings.main_model, prompt_version="v", instructions="i"
        )
        stopped = False
        for page in range(1, pages + 1):
            if not stopped:
                try:
                    client.run(request, Out)
                    sent.append(page)
                except BudgetExceeded:
                    stopped = True
            if progress is not None:
                progress(page, pages)
            if page in after_page:
                after_page[page]()
        return fake_output()

    return convert


def test_deleting_a_running_job_stops_its_model_calls_at_once(env, caplog):
    caplog.set_level(logging.INFO)
    browser = env.client()
    login(browser, ALICE)
    job_id = job_id_from(upload(browser, make_pdf(1)))
    csrf = token(browser, f"/jobs/{job_id}")
    sent: list[int] = []

    def delete_now() -> None:
        response = browser.post(
            f"/jobs/{job_id}/delete", data={"csrf_token": csrf, "confirm": "yes"}
        )
        assert response.status_code == 303

    worker = env.worker()
    worker.converter = paged_converter(5, after_page={1: delete_now}, sent=sent)
    assert worker.run_once() == job_id
    assert sent == [1]  # nothing was sent to the model after "Delete now"
    with session_scope(env.ctx.factory) as session:
        assert session.get(Job, job_id) is None
        assert session.scalar(select(Blob).where(Blob.job_id == job_id)) is None
    messages = [r.getMessage() for r in caplog.records]
    assert any(m.startswith("job_cancelled") for m in messages)
    assert not any(m.startswith("job_failed") for m in messages)


# --------------------------------------------------------------------------- time limit


def test_the_shortest_job_outlasts_the_longest_call_of_its_page():
    """A call that never answers gives up before the job does: it costs its page, not the file."""
    settings = Settings(_env_file=None)  # type: ignore[call-arg]
    call = send_timeout_s(settings.model_timeout_s, page_reader.MAX_OUTPUT_TOKENS)
    assert worker_module.job_time_limit_s(1, settings) > call


def test_waits_and_calls_end_before_the_job_does(env):
    """An outage near the end of a job's time costs its pages, not the document."""
    left: list[float] = []

    def converter(pdf_bytes, /, *, settings, client, progress=None) -> ConversionOutput:
        now, budget = time.monotonic(), client.budget
        left.extend([budget.wait_until - now, budget.calls_until - now])
        return fake_output()

    worker = env.worker(max_job_s=967.0)
    worker.converter = converter
    queue_job(env)
    worker.run_once()
    waits, calls = left
    assert 600 < waits < calls - 60 and calls < 967 - 60


def test_a_conversion_past_its_time_limit_fails_and_the_queue_moves_on(env, caplog):
    caplog.set_level(logging.INFO)
    hung = queue_job(env, age_s=60)
    after = queue_job(env)
    release = threading.Event()
    late: dict = {}

    def converter(pdf_bytes, /, *, settings, client, progress=None) -> ConversionOutput:
        if not env.converter.calls:
            env.converter.calls.append({"pdf": pdf_bytes, "hung": True})
            release.wait(120)  # stuck (a MuPDF loop, say)
            try:
                client.budget.reserve(0.001)
            except JobCancelled:
                late["spend_refused"] = True
            return fake_output()
        return env.converter(pdf_bytes, settings=settings, client=client, progress=progress)

    worker = env.worker(lease_s=0.3, max_job_s=0.5, timeout_grace_s=0.1)
    worker.converter = converter
    started = time.monotonic()
    assert worker.run_once() == hung
    assert time.monotonic() - started < 60  # (the converter is stuck for two minutes)
    job = env.job(hung)
    assert job.status == "failed" and job.error_code == "timeout" and job.lease_until is None
    assert worker.requeue_expired(now=utcnow() + timedelta(hours=1)) == (0, 0)  # not retried
    assert worker.run_once() == after  # the hung document no longer blocks everyone else
    assert env.job(after).status == "done"
    release.set()
    deadline = time.monotonic() + 60
    while "spend_refused" not in late and time.monotonic() < deadline:
        time.sleep(0.02)
    assert late == {"spend_refused": True}
    assert env.job(hung).status == "failed"  # its late result was not stored
    messages = " ".join(r.getMessage() for r in caplog.records)
    assert "job_timeout" in messages and "conversion_abandoned" in messages


# --------------------------------------------------------------------------- storing


def test_nul_characters_from_the_pdf_are_removed_before_storing(env):
    job_id = queue_job(env)
    env.converter.output = output_with_nul()
    assert env.run_worker() == job_id
    job = env.job(job_id)
    assert job.status == "done"
    assert job.html is not None and "\x00" not in job.html and "paragraph" in job.html
    assert "\x00" not in json.dumps(job.result_json)
    assert job.result_json is not None and job.result_json["elements"][1]["text"] == "paragraph"


# --------------------------------------------------------------------------- caps per job


def test_job_caps_cover_every_attempt_not_each_one(env):
    job_id = queue_job(env)
    settings = env.settings
    spent: dict = {}

    def first_attempt(pdf_bytes, /, *, settings, client, progress=None) -> ConversionOutput:
        assert progress is not None
        client.defaults["equation"] = {"latex": "x"}
        request = VisionRequest(
            step="equation", model=settings.main_model, prompt_version="v", instructions="i"
        )
        for _ in range(3):
            client.run(request, Out)
        # refused by a service that is out: none of the job's calls
        client.budget.settle(client.budget.reserve(0.01), 0.0, not_served=True)
        progress(1, 2)  # records the spend so far on the job
        spent["usd"] = client.budget.spent_usd
        # The process stalls; another worker finds the lease expired and requeues the job.
        env.worker(lease_s=60).requeue_expired(now=utcnow() + timedelta(minutes=5))
        progress(2, 2)  # raises JobCancelled
        raise AssertionError("not reached")

    stale = env.worker(lease_s=60)
    stale.converter = first_attempt
    assert stale.run_once() == job_id
    job = env.job(job_id)
    assert job.status == "queued" and job.attempts == 1
    assert job.model_calls == 3 and job.cost_usd == pytest.approx(spent["usd"])

    assert env.run_worker() == job_id
    budget = env.converter.calls[-1]["client"].budget
    max_usd, max_calls = job_caps(settings, 1)
    assert budget.max_calls == max_calls - 3
    assert budget.max_usd == pytest.approx(max_usd - spent["usd"])
    job = env.job(job_id)
    assert job.status == "done" and job.attempts == 2
    assert job.model_calls == 3 + 3  # earlier attempt + this one (fake result: 3 calls)
    assert job.cost_usd == pytest.approx(spent["usd"] + 0.012)


def test_a_connection_lost_around_a_model_call_costs_neither_the_page_nor_its_answer(env):
    """The database went away for a moment while a call's cost was held or settled: the call
    failed, so its page was left "not converted", and an answer that was paid for was dropped."""
    lost = ["UPDATE jobs SET cost_usd", "INSERT INTO spend_holds", "DELETE FROM spend_holds"]

    def lose(_conn, _cursor, statement, *_):
        if lost and lost[0] in statement:
            raise OperationalError(lost.pop(0), {}, Exception("the connection is lost"))

    def convert(pdf_bytes, /, *, settings, client, progress=None) -> ConversionOutput:
        client.defaults["equation"] = {"latex": "x"}
        request = VisionRequest(
            step="equation", model=settings.main_model, prompt_version="v", instructions="i"
        )
        answers.extend(client.run(request, Out)[0] for _ in range(2))
        return env.converter(pdf_bytes, settings=settings, client=client, progress=progress)

    answers: list[Out | None] = []
    worker, job_id = env.worker(), queue_job(env)
    worker.converter = convert
    event.listen(env.ctx.factory.kw["bind"], "before_cursor_execute", lose)
    assert worker.run_once() == job_id and not lost
    assert answers == [Out(latex="x")] * 2
    books = env.ctx.guard.snapshot()
    assert env.job(job_id).status == "done" and books.held_usd == 0
    assert 0 < books.spent_usd < 0.1  # both calls, and no hold


def operational_error() -> OperationalError:
    return OperationalError("UPDATE jobs SET html=SECRET-DOC-TEXT", {}, Exception("gone"))


def test_a_store_failure_fails_the_job_instead_of_converting_it_again(env, monkeypatch, caplog):
    caplog.set_level(logging.INFO)
    monkeypatch.setattr(worker_module, "STORE_RETRY_DELAY_S", 0.0)
    job_id = queue_job(env)
    worker = env.worker(lease_s=60)

    def broken(attempt, output):
        raise operational_error()

    monkeypatch.setattr(worker, "_write_result", broken)
    assert worker.run_once() == job_id
    job = env.job(job_id)
    assert job.status == "failed" and job.error_code == "store_failed"
    assert job.lease_until is None and job.html is None
    assert worker.requeue_expired(now=utcnow() + timedelta(hours=1)) == (0, 0)
    assert worker.run_once() is None
    assert len(env.converter.calls) == 1  # converted (and paid for) once
    text = " ".join(f"{r.getMessage()} {r.__dict__}" for r in caplog.records)
    assert "job_store_retry" in text and "job_store_failed" in text
    for secret in SECRETS:
        assert secret not in text

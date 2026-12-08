"""A conversion runs in a child process the worker can kill (web/isolated_convert.py).

A crash, an out of memory or a hang in the child fails that job and nothing else; a normal
conversion gives what `convert_pdf` gives, and spends what it spends.
"""

from __future__ import annotations

import functools
import json
import os
import socket
import subprocess
import threading
import time
from datetime import timedelta
from pathlib import Path

import pytest
from sqlalchemy import select

from fixtures.web.support import ALICE, WebEnv, make_settings
from readablestem.config import Settings
from readablestem.core.budget import InMemorySpendGuard, JobBudget
from readablestem.core.types import TagFacts
from readablestem.models import make_vision_client
from readablestem.pipeline.run import convert_pdf
from readablestem.web import conversion_child as protocol
from readablestem.web import isolated_convert
from readablestem.web.db import Blob, Job, User, session_scope, utcnow
from readablestem.web.isolated_convert import (
    ConversionCrashed,
    ConversionOom,
    ConversionTimeout,
    _Conversion,
    _Protocol,
    convert_isolated,
    resolve_schema,
    settings_for_child,
)
from readablestem.web.views import job_error_message
from readablestem.web.worker import Worker, default_converter, error_code_for
from tagged_support import empty_heading_pdf

LECTURE_NOTES = Path(__file__).parent / "fixtures" / "layout" / "lecture_notes.pdf"


def offline_settings(**overrides) -> Settings:
    return Settings(_env_file=None, env="dev", fake_models=True, **overrides)  # type: ignore[call-arg]


def offline_client(settings: Settings, calls: int = 1000):
    budget = JobBudget(guard=InMemorySpendGuard(100.0), max_usd=50.0, max_calls=calls)
    return make_vision_client(settings, budget, fake=True), budget


class Spawned:
    """Every child `convert_isolated` starts, to look at after the call."""

    def __init__(self, monkeypatch) -> None:
        self.processes: list[subprocess.Popen] = []
        real = subprocess.Popen

        def popen(*args, **kwargs):
            process = real(*args, **kwargs)
            self.processes.append(process)
            return process

        monkeypatch.setattr(isolated_convert.subprocess, "Popen", popen)

    def all_gone(self) -> bool:
        gone = True
        for process in self.processes:
            gone &= process.poll() is not None
            try:
                os.killpg(process.pid, 0)  # its process group, the render probes too
                gone = False
            except ProcessLookupError:
                pass
        return gone


@pytest.fixture
def spawned(monkeypatch) -> Spawned:
    return Spawned(monkeypatch)


def without_timings(value):
    if isinstance(value, dict):
        return {k: without_timings(v) for k, v in value.items() if k != "latency_ms"}
    if isinstance(value, list):
        return [without_timings(v) for v in value]
    return value


# --------------------------------------------------------------------------- the protocol


def test_the_child_gets_no_secret_and_not_the_database():
    settings = make_settings(
        Path("."),
        openai_api_key="sk-secret",
        anthropic_api_key="sk-ant-secret",
        session_secret="s" * 40,
        cron_token="c" * 40,
        database_url="postgresql://user:password@host/db",
    )
    values = settings_for_child(settings)
    assert "database_url" not in values and "admin_emails" not in values
    text = repr(values)
    for secret in ("sk-secret", "sk-ant-secret", "s" * 40, "c" * 40, "password"):
        assert secret not in text
    assert values["max_pages_per_job"] == settings.max_pages_per_job  # the rest is carried


def test_a_request_may_name_only_a_pydantic_model_of_this_package():
    assert resolve_schema("readablestem.pipeline.equation_step:EquationOutput")
    for name in (
        "os:system",
        "builtins:dict",
        "readablestem.core.types:ModelCall.__init__",
        "readablestem.pipeline.run:convert_pdf",
        "readablestem.pipeline.equation_step:<locals>.X",
        "readablestem.pipeline.equation_step",
    ):
        with pytest.raises((_Protocol, AttributeError)):
            resolve_schema(name)


def conversion(**overrides) -> _Conversion:
    settings = offline_settings()
    client, _ = offline_client(settings)
    values = dict(
        settings=settings,
        client=client,
        pages=None,
        progress=None,
        concurrency=1,
        notice=None,
        source_note=None,
        options=None,
        stage_progress=None,
        step_cache=None,
        call_observer=None,
        tag_observer=None,
        cancelled=None,
        limit_s=None,
        fault=None,
        fault_at="start",
    )
    values.update(overrides)
    return _Conversion(b"%PDF-", **values)  # type: ignore[arg-type]


MODEL_HEADER = {
    "op": "model",
    "id": 1,
    "step": "equation",
    "model": offline_settings().main_model,
    "prompt_version": "v",
    "instructions": "i",
    "context_text": None,
    "max_output_tokens": 100,
    "image_detail": "high",
    "context_limit": None,
    "effort": None,
    "timeout_s": None,
    "schema": "readablestem.pipeline.equation_step:EquationOutput",
    "is_fallback": False,
}


def test_a_pair_the_child_met_that_the_list_does_not_hold_is_logged_by_the_parent_for_the_job(
    rendered_logs,
):
    """The child has no log (its stderr goes nowhere): each pair `triage` reports there travels
    to the parent, which writes the line under the job the worker bound."""
    from readablestem.core import triage
    from readablestem.core.types import Kind
    from readablestem.observability.logging import job_log_context

    sent: list[dict] = []

    class Link:
        def send(self, header, blobs=()):
            sent.append(header)

    init = dict(progress=False, stage_progress=False, step_cache=False, call_observer=False)
    init |= dict(tag_observer=False)
    init |= dict(pdf=b"", verifier=None, pages=None, concurrency=1, notice=None)
    init |= dict(source_note=None, options=None)

    def convert_pdf(pdf, **kwargs):
        assert triage.asks(Kind.TABLE, "a_code_the_child_made_up", element_id="p4-t2")
        assert triage.asks(Kind.TABLE, "a_code_the_child_made_up", element_id="p4-t3")  # once
        return "done"

    try:
        assert protocol._convert(
            Link(), init, protocol._Faults(None, "start", 0), convert_pdf, None
        )
    finally:
        triage.send_reports_to(None)
    assert sent == [
        {"op": "reported", "kind": "table", "code": "a_code_the_child_made_up", "element": "p4-t2"}
    ]
    assert not rendered_logs()  # nothing was logged in the child
    c = conversion()
    with job_log_context("job-from-the-child"):
        c._handle([json.dumps(sent[0]).encode()])
    [line] = rendered_logs()
    assert line["severity"] == "ERROR" and "a_code_the_child_made_up" in line["message"]
    assert "p4-t2" in line["message"] and line["job_id"] == "job-from-the-child"


# --------------------------------------------------------------------------- normal runs


def test_a_conversion_in_the_child_gives_what_convert_pdf_gives_and_spends_the_same():
    pdf = LECTURE_NOTES.read_bytes()
    settings = offline_settings(feature_tables=True)
    own_client, own_budget = offline_client(settings)
    kid_client, kid_budget = offline_client(settings)
    own = convert_pdf(pdf, settings=settings, client=own_client)
    kid = convert_isolated(pdf, settings=settings, client=kid_client)
    assert without_timings(kid.result.model_dump(mode="json")) == without_timings(
        own.result.model_dump(mode="json")
    )
    assert kid.crops == own.crops and kid.crops
    assert kid.result.html == own.result.html
    assert kid.result.stats.model_calls == own.result.stats.model_calls > 0
    # Spend is reserved and settled in this process, on the budget this process holds.
    assert own_budget.spent_usd > 0
    assert kid_budget.spent_usd == pytest.approx(own_budget.spent_usd)
    assert kid_budget.calls == own_budget.calls

    # What reading the file's tags left unsaid is told as soon as it is known: the child's own log
    # is not kept. A heading that holds no text is counted as nothing to say, not as a loss.
    tagged_file = empty_heading_pdf()
    told, own_told = [], []
    convert_isolated(
        tagged_file,
        settings=settings,
        client=offline_client(settings)[0],
        tag_observer=told.append,
    )
    convert_pdf(
        tagged_file,
        settings=settings,
        client=offline_client(settings)[0],
        tag_observer=own_told.append,
    )
    assert told == own_told == [TagFacts(headings_nothing_to_say=1)]


# --------------------------------------------------------------------------- a bad child


DEATHS = [
    ("abort", ConversionCrashed),
    ("segv", ConversionCrashed),
    ("exit", ConversionCrashed),
    ("oom", ConversionOom),
    ("kill9", ConversionOom),
]
# (A MemoryError inside a model step is that step's failure, as it is in process: "oom" is
# tried where it ends the run.)
DEATH_CASES = [("segv", "progress", ConversionCrashed), ("kill9", "progress", ConversionOom)]


@pytest.mark.parametrize(("fault", "at", "error"), DEATH_CASES)
def test_a_child_that_dies_fails_the_call_and_not_the_process(spawned, fault, at, error):
    settings = offline_settings()
    client, _ = offline_client(settings)
    started = time.monotonic()
    with pytest.raises(error) as caught:
        convert_isolated(
            LECTURE_NOTES.read_bytes(),
            settings=settings,
            client=client,
            progress=lambda *_: None,
            fault=fault,
            fault_at=at,
        )
    assert caught.value.code == error.code == error_code_for(caught.value)
    assert time.monotonic() - started < 120  # (a hang is an hour: only "not waited out")
    assert spawned.all_gone()


def test_a_hanging_child_is_killed_at_the_time_limit(spawned, monkeypatch):
    monkeypatch.setattr(isolated_convert, "DEADLINE_SLACK_S", 0.0)
    settings = offline_settings()
    client, _ = offline_client(settings)
    started = time.monotonic()
    with pytest.raises(ConversionTimeout) as caught:
        convert_isolated(b"%PDF-1.4", settings=settings, client=client, limit_s=1.5, fault="hang")
    assert error_code_for(caught.value) == "timeout"
    assert 1.4 < time.monotonic() - started < 120
    assert spawned.all_gone()


def test_the_child_cannot_use_more_than_its_memory_cap(spawned):
    """A real allocation past the cap, not a stand-in: `conversion_memory_mb` is enforced."""
    settings = offline_settings(conversion_memory_mb=1536)
    client, _ = offline_client(settings)
    with pytest.raises(ConversionOom):
        convert_isolated(b"%PDF-1.4", settings=settings, client=client, fault="oom")


# --------------------------------------------------------------------------- on the worker


@pytest.fixture
def env(tmp_path):
    env = WebEnv(tmp_path)
    with env.running():
        env.allow(ALICE)
        yield env


def queue_job(env, *, age_s: float = 0.0) -> str:
    with session_scope(env.ctx.factory) as session:
        user = session.scalar(select(User).where(User.email == ALICE))
        assert user is not None
        now = utcnow() - timedelta(seconds=age_s)
        job = Job(
            user_id=user.id,
            filename="notes.pdf",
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
                content=LECTURE_NOTES.read_bytes(),
            )
        )
        return job.id


def offline_factory(settings, budget):
    return make_vision_client(settings, budget, fake=True)


def worker_with(env, **kwargs) -> Worker:
    return Worker(
        env.settings,
        env.ctx.factory,
        converter=kwargs.pop("converter", default_converter()),
        client_factory=offline_factory,
        **kwargs,
    )


@pytest.mark.parametrize(
    ("fault", "code"),
    [("abort", "conversion_crashed")],
)
def test_a_poison_pdf_fails_its_job_at_once_and_the_next_job_converts(env, fault, code):
    poisoned = queue_job(env, age_s=10)
    good = queue_job(env)
    converter = functools.partial(convert_isolated, fault=fault, fault_at="progress")
    assert worker_with(env, converter=converter).run_once() == poisoned
    job = env.job(poisoned)
    assert job.status == "failed" and job.error_code == code
    assert job.attempts == 1  # not requeued, not tried three times
    assert job.lease_until is None and job.finished_at is not None
    assert job_error_message(code) != job_error_message("no such code")
    # The web process is still here, and the queue goes on.
    assert worker_with(env).run_once() == good
    assert env.job(good).status == "done"
    assert env.worker().requeue_expired() == (0, 0)


def test_shutdown_kills_the_child_and_leaves_the_job_for_the_next_worker(env, spawned):
    job_id = queue_job(env)
    converter = functools.partial(convert_isolated, fault="hang", fault_at="progress")
    worker = worker_with(env, converter=converter, lease_s=60)
    runner = threading.Thread(target=worker.run_once)
    runner.start()
    deadline = time.monotonic() + 120
    while not spawned.processes and time.monotonic() < deadline:
        time.sleep(0.05)
    assert spawned.processes
    started = time.monotonic()
    worker.stop(timeout=1)  # what SIGTERM does
    runner.join(60)
    assert not runner.is_alive()
    assert time.monotonic() - started < 60  # (the child hangs for an hour)
    assert spawned.all_gone()
    job = env.job(job_id)
    lease = job.lease_until
    assert job.status == "running" and lease is not None
    assert env.worker().requeue_expired() == (1, 0)  # requeued at once, as before
    assert env.job(job_id).status == "queued"


# --------------------------------------------------------------------------- review fixes


def test_a_sigkill_from_outside_is_run_once_more_and_then_called_out_of_memory(monkeypatch):
    runs: list[str | None] = []
    real = isolated_convert._Conversion

    def conversion_killed_each_time(*args, **kwargs):
        runs.append(kwargs["fault"])
        return real(*args, **{**kwargs, "fault": "kill9"})

    monkeypatch.setattr(isolated_convert, "_Conversion", conversion_killed_each_time)
    settings = offline_settings()
    client, _ = offline_client(settings)
    with pytest.raises(ConversionOom) as caught:
        convert_isolated(b"%PDF-1.4", settings=settings, client=client)
    assert isinstance(caught.value, isolated_convert.ConversionExternalKill)
    assert error_code_for(caught.value) == "conversion_oom" and len(runs) == 2


@pytest.mark.parametrize(
    "changes",
    [
        {"step": "rm -rf"},
        {"image_detail": "ultra"},
        {"max_output_tokens": 10**9},
        {"max_output_tokens": True},
        {"model": 5},
        {"model": "gpt-not-configured"},
        {"timeout_s": "soon"},
        {"schema": "os:system"},
    ],
)
def test_a_model_request_outside_the_bounds_is_answered_with_an_error_not_sent(changes):
    sent: list = []
    c = conversion()
    c.client = type("Never", (), {"run": lambda *a, **k: sent.append(a)})()  # type: ignore[assignment]
    replies: list = []
    c._reply = lambda ident, **kw: replies.append((ident, kw))  # type: ignore[method-assign]
    c._model({**MODEL_HEADER, **changes}, [])
    assert not sent
    assert replies and replies[0][0] == 1 and "error" in replies[0][1]


def test_a_child_flooding_the_parent_with_requests_is_refused(monkeypatch):
    release = threading.Event()
    c = conversion()
    c.client = type("Slow", (), {"run": lambda *a, **k: release.wait(5)})()  # type: ignore[assignment]
    c._reply = lambda *a, **k: None  # type: ignore[method-assign]
    frame = [json.dumps(MODEL_HEADER).encode()]
    try:
        for _ in range(c.max_in_flight):
            c._handle(frame)
        with pytest.raises(_Protocol, match="flood"):
            c._handle(frame)
    finally:
        release.set()


def test_a_frame_cut_short_is_the_end_and_an_oversized_one_is_refused():
    a, b = socket.socketpair()
    with a, b:
        a.sendall(protocol._COUNT.pack(1) + protocol._LENGTH.pack(50) + b"short")
        a.shutdown(socket.SHUT_WR)
        assert protocol.read_frame(b) is None
    a, b = socket.socketpair()
    with a, b:
        protocol.write_frame(a, [b"x" * 100])
        with pytest.raises(ValueError, match="too large"):
            protocol.read_frame(b, limit=10)
    a, b = socket.socketpair()
    with a, b:
        a.sendall(protocol._COUNT.pack(protocol.MAX_PARTS + 1))
        with pytest.raises(ValueError, match="too many"):
            protocol.read_frame(b)


@pytest.mark.parametrize(
    "header",
    [
        b"not json",
        b"[]",
        b'{"op": "format_disk"}',
        b'{"op": "progress", "id": 1, "done": "1", "total": 2}',
        b'{"op": "stage", "id": 1, "event": {"stage": "nonsense"}}',
        b'{"op": "done", "result": {}, "checks": [], "crop_ids": []}',
        b'{"op": "done", "result": {}, "checks": [], "crop_ids": ["a"]}',
        b'{"op": "reported", "kind": "nonsense", "code": "c", "element": null}',
        b'{"op": "reported", "kind": "equation", "code": 5, "element": null}',
    ],
)
def test_a_frame_that_is_not_the_protocol_is_refused(header):
    c = conversion(progress=lambda *_: None, stage_progress=lambda _e: None)
    with pytest.raises(_Protocol):
        c._handle([header])

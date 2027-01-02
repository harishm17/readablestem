"""A conversion runs in a child process the worker can kill (web/isolated_convert.py).

A crash, an out of memory or a hang in the child fails that job and nothing else; a normal
conversion gives what `convert_pdf` gives, and spends what it spends.
"""

from __future__ import annotations

import base64
import functools
import json
import os
import queue
import random
import re
import socket
import subprocess
import sys
import threading
import time
from contextlib import nullcontext
from datetime import timedelta
from pathlib import Path

import pymupdf
import pytest
from pydantic import ValidationError
from sqlalchemy import func, select

from fixtures.web.support import ALICE, WebEnv, login, make_settings
from readablestem.config import Settings
from readablestem.core.budget import InMemorySpendGuard, JobBudget
from readablestem.core.types import StepFacts, TagFacts
from readablestem.core.untrusted import validator
from readablestem.models import make_vision_client
from readablestem.models.base import VisionRequest
from readablestem.models.question import question_key
from readablestem.pipeline.run import convert_pdf
from readablestem.web import conversion_child as protocol
from readablestem.web import finished_page, isolated_convert, worker
from readablestem.web.db import Blob, Job, QuotaDay, SpendDay, User, session_scope, utcnow
from readablestem.web.isolated_convert import (
    ConversionCrashed,
    ConversionOom,
    ConversionTimeout,
    ConversionTooLarge,
    ConversionUnavailable,
    _Conversion,
    _Protocol,
    convert_isolated,
    resolve_schema,
    settings_for_child,
)
from readablestem.web.views import job_error_message
from readablestem.web.worker import Worker, Workers, default_converter, error_code_for
from steps_support import reader_client
from tagged_support import empty_heading_pdf

LECTURE_NOTES = Path(__file__).parent / "fixtures" / "layout" / "lecture_notes.pdf"
# Typed pages and scans in one file: the model reads some, and pictures come back.
MIXED_COURSE = Path(__file__).parent / "fixtures" / "handwriting" / "mixed_course.pdf"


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
        return {k: without_timings(v) for k, v in value.items() if not k.endswith("_ms")}
    if isinstance(value, list):
        return [without_timings(v) for v in value]
    return value


# --------------------------------------------------------------------------- the protocol


def test_the_child_gets_no_secret_and_not_the_database():
    settings = make_settings(
        Path("."),
        anthropic_api_key="sk-ant-secret",
        session_secret="s" * 40,
        database_url="postgresql://user:password@host/db",
    )
    values = settings_for_child(settings)
    assert "database_url" not in values and "admin_emails" not in values
    text = repr(values)
    for secret in ("sk-secret", "sk-ant-secret", "s" * 40, "password"):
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
    "free_text": False,
    "lead_in": None,
    "strict_picture_size": False,
    "cache_pictures": False,
    "number_pictures": False,
    "schema": "readablestem.pipeline.equation_step:EquationOutput",
    "is_fallback": False,
}


def test_a_pair_the_child_met_that_the_list_does_not_hold_is_logged_by_the_parent_for_the_job(
    rendered_logs,
):
    """The child has no log (its stderr goes nowhere): a pair `triage` reports there travels to
    the parent, which writes the line under the job the worker bound."""
    from readablestem.observability.logging import job_log_context

    code = "a_code_the_child_made_up"
    frame = {"op": "reported", "kind": "table", "code": code, "element": "p4-t2"}
    with job_log_context("job-from-the-child"):
        conversion()._handle([json.dumps(frame).encode()])
    [line] = rendered_logs()
    assert line["severity"] == "ERROR" and code in line["message"]
    assert "p4-t2" in line["message"] and line["job_id"] == "job-from-the-child"


# --------------------------------------------------------------------------- normal runs


def test_a_conversion_in_the_child_gives_what_convert_pdf_gives_and_spends_the_same():
    pdf = MIXED_COURSE.read_bytes()
    settings = offline_settings()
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


def test_a_child_that_never_reads_its_answers_is_ended(spawned, monkeypatch):
    """Answers were sent with no limit by the loop that ends a child, so such a child was never
    ended, and the pictures it had sent were never given back."""
    asks = (
        "import socket, sys, time\n"
        "from readablestem.web import conversion_child as protocol\n"
        "link = socket.socket(fileno=int(sys.argv[1]))\n"
        "ask = protocol.encode({'op': 'progress', 'done': 0, 'total': 1, 'id': 1})\n"
        "while True: protocol.write_frame(link, ask)\n"
    )
    monkeypatch.setattr(isolated_convert, "REPLY_LIMIT_S", 0.5)
    monkeypatch.setattr(
        isolated_convert,
        "child_command",
        lambda fd, memory, cpu: [sys.executable, "-c", asks, str(fd)],
    )
    settings = offline_settings()
    client, _ = offline_client(settings)
    with pytest.raises(ConversionCrashed):
        convert_isolated(
            b"%PDF-1.4", settings=settings, client=client, progress=lambda *_: None, limit_s=60
        )
    assert spawned.all_gone()


@pytest.mark.skipif(not Path("/proc/self/status").exists(), reason="reads /proc")
def test_a_last_message_made_to_fill_the_memory_ends_its_conversion_only(spawned, monkeypatch):
    """An error was kept for every wrong item, in the web process."""
    sends = (
        "import socket, sys\n"
        "from readablestem.web import conversion_child as protocol\n"
        "result = {'pipeline_version': 'x', 'elements': [{}] * int(sys.argv[2]),\n"
        "          'title': ',' * int(sys.argv[4]), 'stats':\n"
        "          {'pages': 1, 'cost_usd': 0, 'latency_ms': 0, 'model_calls': 0}}\n"
        "facts = {'calls': [{}] * int(sys.argv[3])}\n"
        "last = {'op': 'done', 'crops': 0, 'result': result, 'facts': facts}\n"
        "protocol.write_frame(socket.socket(fileno=int(sys.argv[1])), protocol.encode(last))\n"
    )
    settings = offline_settings()
    client, _ = offline_client(settings)

    def most_memory() -> int:
        status = Path("/proc/self/status").read_text()
        return int(re.search(r"VmHWM:\s+(\d+) kB", status)[1]) // 1024  # type: ignore[index]

    many = isolated_convert.MAX_JSON_CONTAINERS
    for elements, calls, commas, error in (
        (350_000, 0, 0, ConversionCrashed),
        (0, 350_000, 0, ConversionCrashed),
        (many, 0, 0, ConversionTooLarge),
        (0, 0, 4 * many, None),  # a long text is no reason to refuse a result
    ):
        command = [sys.executable, "-c", sends]
        monkeypatch.setattr(
            isolated_convert,
            "child_command",
            lambda fd, *_, n=(elements, calls, commas): [*command, str(fd), *map(str, n)],  # noqa: B023
        )
        before = most_memory()
        with pytest.raises(error) if error else nullcontext():
            convert_isolated(b"%PDF-1.4", settings=settings, client=client, limit_s=60)
        assert most_memory() - before < 100
    assert spawned.all_gone()

    def errors(wrong: int) -> int:
        with pytest.raises(ValidationError) as refused:
            validator(StepFacts).validate_python({"calls": [{}] * wrong})
        return refused.value.error_count()

    assert errors(9) == errors(1)  # also where an earlier test took more memory


def test_a_child_that_cannot_run_is_the_services_fault_and_not_the_files(spawned, monkeypatch):
    broken = [sys.executable, "-c", "import a_library_that_is_missing"]
    monkeypatch.setattr(isolated_convert, "child_command", lambda *_: broken)
    settings = offline_settings()
    client, _ = offline_client(settings)
    with pytest.raises(ConversionUnavailable):
        convert_isolated(b"%PDF-1.4", settings=settings, client=client, limit_s=60)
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


def queue_job(env, *, age_s: float = 0.0, file: Path = LECTURE_NOTES) -> str:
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
                content=file.read_bytes(),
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
        client_factory=kwargs.pop("client_factory", offline_factory),
        **kwargs,
    )


def pages_with_photographs(path: Path, pages: int) -> Path:
    """A sentence and a photograph a page, each picture's crop about 6 MB."""
    side = 1400
    noise = random.Random(1)
    with pymupdf.open() as doc:
        for number in range(pages):
            page = doc.new_page(width=612, height=792)
            page.insert_text((54, 72), f"Specimen {number} was photographed under a microscope.")
            picture = pymupdf.Pixmap(pymupdf.csRGB, side, side, noise.randbytes(side**2 * 3), 0)
            page.insert_image((54, 120, 558, 624), stream=picture.tobytes("jpeg"))
        doc.save(path)
    return path


def test_a_result_larger_than_one_frame_is_stored_whole_up_to_the_limit_for_one_result(
    env, monkeypatch, tmp_path
):
    """A long document of photographs came back in one frame, over what a frame may be, and the job
    said the file crashed the converter."""
    file = pages_with_photographs(tmp_path / "photographs.pdf", 3)
    monkeypatch.setattr(protocol, "MAX_FRAME_BYTES", 14 * 2**20)
    monkeypatch.setattr(isolated_convert, "HELD_BYTES", 14 * 2**20)
    read = '<p>A specimen.</p><figure data-role="photo" data-src="box:149,331,1539,1721"></figure>'
    photographed = lambda settings, budget: reader_client(read, budget=budget)  # noqa: E731
    job_id = queue_job(env, file=file)
    assert worker_with(env, client_factory=photographed).run_once() == job_id
    assert env.job(job_id).status == "done"
    with session_scope(env.ctx.factory) as session:
        crops = session.scalars(
            select(Blob.content).where(Blob.job_id == job_id, Blob.kind == "crop")
        ).all()
    assert len(crops) == 3 and sum(map(len, crops)) > 14 * 2**20

    for limit, most, source in (
        ("MAX_JSON_BYTES", 1000, LECTURE_NOTES),
        ("MAX_KEPT_BYTES", 14 * 2**20, file),
    ):
        with monkeypatch.context() as patched:
            patched.setattr(isolated_convert, limit, most)
            job_id = queue_job(env, file=source)
            assert worker_with(env, client_factory=photographed).run_once() == job_id
        job = env.job(job_id)
        assert job.status == "failed" and job.error_code == "result_too_large", limit


def test_a_child_that_repeats_a_picture_or_names_one_at_length_is_refused():
    c = conversion()
    with pytest.raises(_Protocol):
        c._handle([json.dumps({"op": "crops", "ids": ["a" * 65]}).encode(), b"png"])
    frame = [b'{"op": "crops", "ids": ["a"]}', b"png"]
    c._handle(frame)
    with pytest.raises(_Protocol):
        c._handle(frame)


def test_a_model_answer_that_comes_after_the_end_is_dropped():
    c = conversion()
    c.sock, other = socket.socketpair()
    other.close()
    c.reap()
    c._reply(1, value="late")  # (raised, it would end its thread with a traceback)


def test_a_poison_pdf_fails_its_job_at_once_and_the_next_job_converts(env, monkeypatch):
    fault, code = ("abort", "conversion_crashed")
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
    monkeypatch.setattr(finished_page, "QUICK_S", 0)
    assert worker_with(env).run_once() == good
    assert env.job(good).status == "done"
    assert not env.job(good).html_stale  # its page was made in a child too
    assert env.worker().requeue_expired() == (0, 0)


def test_the_first_draft_takes_the_equations_the_worker_has_cleaned(env, monkeypatch):
    monkeypatch.setattr(finished_page, "make", finished_page.make_isolated)
    job_id = queue_job(env)
    assert worker_with(env, converter=env.converter).run_once() == job_id
    monkeypatch.setattr("readablestem.pipeline.safe_html._parsed", lambda mathml: None)
    with env.client() as client:
        login(client, ALICE)
        page = client.get(f"/jobs/{job_id}/view").text
    assert "Draft" in page and "<math " in page


@pytest.mark.parametrize("limit", ["LIMIT_S", "MAX_HEAD_BYTES"])
def test_a_page_that_cannot_be_made_is_the_conversions_own_with_its_pictures(
    env, monkeypatch, limit
):
    """The conversion's own page only names its pictures. Shown because neither the worker nor
    the first view could make the page, it holds every one, as cut."""
    monkeypatch.setattr(finished_page, "QUICK_S", 0)
    monkeypatch.setattr(finished_page, limit, 0)
    job_id = queue_job(env, file=MIXED_COURSE)
    assert worker_with(env).run_once() == job_id
    assert env.job(job_id).status == "done" and env.job(job_id).html_stale

    def broken(*args, **kwargs):
        raise RuntimeError("no page")

    monkeypatch.setattr("readablestem.web.review.rerender_html", broken)
    with env.client() as client:
        login(client, ALICE)
        page = client.get(f"/jobs/{job_id}/view")
        assert page.status_code == 200
        held = [
            base64.b64decode(where.partition("base64,")[2])
            if where.startswith("data:")
            else client.get(where).content
            for where in re.findall(r'<img src="([^"]+)"', page.text)
        ]
    with session_scope(env.ctx.factory) as session:
        crops = set(session.scalars(select(Blob.content).where(Blob.job_id == job_id)))
    assert len(held) == page.text.count("<img ") > 0
    assert set(held) <= crops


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
    worker.begin_shutdown()  # what SIGTERM does
    worker.stop(timeout=1)  # and the app's end, while the first is under way
    runner.join(60)
    assert not runner.is_alive()
    assert time.monotonic() - started < 60  # (the child hangs for an hour)
    assert spawned.all_gone()
    job = env.job(job_id)
    lease = job.lease_until
    assert job.status == "running" and lease is not None
    assert (job.given_back, job.attempts_at_retry) == (1, 1)  # one stop, one attempt given back
    assert env.worker().requeue_expired() == (1, 0)  # requeued at once, as before
    assert env.job(job_id).status == "queued"


class Deploy:
    """A document the model is reading when its server is told to stop: `asked` and `paid` are the
    pages every server asked for and what those cost."""

    def __init__(self, env: WebEnv) -> None:
        self.env, self.asked, self.paid = env, [], []
        self.answer, self.sent = threading.Event(), threading.Event()
        self.job_id = queue_job(env)
        self.old = Workers(lambda _first: worker_with(env, client_factory=self.slow), 1)
        self.old.start()
        assert self.sent.wait(120)
        self.stopping = threading.Thread(target=self.old.stop, args=(3,))

    def stop(self) -> None:
        self.old.begin_shutdown()  # what SIGTERM does
        self.stopping.start()  # and the app's end

    def client(self, settings, budget, wait=lambda: None):
        client, settle = make_vision_client(settings, budget, fake=True), budget.settle

        def settled(reservation, usd):
            self.asked.append(client.requests[-1].context_text)
            wait()
            settle(reservation, usd)
            self.paid.append(usd)

        budget.settle = settled
        return client

    def slow(self, settings, budget):
        def wait():
            self.sent.set()
            self.answer.wait(120)

        return self.client(settings, budget, wait)

    def next_server(self, begun=lambda: None) -> Job:
        """The next server converts the document; `begun` is called once it has taken it over."""

        def factory(settings, budget):
            begun()
            return self.client(settings, budget)

        deadline = time.monotonic() + 60
        while self.env.job(self.job_id).status == "running" and time.monotonic() < deadline:
            self.env.worker().requeue_expired()
            time.sleep(0.05)
        assert worker_with(self.env, client_factory=factory).run_once() == self.job_id
        job = self.env.job(self.job_id)
        assert job.status == "done" and job.held_usd == 0
        return job

    def books(self) -> tuple[float, float]:
        with session_scope(self.env.ctx.factory) as session:
            day = session.scalar(select(func.sum(SpendDay.spent_usd))) or 0
            return float(day), float(session.scalar(select(func.sum(QuotaDay.spent_usd))) or 0)


@pytest.fixture
def deploy(tmp_path):
    env = WebEnv(tmp_path, feature_page_reader=True, page_reader_typed_pages=True)
    with env.running():
        env.allow(ALICE)
        deploy = Deploy(env)
        try:
            yield deploy
        finally:
            deploy.answer.set()
            deploy.old.stop(3)


def test_an_answer_that_comes_after_a_deploy_is_paid_once_and_not_asked_for_again(deploy):
    """The document costs what its requests cost, in its own row, the day's books and the
    account's, though the next server had taken it over when the old one's answer came."""

    def begun():
        deploy.answer.set()
        deploy.stopping.join(30)  # the old server stays until it has the answer
        assert deploy.paid and len(deploy.paid) == len(deploy.asked)

    deploy.stop()
    job = deploy.next_server(begun)
    assert len(deploy.asked) == len(set(deploy.asked)) == job.model_calls
    paid = pytest.approx(sum(deploy.paid))
    assert (job.cost_usd, *deploy.books()) == (paid, paid, paid)


def test_a_request_still_open_when_the_server_goes_keeps_its_whole_hold(monkeypatch, deploy):
    """Nobody knows what it cost: the document counts all that was held for it. Only its price,
    should it come after all, takes the hold's place, once."""
    monkeypatch.setattr(worker, "ANSWERS_WAIT_S", 0.0)
    deploy.stop()
    deploy.stopping.join(30)
    assert not deploy.stopping.is_alive() and not deploy.paid
    held, still_open = deploy.env.job(deploy.job_id).cost_usd, len(deploy.asked)
    assert held > 0 and still_open > 0
    job = deploy.next_server()
    assert job.cost_usd == pytest.approx(held + sum(deploy.paid))
    before = len(deploy.paid)
    deploy.answer.set()
    isolated_convert.wait_for_answers(time.monotonic() + 30)
    assert len(deploy.paid) == before + still_open
    assert deploy.env.job(deploy.job_id).cost_usd == pytest.approx(sum(deploy.paid))


# --------------------------------------------------------------------------- review fixes


@pytest.mark.parametrize(
    ("oom_kills", "code"),
    [((0, 0, 0, 0), "conversion_interrupted"), ((0, 1, 1, 2), "conversion_oom")],
)
def test_a_sigkill_from_outside_is_run_once_more_and_then_said_by_its_cause(
    env, monkeypatch, oom_kills, code
):
    """Killed from outside twice: the service's side, with "Try again" (the finished steps
    are kept), unless the kernel's OOM killer took it both times (the file's size)."""
    runs: list[str | None] = []
    real = isolated_convert._Conversion
    counts = iter(oom_kills)  # the cgroup's OOM-kill counter: before and after each child

    def conversion_killed_each_time(*args, **kwargs):
        runs.append(kwargs["fault"])
        return real(*args, **{**kwargs, "fault": "kill9"})

    monkeypatch.setattr(isolated_convert, "_Conversion", conversion_killed_each_time)
    monkeypatch.setattr(isolated_convert, "cgroup_oom_kills", lambda: next(counts))
    job_id = queue_job(env)
    assert worker_with(env, converter=convert_isolated).run_once() == job_id
    job = env.job(job_id)
    assert job.status == "failed" and job.error_code == code and len(runs) == 2
    client = env.client()
    login(client, ALICE)
    page = client.get(f"/jobs/{job_id}").text
    assert (f"/jobs/{job_id}/retry" in page) == (code == "conversion_interrupted")


def test_the_run_after_a_sigkill_pays_for_no_answer_twice(env, monkeypatch):
    clean = queue_job(env)
    assert worker_with(env, converter=convert_isolated).run_once() == clean
    real, runs = isolated_convert._Conversion.run, []

    def killed_at_the_end_of_the_first(self):
        runs.append(real(self))
        if len(runs) == 1:
            raise isolated_convert.ConversionInterrupted("killed")
        return runs[-1]

    monkeypatch.setattr(isolated_convert._Conversion, "run", killed_at_the_end_of_the_first)
    job_id = queue_job(env)
    assert worker_with(env, converter=convert_isolated).run_once() == job_id
    job, once = env.job(job_id), env.job(clean)
    assert (job.status, len(runs)) == ("done", 2)
    assert once.model_calls > 0
    assert (job.model_calls, job.cost_usd) == (once.model_calls, pytest.approx(once.cost_usd))


@pytest.mark.parametrize(
    "changes",
    [
        {"step": "rm -rf"},
        {"image_detail": "ultra"},
        {"max_output_tokens": 10**9},
        {"max_output_tokens": True},
        {"model": "claude-not-configured"},
        {"timeout_s": "soon"},
        {"schema": "os:system"},
        {"padding": "x" * isolated_convert.MAX_REQUEST_JSON_BYTES},
    ],
)
def test_a_model_request_outside_the_bounds_is_answered_with_an_error_not_sent(changes):
    sent: list = []
    c = conversion(settings=offline_settings())
    record = lambda *a, **k: sent.append(a)  # noqa: E731
    c.client = type("Never", (), {"run": record, "run_text": record})()  # type: ignore[assignment]
    replies: list = []
    c._reply = lambda ident, **kw: replies.append((ident, kw))  # type: ignore[method-assign]
    c._handle([json.dumps({**MODEL_HEADER, **changes}).encode()])
    assert not sent
    assert replies and replies[0][0] == 1 and "error" in replies[0][1]


def test_a_request_reaches_the_client_as_the_step_made_it():
    asked = VisionRequest(
        step="page_reader",
        model=offline_settings().cheap_model,
        prompt_version="p",
        instructions="i",
        images=[b"png"],
        context_text="<text_layer>",
        max_output_tokens=200,
        image_detail="low",
        context_limit=9,
        effort="medium",
        timeout_s=12.5,
        free_text=True,
        lead_in="Page 1",
        strict_picture_size=True,
        cache_pictures=True,
        number_pictures=True,
    )
    crossed: list = []
    link = type("Link", (), {"call": lambda _self, *frame: crossed.append(frame)})()
    protocol.ProxyClient(link, protocol._Faults(None, "", 0)).run_text(asked)  # type: ignore[arg-type]
    [(header, images)] = crossed
    assert conversion()._request(json.loads(json.dumps(header)), images) == asked


def test_the_child_names_the_answer_to_keep_and_cannot_write_one():
    kept: dict = {}
    replies: queue.Queue = queue.Queue()
    cache = type("Cache", (), {"keep": lambda _self, key, row: kept.update({key: row})})()
    c = conversion(step_cache=cache)
    c._reply = lambda ident, **kw: replies.put(kw)  # type: ignore[method-assign]
    c._handle([json.dumps(MODEL_HEADER).encode()])
    answer, call = replies.get(timeout=30)["value"]
    asked = question_key(c.settings, c._request(MODEL_HEADER, []), type(answer))
    made_up = {"payload": {"latex": "x"}, "call": call.model_dump(mode="json")}
    for key in ("0" * 64, asked):
        keep = {"op": "cache_keep", "id": 2, "key": key, "forget": False, "row": made_up}
        c._handle([json.dumps(keep).encode()])
    assert list(kept) == [asked] and kept[asked]["payload"] == answer.model_dump(mode="json")


def test_a_child_flooding_the_parent_with_requests_is_refused_and_leaves_the_others_theirs():
    """One child has no more requests out than its share, and all together those of two."""
    release, out = threading.Event(), []
    children = [conversion() for _ in range(3)]
    frame = [json.dumps(MODEL_HEADER).encode()]
    try:
        for number, c in enumerate(children):
            slow = lambda *a, number=number, **k: out.append(number) or release.wait(5)  # noqa: E731
            c.client = type("Slow", (), {"run": slow})()  # type: ignore[assignment]
            c._reply = lambda *a, **k: None  # type: ignore[method-assign]
            for _ in range(c.max_in_flight):
                c._handle(frame)
            with pytest.raises(_Protocol, match="flood"):
                c._handle(frame)
        until = time.monotonic() + 10
        while len(out) < 2 and time.monotonic() < until:
            time.sleep(0.02)
        time.sleep(0.3)  # whoever else may ask has
        assert sorted(out) == [0, 1]
        children[2].reap()  # what still waited for a turn is not asked for a child that is gone
    finally:
        release.set()
    until = time.monotonic() + 10
    while any(c.in_flight for c in children) and time.monotonic() < until:
        time.sleep(0.02)
    assert [out.count(number) for number in range(3)] == [4, 4, 0]


def test_no_more_is_read_of_a_child_than_fits_beside_what_the_model_is_being_asked(monkeypatch):
    request = json.dumps(MODEL_HEADER).encode()
    monkeypatch.setattr(isolated_convert, "HELD_BYTES", len(request) + 10)
    asked, release, admitted = threading.Event(), threading.Event(), threading.Event()
    c = conversion()
    c._model = lambda *_: asked.set() or release.wait(5)  # type: ignore[method-assign]
    c._handle([request, b"8 bytes."])
    assert asked.wait(5)
    threading.Thread(target=lambda: c._admit(8) and admitted.set(), daemon=True).start()
    assert not admitted.wait(0.3)
    release.set()
    assert admitted.wait(5)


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
        b'{"op": "stage", "id": 1, "event": {"stage": "pages"}}' + b" " * 2**22,  # kept, so small
        b'{"op": "done", "result": {}, "crops": 0}',
        b'{"op": "done", "result": {}, "crops": 1}',
        b'{"op": "crops", "ids": ["a"]}',
        b'{"op": "reported", "kind": "nonsense", "code": "c", "element": null}',
        b'{"op": "reported", "kind": "equation", "code": 5, "element": null}',
    ],
)
def test_a_frame_that_is_not_the_protocol_is_refused(header):
    c = conversion(progress=lambda *_: None, stage_progress=lambda _e: None)
    with pytest.raises(_Protocol):
        c._handle([header])

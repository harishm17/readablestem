"""The sandbox probe at start-up, its place on /healthz/ops, and the switch it is for LaTeX source
(`web/sandbox_status.py`): FEATURE_LATEX_SOURCE takes effect only while the last probe
PASSED."""

from __future__ import annotations

import logging
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field

import pytest
from lxml import html
from sqlalchemy import select

from fixtures.web.support import (
    ADMIN,
    ALICE,
    WebEnv,
    csrf_from,
    job_id_from,
    login,
    make_pdf,
    upload,
)
from readablestem.core import sandbox
from readablestem.observability.logging import FIELDS_ATTR
from readablestem.source import latexml
from readablestem.web.db import Job, JobStatus, session_scope
from readablestem.web.routes import uploads
from readablestem.web.sandbox_status import SandboxStatus, run_probe

ARTICLE = "\\documentclass{article}\n\\begin{document}\nHello $x^2$.\n\\end{document}\n"


@dataclass
class FakeCheck:
    name: str
    value: str


@dataclass
class FakeReport:
    checks: list[FakeCheck] = field(default_factory=list)
    passed: bool = True


def report(passed: bool = True) -> FakeReport:
    return FakeReport(
        [
            FakeCheck("bwrap", "ok" if passed else "fail"),
            FakeCheck("sandbox_start_error", "/secret/path: boom"),
            FakeCheck("sandbox_seccomp", "ok"),
            FakeCheck("sandbox_cgroup", "unavailable"),
            FakeCheck("sandbox_total_bound_mb", "2048"),
        ],
        passed,
    )


def finish(thread: threading.Thread | None) -> None:
    assert thread is not None
    thread.join(10)
    assert not thread.is_alive()


# ------------------------------------------------------------------------------ the probe run


def test_a_failing_probe_does_not_allow_source(caplog):
    status = SandboxStatus()
    with caplog.at_level(logging.INFO):
        finish(run_probe(status, timeout_s=5, probe=lambda: report(False), installed=lambda: True))
    assert status.public()["result"] == "fail" and not status.allows_source()
    assert any(getattr(r, FIELDS_ATTR, {}).get("result") == "FAIL" for r in caplog.records)


# --------------------------------------------------------------------- start-up and /admin/health


def test_the_web_process_runs_the_probe_in_the_background_and_admin_health_shows_it(
    tmp_path, monkeypatch
):
    from readablestem.ops import sandbox_probe

    release = threading.Event()
    monkeypatch.setattr(latexml, "installed", lambda: True)
    monkeypatch.setattr(sandbox_probe, "probe", lambda **kw: release.wait(10) and report())
    env = WebEnv(tmp_path, sandbox_probe_at_startup=True)
    with env.running() as client:
        env.allow(ADMIN, admin=True)
        login(client, ADMIN)
        # The probe is still running: start-up and the health routes did not wait for it.
        assert client.get("/healthz").status_code == 200
        assert client.get("/admin/health").json()["sandbox"]["state"] == "running"
        release.set()
        for _ in range(100):
            shown = client.get("/admin/health").json()["sandbox"]
            if shown["state"] != "running":
                break
            time.sleep(0.05)
        assert shown["state"] == "pass" and shown["result"] == "pass"
        assert set(shown) >= {"state", "checks", "bound_mb", "cgroup", "seccomp", "checked_at"}


# ------------------------------------------------------------- the switch for LaTeX source


@pytest.fixture
def source_env(tmp_path, monkeypatch):
    monkeypatch.setattr(latexml, "installed", lambda: True)
    monkeypatch.setattr(sandbox, "available", lambda: True)
    env = WebEnv(
        tmp_path,
        feature_latex_source=True,
        per_user_daily_page_quota=500,
    )
    with env.running() as client:
        env.allow(ALICE)
        login(client, ALICE)
        env.browser = client
        yield env


def send(env, data: bytes, filename: str):
    token = csrf_from(env.browser.get("/app").text)
    return env.browser.post(
        "/jobs",
        data={"csrf_token": token},
        files={"pdf": (filename, data, "application/octet-stream")},
    )


def job_names(env) -> list[str]:
    with session_scope(env.ctx.factory) as session:
        return sorted(j.filename for j in session.scalars(select(Job)))


@pytest.mark.parametrize("state", ["not_run", "fail", "running"])
def test_a_tex_file_is_unavailable_unless_the_probe_passed(source_env, state, monkeypatch):
    monkeypatch.setattr(uploads, "PROBE_WAIT_S", 0.1)  # "running": the probe takes longer than that
    source_env.ctx.sandbox.set(state)
    response = send(source_env, ARTICLE.encode(), "a.tex")
    assert response.status_code == 503 and response.headers["retry-after"] == "3600"
    assert job_names(source_env) == []


@pytest.mark.parametrize(("answer", "status"), [("pass", 303), ("fail", 503)])
def test_a_tex_file_sent_while_the_probe_runs_gets_the_probes_answer(source_env, answer, status):
    source_env.ctx.sandbox.running()
    page = source_env.browser.get("/app").text
    assert ".tex" in html.fromstring(page).xpath("//input[@type='file']")[0].get("accept")
    with ThreadPoolExecutor(1) as other:
        sent = other.submit(send, source_env, ARTICLE.encode(), "a.tex")
        with pytest.raises(TimeoutError):  # neither refused nor taken yet
            sent.result(0.5)
        assert job_names(source_env) == []
        source_env.ctx.sandbox.set(answer)
        assert sent.result(10).status_code == status
    assert job_names(source_env) == (["a.tex"] if answer == "pass" else [])


@pytest.mark.parametrize(
    ("answer", "ended"),
    [("pass", (JobStatus.DONE, None)), ("fail", ("failed", "source_unavailable"))],
)
def test_a_tex_file_queued_before_a_restart_waits_for_the_new_probe(source_env, answer, ended):
    assert send(source_env, ARTICLE.encode(), "a.tex").status_code == 303
    source_env.ctx.sandbox.running()  # the new server has started
    assert source_env.run_worker() is None
    pdf = job_id_from(upload(source_env.browser, make_pdf(1)))  # does not wait behind it
    assert source_env.run_worker() == pdf
    source_env.ctx.sandbox.set(answer)
    job_id = source_env.run_worker()
    job = source_env.job(job_id)
    assert job.filename == "a.tex" and (job.status, job.error_code) == ended

"""Keep 7 more days (T1-8) and the audit's cap on the documents one person keeps.

Uploads are refused at `MAX_LIVE_JOBS_PER_USER` live documents (test_audit_uploads.py).
Keeping a document longer must not be a way around that number: it is refused, with a
message and nothing changed, when it would put the person over it. A document that is
already live is already one of the counted, so at the cap the button still works; the
refusal matters when the number is lower than it was (a smaller cap after a release) or
when two requests raced past the upload check.
"""

from __future__ import annotations

import re
from datetime import timedelta
from html import unescape

import pytest

from fixtures.web.review_doc import review_output, review_pdf
from fixtures.web.support import (
    ALICE,
    BOB,
    WebEnv,
    fetch,
    job_id_from,
    login,
    token,
    upload,
)
from readablestem.ops.retention import purge_expired
from readablestem.web import shares
from readablestem.web.database import as_utc
from readablestem.web.db import Job, JobStatus, User, session_scope, utcnow
from readablestem.web.routes import job_settings


@pytest.fixture
def env(tmp_path):
    env = WebEnv(tmp_path)
    env.converter.output = review_output()
    with env.running() as client:
        env.allow(ALICE)
        env.allow(BOB)
        login(client, ALICE)
        env.browser = client
        env.job_id = job_id_from(upload(client, review_pdf()))
        env.run_worker()
        yield env


def add_documents(env, email: str, count: int, *, expired: int = 0) -> None:
    """`count` more live documents for the person, and `expired` that are past their
    deletion time (waiting for the purge: they do not count)."""
    now = utcnow()
    with session_scope(env.ctx.factory) as session:
        user = session.query(User).filter(User.email == email).one()
        for number in range(count + expired):
            live = number < count
            session.add(
                Job(
                    user_id=user.id,
                    status=JobStatus.DONE,
                    filename=f"other-{number}.pdf",
                    page_count=1,
                    retention_mode="day",
                    retain_until=now + timedelta(hours=5) if live else now - timedelta(hours=1),
                    created_at=now,
                )
            )


def keep(env):
    csrf = token(env.browser, f"/jobs/{env.job_id}")
    return env.browser.post(f"/jobs/{env.job_id}/keep", data={"csrf_token": csrf})


def stored(env) -> Job:
    return env.job(env.job_id)


def test_keeping_is_refused_over_the_cap_and_changes_nothing(env, monkeypatch):
    add_documents(env, ALICE, 4)
    monkeypatch.setattr(job_settings, "MAX_LIVE_JOBS_PER_USER", 3)
    before = stored(env)
    mode, until = before.retention_mode, before.retain_until
    response = keep(env)
    assert response.status_code == 429
    assert "You are keeping 5 documents, and the most allowed is 3." in response.text
    assert "Delete one you no longer need" in response.text
    assert "Nothing was changed." in response.text
    after = stored(env)
    assert (after.retention_mode, after.retain_until) == (mode, until)


def test_a_developer_look_document_is_not_extended_and_not_refused(env, monkeypatch):
    with session_scope(env.ctx.factory) as session:
        job = session.get(Job, env.job_id)
        assert job is not None
        job.retention_mode, job.opt_in_retention = "dev", True
    add_documents(env, ALICE, 4)
    monkeypatch.setattr(job_settings, "MAX_LIVE_JOBS_PER_USER", 3)
    before = stored(env).retain_until
    assert keep(env).status_code == 303  # "already kept for longer": the same notice as before
    assert stored(env).retain_until == before


def set_retain_until(env, moment) -> None:
    with session_scope(env.ctx.factory) as session:
        job = session.get(Job, env.job_id)
        assert job is not None
        job.retain_until = moment


def retain_in(env) -> timedelta:
    return as_utc(stored(env).retain_until) - utcnow()


def test_a_download_restarts_the_clock_of_a_day_and_a_week_job(env):
    set_retain_until(env, utcnow() + timedelta(hours=2))
    assert fetch(env.browser, f"/jobs/{env.job_id}/download").status_code == 200
    assert timedelta(hours=23, minutes=55) < retain_in(env) <= timedelta(hours=24)

    assert keep(env).status_code == 303
    set_retain_until(env, utcnow() + timedelta(days=1))
    assert fetch(env.browser, f"/jobs/{env.job_id}/download").status_code == 200
    assert timedelta(days=6, hours=23) < retain_in(env) <= timedelta(days=7)


def test_keep_7_more_days_on_the_job_page(env):
    html = env.browser.get(f"/jobs/{env.job_id}").text
    until = f"{as_utc(stored(env).retain_until):%H:%M} UTC"
    line = html.split('id="retention-line"', 1)[1].split("</div>", 1)[0]
    assert until in text_of(line) and f'action="/jobs/{env.job_id}/keep"' in line
    assert html.count(f'action="/jobs/{env.job_id}/keep"') == 1  # once, not repeated below
    set_retain_until(env, utcnow() + timedelta(hours=1))
    soon = env.browser.get(f"/jobs/{env.job_id}").text
    assert soon.count('id="retention-line"') == 1
    response = keep(env)
    assert response.status_code == 303
    job = stored(env)
    assert (job.retention_mode, job.opt_in_retention) == ("week", False)
    assert timedelta(days=6, hours=23) < retain_in(env) <= timedelta(days=7)
    after = env.browser.get(f"/jobs/{env.job_id}").text
    assert f"{as_utc(job.retain_until):%H:%M} UTC" in text_of(after)
    assert response.headers["location"] == f"/jobs/{env.job_id}"


def test_the_review_says_when_the_answers_are_deleted_and_can_keep_them(env):
    """While questions are open: under the question, for the owner alone, and pressing the button
    leads back to the same question. A document kept longer says nothing there."""
    question = f"/jobs/{env.job_id}/review?item=p1-e6"
    html = env.browser.get(question).text
    line = html.split('id="retention-line"', 1)[1].split("</div>", 1)[0]
    assert f"{as_utc(stored(env).retain_until):%H:%M} UTC" in text_of(line)
    assert html.index('id="retention-line"') > html.index('id="actions-p1-e6"')
    with session_scope(env.ctx.factory) as session:
        shares.share(session, session.get(Job, env.job_id), ALICE, BOB, "review")
    with env.client() as reviewer:
        login(reviewer, BOB)
        shown = reviewer.get(question)
        assert shown.status_code == 200 and 'id="retention-line"' not in shown.text

    fields = dict(re.findall(r'name="(\w+)" value="([^"]*)"', line))
    kept = env.browser.post(f"/jobs/{env.job_id}/keep", data=fields)
    assert kept.headers["location"] == f"{question}#decision-title"
    assert timedelta(days=6, hours=23) < retain_in(env) <= timedelta(days=7)
    assert 'id="retention-line"' not in env.browser.get(question).text


def test_the_purge_leaves_a_document_worked_on_since(env):
    """The purge knows only `retain_until`: a decision moved it, so the document is not
    deleted at the hour it would have been."""
    set_retain_until(env, utcnow() + timedelta(hours=1))
    csrf = token(env.browser, f"/jobs/{env.job_id}")
    version = stored(env).result_version
    decided = env.browser.post(
        f"/jobs/{env.job_id}/review/p1-e2",
        data={"csrf_token": csrf, "version": str(version), "action": "accept"},
    )
    assert decided.status_code == 303
    later = utcnow() + timedelta(hours=3)
    assert purge_expired(env.ctx.factory, later).jobs_deleted == 0
    assert purge_expired(env.ctx.factory, utcnow() + timedelta(hours=25)).jobs_deleted == 1


def text_of(html: str) -> str:
    return re.sub(r"\s+", " ", unescape(re.sub(r"<[^>]+>", " ", html))).strip()

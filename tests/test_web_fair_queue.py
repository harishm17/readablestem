"""Round-robin claiming: people take turns, and everything else about the queue is as before.

`Worker.claim` orders by fewest attempts, then the person served least recently, then oldest
(`web/fair_queue.py`). The job page's "documents ahead of yours" replays that order, so
these tests also hold the two together."""

from __future__ import annotations

import functools
import threading
import time
from datetime import timedelta

import pymupdf
import pytest
from sqlalchemy import select

from fixtures.web.support import ALICE, BOB, FakeConverter, WebEnv, make_pdf
from readablestem.web.db import Blob, Job, User, session_scope, utcnow
from readablestem.web.views import DEFAULT_SECONDS_PER_PAGE, queue_ahead, queue_wait
from readablestem.web.worker import Workers

CAROL = "carol@example.org"


@pytest.fixture
def env(tmp_path):
    env = WebEnv(tmp_path)
    with env.running():
        for email in (ALICE, BOB, CAROL):
            env.allow(email)
        yield env


def queue(
    env,
    email: str,
    n: int = 1,
    *,
    first_age_s: float = 0.0,
    pages: int = 1,
    media_type: str = "application/pdf",
) -> list[str]:
    """`n` queued jobs of `email`, one second apart, the first one `first_age_s` old."""
    ids = []
    with session_scope(env.ctx.factory) as session:
        user = session.scalar(select(User).where(User.email == email))
        assert user is not None
        start = utcnow() - timedelta(seconds=first_age_s)
        for i in range(n):
            created = start + timedelta(seconds=i)
            job = Job(
                user_id=user.id,
                filename="f.pdf",
                page_count=pages,
                retain_until=created + timedelta(hours=24),
                created_at=created,
            )
            session.add(job)
            session.flush()
            session.add(
                Blob(
                    job_id=job.id,
                    kind="upload",
                    media_type=media_type,
                    content=make_pdf(pages),
                )
            )
            ids.append(job.id)
    return ids


def claims(env, count: int, *, drained: bool = True) -> list[str]:
    worker = env.worker()
    out = []
    for _ in range(count):
        claim = worker.claim()
        assert claim is not None
        out.append(claim.job_id)
        env.finish(claim.job_id)
    assert not drained or worker.claim() is None
    return out


def test_one_persons_ten_documents_do_not_starve_anothers_one(env):
    many = queue(env, ALICE, 10, first_age_s=120)
    [single] = queue(env, BOB)  # queued after all ten
    order = claims(env, 11)
    assert order.index(single) == 1  # after one of Alice's, not after all ten
    assert [j for j in order if j != single] == many  # her own order is unchanged


def test_a_short_document_starts_while_a_long_one_converts(tmp_path):
    """Two loops: the long document is held open until the short one behind it is done. A second
    long one waits, says so on its page, and starts when the first has ended."""
    short_done, order = threading.Event(), []
    fake = FakeConverter()

    @functools.wraps(fake.__call__)
    def convert(pdf, **kwargs):
        pages = len(pymupdf.open(stream=pdf))
        if pages == 30:
            assert short_done.wait(30)
        order.append(pages)
        if pages == 1:
            short_done.set()
        return fake(pdf, **kwargs)

    env = WebEnv(tmp_path, max_pages_per_job=30, daily_spend_cap_usd=50.0)
    env.converter = convert
    with env.running():
        for email in (ALICE, BOB, CAROL):
            env.allow(email)
        first, second, short = (
            queue(env, email, first_age_s=age, pages=pages)[0]
            for email, age, pages in ((ALICE, 90, 30), (BOB, 60, 25), (CAROL, 30, 1))
        )
        with session_scope(env.ctx.factory) as session:
            ahead = [queue_ahead(session, session.get(Job, job)) for job in (first, short, second)]
        assert ahead == [0, 1, 2]
        workers = Workers(lambda one: env.worker(purge=one))
        workers.start()
        try:
            until = time.monotonic() + 60
            while env.job(second).status != "done" and time.monotonic() < until:
                time.sleep(0.05)
        finally:
            workers.stop(5)
        assert [env.job(job).status for job in (first, second, short)] == ["done"] * 3
        assert order == [1, 30, 25]


def test_the_job_page_counts_one_at_a_time_while_the_money_holds_a_document_back(tmp_path):
    env = WebEnv(tmp_path, max_pages_per_job=30, daily_spend_cap_usd=5.0)
    with env.running():
        for email in (ALICE, BOB, CAROL):
            env.allow(email)
        first, second, short = (
            queue(env, email, first_age_s=age, pages=pages)[0]
            for email, age, pages in ((ALICE, 90, 30), (BOB, 60, 25), (CAROL, 30, 1))
        )
        worker = env.worker()
        claim = worker.claim()
        assert claim is not None and claim.job_id == first
        assert env.worker().claim() is None  # the day's $5 cannot hold what both may need
        with session_scope(env.ctx.factory) as session:
            waiting = session.get(Job, short)
            assert waiting is not None and queue_ahead(session, waiting) == 1
            assert queue_wait(session, waiting)[1] == (30 + 25 + 1) * DEFAULT_SECONDS_PER_PAGE
        env.finish(first)
        assert claims(env, 1, drained=False) == [second]


def test_a_latex_file_converts_alone_and_nobody_passes_it(env):
    """Its sandbox counts the service's threads: a second document's stall LaTeXML."""
    first = queue(env, ALICE, first_age_s=90)[0]
    latex = queue(env, BOB, first_age_s=60, media_type="application/x-readablestem-tex")[0]
    last = queue(env, CAROL, first_age_s=30)[0]
    worker = env.worker()
    for job_id in (first, latex, last):
        with session_scope(env.ctx.factory) as session:
            waiting = session.get(Job, job_id)
            assert waiting is not None and queue_ahead(session, waiting) == 0
        claim = worker.claim()
        assert claim is not None and claim.job_id == job_id
        assert env.worker().claim() is None
        env.finish(job_id)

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
from readablestem.web import fair_queue
from readablestem.web.db import Blob, Job, User, session_scope, utcnow
from readablestem.web.free_memory import free_bytes, processors
from readablestem.web.views import DEFAULT_SECONDS_PER_PAGE, queue_ahead, queue_wait
from readablestem.web.worker import Workers

CAROL = "carol@example.org"
GB = 10**9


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
        workers = Workers(lambda one: env.worker(purge=one), env.settings.conversions_at_once)
        workers.start()
        try:
            until = time.monotonic() + 60
            while env.job(second).status != "done" and time.monotonic() < until:
                time.sleep(0.05)
        finally:
            workers.stop(5)
        assert [env.job(job).status for job in (first, second, short)] == ["done"] * 3
        assert order == [1, 30, 25]


def test_short_documents_convert_together_while_the_pages_read_at_once_fit(tmp_path):
    """Up to four, as long as they read no more pages at once than two long ones (16 each)."""
    started, release = [], {pages: threading.Event() for pages in (10, 9, 8, 6, 1)}
    fake = FakeConverter()

    @functools.wraps(fake.__call__)
    def convert(pdf, **kwargs):
        pages = len(pymupdf.open(stream=pdf))
        started.append(pages)
        assert release[pages].wait(30)
        return fake(pdf, **kwargs)

    def begun(count: int) -> list[int]:
        until = time.monotonic() + 20
        while len(started) < count and time.monotonic() < until:
            time.sleep(0.02)
        time.sleep(0.3)  # whoever else may start has
        return sorted(started, reverse=True)

    env = WebEnv(tmp_path, daily_spend_cap_usd=50.0, worker_poll_s=0.05)
    env.converter = convert
    with env.running():
        for email in (ALICE, BOB, CAROL):
            env.allow(email)
        line = ((ALICE, 90, 10), (BOB, 80, 9), (CAROL, 70, 8), (ALICE, 60, 6), (BOB, 50, 1))
        jobs = [queue(env, email, first_age_s=age, pages=pages)[0] for email, age, pages in line]
        workers = Workers(lambda one: env.worker(purge=one), env.settings.conversions_at_once)
        workers.start()
        try:
            assert begun(3) == [10, 9, 8]  # 6 more would be 33, and nobody passes that one
            with session_scope(env.ctx.factory) as session:
                assert [queue_ahead(session, session.get(Job, job)) for job in jobs[3:]] == [0, 1]
            release[10].set()
            assert begun(5) == [10, 9, 8, 6, 1]
        finally:
            for event in release.values():
                event.set()
            until = time.monotonic() + 20
            while env.job(jobs[-1]).status != "done" and time.monotonic() < until:
                time.sleep(0.02)
            workers.stop(5)


@pytest.mark.parametrize(
    "day_usd, free",
    [
        pytest.param(5.0, 8 * GB, id="the day's $5 cannot hold what both may need"),
        pytest.param(50.0, 4 * GB, id="too little memory for two"),
        pytest.param(50.0, None, id="the memory cannot be read"),
    ],
)
def test_a_document_held_back_waits_its_turn_and_its_page_says_so(tmp_path, day_usd, free):
    env = WebEnv(tmp_path, max_pages_per_job=30, daily_spend_cap_usd=day_usd)
    with env.running():
        for email in (ALICE, BOB, CAROL):
            env.allow(email)
        first, second, short = (
            queue(env, email, first_age_s=age, pages=pages)[0]
            for email, age, pages in ((ALICE, 90, 30), (BOB, 60, 25), (CAROL, 30, 1))
        )
        worker = env.worker(free_memory=lambda: free)
        claim = worker.claim()
        assert claim is not None and claim.job_id == first  # the first never waits
        assert worker.claim() is None
        with session_scope(env.ctx.factory) as session:
            waiting = session.get(Job, short)
            assert waiting is not None and queue_ahead(session, waiting) == 1
            assert queue_wait(session, waiting)[1] == (30 + 25 + 1) * DEFAULT_SECONDS_PER_PAGE
        env.finish(first)
        claim = worker.claim()
        assert claim is not None and claim.job_id == second


def test_a_document_held_back_by_the_memory_starts_when_it_is_free_again(env):
    first, second, third = (queue(env, email)[0] for email in (ALICE, BOB, CAROL))
    free = 4 * GB
    worker = env.worker(free_memory=lambda: free)
    assert worker.claim().job_id == first
    assert worker.claim() is None
    free = 5 * GB
    assert worker.claim().job_id == second
    assert worker.claim() is None  # one more takes more room
    free = 8 * GB
    assert worker.claim().job_id == third


def test_the_free_memory_is_the_containers_and_the_machines_without_cached_files(tmp_path):
    machine, outer, group = tmp_path / "meminfo", tmp_path / "outer", tmp_path / "outer" / "group"
    group.mkdir(parents=True)
    machine.write_text("MemTotal: 32000000 kB\nMemAvailable:   16000000 kB\n")
    assert free_bytes(group, machine) == 16_000_000 * 1024  # no limit: the machine's

    def limit(folder, most: str, used: int, cached: int) -> None:
        (folder / "memory.max").write_text(f"{most}\n")
        (folder / "memory.current").write_text(f"{used}\n")
        stat = f"anon 1\nactive_file {cached // 2}\ninactive_file {cached // 2}\n"
        stat += "slab_reclaimable 0\n"
        (folder / "memory.stat").write_text(stat)

    limit(group, "max", 3 * GB, 0)
    limit(outer, str(8 * GB), 7 * GB, 4 * GB)
    assert free_bytes(group, machine) == 5 * GB  # the limit of the group around it
    machine.write_text("MemAvailable: 1000 kB\n")
    assert free_bytes(group, machine) == 1000 * 1024
    (outer / "memory.stat").unlink()
    assert free_bytes(group, machine) is None


def test_the_processors_are_those_the_containers_share_allows(tmp_path):
    group = tmp_path / "outer" / "inner"
    group.mkdir(parents=True)
    (group / "cpu.max").write_text("max 100000\n")
    (tmp_path / "outer" / "cpu.max").write_text("50000 100000\n")
    assert processors(group) == 0.5  # the group around it has half of one
    (tmp_path / "cpu.max").write_text("unreadable\n")
    assert processors(tmp_path) == 1


@pytest.mark.parametrize("cores, pages", [(2, 5), (8, 10)])
def test_a_latex_file_converts_beside_a_pdf_but_not_beside_another_latex_file(
    env, monkeypatch, cores, pages
):
    """A short one on any machine, a longer one where LaTeXML has a processor to itself."""
    monkeypatch.setattr(fair_queue, "processors", lambda: cores)
    tex, project = "application/x-readablestem-tex", "application/x-readablestem-zip"
    first = queue(env, ALICE, first_age_s=90)[0]
    latex = queue(env, BOB, first_age_s=60, pages=pages, media_type=tex)[0]
    second_latex = queue(env, CAROL, first_age_s=30, pages=pages, media_type=project)[0]
    last = queue(env, ALICE, first_age_s=10)[0]
    order = [first, latex, last, second_latex]
    with session_scope(env.ctx.factory) as session:  # what the job pages say
        places = [queue_ahead(session, session.get(Job, job)) for job in order]
    assert places == [0, 1, 2, 3]
    worker = env.worker()
    started = [worker.claim().job_id, worker.claim().job_id]
    env.finish(first)
    started.append(worker.claim().job_id)
    env.finish(last)
    assert worker.claim() is None  # the second LaTeX file still waits for the first
    env.finish(latex)
    started.append(worker.claim().job_id)
    assert started == order


@pytest.mark.parametrize("kind, pages, cores", [("docx", 1, 8), ("tex", 6, 2)])
def test_a_word_file_or_a_longer_latex_file_converts_alone_and_nobody_passes_it(
    env, monkeypatch, kind, pages, cores
):
    """A second document's threads leave pandoc none, and on a small machine its work takes
    LaTeXML's time."""
    monkeypatch.setattr(fair_queue, "processors", lambda: cores)
    media_type = f"application/x-readablestem-{kind}"
    first = queue(env, ALICE, first_age_s=90)[0]
    source = queue(env, BOB, first_age_s=60, pages=pages, media_type=media_type)[0]
    last = queue(env, CAROL, first_age_s=30)[0]
    worker = env.worker()
    for job_id in (first, source, last):
        with session_scope(env.ctx.factory) as session:
            waiting = session.get(Job, job_id)
            assert waiting is not None and queue_ahead(session, waiting) == 0
        claim = worker.claim()
        assert claim is not None and claim.job_id == job_id
        assert env.worker().claim() is None
        env.finish(job_id)
    # On a service that converts one at a time, the pages behind it add up (nothing shows it: the
    # next one is not held back, it could not start beside the first anyway).
    queue(env, ALICE, first_age_s=90, pages=pages, media_type=media_type)
    queue(env, BOB, first_age_s=60, pages=5)
    last = queue(env, CAROL, first_age_s=30, pages=5)[0]
    assert worker.claim() is not None
    with session_scope(env.ctx.factory) as session:
        waiting = session.get(Job, last)
        assert waiting is not None
        waits = [queue_wait(session, waiting, at_once)[1] for at_once in (1, 2)]
        assert waits[0] - waits[1] == 5 * DEFAULT_SECONDS_PER_PAGE

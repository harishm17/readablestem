"""Spend holds do not outlive the process that made them (`spend_holds`, `web.spend`).

Every hold is a row written in the transaction that makes it and deleted by the settlement
that releases it. A worker that dies leaves rows; the next worker gives them back, by job
when a lease runs out and by age at start-up. Before this, a held amount stayed on the day's
cap (and the open pool) until midnight, so a few crashes could close the day on money nobody
had spent.
"""

from __future__ import annotations

import threading
from datetime import date, timedelta

import pytest
from sqlalchemy import select, update

from fixtures.web.support import ALICE, BOB, WebEnv, job_id_from, login, make_pdf, upload
from readablestem.core.budget import BudgetExceeded
from readablestem.models.fake import FakeVisionClient
from readablestem.web import db
from readablestem.web.database import utc_today
from readablestem.web.db import Job, JobStatus, SpendDay, SpendHold, session_scope, utcnow
from readablestem.web.spend import DbSpendGuard

OPEN = "open"


@pytest.fixture
def factory(tmp_path):
    engine = db.make_engine(f"sqlite:///{tmp_path}/holds.db")
    db.create_all(engine)
    yield db.make_sessionmaker(engine)
    engine.dispose()


def holds(factory) -> list[SpendHold]:
    with session_scope(factory) as session:
        return list(session.scalars(select(SpendHold).order_by(SpendHold.created_at)))


def books(factory, day: date | None = None) -> tuple[float, float, float, float]:
    with session_scope(factory) as session:
        row = session.get(SpendDay, day or utc_today())
        if row is None:
            return (0.0, 0.0, 0.0, 0.0)
        return (row.spent_usd, row.held_usd, row.open_spent_usd, row.open_held_usd)


def test_a_refused_hold_leaves_no_record(factory):
    guard = DbSpendGuard(factory, 0.1, open_cap_usd=0.05)
    with pytest.raises(BudgetExceeded):
        guard.reserve(0.5)
    with pytest.raises(BudgetExceeded):
        guard.reserve(0.08, pool=OPEN)
    assert holds(factory) == [] and books(factory) == (0.0, 0.0, 0.0, 0.0)


def test_after_a_crash_a_new_guard_gives_back_the_holds_of_a_job(factory):
    dead = DbSpendGuard(factory, 1.0, open_cap_usd=0.5)
    view = dead.scoped(OPEN, "a" * 32, attempt=1)
    for _ in range(3):
        view.reserve(0.1)
    dead.scoped(None, "b" * 32, attempt=1).reserve(0.2)
    dead.scoped(OPEN, "a" * 32, attempt=2).reserve(0.05)  # the next attempt of the same job
    assert books(factory) == pytest.approx((0.0, 0.55, 0.0, 0.35))
    # The process is gone: a new one starts with nothing in memory.
    fresh = DbSpendGuard(factory, 1.0, open_cap_usd=0.5)
    assert fresh.release_holds(attempts={"a" * 32: 1}) == (3, pytest.approx(0.3))
    assert books(factory) == pytest.approx((0.0, 0.25, 0.0, 0.05))
    assert sorted((h.job_id, h.attempt) for h in holds(factory)) == [
        ("a" * 32, 2),
        ("b" * 32, 1),
    ]
    assert fresh.release_holds(attempts={"a" * 32: 1}) == (0, 0.0)  # once
    assert fresh.release_holds(attempts={}) == (0, 0.0)
    # The room is really back: the pool takes what the dead attempt had held.
    for _ in range(4):
        fresh.reserve(0.1, pool=OPEN)
    with pytest.raises(BudgetExceeded):
        fresh.reserve(0.1, pool=OPEN)


def test_a_settlement_and_a_release_racing_for_the_same_holds_release_each_once(factory):
    guard = DbSpendGuard(factory, 100.0, open_cap_usd=100.0)
    reservations = [guard.scoped(OPEN, "a" * 32, attempt=1).reserve(0.1) for _ in range(40)]
    barrier = threading.Barrier(5)

    def settle(chunk) -> None:
        barrier.wait()
        for reservation in chunk:
            guard.settle(reservation, 0.05)

    def release() -> None:
        barrier.wait()
        for _ in range(20):
            guard.release_holds(attempts={"a" * 32: 1})

    threads = [threading.Thread(target=settle, args=(reservations[i::4],)) for i in range(4)]
    threads.append(threading.Thread(target=release))
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    spent, held, open_spent, open_held = books(factory)
    assert held == pytest.approx(0.0, abs=1e-9) and open_held == pytest.approx(0.0, abs=1e-9)
    assert spent == pytest.approx(0.05 * 40) and open_spent == pytest.approx(0.05 * 40)
    assert holds(factory) == []


# --------------------------------------------------------------------------- the worker


@pytest.fixture
def env(tmp_path):
    e = WebEnv(tmp_path, signup_mode="open", open_tier_daily_spend_cap_usd=2.0)
    with e.running() as client:
        e.browser = client
        yield e


def queue_job(env, email: str = BOB) -> str:
    env.allow(email)
    client = env.client()
    login(client, email)
    return job_id_from(upload(client, make_pdf(1)))


def test_a_lease_that_runs_out_gives_back_what_the_attempt_held(env):
    job_id, other = queue_job(env), queue_job(env, ALICE)
    worker = env.worker()
    claim = worker.claim()
    assert claim is not None
    held = env.ctx.guard.scoped(None, claim.job_id, attempt=claim.attempt).reserve(
        0.4
    )  # the dead attempt's call
    elsewhere = env.ctx.guard.scoped(None, other).reserve(0.1)  # another job's, still queued
    with session_scope(env.ctx.factory) as session:
        session.execute(
            update(Job)
            .where(Job.id == claim.job_id)
            .values(lease_until=utcnow() - timedelta(seconds=5))
        )
    assert worker.requeue_expired() == (1, 0)
    assert [h.id for h in holds(env.ctx.factory)] == [elsewhere.id]
    assert books(env.ctx.factory)[1] == pytest.approx(0.1)
    assert env.job(claim.job_id).status == JobStatus.QUEUED and held.id != elsewhere.id
    assert job_id != other


def test_the_holds_of_a_new_accounts_job_are_in_the_pool_and_recorded_against_it(env):
    client = env.client()
    login(client, "new@example.org")  # open sign-up: an open-tier account
    job_id = job_id_from(upload(client, make_pdf(1)))
    worker = env.worker()
    seen: dict[str, object] = {}

    def convert(pdf, *, settings, client, **kwargs):
        reservation = client.budget.reserve(0.1)
        seen["during"] = [(h.job_id, h.in_pool) for h in holds(env.ctx.factory)]
        client.budget.settle(reservation, 0.02)
        return env.converter.output.model_copy(deep=True)

    worker.converter = convert
    worker.client_factory = lambda settings, budget: FakeVisionClient(budget=budget)
    assert worker.run_once() == job_id
    assert seen["during"] == [(job_id, True)]
    assert books(env.ctx.factory) == pytest.approx((0.02, 0.0, 0.02, 0.0))

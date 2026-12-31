"""The open-tier spend pool: `DbSpendGuard(..., open_cap_usd=...)` on SQLite (the Postgres
concurrency test is in test_web_postgres.py), and what the app does when the pool is spent.

The pool is a share of the day's cap kept in two more columns of the same row, changed by the
same single conditional UPDATE as the totals (web/spend.py). These tests follow
tests/test_web_spend.py, which keeps pinning the guard's behaviour without a pool.
"""

from __future__ import annotations

import contextlib
import re
import threading
import time
from datetime import date, timedelta

import pytest
from sqlalchemy import select

from fixtures.web.review_doc import review_output, review_pdf
from fixtures.web.support import (
    ALICE,
    BOB,
    WebEnv,
    job_id_from,
    login,
    make_pdf,
    token,
    upload,
)
from readablestem.core.budget import BudgetExceeded, JobBudget
from readablestem.models.fake import FakeVisionClient
from readablestem.ops.retention import purge_expired
from readablestem.web import db, reread, retention
from readablestem.web.database import utc_today
from readablestem.web.db import Job, QuotaDay, SpendDay, User, session_scope
from readablestem.web.recipients import html_text
from readablestem.web.spend import DbSpendGuard, PersonExhausted, PoolExhausted

OPEN = "open"


@pytest.fixture
def factory(tmp_path):
    engine = db.make_engine(f"sqlite:///{tmp_path}/open-spend.db")
    db.create_all(engine)
    yield db.make_sessionmaker(engine)
    engine.dispose()


def day_row(factory, day: date) -> tuple[float, float, float, float]:
    """(spent, held, open spent, open held) of a day."""
    with session_scope(factory) as session:
        row = session.get(SpendDay, day)
        if row is None:
            return (0.0, 0.0, 0.0, 0.0)
        return (row.spent_usd, row.held_usd, row.open_spent_usd, row.open_held_usd)


# --------------------------------------------------------------------------- the guard


def test_an_open_reservation_must_fit_the_pool_and_the_daily_cap(factory):
    guard = DbSpendGuard(factory, 1.0, open_cap_usd=0.3)
    first = guard.reserve(0.2, pool=OPEN)
    with pytest.raises(PoolExhausted) as exc:
        guard.reserve(0.2, pool=OPEN)  # the day has room, the pool has not
    assert exc.value.scope == "daily" and exc.value.pool == OPEN
    assert isinstance(exc.value, BudgetExceeded)
    guard.reserve(0.7)  # invited work is not held back by the pool
    with pytest.raises(BudgetExceeded) as full:
        guard.reserve(0.2)  # now the day itself is full
    assert not isinstance(full.value, PoolExhausted)
    guard.settle(first, 0.05)
    assert day_row(factory, utc_today()) == pytest.approx((0.05, 0.7, 0.05, 0.0))


def test_settling_changes_the_pool_and_the_totals_together(factory):
    guard = DbSpendGuard(factory, 5.0, open_cap_usd=1.0)
    stranger, instructor = guard.reserve(0.4, pool=OPEN), guard.reserve(0.3)
    assert day_row(factory, utc_today()) == pytest.approx((0.0, 0.7, 0.0, 0.4))
    guard.settle(stranger, 0.1)
    guard.settle(instructor, 0.2)
    assert day_row(factory, utc_today()) == pytest.approx((0.3, 0.0, 0.1, 0.0))
    snapshot = guard.snapshot()
    assert snapshot.open_spent_usd == pytest.approx(0.1)
    assert snapshot.open_remaining_usd == pytest.approx(0.9)
    assert snapshot.remaining_for(None) == pytest.approx(4.7)
    assert snapshot.remaining_for(OPEN) == pytest.approx(0.9)


# --------------------------------------------------------------------------- concurrency


def test_threads_never_overshoot_the_pool_or_the_daily_cap(factory):
    """Open and invited threads together: at most 50 cents for the pool, at most a dollar
    for the day, and the day fills up with whatever the pool did not take."""
    guard = DbSpendGuard(factory, 1.0, open_cap_usd=0.5)
    granted = {"open": 0, "invited": 0}
    lock = threading.Lock()

    def worker(kind: str) -> None:
        pool = OPEN if kind == "open" else None
        for _ in range(20):
            with contextlib.suppress(BudgetExceeded):
                guard.reserve(0.01, pool=pool)
                with lock:
                    granted[kind] += 1

    threads = [threading.Thread(target=worker, args=("open",)) for _ in range(8)]
    threads += [threading.Thread(target=worker, args=("invited",)) for _ in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    total = granted["open"] + granted["invited"]
    assert granted["open"] <= 50 and total <= 100
    assert granted["open"] == 50 or total == 100  # one of the two limits is what stopped them
    assert total == 100  # 160 + 80 tries against room for 100: the day is full either way
    snapshot = guard.snapshot()
    assert snapshot.held_usd == pytest.approx(0.01 * total)
    assert snapshot.open_held_usd == pytest.approx(0.01 * granted["open"])
    assert snapshot.open_held_usd <= 0.5 + 1e-9


def test_one_new_account_cannot_use_more_than_its_share_of_the_pool(factory):
    """Eight threads of one person take exactly the share; another person's room is untouched,
    and an invited person has no such share."""
    with session_scope(factory) as session:
        session.add_all(User(id=name, email=f"{name}@example.org") for name in ("ann", "ben"))
    guard = DbSpendGuard(factory, 10.0, open_cap_usd=5.0, open_user_cap_usd=0.5)
    ann, granted, lock = guard.scoped(OPEN, "job", "ann"), [], threading.Lock()

    def worker() -> None:
        for _ in range(20):
            with contextlib.suppress(PersonExhausted):
                held = ann.reserve(0.01)
                with lock:
                    granted.append(held)

    threads = [threading.Thread(target=worker) for _ in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert len(granted) == 50
    assert guard.snapshot().open_held_usd == pytest.approx(0.5)  # a refusal leaves no hold behind
    for held in granted:
        ann.settle(held, 0.002)
    with pytest.raises(PersonExhausted):  # 50 calls at $0.002 leave $0.40 of the $0.50
        ann.reserve(0.41)
    ann.reserve(0.4)
    guard.scoped(OPEN, "job", "ben").reserve(0.5)
    guard.scoped(None, "job", "ann").reserve(3.0)


@pytest.mark.parametrize(
    "spent, owner",
    [
        pytest.param(9.7, None, id="the day"),
        pytest.param(3.7, "ben", id="the pool"),
        pytest.param(0.7, "ann", id="one account's share"),
    ],
)
def test_a_call_waits_for_what_another_document_holds_but_not_for_money_that_is_spent(
    factory, spent, owner
):
    """$0.30 is left under each limit. The other document's call holds $0.25 of it and costs
    $0.05, so a second one that may cost $0.20 fits as soon as that is known, and a third, with
    $0.05 left, never does."""
    with session_scope(factory) as session:
        session.add_all(User(id=name, email=f"{name}@example.org") for name in ("ann", "ben"))
    guard = DbSpendGuard(factory, 10.0, open_cap_usd=4.0, open_user_cap_usd=1.0)
    pool = OPEN if owner else None
    if owner == "ann":
        guard.settle(guard.reserve(spent, pool=OPEN, user_id="ann"), spent)
    else:
        guard.settle(guard.reserve(spent, pool=pool), spent)
    other = guard.reserve(0.25, pool=pool, user_id="ann")
    document = JobBudget(
        guard.scoped(pool, "job", owner), max_usd=6.0, max_calls=100, waits_for_others=True
    )
    threading.Timer(0.2, guard.settle, (other, 0.05)).start()
    document.settle(document.reserve(0.2), 0.2)

    guard.reserve(0.04, pool=pool, user_id="ann")
    asked = time.monotonic()
    with pytest.raises(BudgetExceeded):
        document.reserve(0.2)
    assert time.monotonic() - asked < 5  # nothing that settles can help


# --------------------------------------------------------------------------- the app


def make_env(tmp_path, **overrides) -> WebEnv:
    overrides.setdefault("signup_mode", "open")
    overrides.setdefault("open_tier_daily_spend_cap_usd", 1.0)
    return WebEnv(tmp_path, **overrides)


def spend_pool(env, *, spent: float = 0.0, daily_spent: float = 0.0) -> None:
    """Today's row with the pool (and, on its own, the day) used up as asked."""
    with session_scope(env.ctx.factory) as session:
        session.merge(
            SpendDay(
                day=utc_today(),
                spent_usd=max(spent, daily_spent),
                held_usd=0.0,
                open_spent_usd=spent,
                open_held_usd=0.0,
            )
        )


def test_when_the_pool_is_spent_a_new_account_is_told_and_an_invited_person_is_not(tmp_path):
    env = make_env(tmp_path)
    with env.running() as client:
        env.allow(BOB)
        spend_pool(env, spent=1.0)
        login(client, ALICE)  # signs up: an open-tier account
        refused = upload(client, make_pdf(1))
        assert refused.status_code == 503 and refused.headers["retry-after"]
        assert "Conversions for new accounts are paused for today" in refused.text
        assert "Accounts that were invited are not affected" in refused.text
        page = " ".join(client.get("/app").text.split())
        assert "Conversions for new accounts are paused for today." in page
        assert 'name="pdf"' not in page

        invited = env.client()
        login(invited, BOB)
        assert upload(invited, make_pdf(1)).status_code == 303
        assert "paused" not in invited.get("/app").text


def test_the_worker_leaves_jobs_of_new_accounts_waiting_while_the_pool_is_spent(tmp_path):
    env = make_env(tmp_path)
    with env.running() as client:
        env.allow(BOB)
        login(client, ALICE)  # open tier, queues first
        opened = job_id_from(upload(client, make_pdf(1)))
        invited_client = env.client()
        login(invited_client, BOB)
        invited = job_id_from(upload(invited_client, make_pdf(1)))
        spend_pool(env, spent=1.0)
        worker = env.worker()
        assert worker.open_pool_closed() is True
        assert worker.run_once() == invited  # the older job is skipped, not the newer one
        assert worker.run_once() is None
        assert env.job(opened).status == "queued" and env.job(invited).status == "done"
        # The next day the pool is empty again and the job is taken.
        with session_scope(env.ctx.factory) as session:
            session.query(SpendDay).delete()
        assert worker.run_once() == opened and env.job(opened).status == "done"


def test_a_new_account_that_used_its_share_waits_and_others_go_on(tmp_path):
    env = make_env(tmp_path, open_tier_user_daily_spend_cap_usd=0.5)
    with env.running() as client:
        login(client, ALICE)
        waiting = job_id_from(upload(client, make_pdf(1)))
        other = env.client()
        login(other, BOB)  # a new account too
        served = job_id_from(upload(other, make_pdf(1)))
        # What its calls hold is not spent: the account may still add documents.
        env.ctx.guard.scoped(OPEN, waiting, env.job(waiting).user_id).reserve(0.5)
        assert 'name="pdf"' in client.get("/app").text
        with session_scope(env.ctx.factory) as session:
            session.get(QuotaDay, (env.job(waiting).user_id, utc_today())).spent_usd = 0.5
        refused = upload(client, make_pdf(1))
        assert refused.status_code == 503 and refused.headers["retry-after"]
        assert 'name="pdf"' not in client.get("/app").text
        worker = env.worker()
        assert worker.run_once() == served and worker.run_once() is None
        with session_scope(env.ctx.factory) as session:
            session.query(QuotaDay).delete()
        assert worker.run_once() == waiting


def test_documents_that_wait_for_the_next_day_can_be_kept_until_they_are_converted(
    tmp_path, monkeypatch
):
    """Their 24 hours run while they wait, so what the money of two days does not cover was
    deleted unconverted, and no page said that this could come first or offered to keep them.
    So it is for a document uploaded before the day that the privacy page gives."""
    monkeypatch.setattr(retention, "WAITING_KEPT_FROM", utc_today() + timedelta(days=1))
    env = make_env(tmp_path)
    with env.running() as client:
        login(client, ALICE)
        files = [("pdf", (f"{n}.pdf", make_pdf(1, n), "application/pdf")) for n in ("a", "b")]
        batch = client.post("/jobs", data={"csrf_token": token(client)}, files=files)
        url = batch.headers["location"]
        assert f'action="{url}/keep"' not in client.get(url).text  # today's money covers them
        with session_scope(env.ctx.factory) as session:
            ids = list(session.scalars(select(Job.id)))
            session.get(QuotaDay, (env.job(ids[0]).user_id, utc_today())).spent_usd = 1.0
        page = client.get(url).text
        assert f'action="{url}/keep"' in page and "even if they are still waiting" in page
        page = client.get(f"/jobs/{ids[0]}").text
        assert f'action="/jobs/{ids[0]}/keep"' in page and "even if it is still waiting" in page
        other = env.client()
        login(other, BOB)
        assert other.post(f"{url}/keep", data={"csrf_token": token(other)}).status_code == 404
        kept = client.post(f"{url}/keep", data={"csrf_token": token(client)})
        assert kept.headers["location"] == url
        assert "2 documents will be kept for 7 days" in client.get(url).text
        two_days = db.utcnow() + timedelta(days=2)
        assert purge_expired(env.ctx.factory, two_days).jobs_deleted == 0
        worker = env.worker(clock=lambda: two_days)
        with session_scope(env.ctx.factory) as session:
            session.query(QuotaDay).delete()
        assert {worker.run_once(), worker.run_once()} == set(ids)


def test_a_document_keeps_its_hours_while_it_waits_from_the_day_the_privacy_page_gives(
    tmp_path, monkeypatch
):
    """It is there until it is converted and 24 hours from then, or is deleted 7 days after its
    upload when it still waits. One uploaded before the day has 24 hours from the upload."""
    env = make_env(tmp_path)
    hour = timedelta(hours=1)
    with env.running() as client:
        login(client, ALICE)
        monkeypatch.setattr(retention, "WAITING_KEPT_FROM", utc_today() + timedelta(days=1))
        assert "do not run while it waits" in html_text(client.get("/privacy").text)  # announced
        before = job_id_from(upload(client, make_pdf(1, "before")))
        start = db.utcnow()
        purge_expired(env.ctx.factory, start + 23 * hour)
        assert purge_expired(env.ctx.factory, start + 25 * hour).jobs_deleted == 1
        assert client.get(f"/jobs/{before}").status_code == 404

        monkeypatch.setattr(retention, "WAITING_KEPT_FROM", utc_today())
        assert "do not run while the document waits" in html_text(client.get("/privacy").text)
        # A part chosen on that day can be of a file uploaded the day before, so it is as before.
        part = job_id_from(upload(client, make_pdf(1, "part")))
        with session_scope(env.ctx.factory) as session:
            session.get(Job, part).part_group = "g" * 32
        purge_expired(env.ctx.factory, db.utcnow() + 23 * hour)
        assert purge_expired(env.ctx.factory, db.utcnow() + 25 * hour).jobs_deleted == 1
        first, second = (job_id_from(upload(client, make_pdf(1, n))) for n in ("1", "2"))
        start = db.utcnow()
        assert "if it is not converted by then" in client.get(f"/jobs/{first}").text
        for hours in range(20, 81, 20):
            assert purge_expired(env.ctx.factory, start + hours * hour).jobs_deleted == 0
        assert env.worker(clock=lambda: start + 90 * hour).run_once() == first
        for hours in (100, 113):
            assert purge_expired(env.ctx.factory, start + hours * hour).jobs_deleted == 0
        assert purge_expired(env.ctx.factory, start + 115 * hour).jobs_deleted == 1
        for hours in (130, 150, 167):
            assert purge_expired(env.ctx.factory, start + hours * hour).jobs_deleted == 0
            assert env.job(second).status == "queued"
        assert purge_expired(env.ctx.factory, start + 169 * hour).jobs_deleted == 1


@pytest.mark.parametrize(
    "limits, email, spent, starts",
    [
        pytest.param({}, BOB, 0.0, True, id="room for both"),
        pytest.param({}, BOB, 9.4, True, id="late in the day"),
        pytest.param({}, BOB, 9.6, False, id="the day"),
        # The document's own cap, not a dear page, bounds what it can need.
        pytest.param({"max_usd_per_page": 0.15}, BOB, 9.6, True, id="the day, a low job cap"),
        pytest.param({}, "carol@example.org", 3.6, False, id="the pool"),
        pytest.param({}, ALICE, 0.0, True, id="one account's own files"),
        pytest.param(
            {"open_tier_user_daily_spend_cap_usd": 0.4}, ALICE, 0.0, False, id="its share"
        ),
    ],
)
def test_a_document_starts_beside_another_only_when_the_money_for_both_is_free(
    tmp_path, limits, email, spent, starts
):
    """`spent` today of $10, of which new accounts may use $4 and one of them $1. One that does
    not fit stays queued, and starts under today's rule when nothing else converts."""
    env = make_env(
        tmp_path,
        daily_spend_cap_usd=10.0,
        open_tier_daily_spend_cap_usd=4.0,
        **limits,
    )
    with env.running() as client:
        env.allow(BOB)
        login(client, ALICE)
        first = job_id_from(upload(client, make_pdf(1)))
        other = env.client()
        login(other, email)
        second = job_id_from(upload(other, make_pdf(1, "Optics")))
        spend_pool(env, **{"daily_spent" if email == BOB else "spent": spent})
        worker = env.worker()
        claim = worker.claim()
        assert claim is not None and claim.job_id == first
        beside = env.worker().claim()
        assert (beside is not None) is starts
        if not starts:
            assert env.job(second).status == "queued"
            env.finish(first)
            beside = env.worker().claim()
        assert beside is not None and beside.job_id == second


def test_a_new_account_is_told_what_its_money_covers_and_an_invited_one_is_not(tmp_path):
    """The money runs out long before the page limit, so it is said first and falls as it is
    spent, and a document it does not cover says so while it waits."""

    def covered(client, path: str) -> int:
        found = re.search(r"about (\d+) more pages? today", client.get(path).text)
        assert found, path
        return int(found[1])

    env = make_env(tmp_path, max_pages_per_job=50)
    with env.running() as client:
        login(client, ALICE)
        whole = covered(client, "/app")
        assert 0 < whole < env.ctx.settings.open_tier_daily_page_quota
        assert covered(client, "/account") == whole
        fits = job_id_from(upload(client, make_pdf(1)))
        assert 'id="part-read-note"' not in client.get(f"/jobs/{fits}").text
        with session_scope(env.ctx.factory) as session:
            session.get(QuotaDay, (env.job(fits).user_id, utc_today())).spent_usd = 0.5
        assert covered(client, "/app") < whole
        long = job_id_from(upload(client, make_pdf(whole)))
        page = client.get(f"/jobs/{long}").text
        assert 'id="part-read-note"' in page
        assert "even if it is still waiting" not in page  # it starts in its turn, today
        with session_scope(env.ctx.factory) as session:  # waiting again, some of it read before
            session.get(Job, long).model_calls = 3
        assert 'id="part-read-note"' not in client.get(f"/jobs/{long}").text
        env.allow(BOB)
        invited = env.client()
        login(invited, BOB)
        assert "can be read today" not in invited.get("/app").text


def test_a_review_read_for_a_new_account_draws_on_the_pool(tmp_path):
    env = make_env(tmp_path, open_tier_daily_rereads=10)
    env.converter.output = review_output()
    with env.running() as client:
        env.browser = client
        login(client, ALICE)
        env.job_id = job_id_from(upload(client, review_pdf()))
        env.run_worker()
        env.ctx.client_factory = lambda settings, budget: FakeVisionClient(
            budget=budget,
            defaults={"equation": {"is_equation": True, "latex": "x^2", "confidence": 0.99}},
        )
        before = env.ctx.guard.snapshot().open_spent_usd
        marked = mark_region(env)
        assert marked.status_code == 303
        assert env.ctx.guard.snapshot().open_spent_usd > before

        spend_pool(env, spent=1.0)
        refused = mark_region(env, {"left": "10", "top": "20", "right": "50", "bottom": "35"})
        assert refused.status_code == 422
        text = " ".join(refused.text.split())
        assert reread.OPEN_POOL_REFUSAL in text.replace("&#39;", "'")


def mark_region(env, box=None):
    box = box or {"left": "10", "top": "55", "right": "50", "bottom": "70"}
    path = f"/jobs/{env.job_id}/review"
    version = str(env.job(env.job_id).result_version or 0)
    data = {"csrf_token": token(env.browser, path), "version": version, "kind": "equation"}
    return env.browser.post(f"/jobs/{env.job_id}/pages/1/add", data=data | box)


def test_a_conversion_for_a_new_account_reserves_in_the_pool_and_an_invited_one_does_not(tmp_path):
    env = make_env(tmp_path)
    with env.running() as client:
        env.allow(BOB)
        login(client, ALICE)
        upload(client, make_pdf(1))
        invited_client = env.client()
        login(invited_client, BOB)
        upload(invited_client, make_pdf(1))
        worker = env.worker()
        seen: dict[str, float] = {}

        def convert(pdf, *, settings, client, **kwargs):
            reservation = client.budget.reserve(0.1)  # what every model call does first
            seen[str(len(seen))] = env.ctx.guard.snapshot().open_held_usd
            client.budget.settle(reservation, 0.05)
            return env.converter.output.model_copy(deep=True)

        worker.converter = convert
        worker.client_factory = lambda settings, budget: FakeVisionClient(budget=budget)
        assert worker.run_once() and worker.run_once()
        # The first job is ALICE's (queued first): 0.1 was held in the pool; BOB's held none.
        assert seen == {"0": pytest.approx(0.1), "1": pytest.approx(0.0)}
        snapshot = env.ctx.guard.snapshot()
        assert snapshot.open_spent_usd == pytest.approx(0.05)
        assert snapshot.spent_usd == pytest.approx(0.1)

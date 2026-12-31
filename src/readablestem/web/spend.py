"""Database-backed daily spend cap: `core.budget.SpendGuard` over the `spend_days` table.

Every model call reserves its worst-case cost first. With several workers (threads or
service instances) the check and the hold must be one atomic step, so `reserve` is a
single conditional UPDATE:

    UPDATE spend_days SET held_usd = held_usd + :a
    WHERE day = :d AND spent_usd + held_usd + :a <= :cap

If no row matched, the cap would be exceeded and `BudgetExceeded("daily")` is raised.
Postgres re-checks the WHERE clause against the newest row version when two UPDATEs
collide, and SQLite serialises writers, so concurrent reservations never overshoot.

A process that dies between reserve and settle must not leave its hold in place until the
UTC day ends: a few crashes would close the day on money nobody spent. Every hold is also a
row of `spend_holds`, written in the transaction that makes the hold and deleted by the
settlement that releases it (so a hold is released once, however many settle or release it).
`release_holds` gives back the holds of job attempts whose lease ran out or whose process is
gone, and of any hold older than a job can run; the worker calls it when a lease expires and at
start-up. A hold with no attempt (made by a 0.5.26 attempt before the column existed, or by a
re-read, which has no job attempt) is matched by no attempt and is given back by its age only:
after a deploy that kills such an attempt it holds the day's cap until the longest a job can
run, two leases and a grace have passed. A released hold counts no spend (the call that made
it may have been billed; the provider's own monthly limit is what covers that).

**The open pool.** Jobs of open-tier accounts (`web.access`) also draw on a pool of their
own, `open_cap_usd` (`OPEN_TIER_DAILY_SPEND_CAP_USD`), kept in two more columns of the same
row. A reservation for the pool is still one UPDATE, with one more condition and one more
column to change:

    UPDATE spend_days SET held_usd = held_usd + :a, open_held_usd = open_held_usd + :a
    WHERE day = :d AND spent_usd + held_usd + :a <= :cap
      AND open_spent_usd + open_held_usd + :a <= :open_cap

It must fit both: the pool is a share of the day's cap, not extra money, so the total can
never pass `cap_usd` and strangers can never take more than the pool from the instructors'
budget. Settling changes the totals and the pool's columns in the same statement, and a
reservation remembers its pool, so a call that straddles midnight or is settled through
another view releases the right numbers. The pool's refusal is a `PoolExhausted`, which is
a `BudgetExceeded("daily")` to everything that handles one (a job stopped by it is stopped
for the day, like any other daily stop).

**One person's share.** A new account may use at most `open_user_cap_usd`
(`OPEN_TIER_USER_DAILY_SPEND_CAP_USD`) of the pool a day: what its jobs spent today
(`quota_days.spent_usd`) and hold now (`spend_holds`). It is read after the UPDATE above, in the
same transaction: that UPDATE holds the day's row until the commit, so reservations are checked
one at a time and see each other's holds. Over it, the transaction is undone (`PersonExhausted`).

`largest_reservation_usd(settings)` is the threshold below which the day counts as spent:
uploads are refused and the worker stops claiming jobs once less than that is left,
because no element could be converted with it. `conversion_headroom_usd(settings)` is that
threshold, except that offline replay (nothing is billed) needs none.
"""

from __future__ import annotations

import threading
import uuid
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Any

from sqlalchemy import ColumnElement, Select, and_, case, delete, func, or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from readablestem.config import Settings
from readablestem.core.budget import BudgetExceeded, Reservation, SpendGuard
from readablestem.web.access import OPEN, POOL_OPEN
from readablestem.web.database import insert_ignore, rowcount, utc_today
from readablestem.web.db import (
    QuotaDay,
    SpendDay,
    SpendHold,
    User,
    read_scope,
    session_scope,
    utcnow,
    write_through,
)

# Float sums of many small costs drift by ~1e-16; this keeps an exact fit under the cap.
_EPSILON = 1e-9


class PoolExhausted(BudgetExceeded):
    """The open-tier pool has no room for the reservation (the day's cap might have).
    Scope "daily", so every handler of a daily stop treats it as one; `pool` says which."""

    def __init__(self, cap_usd: float | None, *, held: bool = False) -> None:
        cap = "" if cap_usd is None else f" ${cap_usd:.2f}"
        super().__init__("daily", f"open-tier daily spend cap{cap} reached", held=held)
        self.pool = POOL_OPEN


class PersonExhausted(BudgetExceeded):
    """This new account has used its own share of the pool for today (the pool and the day's
    cap have room). A scope of its own, so what a stopped document says names the account's limit
    and not the service's."""

    def __init__(self, cap_usd: float, *, held: bool = False) -> None:
        said = f"daily spend cap ${cap_usd:.2f} of a new account reached"
        super().__init__("daily_share", said, held=held)


@dataclass(frozen=True)
class SpendSnapshot:
    day: date
    spent_usd: float
    held_usd: float
    cap_usd: float | None
    # The open-tier pool: the part of spent and held that belongs to open-tier jobs.
    open_spent_usd: float = 0.0
    open_held_usd: float = 0.0
    open_cap_usd: float | None = None

    @property
    def remaining_usd(self) -> float | None:
        if self.cap_usd is None:
            return None
        return max(0.0, self.cap_usd - self.spent_usd - self.held_usd)

    @property
    def open_remaining_usd(self) -> float | None:
        """What is left in the open-tier pool alone (None: the pool has no cap)."""
        if self.open_cap_usd is None:
            return None
        return max(0.0, self.open_cap_usd - self.open_spent_usd - self.open_held_usd)

    def remaining_for(self, pool: str | None) -> float | None:
        """What a job drawing on `pool` can still use: the smaller of the day's remainder
        and, for the open pool, the pool's. None when nothing limits it."""
        left = [
            x
            for x in (self.remaining_usd, self.open_remaining_usd if pool == POOL_OPEN else None)
            if x is not None
        ]
        return min(left) if left else None


@dataclass(frozen=True)
class Need:
    """What one document may still take today, with what its calls hold now counted as unspent."""

    user_id: str
    pool: str | None
    most_usd: float  # its own cap leaves it this much, whatever it does
    pages_usd: float  # its pages at a dear page's price, and one call's hold
    held_usd: float = 0.0  # what its calls in flight hold now


def _together(needs: Sequence[Need]) -> float:
    """What must be free for documents that convert side by side, so that what one spends takes
    nothing another needs: each one's pages and one hold, never more than its own cap allows it.
    What their calls hold at one moment may be more: a call that does not fit for that alone waits
    until some of them settle (`core.budget.JobBudget.waits_for_others`)."""
    return sum(min(n.most_usd, n.pages_usd) for n in needs)


class DbSpendGuard:
    """Global daily cap shared by every worker that talks to the same database.

    `cap_usd=None` (local development without a cap) records spend but never refuses.
    `open_cap_usd` is the open-tier pool inside the cap (see the module docstring); None
    records the pool's spend but never refuses on it. `reserve(..., pool="open")` or
    `pooled("open")` is how a job of an open-tier account draws on it. `open_user_cap_usd` is
    the most one such account may use of it a day (None: no limit of its own).
    """

    def __init__(
        self,
        factory: sessionmaker[Session],
        cap_usd: float | None,
        *,
        open_cap_usd: float | None = None,
        open_user_cap_usd: float | None = None,
        clock: Callable[[], datetime] = utcnow,
    ) -> None:
        self.factory = factory
        self.cap_usd = cap_usd
        self.open_cap_usd = open_cap_usd
        self.open_user_cap_usd = open_user_cap_usd
        self._clock = clock
        # Reservation id -> (day, in the open pool): what this process made. The books are
        # `spend_holds`; this only tells a settlement whose row was already released (a hold
        # given back after a lease ran out) which columns the spend belongs in.
        self._holds: dict[str, tuple[date, bool, str | None]] = {}
        self._lock = threading.Lock()

    def _today(self) -> date:
        return utc_today(self._clock())

    @staticmethod
    def _ensure_day(session: Session, day: date) -> None:
        insert_ignore(
            session,
            SpendDay,
            {
                "day": day,
                "spent_usd": 0.0,
                "held_usd": 0.0,
                "open_spent_usd": 0.0,
                "open_held_usd": 0.0,
            },
        )

    def pooled(self, pool: str | None) -> SpendGuard:
        """This guard for jobs that draw on `pool` (None: the day's cap alone). What
        `core.budget.JobBudget` is given, so the budget code needs to know nothing of pools."""
        return self if pool is None else _PooledGuard(self, pool)

    def scoped(
        self,
        pool: str | None,
        job_id: str | None,
        user_id: str | None = None,
        attempt: int | None = None,
    ) -> SpendGuard:
        """`pooled`, and every hold made through it is recorded against `job_id` and its
        `attempt`, so `release_holds(attempts=...)` can give back what that attempt held and
        nothing of a later one's, and against `user_id`, the job's owner, whose
        `quota_days.spent_usd` its settlements add to."""
        if pool is None and job_id is None and user_id is None and attempt is None:
            return self
        return _PooledGuard(self, pool, job_id, user_id, attempt)

    def reserve(
        self,
        amount_usd: float,
        *,
        pool: str | None = None,
        job_id: str | None = None,
        user_id: str | None = None,
        attempt: int | None = None,
    ) -> Reservation:
        """One conditional UPDATE. A refusal by the cap and a missing row look the same to
        it, so when it changes nothing the day's row is made if missing (an insert that does
        nothing when the row exists) and the UPDATE runs once more; only then is it a
        refusal. The extra statements run only on a refusal or the first hold of a day. A refusal
        says whether it is for what calls in flight hold alone (`BudgetExceeded.held`).

        No per-process "row exists" cache decides this: another transaction's new row is
        invisible until it commits, so trusting such a cache refused holds there was room
        for when many started at once (20 threads got 61 of 100).

        With `pool="open"` the same UPDATE also needs room in the open pool and holds there
        too. A refusal is `PoolExhausted` when the day's cap alone would have allowed it,
        else the usual daily refusal. A hold that fits both and takes its owner `user_id` past
        a new account's own share is undone (`PersonExhausted`)."""
        if amount_usd < 0:
            raise ValueError("reservation must be >= 0")
        if pool not in (None, POOL_OPEN):
            raise ValueError(f"unknown spend pool {pool!r}")
        in_pool = pool == POOL_OPEN
        day = self._today()
        values: dict[str, Any] = {"held_usd": SpendDay.held_usd + amount_usd}
        if in_pool:
            values["open_held_usd"] = SpendDay.open_held_usd + amount_usd
        stmt = (
            update(SpendDay)
            .where(SpendDay.day == day)
            .values(**values)
            .execution_options(synchronize_session=False)
        )
        if self.cap_usd is not None:
            stmt = stmt.where(
                SpendDay.spent_usd + SpendDay.held_usd + amount_usd <= self.cap_usd + _EPSILON
            )
        if in_pool and self.open_cap_usd is not None:
            stmt = stmt.where(
                SpendDay.open_spent_usd + SpendDay.open_held_usd + amount_usd
                <= self.open_cap_usd + _EPSILON
            )
        reservation = Reservation(uuid.uuid4().hex, amount_usd)

        def hold(session: Session, maybe_saved: bool) -> None:
            if maybe_saved:
                # That commit may still be running: the day's row is free once it is over.
                session.execute(select(SpendDay.day).where(SpendDay.day == day).with_for_update())
                if session.get(SpendHold, reservation.id) is not None:
                    return
            held = rowcount(session.execute(stmt)) == 1
            if not held:
                self._ensure_day(session, day)
                held = rowcount(session.execute(stmt)) == 1
            if not held:
                fits = self._fits_the_spent(session, day, amount_usd, in_pool, user_id)
                if in_pool and self._pool_is_the_limit(session, day, amount_usd):
                    raise PoolExhausted(self.open_cap_usd, held=fits)
                said = f"daily spend cap ${self.cap_usd:.2f} reached"
                raise BudgetExceeded("daily", said, held=fits)
            if in_pool and user_id is not None and self.open_user_cap_usd is not None:
                spent, on_hold = self._used_by(session, user_id, day)
                if spent + on_hold + amount_usd > self.open_user_cap_usd + _EPSILON:
                    fits = spent + amount_usd <= self.open_user_cap_usd + _EPSILON
                    raise PersonExhausted(self.open_user_cap_usd, held=fits)
            # The hold and its record are one transaction: neither exists without the other.
            session.add(
                SpendHold(
                    id=reservation.id,
                    day=day,
                    amount_usd=amount_usd,
                    in_pool=in_pool,
                    job_id=job_id,
                    attempt=attempt,
                    user_id=user_id,
                    created_at=self._clock(),
                )
            )

        write_through(self.factory, hold)
        with self._lock:
            self._holds[reservation.id] = (day, in_pool, user_id)
        return reservation

    @staticmethod
    def _used_by(session: Session, user_id: str, day: date) -> tuple[float, float]:
        """What `user_id`'s jobs spent on `day`, and what they hold now (one statement, so a
        settlement that moves an amount from one to the other is seen whole)."""
        spent = (
            select(QuotaDay.spent_usd)
            .where(QuotaDay.user_id == user_id, QuotaDay.day == day)
            .scalar_subquery()
        )
        held = (
            select(func.sum(SpendHold.amount_usd))
            .where(SpendHold.user_id == user_id, SpendHold.day == day)
            .scalar_subquery()
        )
        row = session.execute(select(func.coalesce(spent, 0.0), func.coalesce(held, 0.0))).one()
        return float(row[0]), float(row[1])

    def person_can_start(self, headroom_usd: float) -> ColumnElement[bool]:
        """For a query that joins `User`: the job's owner is not a new account that has
        `used_share`. Its queued jobs wait for the next day."""
        if self.open_user_cap_usd is None:
            return User.id.is_not(None)
        used_up = self._share_used(self.open_user_cap_usd - headroom_usd)
        return or_(User.access_tier != OPEN, ~used_up.where(QuotaDay.user_id == User.id).exists())

    def used_share(self, user_id: str, headroom_usd: float, held: Session | None = None) -> bool:
        """Has the new account `user_id` spent so much today that less than `headroom_usd` of its
        share is left? What its calls hold does not count: most of a hold comes back. `held`: as
        `snapshot` takes it."""
        if self.open_user_cap_usd is None:
            return False
        used_up = self._share_used(self.open_user_cap_usd - headroom_usd)
        with read_scope(self.factory, held) as session:
            return session.scalar(used_up.where(QuotaDay.user_id == user_id)) is not None

    def _share_used(self, spent_usd: float) -> Select[str]:
        """The accounts whose jobs have spent `spent_usd` or more today."""
        return select(QuotaDay.user_id).where(
            QuotaDay.day == self._today(), QuotaDay.spent_usd >= spent_usd
        )

    def _pool_is_the_limit(self, session: Session, day: date, amount_usd: float) -> bool:
        """After a refusal for the pool: would the day's cap alone have allowed it? (Read
        in the refusing transaction, only to word the refusal: it decides nothing.)"""
        if self.cap_usd is None:
            return True
        row = session.execute(
            select(SpendDay.spent_usd, SpendDay.held_usd).where(SpendDay.day == day)
        ).first()
        committed = float(row[0]) + float(row[1]) if row else 0.0
        return committed + amount_usd <= self.cap_usd + _EPSILON

    def _fits_the_spent(
        self, session: Session, day: date, amount_usd: float, in_pool: bool, user_id: str | None
    ) -> bool:
        """After a refusal: would every limit have allowed it, had nothing been on hold?"""
        row = session.execute(
            select(SpendDay.spent_usd, SpendDay.open_spent_usd).where(SpendDay.day == day)
        ).one()
        limits = [(self.cap_usd, float(row[0]))]
        if in_pool:
            limits.append((self.open_cap_usd, float(row[1])))
        if in_pool and user_id is not None:
            limits.append((self.open_user_cap_usd, self._used_by(session, user_id, day)[0]))
        return all(cap is None or spent + amount_usd <= cap + _EPSILON for cap, spent in limits)

    def settle(self, reservation: Reservation, actual_usd: float) -> None:
        """Replace the hold with the actual cost. The hold's record is deleted first and only
        the settlement that deleted it releases the amount, so a hold that was already given
        back (`release_holds`) is not given back twice: the spend is still counted."""
        spent = max(0.0, actual_usd)
        with self._lock:
            hint = self._holds.pop(reservation.id, None)
        removed = False  # a try before this one deleted the hold, if its commit was saved

        def replace(session: Session, maybe_saved: bool) -> None:
            nonlocal removed
            row = session.execute(
                select(
                    SpendHold.day, SpendHold.in_pool, SpendHold.amount_usd, SpendHold.user_id
                ).where(SpendHold.id == reservation.id)
            ).first()
            won = row is not None and (
                rowcount(
                    session.execute(
                        delete(SpendHold)
                        .where(SpendHold.id == reservation.id)
                        .execution_options(synchronize_session=False)
                    )
                )
                == 1
            )
            if not won and maybe_saved and removed:
                return  # it was saved, before the look above or while the delete waited for it
            removed = won
            if won and row is not None:
                day, in_pool, release = row.day, bool(row.in_pool), float(row.amount_usd)
                user_id = row.user_id
            else:  # released already, or not ours: the spend still counts, nothing is released
                day, in_pool, user_id = hint if hint is not None else (self._today(), False, None)
                release = 0.0
            held_after = SpendDay.held_usd - release
            values: dict[str, Any] = {
                "held_usd": case((held_after < 0, 0.0), else_=held_after),
                "spent_usd": SpendDay.spent_usd + spent,
            }
            if in_pool:
                open_held_after = SpendDay.open_held_usd - release
                values["open_held_usd"] = case((open_held_after < 0, 0.0), else_=open_held_after)
                values["open_spent_usd"] = SpendDay.open_spent_usd + spent
            stmt = (
                update(SpendDay)
                .where(SpendDay.day == day)
                .values(**values)
                .execution_options(synchronize_session=False)
            )
            # The day's row exists: the reservation made it. Only a settlement of a hold this
            # database never saw can find none, and then it is made first.
            if rowcount(session.execute(stmt)) != 1:
                self._ensure_day(session, day)
                session.execute(stmt)
            if user_id is not None and spent > 0:
                self._add_to_user(session, user_id, day, spent)

        write_through(self.factory, replace)

    @staticmethod
    def _add_to_user(session: Session, user_id: str, day: date, spent: float) -> None:
        """Add `spent` to the owner's `quota_days.spent_usd` for `day`: what that person's jobs
        cost, kept as long as the row. An owner erased while the call ran has no user row for
        the row to point at: the spend then counts in the day's total only."""
        try:
            with session.begin_nested():
                insert_ignore(session, QuotaDay, {"user_id": user_id, "day": day, "pages": 0})
                session.execute(
                    update(QuotaDay)
                    .where(QuotaDay.user_id == user_id, QuotaDay.day == day)
                    .values(spent_usd=QuotaDay.spent_usd + spent)
                    .execution_options(synchronize_session=False)
                )
        except IntegrityError:
            return

    def release_holds(
        self,
        *,
        attempts: Mapping[str, int] | None = None,
        older_than_s: float | None = None,
    ) -> tuple[int, float]:
        """Give back holds nobody will settle: those of the attempts in `attempts` (job id ->
        attempt number; that attempt died or overran its lease) and/or older than
        `older_than_s` seconds (a job cannot run that long). Only the named attempt's holds go:
        a later attempt of the same job, already running, keeps its own, and a hold with no
        attempt is released by `older_than_s` alone. Returns (holds
        released, dollars). No spend is counted. Safe against a live settlement of the same
        hold: whoever deletes the record releases it."""
        conditions = []
        if attempts is not None:
            if not attempts:
                return 0, 0.0
            conditions.extend(
                and_(SpendHold.job_id == job_id, SpendHold.attempt == attempt)
                for job_id, attempt in attempts.items()
            )
        if older_than_s is not None:
            conditions.append(
                SpendHold.created_at < self._clock() - timedelta(seconds=older_than_s)
            )
        if not conditions:
            raise ValueError("release_holds needs attempts or older_than_s")
        released, dollars = 0, 0.0
        with session_scope(self.factory) as session:
            rows = session.execute(
                select(SpendHold.id, SpendHold.day, SpendHold.in_pool, SpendHold.amount_usd).where(
                    or_(*conditions)
                )
            ).all()
            totals: dict[date, list[float]] = {}
            for row in rows:
                gone = session.execute(
                    delete(SpendHold)
                    .where(SpendHold.id == row.id)
                    .execution_options(synchronize_session=False)
                )
                if rowcount(gone) != 1:
                    continue
                total = totals.setdefault(row.day, [0.0, 0.0])
                total[0] += float(row.amount_usd)
                if row.in_pool:
                    total[1] += float(row.amount_usd)
                released += 1
                dollars += float(row.amount_usd)
            for day, (held, open_held) in totals.items():
                held_after = SpendDay.held_usd - held
                open_after = SpendDay.open_held_usd - open_held
                session.execute(
                    update(SpendDay)
                    .where(SpendDay.day == day)
                    .values(
                        held_usd=case((held_after < 0, 0.0), else_=held_after),
                        open_held_usd=case((open_after < 0, 0.0), else_=open_after),
                    )
                    .execution_options(synchronize_session=False)
                )
        return released, dollars

    def short_of(
        self,
        session: Session,
        books: SpendSnapshot,
        need: Need,
        others: Sequence[Need],
    ) -> str | None:
        """Which of the limits `need` shares with `others` could not hold them all: "day", "pool",
        "person" (its owner's own share) or None. A limit it shares with none of them binds it as
        it would alone, so it is not asked here. `books`: `snapshot(session)`, read by the
        caller in the transaction that claims the document."""

        def short(cap: float | None, spent: float, held: float, sharing: list[Need]) -> bool:
            if cap is None or not sharing:
                return False
            # (what these documents hold is inside their needs; the rest is a re-read's, say)
            foreign = max(0.0, held - sum(n.held_usd for n in sharing))
            return cap - spent - foreign < _together([*sharing, need]) - _EPSILON

        if short(books.cap_usd, books.spent_usd, books.held_usd, list(others)):
            return "day"
        if need.pool != POOL_OPEN:
            return None
        pooled = [n for n in others if n.pool == POOL_OPEN]
        if short(books.open_cap_usd, books.open_spent_usd, books.open_held_usd, pooled):
            return "pool"
        own = [n for n in pooled if n.user_id == need.user_id]
        if own and self.open_user_cap_usd is not None:
            used = self._used_by(session, need.user_id, books.day)
            if short(self.open_user_cap_usd, *used, own):
                return "person"
        return None

    def snapshot(self, held: Session | None = None) -> SpendSnapshot:
        """Today's money. `held`: the session the caller has open, if it has one (`db.read_scope`).
        Only reads take one: a reservation and its settlement commit on their own."""
        day = self._today()
        with read_scope(self.factory, held) as session:
            row = session.execute(
                select(
                    SpendDay.spent_usd,
                    SpendDay.held_usd,
                    SpendDay.open_spent_usd,
                    SpendDay.open_held_usd,
                ).where(SpendDay.day == day)
            ).first()
        spent, on_hold, open_spent, open_held = (
            (float(row[0]), float(row[1]), float(row[2]), float(row[3]))
            if row
            else (0.0, 0.0, 0.0, 0.0)
        )
        return SpendSnapshot(
            day=day,
            spent_usd=spent,
            held_usd=on_hold,
            cap_usd=self.cap_usd,
            open_spent_usd=open_spent,
            open_held_usd=open_held,
            open_cap_usd=self.open_cap_usd,
        )

    def spent_usd(self) -> float:
        return self.snapshot().spent_usd

    def cap_reached(self, headroom_usd: float = 0.0, *, pool: str | None = None) -> bool:
        """True when not even `headroom_usd` (e.g. one cheap model call) fits today, for a
        job drawing on `pool` (the open pool is also bounded by the day's cap)."""
        remaining = self.snapshot().remaining_for(pool)
        return remaining is not None and remaining <= headroom_usd


class _PooledGuard:
    """A `DbSpendGuard` seen by the jobs of one pool and/or one job: `reserve` holds in that
    pool too and records the hold against that job."""

    def __init__(
        self,
        guard: DbSpendGuard,
        pool: str | None,
        job_id: str | None = None,
        user_id: str | None = None,
        attempt: int | None = None,
    ) -> None:
        self._guard = guard
        self.pool = pool
        self.job_id = job_id
        self.user_id = user_id
        self.attempt = attempt

    def reserve(self, amount_usd: float) -> Reservation:
        return self._guard.reserve(
            amount_usd,
            pool=self.pool,
            job_id=self.job_id,
            user_id=self.user_id,
            attempt=self.attempt,
        )

    def settle(self, reservation: Reservation, actual_usd: float) -> None:
        self._guard.settle(reservation, actual_usd)

    def spent_usd(self) -> float:
        return self._guard.spent_usd()

    def snapshot(self) -> SpendSnapshot:
        return self._guard.snapshot()

    def cap_reached(self, headroom_usd: float = 0.0) -> bool:
        return self._guard.cap_reached(headroom_usd, pool=self.pool)


def largest_reservation_usd(settings: Settings) -> float:
    """Worst-case cost of the largest single model call the pipeline reserves.

    That is a crop plus its fenced neighbouring text, at the larger output limit of the
    two steps, on the dearer model (`ops.limits.largest_reservation_usd`, without the
    optional steps: about $0.11 on claude-opus-5-6 at 2026-10 prices). With less than this left
    under the daily cap the first reservation
    of a typical document fails, so admitting an upload, or claiming a job, would only
    produce a document with everything flagged "not converted".
    """
    from readablestem.ops.limits import largest_reservation_usd as largest

    return largest(settings, optional_steps=False)


def conversion_headroom_usd(settings: Settings) -> float:
    """What must be left under the daily cap for a conversion to start: one largest
    reservation, except when no call can be billed. Offline replay (`MODEL_ANSWERS_FILE`
    with `MODEL_ANSWERS_OFFLINE`) answers from a file and never reserves, and the offline
    fake client is not billed, so a small cap must not turn their uploads away."""
    if settings.fake_models or (settings.model_answers_file and settings.model_answers_offline):
        return 0.0
    return largest_reservation_usd(settings)

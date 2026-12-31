"""Spend control: every model call reserves its worst-case cost before it is sent.

Three layers, all enforced before a request leaves the machine:

1. `SpendGuard` - the global daily cap. The web app uses a Postgres-backed guard (one row
   per UTC day, conditional UPDATE, so concurrent workers cannot overshoot). CLI runs use
   `InMemorySpendGuard` with an explicit `--max-usd`.
2. `JobBudget` - per-document caps on dollars and number of calls.
3. The provider's own monthly limit (set in its dashboard; documented in
   docs/deploy-railway.md). Only that one survives a bug in this code.

Flow for one call: `reservation = budget.reserve(estimate)` -> call the model ->
`budget.settle(reservation, actual_cost)`. If the call raises, `settle(reservation, 0)`
releases the hold (the provider may still bill a failed call; the estimate is an upper
bound, so settling at the real usage when it is known is preferred).
"""

from __future__ import annotations

import math
import threading
import time
import uuid
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Protocol

# How long a refused reservation waits for one call in flight to settle (a model call ends,
# at the latest, with the provider's timeout), and the refusals that a settlement can undo:
# the job's dollar cap and the day's. A call cap is not one.
SETTLE_WAIT_S = 120.0
# A refused reservation asks again after each settlement while the job still has holds open, for
# at most this many `SETTLE_WAIT_S` in all. One wait covers every call that was in flight when it
# began (each ends within the provider's timeout); the extra rounds cover calls that start and
# hold again while it waits. The total is the longest a reservation can stand still: the loop
# also ends at the first refusal with no hold of the job open and none settled during it, so it can
# never wait on nothing. It is also the longest a reservation queued behind a waiting one stands
# still (`JobBudget.reserve`).
SETTLE_WAIT_ROUNDS = 3
_SETTLING_HELPS = frozenset({"job_usd", "daily", "daily_share"})
# How often a reservation asks again while only the holds of other documents are in its way
# (`JobBudget.waits_for_others`): nothing here tells it that one of those settled.
OTHERS_POLL_S = 0.5
# A model call is not begun with less than this left of the job's time (`JobBudget.calls_until`):
# it would be stopped before its answer is whole, and paid for.
LEAST_CALL_S = 30.0


class BudgetExceeded(RuntimeError):
    """A cap would be exceeded. `scope` is "daily", "daily_share" (the web app's share of the day
    for one new account), "job_usd" or "job_calls". `held`: what is spent leaves room, and only
    what calls in flight hold is in the way, whichever document they are of."""

    def __init__(self, scope: str, message: str, *, held: bool = False) -> None:
        super().__init__(message)
        self.scope = scope
        self.held = held


@dataclass(frozen=True)
class Reservation:
    id: str
    amount_usd: float


class SpendGuard(Protocol):
    def reserve(self, amount_usd: float) -> Reservation:
        """Hold `amount_usd` against the cap or raise BudgetExceeded."""
        ...

    def settle(self, reservation: Reservation, actual_usd: float) -> None:
        """Replace the hold with the actual cost (0 releases it)."""
        ...

    def spent_usd(self) -> float:
        """Settled spend in the current period (excludes open holds)."""
        ...


@dataclass
class InMemorySpendGuard:
    """Process-local guard for CLI runs and tests. Thread-safe."""

    cap_usd: float
    _spent: float = 0.0
    _held: dict[str, float] = field(default_factory=dict)
    _lock: threading.Lock = field(default_factory=threading.Lock, repr=False)

    def reserve(self, amount_usd: float) -> Reservation:
        if amount_usd < 0:
            raise ValueError("reservation must be >= 0")
        with self._lock:
            committed = self._spent + sum(self._held.values())
            if committed + amount_usd > self.cap_usd + 1e-12:
                raise BudgetExceeded(
                    "daily",
                    f"spend cap ${self.cap_usd:.2f} reached "
                    f"(spent ${self._spent:.4f}, held ${sum(self._held.values()):.4f})",
                )
            res = Reservation(uuid.uuid4().hex, amount_usd)
            self._held[res.id] = amount_usd
            return res

    def settle(self, reservation: Reservation, actual_usd: float) -> None:
        with self._lock:
            self._held.pop(reservation.id, None)
            self._spent += max(0.0, actual_usd)

    def spent_usd(self) -> float:
        with self._lock:
            return self._spent


@dataclass
class JobBudget:
    """Per-job caps layered on top of a global `SpendGuard`."""

    guard: SpendGuard
    max_usd: float
    max_calls: int
    spent_usd: float = 0.0
    calls: int = 0
    # The job's time, in `time.monotonic` seconds. A request the provider does not answer is sent
    # again until `wait_until` at the latest (`models.base.next_send`); None: for about a minute
    # only, for a caller somebody waits for. No call begins or runs past `calls_until`.
    wait_until: float | None = None
    calls_until: float = math.inf
    # True once the job was stopped: a request waiting to be sent again does not wait on.
    stopped: Callable[[], bool] = field(default=lambda: False, repr=False)
    # A document that converts beside others waits for their holds as it does for its own. Not a
    # reading somebody waits for: it is refused, and the person is told.
    waits_for_others: bool = False
    _held: float = 0.0
    # Reservations made and not yet settled, and how many have been settled: what a refused
    # reservation waits on (`reserve`).
    _open: int = 0
    _settled: int = 0
    # The reservations of this job that are asking, in the order they came (`reserve`): the first
    # is the one that may take room, a refused one waits there for a settlement.
    _line: deque[object] = field(default_factory=deque, repr=False)
    _lock: threading.Condition = field(default_factory=threading.Condition, repr=False)

    def call_time_s(self) -> float:
        """The seconds left for a call of this job."""
        return self.calls_until - time.monotonic()

    def over(self) -> bool:
        """Nothing more is sent for this job: it was stopped, or its time is used up."""
        return self.stopped() or self.call_time_s() < LEAST_CALL_S

    def reserve(self, amount_usd: float) -> Reservation:
        """Hold `amount_usd` against the job's and the daily dollar caps, and one of the
        job's model calls. Raises BudgetExceeded.

        A dollar cap is never smaller than what is spent plus what the calls in flight hold,
        and a call refused for a dollar cap while others of this job are in flight is not
        yet over it: their holds are usually far above their cost. One rule for every such
        refusal: it is final only when none of the job's other holds is open and none settled while
        it was being refused. Otherwise it waits for a settlement (one that came during the refusal
        counts) and asks again, until the hold fits, the refusal is final, or
        `SETTLE_WAIT_ROUNDS` x `SETTLE_WAIT_S` have passed (a hold that never settles cannot
        stop a job from ending). With `waits_for_others` it waits in the same way, and as long at
        most, while the holds of other jobs alone are in its way (`BudgetExceeded.held`), but not
        once the job is over.

        Reservations are served in the order they ask: while a refused one waits, the others of
        the job queue behind it instead of taking the room that settles, so a large hold is not
        starved by the small ones that keep coming. A queued reservation waits at most until the
        one ahead is served or gives up, and never past the same total bound; the waiting one
        holds nothing while it waits, so a call that settles its hold before it asks again can
        never be waited on by the line. (So a caller must not keep holds while it
        asks for more: it would wait on its own.)"""
        deadline = time.monotonic() + SETTLE_WAIT_ROUNDS * SETTLE_WAIT_S
        place = object()
        with self._lock:
            self._line.append(place)
        try:
            with self._lock:  # my turn: first in line, or out of time (then one plain attempt)
                self._lock.wait_for(
                    lambda: self._line[0] is place, max(0.0, deadline - time.monotonic())
                )
            while True:
                with self._lock:
                    settled_before = self._settled
                try:
                    return self._reserve(amount_usd)
                except BudgetExceeded as exc:
                    if exc.scope not in _SETTLING_HELPS:
                        raise
                    others = self.waits_for_others and exc.held and not self.over()
                    with self._lock:
                        left = deadline - time.monotonic()
                        may_fit = self._open or self._settled > settled_before or others
                        if not may_fit or left <= 0:
                            raise
                        self._lock.wait_for(
                            lambda before=settled_before: self._settled > before,
                            min(OTHERS_POLL_S if others else SETTLE_WAIT_S, left),
                        )
        finally:
            with self._lock:
                self._line.remove(place)
                self._lock.notify_all()

    def _reserve(self, amount_usd: float) -> Reservation:
        """One attempt at `reserve`."""
        with self._lock:
            if self.calls + 1 > self.max_calls:
                raise BudgetExceeded("job_calls", f"document call cap {self.max_calls} reached")
            if self.spent_usd + self._held + amount_usd > self.max_usd + 1e-12:
                raise BudgetExceeded("job_usd", f"document spend cap ${self.max_usd:.2f} reached")
            reservation = self.guard.reserve(amount_usd)  # may raise "daily"
            self.calls += 1
            self._held += amount_usd
            self._open += 1
            return reservation

    def settle(
        self, reservation: Reservation, actual_usd: float, *, not_served: bool = False
    ) -> None:
        """Replace the hold with the actual cost. `not_served`: the provider did nothing for the
        send and bills nothing, so it was none of the job's calls (an outage would use them up)."""
        try:
            self.guard.settle(reservation, actual_usd)
        finally:
            # Last, so a call waiting on this settlement finds the day's books settled too.
            with self._lock:
                self._held = max(0.0, self._held - reservation.amount_usd)
                self.spent_usd += max(0.0, actual_usd)
                self._open = max(0, self._open - 1)
                self.calls -= not_served
                self._settled += 1
                self._lock.notify_all()

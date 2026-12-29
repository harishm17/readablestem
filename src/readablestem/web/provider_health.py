"""Is the model provider answering? (T3-1)

This module answers from what the worker already sees: the outcome of each request it
sends (`ModelCall.outcome`), kept for a few minutes in memory.

The service counts as **not answering** when at least `MIN_CALLS` requests were sent to one model
in the last `WINDOW_S` seconds and the most recent `MIN_CALLS` of them all ended in `api_error` or
`timeout` (one model can be down alone, and a document needs them all), or when the last request
of any was refused for the key or the account (`ModelCall.account_refused`: no credit, a key that
is not accepted), which no other request can get past. A refusal or an unusable answer is the
model's, not an outage, and a single failure among successes is noise. One success of that model
ends it at once.

A request waits for a service that is out (`models.base.next_send`), so in an outage none may end
for minutes. The service counts as not answering then too, once nothing was answered for
`DOWN_AFTER_S` while requests go on asking, and as **slow** (`is_slow`, said on the page of a
document being converted) after `SLOW_AFTER_S`.

While it is down the worker claims no new document (`Worker.provider_closed`): each would only end
unread. It asks the model that failed one tiny question a minute instead (`ask`), also while the
requests of a document wait, and the first answer ends the pause. So does a restart, and so do
`WINDOW_S` seconds in which nothing could be asked. While the question itself fails, the pause goes
on, and `/healthz/ops` says so. Per process; it holds only times and outcome words, nothing from a
document.

The converter reports each request's `ModelCall` (`convert_pdf(call_observer=)`, passed by
the worker, and by `web.reread` for an "Ask the model to read it again"); the public `/status`
page, the job page and `/healthz/ops` read `HEALTH`.
"""

from __future__ import annotations

import threading
import time
from collections import deque
from collections.abc import Callable
from datetime import UTC, datetime
from typing import TYPE_CHECKING

from readablestem.core.budget import JobBudget, SpendGuard
from readablestem.models.base import (
    OUTAGE_WAIT_S,
    VisionClient,
    VisionRequest,
    rate_gate,
)

if TYPE_CHECKING:
    from readablestem.config import Settings
    from readablestem.core.types import ModelCall

WINDOW_S = 600.0
MIN_CALLS = 5
KEEP = 50
SLOW_AFTER_S = 15.0
# Longer than a request that fails by its own fault is sent again, so that a page the service cannot
# read holds no other document back. One that alone is refused as in an outage does until the
# question (`ask`) is answered.
DOWN_AFTER_S = OUTAGE_WAIT_S + 30.0
FAILURES = frozenset({"api_error", "timeout"})
# Outcomes that say nothing about the service being up: the request was never sent, or
# the answer was the model's own (a refusal, unusable output).
IGNORED = frozenset({"budget_exceeded", "skipped"})


class ProviderHealth:
    def __init__(self, clock: Callable[[], float] = time.time) -> None:
        self._clock = clock
        self._lock = threading.Lock()
        self._calls: deque[tuple[float, bool, str]] = deque(maxlen=KEEP)
        self._account_refused = False  # by the last request
        self._next_ask = 0.0  # when the service, being down, may be asked again (`may_ask`)

    def record(self, call: ModelCall) -> None:
        """One request ended."""
        if call.outcome in IGNORED:
            return
        with self._lock:
            self._calls.append((self._clock(), call.outcome in FAILURES, call.model))
            self._account_refused = call.account_refused

    def _recent(self) -> list[tuple[float, bool, str]]:
        cutoff = self._clock() - WINDOW_S
        return [c for c in self._calls if c[0] >= cutoff]

    def _down(self, recent: list[tuple[float, bool, str]]) -> str | None:
        if self._account_refused and recent:
            return recent[-1][2]
        for model in dict.fromkeys(m for _, _, m in reversed(recent)):
            last = [failed for _, failed, m in recent if m == model][-MIN_CALLS:]
            if len(last) == MIN_CALLS and all(last):
                return model
        return None

    def down_model(self) -> str | None:
        """The model that does not answer, None while they all do."""
        with self._lock:
            return self._down(self._recent())

    def is_down(self) -> bool:
        return self.down_model() is not None or rate_gate().failing_for() >= DOWN_AFTER_S

    def is_slow(self) -> bool:
        """Down, or not answering the requests that wait for it now."""
        return self.is_down() or rate_gate().failing_for() >= SLOW_AFTER_S

    def observed(self) -> tuple[int, int, datetime | None]:
        """What the last `WINDOW_S` seconds show: requests answered or failed, how many of them
        failed, and when the newest ended (None when there were none). The status page says
        "no recent requests" rather than "no problems" when the first is 0."""
        with self._lock:
            recent = self._recent()
        if not recent:
            return 0, 0, None
        failed = sum(was_failure for _, was_failure, _ in recent)
        return len(recent), failed, datetime.fromtimestamp(recent[-1][0], UTC)

    def down_since(self) -> datetime | None:
        """When the run of failures that makes the service "not answering" began (the first
        of the unbroken run, at most `WINDOW_S` ago, or of the wait for an answer), else None."""
        with self._lock:
            recent = self._recent()
            if (model := self._down(recent)) is None:
                waited = rate_gate().failing_for()
                if waited < DOWN_AFTER_S:
                    return None
                return datetime.fromtimestamp(self._clock() - waited, UTC)
            started = recent[-1][0]
            for at, failed, asked in reversed(recent):
                if asked != model:
                    continue
                if not failed:
                    break
                started = at
        return datetime.fromtimestamp(started, UTC)

    def may_ask(self) -> bool:
        """True once in `ASK_EVERY_S`, for whichever worker comes first."""
        with self._lock:
            now = time.monotonic()
            if now < self._next_ask:
                return False
            self._next_ask = now + ASK_EVERY_S
            return True

    def reset(self) -> None:
        with self._lock:
            self._next_ask = 0.0
            self._calls.clear()
            self._account_refused = False


# One per process: the worker threads write, the pages read.
HEALTH = ProviderHealth()


# Seconds between two questions while the service is down, and the most one may write: enough for
# an answer to begin, so one that is billed (the last of an outage) costs well under a cent.
ASK_EVERY_S = 60.0
ASK_MAX_TOKENS = 16


def ask(
    client_factory: Callable[[Settings, JobBudget], VisionClient],
    settings: Settings,
    guard: SpendGuard,
) -> None:
    """Ask the model that failed whether it answers, with nothing from any document, and tell
    `HEALTH` how it ended. Drawn on the day's budget like every request. When there is no way to
    ask (the client cannot send it), `HEALTH` starts over and the next document finds out."""
    once = settings.model_copy(update={"model_max_retries": 0})
    client = client_factory(once, JobBudget(guard=guard, max_usd=1.0, max_calls=1))
    request = VisionRequest(
        step="check",
        model=rate_gate().out_model() or HEALTH.down_model() or settings.main_model,
        prompt_version="ready",
        instructions="Answer with the word ready.",
        context_text="Ready?",
        max_output_tokens=ASK_MAX_TOKENS,
        effort="low",
        free_text=True,
    )
    _, call = client.run_text(request)
    if call.outcome == "skipped":
        HEALTH.reset()
    else:
        HEALTH.record(call)

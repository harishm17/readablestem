"""A 429 on one request pauses every request of the process for its retry-after."""

from __future__ import annotations

import pytest

from readablestem.models.base import RateGate, SendReply, next_send


class Clock:
    def __init__(self) -> None:
        self.now = 100.0
        self.slept: list[float] = []

    def __call__(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.slept.append(seconds)
        self.now += seconds


def gate() -> tuple[RateGate, Clock]:
    clock = Clock()
    return RateGate(clock=clock, sleep=clock.sleep), clock


def test_a_pause_makes_the_next_request_wait_it_out_once():
    g, clock = gate()
    g.pause(3.0)
    clock.now += 1.0  # one second of it has passed
    assert g.wait() == pytest.approx(2.0)
    assert g.wait() == 0.0  # the pause is over for everybody
    assert clock.slept == [pytest.approx(2.0)]


def test_refusals_are_waited_out_for_a_minute_by_all_requests_together():
    """Each page of a document whose key stays refused must not wait its own minute."""
    g, clock = gate()

    def refused_for_ever(**kwargs) -> tuple[int, float]:
        reply, began, sends = (
            SendReply("api_error", status=429, retryable=True, **kwargs),
            clock(),
            1,
        )
        while (wait := next_send(g, reply, sends=sends, delay_s=20.0, max_retries=2)) is not None:
            clock.sleep(wait)
            sends += 1
        return sends, clock() - began

    assert refused_for_ever(code="insufficient_quota") == (3, 40.0)  # nobody waits for credit
    g.answered()
    assert refused_for_ever() == (4, 60.0)
    assert refused_for_ever() == (3, 40.0)  # the next page: only `max_retries`
    next_send(g, SendReply("ok"), sends=1, delay_s=0.0, max_retries=2)
    assert refused_for_ever() == (4, 60.0)

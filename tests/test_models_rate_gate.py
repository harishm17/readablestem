"""A 429 on one request pauses every request of the process for its retry-after."""

from __future__ import annotations

import pytest

from readablestem.models.base import RateGate, SendReply, Sends, next_send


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
    assert sum(clock.slept) == pytest.approx(2.0)


def test_refusals_are_waited_out_for_a_minute_by_all_requests_together():
    """Each page of a document whose key stays refused must not wait its own minute."""
    g, clock = gate()

    def refused_for_ever(**kwargs) -> tuple[int, float]:
        reply = SendReply("api_error", status=429, retryable=True, **kwargs)
        began, sends = clock(), Sends(g)
        sends.sent()
        while (wait := next_send(sends, reply, delay_s=20.0, max_retries=2)) is not None:
            clock.sleep(wait)
            sends.sent()
        return sends.count, clock() - began

    assert refused_for_ever(code="insufficient_quota") == (3, 40.0)  # nobody waits for credit
    g.answered(Sends(g))
    assert refused_for_ever() == (4, 60.0)
    assert refused_for_ever() == (3, 40.0)  # the next page: only `max_retries`
    next_send(Sends(g), SendReply("ok"), delay_s=0.0, max_retries=2)
    assert refused_for_ever() == (4, 60.0)


@pytest.mark.parametrize(
    "status, retry_after, answered_at, time_left, waited",
    [
        (529, None, None, 5000.0, (570, 600)),  # nobody is answered: ten minutes
        (529, None, None, 300.0, (270, 300)),  # but no longer than the job has
        (529, None, 200.0, 5000.0, (260, 295)),  # another request was answered: a minute more
        (529, None, 200.0, 240.0, (200, 235)),  # but not past what the job has
        (500, None, None, 5000.0, (30, 61)),  # a request may cause this one itself: a minute
        (429, 20.0, None, 5000.0, (570, 600)),  # over the rate
        (429, None, None, 5000.0, (30, 61)),  # over the month's spending limit: no use to wait
    ],
)
def test_a_request_waits_for_a_service_that_is_out_and_not_for_its_own_fault(
    status, retry_after, answered_at, time_left, waited
):
    g, clock = gate()
    began = clock()
    reply = SendReply("api_error", status=status, retryable=True, retry_after_s=retry_after)
    sends = Sends(g, wait_until=began + time_left)
    sends.sent()
    while (wait := next_send(sends, reply, delay_s=0.5, max_retries=2)) is not None:
        clock.sleep(wait)
        if answered_at is not None and clock() - began >= answered_at:
            other = Sends(g)
            other.sent()
            g.answered(other)
        sends.sent()
    assert waited[0] <= clock() - began <= waited[1]

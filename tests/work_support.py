"""A limit on the work a test's code does, for tests of input made to take for ever."""

from __future__ import annotations

import resource
from collections.abc import Generator
from contextlib import contextmanager


def _cpu_seconds() -> float:
    used = (resource.getrusage(who) for who in (resource.RUSAGE_SELF, resource.RUSAGE_CHILDREN))
    return sum(u.ru_utime + u.ru_stime for u in used)


@contextmanager
def cpu_limit(seconds: float) -> Generator[None]:
    """The block may use this much processor time, its finished child processes included. Not
    the clock on the wall: that also counts the time other programs had the machine."""
    start = _cpu_seconds()
    yield
    used = _cpu_seconds() - start
    assert used < seconds, f"{used:.1f} s of processor time, over the limit of {seconds} s"

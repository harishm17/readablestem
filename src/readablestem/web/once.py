"""A result kept for the process and made once, however many ask for it at the same time.

`functools.cache` alone keeps the result, but everybody who asks before the first one is ready
makes it too. After a start that is each of the first visitors, and they share one interpreter:
ten together waited ten times as long as one.
"""

from __future__ import annotations

import threading
from collections.abc import Callable
from functools import cache, wraps


def made_once[T](make: Callable[[], T]) -> Callable[[], T]:
    """`cache`, with the others waiting for the one that makes it. If making it fails, the
    failure is that caller's and the next one tries again."""
    lock = threading.Lock()
    kept = cache(make)

    @wraps(make)
    def ask() -> T:
        with lock:
            return kept()

    return ask

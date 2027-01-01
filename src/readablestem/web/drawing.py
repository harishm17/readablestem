"""Drawing a whole document inside a request, without a database connection.

A 100-page document takes seconds to draw. The web process has ten connections (`db.make_engine`),
so ten requests that each kept one while they drew stopped every other page until a drawing ended.
Whoever draws therefore waits for a turn with no connection (`turn`), reads what the page is made
from, gives the connection back (`give_back`) and draws. The session goes on after that: its next
statement takes a connection again.

The document may be changed or deleted meanwhile, as it could while a connection was held: no
row is locked for a drawing. So what is stored or served afterwards is asked for again first
(`routes.files.current_file`). A session that did lock its row (`KEEPS_ROW`) keeps both, and draws
at once: others wait for that row.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Generator
from contextlib import contextmanager

from sqlalchemy import func, select
from sqlalchemy.exc import TimeoutError as SATimeoutError
from sqlalchemy.orm import Session

from readablestem.web.db import Blob, Job

# The drawings share one interpreter, so more of them at once end no sooner: they take memory, and
# time from every small request beside them. Short documents have turns of their own, so nobody
# waits behind somebody else's long ones for a page that takes a moment.
AT_ONCE = 2
SHORT_AT_ONCE = 4
_turns = threading.BoundedSemaphore(AT_ONCE)
_short_turns = threading.BoundedSemaphore(SHORT_AT_ONCE)
_going_on: list[bool] = []  # one entry for each turn taken, of either kind

# A short document is drawn in under half a second or so. Its pages alone do not say that: one
# photographed page takes longer than twenty typed ones, by the size of its picture.
SHORT_PAGES = 20
SHORT_PICTURES = 4 * 1024 * 1024

# How long one request waits in all, for its turns and for another request that draws the same
# page, and how many may wait at once. A request that waits keeps its server thread, there are 40
# (Starlette's default), and nearly every page needs one, the health checks too: with no limit,
# sixty large documents opened together stopped them all for half a minute.
WAIT_S = 60.0
# Those that wait for a short document's turn have places of their own, as the turns are.
MAX_WAITING = 16
SHORT_MAX_WAITING = 8
_waiting = threading.BoundedSemaphore(MAX_WAITING)
_short_waiting = threading.BoundedSemaphore(SHORT_MAX_WAITING)

# `session.info` keys: the session locked its document's row and keeps it to the end; and how
# long its request may still wait.
KEEPS_ROW = "keeps_the_row"
_WAIT_LEFT = "drawing_wait_left"


class NoTurn(SATimeoutError):
    """No turn came free in `WAIT_S`, or too many wait for one already. Answered like a connection
    that did not come free: a calm 503."""


def give_back(session: Session) -> None:
    """Commit, which gives the session's connection back to the pool. Its objects stay as they
    were read."""
    if not session.info.get(KEEPS_ROW):
        session.commit()


def wait_for(
    session: Session, lock: threading.Lock | threading.Semaphore, *, short: bool = False
) -> None:
    """Take `lock`, waited for with no connection, for what is left of the request's `WAIT_S`.
    `short`: it is the turn of a short document."""
    give_back(session)
    if lock.acquire(blocking=False):
        return
    places = _short_waiting if short else _waiting
    if not places.acquire(blocking=False):
        raise NoTurn
    left = session.info.get(_WAIT_LEFT, WAIT_S)
    began = time.monotonic()
    try:
        taken = lock.acquire(timeout=max(left, 0.0))
    finally:
        places.release()
    session.info[_WAIT_LEFT] = left - (time.monotonic() - began)
    if not taken:
        raise NoTurn


def never_wait(session: Session) -> None:
    """Nobody waits for what `session` draws: a turn that is not free now is not waited for
    (`NoTurn`)."""
    session.info[_WAIT_LEFT] = 0.0


def is_short(session: Session, job: Job) -> bool:
    """Is `job` drawn in a moment? By its pages and the bytes of its stored pictures."""
    if job.page_count > SHORT_PAGES:
        return False
    pictures = select(func.sum(func.length(Blob.content))).where(
        Blob.job_id == job.id, Blob.kind == "crop"
    )
    return (session.scalar(pictures) or 0) <= SHORT_PICTURES


@contextmanager
def turn(session: Session, *, short: bool = False) -> Generator[None]:
    """A turn to draw, waited for with no connection. Read inside it, then `give_back`."""
    if session.info.get(KEEPS_ROW):
        yield
        return
    turns = _short_turns if short else _turns
    wait_for(session, turns, short=short)
    _going_on.append(short)
    try:
        yield
    finally:
        _going_on.remove(short)
        turns.release()


def going_on() -> bool:
    """Does anybody have a turn now? A page is two to three times slower beside a drawing."""
    return bool(_going_on)


@contextmanager
def lent(session: Session) -> Generator[Session]:
    """`session` for some statements, and its connection back in the pool after them."""
    yield session
    give_back(session)

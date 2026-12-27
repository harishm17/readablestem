"""Drawing a whole document inside a request, without a database connection.

A 100-page document takes seconds to draw. The web process has ten connections (`db.make_engine`),
so ten requests that each kept one while they drew stopped every other page until a drawing ended.
Whoever draws therefore waits for a turn with no connection (`turn`), reads what the page is made
from, gives the connection back (`give_back`) and draws. The session goes on after that: its next
statement takes a connection again.

The document may be changed or deleted meanwhile, as it could while a connection was held: no
row is locked for a drawing. So what is stored or served afterwards is asked for again first
(`routes.jobs.current_file`). A session that did lock its row (`KEEPS_ROW`) keeps both, and draws at
once: others wait for that row.
"""

from __future__ import annotations

import threading
from collections.abc import Generator
from contextlib import contextmanager

from sqlalchemy.exc import TimeoutError as SATimeoutError
from sqlalchemy.orm import Session

# The drawings share one interpreter, so more of them at once end no sooner: they take memory, and
# time from every small request beside them.
AT_ONCE = 2
WAIT_S = 60.0  # fifty large documents opened at the same moment all get their turn
_turns = threading.BoundedSemaphore(AT_ONCE)

# `session.info` key: the session locked its document's row and keeps it to the end.
KEEPS_ROW = "keeps_the_row"


class NoTurn(SATimeoutError):
    """No turn came free in `WAIT_S`. Answered like a connection that did not: a calm 503."""


def give_back(session: Session) -> None:
    """Commit, which gives the session's connection back to the pool. Its objects stay as they
    were read."""
    if not session.info.get(KEEPS_ROW):
        session.commit()


@contextmanager
def turn(session: Session) -> Generator[None]:
    """A turn to draw, waited for with no connection. Read inside it, then `give_back`."""
    if session.info.get(KEEPS_ROW):
        yield
        return
    give_back(session)
    if not _turns.acquire(timeout=WAIT_S):
        raise NoTurn
    try:
        yield
    finally:
        _turns.release()


@contextmanager
def lent(session: Session) -> Generator[Session]:
    """`session` for some statements, and its connection back in the pool after them."""
    yield session
    give_back(session)

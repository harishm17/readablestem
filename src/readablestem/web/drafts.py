"""The page of a draft (`routes.jobs.served_html`), kept for the next request of the same version.

A draft is made from the stored result in the checker's words and never stored, and one review
asks for it again and again: the frame beside each page of the PDF, the job page's preview, "view",
a download. The web process keeps the last one it made of each document in memory, so a draft is
rendered once for each version and not once for each request.

- The caller names everything the page is made from (`made_from`); any difference is another page.
  Nothing has to be told of a write, so several web processes are each right on their own.
- It sits behind the routes' access check (`routes.jobs.current_file`), which every request
  passes before anything is looked up here.
- At most `CACHE_BYTES` in all and `LARGEST` for one page: a bigger page is made again for each
  request. One page for each document: a new version takes the place of the one before.
- A page leaves the memory `KEEP_S` after it was last asked for, and at once when its document is
  deleted in this process (`forget_job`, called by `ops.retention.delete_jobs`). Once another
  process has deleted the document nobody passes the access check, so nothing renews it.
- The document's cleaned equations (`cleaned_equations`) are kept beside it, at most
  `EQUATIONS_BYTES` in all, and leave when it does: after an answer nearly all are the same again.
- Of several requests for the same document at once, one makes the page and the others wait for it.
"""

from __future__ import annotations

import contextlib
import json
import threading
from collections.abc import Callable, Generator, Hashable, Iterable
from weakref import WeakValueDictionary

from sqlalchemy.orm import Session

from readablestem.pipeline.safe_html import cleaned_before
from readablestem.web import drawing
from readablestem.web.page_images import RenderCache

# A page is its text and its pictures: 0.1 to 1.5 MB for most documents, 14 MB for a dense one of
# 100 pages, about 30 MB for a scanned one.
CACHE_BYTES = 64 * 1024 * 1024
LARGEST = CACHE_BYTES // 2
KEEP_S = 5 * 60  # each page turned asks for the draft again, so this is time without a turn
CACHE = RenderCache(CACHE_BYTES, largest=LARGEST, keep_s=KEEP_S, from_use=True)
EQUATIONS_BYTES = 16 * 1024 * 1024
EQUATIONS = RenderCache(EQUATIONS_BYTES, largest=EQUATIONS_BYTES // 2, keep_s=KEEP_S, from_use=True)

# One lock for each document being asked for; it goes when the last request lets go of it.
_LOCKS: WeakValueDictionary[str, threading.Lock] = WeakValueDictionary()
_LOCKS_GUARD = threading.Lock()


def page_of(session: Session, job_id: str, made_from: Hashable, make: Callable[[], str]) -> str:
    """The draft kept for `made_from`, or the one `make` returns, which is then kept. When
    `make` raises, so does this, and nothing is kept. Another request that makes it is waited for
    with no connection, no longer than for a turn (`drawing.wait_for`)."""
    with _LOCKS_GUARD:
        lock = _LOCKS.setdefault(job_id, threading.Lock())
    drawing.wait_for(session, lock)
    try:
        kept = CACHE.get(job_id, made_from, "draft")
        if kept is None:
            page = make()
            CACHE.drop_job(job_id)
            CACHE.put(job_id, made_from, "draft", page.encode("utf-8"))
            return page
        EQUATIONS.get(job_id, None, "equations")  # looked at, so the next answer finds them
    finally:
        lock.release()
    return kept.decode("utf-8")


@contextlib.contextmanager
def cleaned_equations(job_id: str) -> Generator[None]:
    """A page of this document made inside takes the equations its last page was made with, and
    those of this one are kept for the next. When the render raises, nothing new is kept."""
    kept = EQUATIONS.get(job_id, None, "equations")
    with cleaned_before(json.loads(kept) if kept is not None else {}) as cleaned:
        yield
    EQUATIONS.drop_job(job_id)  # also when there are none now, or too many to keep
    if cleaned:
        EQUATIONS.put(job_id, None, "equations", json.dumps(cleaned).encode("ascii"))


def forget_job(job_ids: Iterable[str]) -> None:
    """Drop the drafts and equations of these jobs (they were deleted or expired)."""
    ids = set(job_ids)
    CACHE.forget_job(ids)
    EQUATIONS.forget_job(ids)

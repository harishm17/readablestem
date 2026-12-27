"""The pictures of the next question, drawn while the person looks at this one.

A question's pictures are drawn in a child process (`web.page_images`), half a second of work or
more. The review screen therefore says, once its answer is sent, which pictures the question after
this one shows (`want`), and one thread draws them into the pictures' own memory cache. The
picture routes know nothing of it: they find the picture there, or draw it as they always did.

- One thread for the process, and only while something is wanted: one picture at a time, one copy
  of a PDF, no thread of the pool that answers requests.
- A drawing starts only while no request draws or waits to. It takes no render slot, so no request
  is refused for it, but one that has started runs to its end (`page_images.RENDER_TIMEOUT_S` at
  most) beside the requests that come meanwhile, as one child more, and takes processor time from
  them on a full machine.
- Only for a few people at a time (`MOST_PEOPLE`); with more, the pictures are drawn when asked for.
- One question for each person, the last one shown. It is dropped when they open another screen of
  a review, when it has waited `KEEP_WAITING_S`, and when the server stops (`forget`).
- Whoever draws checks the access to the document first, as the picture routes do (`routes.split`).
  A drawing that fails is logged as theirs is, and the person's own request then tries again.
"""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field

from readablestem.web import page_images
from readablestem.web.logsafe import log_event, log_exception

logger = logging.getLogger(__name__)

PAUSE_S = 0.5  # first the browser asks for the pictures of the question it was just given
KEEP_WAITING_S = 30.0
# People who opened a review screen in the last `KEEP_WAITING_S`. One to three wait far less. Five
# keep the requests' children busy themselves: one more child then made the slowest clicks slower.
MOST_PEOPLE = 3


@dataclass(frozen=True)
class Picture:
    job_id: str
    what: str  # for the log, as the picture routes say it
    draw: Callable[[], object]


@dataclass(eq=False)
class _Question:
    pictures: list[Picture]
    shown: float = field(default_factory=time.monotonic)


_LOCK = threading.Lock()
_WANTED: dict[str, _Question] = {}  # by user id, the one waiting longest first
_SEEN: dict[str, float] = {}  # when each person's last review screen was sent
_THREADS: list[threading.Thread] = []  # the one that draws, while there is something to draw


def want(user_id: str, pictures: list[Picture]) -> None:
    """Draw `pictures` when there is time, and no longer what this person's last screen wanted."""
    with _LOCK:
        _WANTED.pop(user_id, None)
        now = _SEEN[user_id] = time.monotonic()
        for gone in [u for u, seen in _SEEN.items() if now - seen > KEEP_WAITING_S]:
            del _SEEN[gone]
        if len(_SEEN) > MOST_PEOPLE:
            _WANTED.clear()
            return
        if not pictures:
            return
        _WANTED[user_id] = _Question(pictures)
        if _THREADS:
            return
        thread = threading.Thread(target=_work, name="next-pictures", daemon=True)
        try:
            thread.start()
        except RuntimeError as exc:  # no thread can start: the pictures are drawn when asked for
            _WANTED.clear()
            log_exception(logger, "next_pictures_failed", exc)
            return
        _THREADS.append(thread)


def forget() -> None:
    """Draw nothing more of what was wanted (the server stops), and forget who was there."""
    with _LOCK:
        _WANTED.clear()
        _SEEN.clear()


def _work() -> None:
    while True:
        with _LOCK:
            if not _WANTED:
                _THREADS.clear()
                return
            user_id, question = next(iter(_WANTED.items()))
        try:
            _draw(user_id, question)
        except Exception as exc:
            log_exception(logger, "next_pictures_failed", exc)
        with _LOCK:
            if _WANTED.get(user_id) is question:
                del _WANTED[user_id]


def _draw(user_id: str, question: _Question) -> None:
    time.sleep(max(0.0, question.shown + PAUSE_S - time.monotonic()))
    left = list(question.pictures)
    while left and _WANTED.get(user_id) is question:
        if time.monotonic() > question.shown + KEEP_WAITING_S:
            return
        if not page_images.GATE.idle():
            time.sleep(PAUSE_S)
            continue
        try:
            left[0].draw()
        except page_images.RenderFailed as exc:
            failed = left[0]
            log_event(
                logger, "page_image_failed", job_id=failed.job_id, what=failed.what, code=exc.code
            )
        del left[0]

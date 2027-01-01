"""Page images for the review screen, rendered on demand from the stored upload.

The review screen shows each page of the PDF with the fixes marked on it, and a wider
crop around an equation for the side-by-side compare. Both are rendered here when the
browser asks (an answer asks for the next question's crop itself, `split.next_picture`), from
the job's own upload, and never stored on disk: the route answers with
`Cache-Control: private, no-store` (like the crops). The web process keeps the pictures
it just made in a small memory cache (`RenderCache`), so a page asked for again, or the
review screen opened a second time, does not start MuPDF again (F-284). The cache holds at
most `CACHE_BYTES` of pictures and lives in this process only. A job's pictures leave it when
the job is deleted in this process (`forget_job`, called by `ops.retention.delete_jobs`), and
each at the latest `KEEP_S` after it was made. It sits behind the routes' access check: a hit is
only ever answered to a request that has already been allowed to see the job.

MuPDF runs in the upload probe's child process (`web.pdf_probe`, with its 768 MB address
space cap), never in the web process: a page that crashes or hangs MuPDF kills a child,
and the request gets a `RenderFailed` instead.

A render needs a slot (`render_slot`), taken *before* the route loads the upload, so a
burst of image requests cannot park threads each holding a copy of a large PDF:

- each user has at most `MAX_RENDERS_PER_USER` renders in progress; one more is refused
  at once (`RenderLimited`, the route answers 429). A review page asks for two images at a
  time (the page and the item's region), so a person never meets this; a script firing a
  hundred requests does;
- at most `MAX_CONCURRENT_RENDERS` children run at once per instance; a request waits
  at most `SLOT_WAIT_S` for one (`RenderBusy`, 503). With the per-user cap, one user can
  keep at most four threads waiting. A picture of the routes takes its place among them only
  while it is drawn (`person_slot`), so one in memory, or a request that waits for a drawing
  already begun, holds up nobody else.

A picture asked for while it is being drawn is not drawn twice: the second one waits for the first,
`SLOT_WAIT_S` at most.

The functions here are the seam the web tests replace with fakes.
"""

from __future__ import annotations

import contextlib
import json
import math
import re
import subprocess
import threading
import time
from collections import OrderedDict
from collections.abc import Callable, Generator, Hashable, Iterable, Iterator, Sequence, Sized
from contextlib import AbstractContextManager, contextmanager
from weakref import WeakValueDictionary

from readablestem.core import sandbox, structure_move
from readablestem.web import probe_child
from readablestem.web.pdf_probe import PNG_MAGIC

BBox = tuple[float, float, float, float]

PAGE_ZOOM = 2.0  # 144 dpi: sharp on a 2x screen at the width the review screen shows
PAGE_MAX_SIDE_PX = 2000
REGION_MAX_SIDE_PX = 1600
RENDER_TIMEOUT_S = 20.0
SIZES_TIMEOUT_S = 15.0
MAX_CONCURRENT_RENDERS = 2
MAX_RENDERS_PER_USER = 4
SLOT_WAIT_S = 3.0


class RenderFailed(Exception):
    """No image: the child crashed, timed out, or refused the request. `code` is a
    category ("render_failed", "busy", "user_busy"), safe to log."""

    def __init__(self, code: str = "render_failed") -> None:
        super().__init__(code)
        self.code = code


class RenderBusy(RenderFailed):
    """Every render slot of this instance stayed taken for `SLOT_WAIT_S`."""

    def __init__(self) -> None:
        super().__init__("busy")


class RenderLimited(RenderFailed):
    """This user already has `MAX_RENDERS_PER_USER` renders in progress."""

    def __init__(self) -> None:
        super().__init__("user_busy")


class RenderGate:
    """Render slots: `per_user` at a time for each user (refused at once beyond that),
    `total` at a time for the instance (waited for, `wait_s` at most). Per process."""

    def __init__(self, total: int, per_user: int, wait_s: float) -> None:
        self.per_user = per_user
        self.wait_s = wait_s
        self._slots = threading.BoundedSemaphore(total)
        self._users: dict[str, int] = {}
        self._lock = threading.Lock()

    def left(self, user_id: str) -> int:
        """How many more renders this user may begin now."""
        with self._lock:
            return self.per_user - self._users.get(user_id, 0)

    @contextmanager
    def slot(self, user_id: str) -> Generator[None]:
        with self.person(user_id), self.place():
            yield

    @contextmanager
    def place(self) -> Generator[None]:
        """One of the instance's `total`."""
        if not self._slots.acquire(timeout=self.wait_s):
            raise RenderBusy()
        try:
            yield
        finally:
            self._slots.release()

    @contextmanager
    def person(self, user_id: str) -> Generator[None]:
        """One of the user's `per_user`."""
        with self._lock:
            if self._users.get(user_id, 0) >= self.per_user:
                raise RenderLimited()
            self._users[user_id] = self._users.get(user_id, 0) + 1
        try:
            yield
        finally:
            with self._lock:
                left = self._users.get(user_id, 1) - 1
                if left:
                    self._users[user_id] = left
                else:
                    self._users.pop(user_id, None)


_Key = tuple[str, Hashable, Hashable]


class RenderCache[Made: Sized]:
    """Things already made for a job (page pictures here, drafts in `web.drafts`), by (job, what
    it was made from, what was made): a least-recently-used cache bounded by the bytes it holds
    (and by `MAX_ENTRIES`, so that many tiny ones cannot fill it). One bigger than `largest` (a
    quarter of the bound) is not kept. One of a job that was deleted is not kept either: a render
    that was still running when its job went finishes after `forget_job`. With `keep_s`, each
    leaves the memory that many seconds after it was made, or with `from_use` after it was last
    asked for: a timer drops it, as the deletion of its job may run in another process. With
    `in_use_s` as well, one asked for in the last that many seconds is not dropped for another:
    the other is not kept. Per process, thread safe."""

    MAX_ENTRIES = 512
    MAX_GONE = 4096  # deleted jobs remembered, so a late render of one keeps nothing

    def __init__(
        self,
        limit_bytes: int,
        *,
        largest: int | None = None,
        keep_s: float = math.inf,
        from_use: bool = False,
        in_use_s: float = 0.0,
    ) -> None:
        self._limit = limit_bytes
        self._largest = limit_bytes // 4 if largest is None else largest
        self._keep_s = keep_s
        self._from_use = from_use
        self._in_use_s = in_use_s
        self._timer: threading.Timer | None = None
        # each with the time (`time.monotonic`) it leaves at
        self._items: OrderedDict[_Key, tuple[Made, float]] = OrderedDict()
        self._gone: OrderedDict[str, None] = OrderedDict()
        self._bytes = 0
        self._lock = threading.Lock()

    def get(self, job_id: str, made_from: Hashable, what: Hashable) -> Made | None:
        key = (job_id, made_from, what)
        with self._lock:
            made, until = self._items.get(key, (None, math.inf))
            if made is None or until <= time.monotonic():
                return None
            if self._from_use:
                self._items[key] = made, time.monotonic() + self._keep_s
                self._wake()  # should no thread have started when the timer was last set
            self._items.move_to_end(key)
            return made

    def put(self, job_id: str, made_from: Hashable, what: Hashable, made: Made) -> bool:
        """Is it kept now?"""
        if len(made) > self._largest:
            return False
        key = (job_id, made_from, what)
        with self._lock:
            if job_id in self._gone:
                return False
            self._drop([key])
            now = time.monotonic()
            while self._items and (
                self._bytes + len(made) > self._limit or len(self._items) >= self.MAX_ENTRIES
            ):
                oldest, (_, until) = next(iter(self._items.items()))
                if self._in_use_s and until - self._keep_s > now - self._in_use_s:
                    return False
                self._drop([oldest])
            self._items[key] = made, now + self._keep_s
            self._bytes += len(made)
            self._wake()
            return True

    def _drop(self, keys: Iterable[_Key]) -> None:
        """With the lock held."""
        for key in keys:
            if (gone := self._items.pop(key, None)) is not None:
                self._bytes -= len(gone[0])

    def _wake(self) -> None:
        """Have the next one to leave dropped at its time. With the lock held."""
        if self._keep_s < math.inf and self._items and self._timer is None:
            first = min(until for _, until in self._items.values())
            timer = threading.Timer(max(0.0, first - time.monotonic()), self._expire)
            timer.daemon = True
            with contextlib.suppress(RuntimeError):  # no thread can start: the next use tries
                timer.start()
                self._timer = timer

    def _expire(self) -> None:
        with self._lock:
            now = time.monotonic()
            self._drop([key for key, (_, until) in self._items.items() if until <= now])
            self._timer = None
            self._wake()

    def drop_job(self, job_id: str) -> None:
        """Drop what is kept of a job that goes on."""
        with self._lock:
            self._drop([k for k in self._items if k[0] == job_id])

    def forget_job(self, job_ids: Iterable[str]) -> None:
        """Drop what is kept of deleted jobs, and keep nothing more of theirs."""
        ids = set(job_ids)
        with self._lock:
            self._drop([k for k in self._items if k[0] in ids])
            self._gone.update(dict.fromkeys(ids))
            while len(self._gone) > self.MAX_GONE:
                self._gone.popitem(last=False)

    def size(self) -> tuple[int, int]:
        """(entries, bytes)."""
        with self._lock:
            return len(self._items), self._bytes


# A 144 dpi page is 100 to 400 KB, so 32 MB holds a 100-page review, and the web process on the
# small production plan has little memory to give.
CACHE_BYTES = 32 * 1024 * 1024
KEEP_S = 60 * 60  # the hourly purge deletes documents in a process of its own
CACHE = RenderCache[bytes](CACHE_BYTES, keep_s=KEEP_S)


def forget_job(job_ids: Iterable[str]) -> None:
    """Drop every picture of these jobs (they were deleted or expired)."""
    CACHE.forget_job(job_ids)


GATE = RenderGate(MAX_CONCURRENT_RENDERS, MAX_RENDERS_PER_USER, SLOT_WAIT_S)


def render_slot(user_id: str) -> AbstractContextManager[None]:
    """Hold a render slot for `user_id` while loading the PDF and rendering from it.
    Entering it raises RenderLimited or RenderBusy."""
    return GATE.slot(user_id)


def person_slot(user_id: str) -> AbstractContextManager[None]:
    """Hold only the user's own share of the slots, for a picture that may be in memory already:
    `render_region` takes the instance's when it has to load the PDF. Entering it raises
    RenderLimited."""
    return GATE.person(user_id)


PAGE_ASKS_FOR = 2  # the page and the item's region


def room_for_early(user_id: str) -> bool:
    """Would a picture drawn before anybody asks leave this user the slots for the next page's?"""
    return GATE.left(user_id) > PAGE_ASKS_FOR


def _child(
    args: list[str], data: bytes, timeout_s: float, *, most: int = sandbox.MAX_CONFINED_OUTPUT
) -> bytes:
    """What a `pdf_probe` child asked `args` says of the PDF, or RenderFailed, also for one of over
    `most` bytes. The caller holds a render slot (`render_slot`)."""
    try:
        # no keys or secrets for the process that reads the PDF, and confined (no other
        # process's environment, no network)
        status, out = probe_child.run(args, data, timeout_s, max_output=most)
    except (subprocess.TimeoutExpired, OSError):
        raise RenderFailed() from None
    if status != 0:
        raise RenderFailed()
    return out


# One lock for each picture being drawn; it goes when the last request lets go of it.
_LOCKS: WeakValueDictionary[_Key, threading.Lock] = WeakValueDictionary()
_LOCKS_GUARD = threading.Lock()


def _numbers(box: BBox) -> str:
    return ",".join(f"{v:.2f}" for v in box)


def render_region(
    pdf: bytes | Callable[[], bytes],
    page: int,
    *,
    zoom: float = PAGE_ZOOM,
    max_side: int = PAGE_MAX_SIDE_PX,
    clip: BBox | None = None,
    mark: BBox | None = None,
    chars: Iterable[str] = (),
    box: BBox | None = None,
    snap: bool = False,
    trim: bool = False,
    cache_as: tuple[str, str] | None = None,
) -> bytes:
    """PNG of page `page` (0-based), or of `clip` on it; glyphs of `chars` inside `mark`
    are outlined, and so is `box` as a whole; with `snap` the clip's edges move to whole
    lines and words (`pdf_probe.snap_band`); with `trim` the words its left and right
    edges cut are painted over, the clip unchanged (`pdf_probe.cut_words`). Raises
    RenderFailed.

    `cache_as=(job_id, upload_id)` is what the web routes pass: the picture is looked up
    in, and kept in, `CACHE` under the exact arguments of the render. `upload_id` names the
    upload row, which is never rewritten (a different upload is a different row), so a hit is always
    the picture of this upload. `pdf` may then be a function that loads the PDF, called only on a
    miss, with one of the instance's slots taken here (the caller holds a `person_slot`): a repeat
    loads nothing and waits for no slot. Of several asking for one picture at once, one draws it and
    the others wait for it, `SLOT_WAIT_S` at most: then they draw it too, so a page that hangs costs
    each of them little more than its own time limit."""
    args = ["render", str(page), f"{zoom:.4f}", str(max_side)]
    if clip is not None:
        args += ["--clip", _numbers(clip)]
    hexes = ",".join(f"{ord(c):x}" for c in sorted(set(chars)) if len(c) == 1)
    if mark is not None and hexes:
        args += ["--mark", _numbers(mark), "--chars", hexes]
    if box is not None:
        args += ["--box", _numbers(box)]
    if snap:
        args += ["--snap", "1"]
    if trim:
        args += ["--trim", "1"]
    if cache_as is None:
        return _drawn(args, pdf)
    what = tuple(args)
    with _LOCKS_GUARD:
        lock = _LOCKS.setdefault((*cache_as, what), threading.Lock())
    alone = lock.acquire(timeout=SLOT_WAIT_S)
    try:
        png = CACHE.get(*cache_as, what)
        if png is None:
            png = _drawn(args, pdf)
            CACHE.put(*cache_as, what, png)
    finally:
        if alone:
            lock.release()
    return png


def _drawn(args: list[str], pdf: bytes | Callable[[], bytes]) -> bytes:
    if isinstance(pdf, bytes):
        png = _child(args, pdf, RENDER_TIMEOUT_S)
    else:
        with GATE.place():
            png = _child(args, pdf(), RENDER_TIMEOUT_S)
    if not png.startswith(PNG_MAGIC):
        raise RenderFailed()
    return png


def region_looks(
    pdf: bytes, regions: Sequence[tuple[int, BBox | None]], *, zoom: float, max_side: int
) -> Iterator[str | None]:
    """For each region (a 0-based page, and a box on it or None for all of it) the SHA-256 of
    what `render_region` draws, or None where that raises RenderFailed. One child draws them
    all, so a region costs its drawing and not a process; each comes as soon as it is drawn.

    A region has what it has in `render_region`: `RENDER_TIMEOUT_S`, and a new child under the
    memory cap where the one that drew others before it died on it. One that takes too long, or
    that a new child dies on, is None, and the regions after it go to another child."""
    left = list(regions)
    while left:
        drawn = 0
        for look in _looks(pdf, left, zoom, max_side):
            drawn += 1
            yield look
        if not drawn:  # the first region of a new child, and it died on it
            yield None
        left = left[drawn or 1 :]


_DIGEST = re.compile(rb"[0-9a-f]{64}\n")
_LINE = 100  # a digest and its newline, with room


def _looks(
    pdf: bytes, regions: list[tuple[int, BBox | None]], zoom: float, max_side: int
) -> Iterator[str | None]:
    """What one child says of `regions`, in order, until it dies; None and no more for a region
    that took over `RENDER_TIMEOUT_S`."""
    asked = [str(page) if box is None else f"{page}:{_numbers(box)}" for page, box in regions]
    args = ["looks", f"{zoom:.4f}", str(max_side), *asked]
    try:
        with probe_child.child(args, moved=isinstance(pdf, structure_move.Moved)) as child:
            yield from _said(child, pdf, len(regions))
    except OSError:  # no child can start
        return


def _said(child: subprocess.Popen[bytes], pdf: bytes, regions: int) -> Iterator[str | None]:
    """`_looks`, of the child that was asked."""
    assert child.stdin is not None and child.stdout is not None
    stdin, stdout = child.stdin, child.stdout
    fired = threading.Event()

    def expire() -> None:
        fired.set()
        sandbox.stop(child)

    def in_time(read: Callable[[], bytes]) -> bytes:
        stop = threading.Timer(RENDER_TIMEOUT_S, expire)
        stop.start()
        try:
            return read()
        finally:
            stop.cancel()

    def following() -> bytes:
        return stdout.readline(_LINE)

    def first() -> bytes:
        with contextlib.suppress(OSError):  # the child ended before it read it all
            stdin.write(pdf)
        with contextlib.suppress(OSError):
            stdin.close()
        return following()

    for number in range(regions):
        line = in_time(following if number else first)
        if fired.is_set():
            yield None
            return
        if not line.endswith(b"\n"):
            return
        yield line.decode().strip() if _DIGEST.fullmatch(line) else None


def render_page(
    pdf: bytes | Callable[[], bytes], page: int, cache_as: tuple[str, str] | None = None
) -> bytes:
    """The whole page at `PAGE_ZOOM`."""
    return render_region(pdf, page, cache_as=cache_as)


def page_sizes(pdf: bytes) -> dict[int, tuple[float, float]]:
    """0-based page -> (width, height) in points, for results stored before they recorded
    page sizes. Raises RenderFailed."""
    out = _child(["sizes"], pdf, SIZES_TIMEOUT_S, most=sandbox.MAX_JSON_OUTPUT)
    try:
        answer = json.loads(out.decode("utf-8").strip().splitlines()[-1])
        sizes = answer["sizes"]
        return {i: (float(w), float(h)) for i, (w, h) in enumerate(sizes)}
    except (ValueError, KeyError, IndexError, TypeError):
        raise RenderFailed() from None


def region_text(pdf: bytes, page: int, clip: BBox) -> str:
    """The words inside `clip` on page `page` (0-based): the text layer of a region the
    reviewer marked. Raises RenderFailed."""
    args = ["text", str(page), _numbers(clip)]
    out = _child(args, pdf, SIZES_TIMEOUT_S, most=sandbox.MAX_JSON_OUTPUT)
    try:
        answer = json.loads(out.decode("utf-8").strip().splitlines()[-1])
        text = answer["text"]
    except (ValueError, KeyError, IndexError, TypeError):
        raise RenderFailed() from None
    if not isinstance(text, str):
        raise RenderFailed()
    return text

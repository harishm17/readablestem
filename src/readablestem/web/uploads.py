"""Upload intake: size limit while streaming, PDF magic bytes, readability and page count.

Uploads are untrusted bytes from the internet, so:

- The size limit is enforced *while the body streams in* (`read_upload_form`), not after
  the whole body has been buffered. A Content-Length over the limit is refused before
  reading anything.
- The file is kept in memory (never spooled to disk; a Word or PowerPoint file is the one
  exception, see `web.office_convert`) and is only stored once every check has passed.
- The PDF is opened in a short-lived child process (`inspect_upload`, see
  `web.pdf_probe`): a malformed file that crashes or hangs MuPDF takes down a child, not
  the web server.

- A body that says (Content-Length) it is more than the person may still store is refused
  before any of it is read (`routes.jobs._storage_refusal`, with the words of a file refused
  after being read).
- At most `MAX_CONCURRENT_UPLOADS` uploads are taken in at once, and one per user
  (`UploadGate`). The file is held once while it is read (`_body_of` hands out the parser's
  buffer, it does not copy it), and a second and third time by the database driver when it is
  stored (measured with SQLite: 3 times in all; Postgres has not been measured). The probe child
  reads it from a pipe. So each costs about three times its size: with the defaults (3 at once,
  up to 100 MB each: `MAX_LARGE_UPLOAD_MB`) that is at most about 900 MB when all three are as
  large as allowed, and near 100 MB for ordinary 5 to 10 MB files, however many requests arrive
  at once; see
  docs/deploy-railway.md, "Request size", for the memory to allow. Over the limit the user
  gets a short "try again in a moment" page before any of the body is read. The next PDFs of an
  upload are checked in the places no upload uses (`ChecksAhead`), at most two in all. No more
  than `MAX_CONCURRENT_UPLOADS` files are checked at once, theirs included (`UploadGate.checking`).

Every rejection is an `UploadRejected` with a category `code`, safe to log.
"""

from __future__ import annotations

import contextlib
import io
import json
import os
import signal
import stat
import subprocess
import sys
import threading
import time
import unicodedata
from collections.abc import AsyncGenerator, Callable, Generator, Iterable
from concurrent.futures import Future, ThreadPoolExecutor, wait
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from starlette.datastructures import UploadFile
from starlette.formparsers import MultiPartException, MultiPartParser
from starlette.requests import Request

from readablestem.core import sandbox, structure_move
from readablestem.core.childenv import child_env
from readablestem.source import intake as source_intake
from readablestem.web import archive_intake, office_convert
from readablestem.web.pdf_probe import (
    EXIT_OUT_OF_MEMORY,
    looks_like_pdf,
)

if TYPE_CHECKING:
    from readablestem.config import Settings
    from readablestem.pipeline.page_type import ImagePageCount

# Room for the multipart boundaries and the small text fields around the file itself.
FORM_OVERHEAD_BYTES = 64 * 1024
INSPECT_TIMEOUT_S = 30.0
# How long a check begun before its file's turn (`ChecksAhead`) keeps its place while another
# person's upload waits for one: then it is stopped, and run again in its file's turn.
GIVE_WAY_S = 10.0
# Status code per rejection code.
REJECTION_STATUS = {
    "missing_file": 400,
    "bad_form": 400,
    "empty": 400,
    "not_pdf": 415,
    "too_large": 413,
    "too_many_files": 400,
    "encrypted": 422,
    "unreadable": 422,
    "damaged": 422,
    "too_slow": 422,  # a child was stopped at its time limit: nothing is known of the file
    "no_pages": 422,
    "too_many_pages": 422,
    "page_too_large": 422,
    "image_too_large": 422,
    "content_too_large": 422,
    "too_many_links": 422,
    "scanned": 422,
    "scanned_ocr": 422,
    "handwritten": 422,
    "handwritten_no_text": 422,
    "no_content": 422,
    # Word and PowerPoint files (web.office_convert).
    "office_unavailable": 422,
    "office_unsupported": 415,
    "office_old_or_locked": 422,
    "office_unsafe": 422,
    "office_failed": 422,
    "office_slow": 422,  # ... and so for a Word or PowerPoint file
    "office_busy": 503,
    "office_budget": 422,  # several Word files in one upload used up the time for them
}


class UploadRejected(Exception):
    """The upload cannot be accepted. `code` is a category (see REJECTION_STATUS);
    `pages` the page count when it is the reason ("too_many_pages")."""

    def __init__(self, code: str, pages: int | None = None) -> None:
        super().__init__(code)
        self.code = code
        self.pages = pages

    @property
    def status_code(self) -> int:
        return REJECTION_STATUS.get(self.code, 400)


class CheckKilled(UploadRejected):
    """The check's child was ended by a SIGKILL this process did not send: the kernel, for want of
    memory. It says as much of what else ran as of the file."""


class GaveWay(UploadRejected):
    """The check was stopped for another person's upload (`UploadGate.must_give_way`): it says
    nothing of the file."""


@dataclass(eq=False)
class CheckPlace:
    """One check's place among the `limit` (`UploadGate.checking`). `upload`: whose it is.
    `ahead`: its file's turn has not come."""

    upload: object
    ahead: bool = False
    since: float = 0.0  # when its child could start
    gave_way: bool = False


@dataclass
class UploadedFile:
    filename: str  # a display name (`safe_filename`)
    data: bytes


@dataclass
class UploadForm:
    fields: dict[str, str]
    files: list[UploadedFile] = field(default_factory=list)  # empty when no file was chosen

    @property
    def filename(self) -> str:
        """The first file's name ("" when none was chosen)."""
        return self.files[0].filename if self.files else ""

    @property
    def data(self) -> bytes | None:
        """The first file's bytes (None when no file was chosen)."""
        return self.files[0].data if self.files else None


def max_upload_bytes(max_upload_mb: int) -> int:
    return max_upload_mb * 1024 * 1024


# The two sizes an upload is held to, each with one name wherever a page or a refusal says it
# (SW12). Both are read from the settings, never typed:
# - "one document" (`max_pages_per_job`, `max_upload_mb`): converted as it is;
# - "one file" (`source_page_limit`, `upload_limit_mb`): the most one upload may be. A file
#   bigger than one document is kept so its pages can be chosen, in parts that are documents.
def one_document(settings: Settings) -> str:
    """The size of one document, as the pages say it: "100 pages and 50 MB"."""
    return f"{settings.max_pages_per_job} pages and {settings.max_upload_mb} MB"


def zip_limits() -> str:
    """What a project zip may be, as the pages say it: "20 MB, 100 MB unpacked and 500 files", read
    from the limits the intake enforces (`archive_intake.DEFAULT_LIMITS`)."""
    limits = archive_intake.DEFAULT_LIMITS
    mb = 1024 * 1024
    return (
        f"{limits.max_zip_bytes // mb} MB, {limits.max_unpacked_bytes // mb} MB unpacked and "
        f"{limits.max_entries} files"
    )


def latex_limits() -> dict[str, object]:
    """What the LaTeX help says of a source, read from the limits the intake enforces: one
    `.tex` file, all the text of a zip, one file in a zip, and how deep a path may go."""
    mb = 1024 * 1024
    return {
        "tex_file_limit": f"{source_intake.MAX_TEXT_FILE_BYTES // mb} MB",
        "tex_total_limit": f"{source_intake.MAX_TEXT_TOTAL_BYTES // mb} MB",
        "zip_member_limit": f"{archive_intake.DEFAULT_LIMITS.max_file_bytes // mb} MB",
        "zip_depth": archive_intake.DEFAULT_LIMITS.max_depth,
    }


def one_file(settings: Settings) -> str:
    """The size of one file, as the pages say it: "500 pages and 100 MB"."""
    return f"{settings.source_page_limit} pages and {settings.upload_limit_mb} MB"


@dataclass
class UploadGate:
    """Bounds uploads in progress: `limit` in total and one per user (module docstring).

    `enter(user_id)` returns None when admitted (call `leave(user_id)` afterwards, in a
    `finally`), else the reason: "busy" (too many in total) or "own_upload" (this user
    already has one in progress). Per process; each instance has its own memory.

    A place no upload uses may be lent to a file that is checked before its turn
    (`ChecksAhead`): `lend()` says whether one was free, `give_back()` returns it. Lending never
    keeps an upload out, and nothing is lent while uploads and loans fill the places: at most
    `limit - 1` files are checked ahead in the whole process.

    A check runs inside `checking()`: at most `limit` children at once, as many as with no file
    ahead, so the memory hostile files can fill is the same. An upload that comes while files are
    checked ahead may wait for one of them; nothing more is lent then. A file whose turn it is gets
    the next free place, and one check ahead that has had `GIVE_WAY_S` stops for each that waits
    (`must_give_way`). There is always one to stop: at most `limit` files have their turn.
    """

    limit: int
    _users: set[str] = field(default_factory=set)
    _lent: int = 0
    _lock: threading.Lock = field(default_factory=threading.Lock, repr=False)
    _places: threading.Condition = field(default_factory=threading.Condition, repr=False)
    _asking: list[CheckPlace] = field(default_factory=list, repr=False)
    _checked: list[CheckPlace] = field(default_factory=list, repr=False)

    @contextlib.contextmanager
    def checking(self, place: CheckPlace) -> Generator[None]:
        def free() -> bool:  # and `place` is the next: first the files whose turn it is
            first = min(self._asking, key=lambda asking: asking.ahead)
            return len(self._checked) < self.limit and first is place

        with self._places:
            self._asking.append(place)
            try:
                self._places.wait_for(free)
                place.since = time.monotonic()
                self._checked.append(place)
            finally:
                self._asking.remove(place)
                self._places.notify_all()
        try:
            yield
        finally:
            with self._places:
                self._checked.remove(place)
                self._places.notify_all()

    def has_its_turn(self, place: CheckPlace) -> None:
        """The turn of a file checked ahead has come: its check is no longer stopped for others."""
        with self._places:
            place.ahead = False
            self._places.notify_all()

    def must_give_way(self, place: CheckPlace) -> bool:
        """Whether the check in `place` must stop now: it is ahead of its file's turn, has had
        `GIVE_WAY_S`, and a file of another upload whose turn it is waits for a place that no
        other check is already giving up."""
        with self._places:
            if place.ahead and time.monotonic() - place.since >= GIVE_WAY_S:
                asking = sum(not p.ahead and p.upload is not place.upload for p in self._asking)
                coming = self.limit - len(self._checked) + sum(p.gave_way for p in self._checked)
                place.gave_way = place.gave_way or asking > coming
            return place.gave_way

    def enter(self, user_id: str) -> str | None:
        with self._lock:
            if user_id in self._users:
                return "own_upload"
            if len(self._users) >= self.limit:
                return "busy"
            self._users.add(user_id)
            return None

    def leave(self, user_id: str) -> None:
        with self._lock:
            self._users.discard(user_id)

    def lend(self) -> bool:
        with self._lock:
            if len(self._users) + self._lent >= self.limit:
                return False
            self._lent += 1
            return True

    def give_back(self) -> None:
        with self._lock:
            self._lent -= 1


class _InMemoryParser(MultiPartParser):
    # Keep the file in memory (the default spools to a temp file after 1 MB) so document
    # bytes never touch the server's disk. Memory is bounded by the streaming limit.
    spool_max_size = 2**31


async def read_upload_form(
    request: Request,
    *,
    max_bytes: int,
    max_total_bytes: int | None = None,
    max_files: int = 1,
) -> UploadForm:
    """Parse a multipart upload of up to `max_files` files, refusing a file of more than
    `max_bytes` and a body of more than `max_total_bytes` (default `max_bytes`: with one
    file, the same limit) of file data.

    Raises UploadRejected("too_large") as soon as the body exceeds the limit (plus a
    little room for the form fields), UploadRejected("too_many_files") for more than
    `max_files` files, and UploadRejected("bad_form") for malformed bodies.
    """
    total = max_bytes if max_total_bytes is None else max(max_total_bytes, max_bytes)
    limit = total + FORM_OVERHEAD_BYTES
    declared = request.headers.get("content-length")
    if declared is not None and declared.isdecimal() and int(declared) > limit:
        raise UploadRejected("too_large")
    content_type = request.headers.get("content-type", "")
    if not content_type.startswith("multipart/form-data"):
        raise UploadRejected("bad_form")

    async def limited() -> AsyncGenerator[bytes]:
        received = 0
        async for chunk in request.stream():
            received += len(chunk)
            if received > limit:
                raise UploadRejected("too_large")
            yield chunk

    parser = _InMemoryParser(
        request.headers, limited(), max_files=max_files + 1, max_fields=20, max_part_size=64 * 1024
    )
    try:
        form = await parser.parse()
    except MultiPartException:
        raise UploadRejected("bad_form") from None
    try:
        fields: dict[str, str] = {}
        uploads: list[UploadFile] = []
        for key, value in form.multi_items():
            if isinstance(value, str):
                fields.setdefault(key, value)
            elif key == "pdf" and value.filename:
                uploads.append(value)
        if len(uploads) > max_files:
            raise UploadRejected("too_many_files")
        files = []
        for upload in uploads:
            data = _body_of(upload)
            if len(data) > max_bytes:
                raise UploadRejected("too_large")
            files.append(UploadedFile(safe_filename(upload.filename), data))
        return UploadForm(fields=fields, files=files)
    finally:
        await form.close()


def _body_of(upload: UploadFile) -> bytes:
    """The bytes of an uploaded file, without a second copy of them. The parser keeps the file
    in a `BytesIO` (`_InMemoryParser`), and `read()` copies it, so a 100 MB file peaked at
    twice its size; `getvalue()` hands out the buffer itself. A file that is not in memory (not
    the case here) is read."""
    held = getattr(upload.file, "_file", None)  # SpooledTemporaryFile's in-memory buffer
    if isinstance(held, io.BytesIO):
        return held.getvalue()
    upload.file.seek(0)
    return upload.file.read()


def safe_filename(raw: str | None, *, limit: int = 200) -> str:
    """Display name for an uploaded file: base name only, no control characters, bounded.

    The filename is document-derived: it is shown to its owner and deleted with the job,
    never logged.
    """
    name = (raw or "").replace("\\", "/").rsplit("/", 1)[-1]
    name = "".join(ch for ch in name if unicodedata.category(ch)[0] != "C").strip()
    if len(name) > limit:
        stem, dot, ext = name.rpartition(".")
        short_ext = dot and len(ext) <= 10
        name = (stem[: limit - len(ext) - 1] + dot + ext) if short_ext else name[:limit]
    return name or "document.pdf"


# --------------------------------------------------------------------------- isolation


def inspect_pdf_isolated(
    data: bytes,
    *,
    max_pages: int,
    timeout_s: float = INSPECT_TIMEOUT_S,
    allow_image_pages: bool = False,
) -> int:
    """The page count, or UploadRejected, from `web.pdf_probe.inspect` in a child process; a crash
    is "unreadable", a check stopped at `timeout_s` "too_slow".

    Cheap checks (empty, magic bytes) run here first so obvious junk never starts a child.
    Costs about 0.1 s per upload. Call it from a worker thread, not the event loop.
    """
    return inspect_pdf_detail(
        data, max_pages=max_pages, timeout_s=timeout_s, allow_image_pages=allow_image_pages
    )[0]


def inspect_pdf_detail(
    data: bytes,
    *,
    max_pages: int,
    timeout_s: float = INSPECT_TIMEOUT_S,
    allow_image_pages: bool = False,
    count_image_pages: bool = False,
) -> tuple[int, ImagePageCount]:
    """`(pages, image_pages)`: `inspect_pdf_isolated` and, when `allow_image_pages` (the person
    asked for scanned and handwritten pages to be converted) or `count_image_pages` (the
    deployment offers to read them), how many pages the probe found the image page pass would
    read, by kind, "at least" when some page's drawings were not analysed
    (`page_type.ImagePageCount`; none without either)."""
    return _probe(
        data,
        max_pages=max_pages,
        timeout_s=timeout_s,
        allow_image_pages=allow_image_pages,
        count_image_pages=count_image_pages,
    )


def inspect_upload(
    data: bytes,
    *,
    max_pages: int,
    timeout_s: float = INSPECT_TIMEOUT_S,
    allow_image_pages: bool = False,
    count_image_pages: bool = False,
    max_bytes: int | None = None,
    give_way: Callable[[], bool] | None = None,
) -> tuple[int, ImagePageCount, bytes]:
    """`inspect_pdf_detail` for an upload, and the upload's bytes: the PDF as MuPDF may run it
    (`core.structure_move`: its structure tree moved to a private key, so no page of it is ever
    run with a tree to walk). One child for each file, in its own time (`pdf_probe`, the `check`
    mode): it does the checks that load no page, gives back the moved bytes, and runs the page
    checks on them only once they are all here (`_take_checked`), so a page cannot change what is
    stored. The moved bytes are at most `structure_move.moved_cap(len(data), max_bytes)`
    (`max_bytes` is the most a stored file may be): over it the upload is "too_large", and the
    child's output is not read past it. Raises `UploadRejected`; `GaveWay` where `give_way`,
    asked a few times a second, said to stop."""
    _pdf_or_reject(data)
    first, moved, last = _run_check_child(
        [
            "check",
            str(max_pages),
            str(len(data)),
            "-" if max_bytes is None else str(max_bytes),
            *_page_words(allow_image_pages, count_image_pages),
        ],
        data,
        timeout_s,
        structure_move.moved_cap(len(data), max_bytes),
        give_way,
    )
    pages = _answer(first)["pages"]
    found = _image_pages(_answer(last))
    if not looks_like_pdf(moved):
        raise UploadRejected("unreadable")
    return pages, found, moved


type Checked = tuple[int, ImagePageCount, bytes]  # what `inspect_upload` gives
type Check = Callable[[bytes, float, Callable[[], bool]], Checked]  # its bytes, seconds, `give_way`


class ChecksAhead:
    """The PDFs of one upload, the next ones checked while one has its turn: each in its own
    child as ever (`check`: `inspect_upload`), as many as the gate has free places for
    (`UploadGate.lend`). `take` gives a file's answer in its turn, so what is done with the
    answers, and in which order, does not change. A place is lent until its file's turn, so the
    moved bytes that wait are bounded with the children. Leaving the `with` waits for the
    children that still run.

    A check has the same time ahead as in its file's turn. After `GIVE_WAY_S`, if another
    person's upload waits for a place, one that is still ahead is stopped, and run again when its
    file's turn comes; the others go on. From its file's turn on it is not stopped for anyone."""

    def __init__(self, gate: UploadGate, files: Iterable[bytes], check: Check) -> None:
        self._gate = gate
        self._check = check
        self._waiting = dict.fromkeys(files)  # in order; a file sent twice is checked once
        self._ahead: dict[bytes, tuple[Future[Checked], CheckPlace, float]] = {}
        self._pool = ThreadPoolExecutor(gate.limit, thread_name_prefix="check-ahead")
        # Spent on a check that was run again, or on waiting for a place: not the files' own time.
        self.lost_s = 0.0

    def __enter__(self) -> ChecksAhead:
        return self

    def __exit__(self, *_: object) -> None:
        self._pool.shutdown(wait=True)
        for _file in self._ahead:
            self._gate.give_back()
        self._ahead.clear()

    def take(self, data: bytes, timeout_s: float, check: Check | None = None) -> Checked:
        """`check` of `data` in at most `timeout_s`, begun before if there was a place
        (`check`: another one than the upload's, for a file that is checked a second time). Files
        checked side by side slow each other where the processors are few, and share the memory, so
        a "too_slow" or a `CheckKilled` among them is not believed: the file is checked again with
        nothing of this upload beside it, and the rest one after another. One that gave way is run
        again with the time it had, beside the others."""
        started, lost_s = time.monotonic(), self.lost_s
        check = check or self._check
        self._waiting.pop(data, None)
        begun = self._ahead.pop(data, None)
        if begun is not None:
            self._gate.has_its_turn(begun[1])
            self._gate.give_back()
        while self._waiting and self._gate.lend():
            following = next(iter(self._waiting))
            del self._waiting[following]
            place = CheckPlace(self, ahead=True)
            try:
                ahead = self._pool.submit(self._run, self._check, following, timeout_s, place)
            except RuntimeError:  # no thread can start: one file after another, as without places
                self._gate.give_back()
                self._waiting.clear()
                break
            self._ahead[following] = ahead, place, timeout_s
        beside = begun is not None
        try:
            if begun is not None:
                with contextlib.suppress(GaveWay):
                    return begun[0].result()
                timeout_s = max(timeout_s, begun[2])
            beside = not all(ahead.done() for ahead, _, _ in self._ahead.values())
            checked = self._run(check, data, timeout_s, CheckPlace(self))
            if begun is not None:  # a good file: what giving way cost it is not its own time
                self.lost_s = lost_s + time.monotonic() - started
            return checked
        except UploadRejected as exc:
            if not beside or not (exc.code == "too_slow" or isinstance(exc, CheckKilled)):
                raise
        self._waiting.clear()
        wait([ahead for ahead, _, _ in self._ahead.values()])
        self.lost_s = lost_s + time.monotonic() - started
        return self._run(check, data, timeout_s, CheckPlace(self))

    def _run(self, check: Check, data: bytes, timeout_s: float, place: CheckPlace) -> Checked:
        """`check` once `place` is given. The wait for it is the upload's own, unless the file is
        checked ahead."""
        own, asked = not place.ahead, time.monotonic()
        with self._gate.checking(place):
            if own:
                self.lost_s += time.monotonic() - asked
            return check(data, timeout_s, lambda: self._gate.must_give_way(place))


def _run_child(args: list[str], data: bytes, timeout_s: float) -> bytes:
    """The stdout of a `pdf_probe` child that reads `data`; `UploadRejected("too_slow")` where it
    does not finish in time (a long file can be a good one), `"unreadable"` where it cannot start,
    `"too_large"` where it ran out of memory without an answer (`_out_of_memory`). The child is
    told the bytes are moved where `data` is `structure_move.Moved`: the server vouches for
    them."""
    command = [sys.executable, "-m", "readablestem.web.pdf_probe", *args]
    try:
        # no secrets, and confined: no other process's environment, no network. MuPDF's own
        # messages (stderr) are discarded, never logged.
        env = child_env(moved=isinstance(data, structure_move.Moved))
        completed = sandbox.run_confined(command, env, data, timeout_s)
    except subprocess.TimeoutExpired:
        raise UploadRejected("too_slow") from None
    except OSError:
        raise UploadRejected("unreadable") from None
    if _out_of_memory(completed.returncode):
        raise UploadRejected("too_large")
    return completed.stdout


GIVE_WAY_POLL_S = 0.2  # between two looks at whether a check must give way
ANSWER_ROOM = 4096  # a line the `check` child answers with, before the moved bytes and after


def _run_check_child(
    args: list[str],
    data: bytes,
    timeout_s: float,
    max_bytes: int,
    give_way: Callable[[], bool] | None,
) -> tuple[bytes, bytes, bytes]:
    """`(first line, moved bytes, last line)` of the `check` child (`_take_checked`)."""
    with sandbox.confined(
        [sys.executable, "-m", "readablestem.web.pdf_probe", *args], child_env()
    ) as (argv, env):
        try:
            child = subprocess.Popen(
                argv,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,  # MuPDF's own messages are discarded, never logged
                env=env,
            )
        except OSError:
            raise UploadRejected("unreadable") from None
        return _take_checked(child, data, timeout_s, max_bytes, give_way)


def _take_checked(
    child: subprocess.Popen[bytes],
    data: bytes,
    timeout_s: float,
    max_bytes: int,
    give_way: Callable[[], bool] | None,
) -> tuple[bytes, bytes, bytes]:
    """Feed `data` to the `check` child and take what it says: a line that gives the number of
    the moved bytes, exactly that many bytes, and the line of the page checks. The child's stdin
    ends only when all the bytes are here, and the child loads no page before that, so nothing a
    page does can reach them.

    `UploadRejected`: "too_large" where the bytes would be over `max_bytes` (none of them is
    read) or the child ran out of memory without an answer (`_out_of_memory`); "too_slow" where
    it was stopped at `timeout_s` (`GaveWay` where `give_way` said so); "unreadable" where it
    did not end with exit code 0 (it died, before or after the bytes: they are not taken), or gave
    fewer bytes than it said, or anything but one line after them."""
    stopped: list[UploadRejected] = []  # why this process ended the child, if it did
    ended = threading.Event()  # nothing is left to stop
    stop_at = time.monotonic() + timeout_s
    taken = threading.Event()  # the moved bytes are here (or the child is stopped)

    def watch() -> None:
        while not ended.wait(max(0.0, min(stop_at - time.monotonic(), GIVE_WAY_POLL_S))):
            if time.monotonic() >= stop_at:
                stopped.append(UploadRejected("too_slow"))
            elif give_way is not None and give_way():
                stopped.append(GaveWay("too_slow"))
            else:
                continue
            sandbox.stop(child)
            return

    watcher = threading.Thread(target=watch, daemon=True)

    def feed() -> None:
        assert child.stdin is not None
        with contextlib.suppress(OSError, ValueError):  # the child ended before it read it all
            child.stdin.write(data)
            child.stdin.flush()
            taken.wait()
        with contextlib.suppress(OSError, ValueError):
            child.stdin.close()

    feeder = threading.Thread(target=feed, daemon=True)
    try:
        watcher.start()
        feeder.start()
        assert child.stdout is not None
        first = child.stdout.readline(ANSWER_ROOM)
        size = _said_bytes(first)
        if size > max_bytes:
            raise UploadRejected("too_large")
        moved = child.stdout.read(size)
        taken.set()
        last = child.stdout.read(ANSWER_ROOM + 1)
        if len(last) > ANSWER_ROOM:
            raise UploadRejected("unreadable")
        status = child.wait()
    finally:
        ended.set()
        sandbox.stop(child)  # one that is done is not touched; one still running is stopped
        taken.set()
        if feeder.ident is not None:  # else no thread could start
            feeder.join()
    if stopped:
        raise stopped[0]
    if status == -signal.SIGKILL:
        raise CheckKilled("too_large")
    if status != 0:  # a child that died has not said it all, whatever it said
        raise UploadRejected("too_large" if _out_of_memory(status) else "unreadable")
    if len(moved) != size:
        raise UploadRejected("unreadable")
    return first, moved, last


def _said_bytes(line: bytes) -> int:
    """How many moved bytes the `check` child says follow its first line: none after a refusal
    or a line that is no answer (`_answer` then says why)."""
    try:
        size = json.loads(line).get("bytes", 0)
    except (ValueError, AttributeError):
        return 0
    return size if isinstance(size, int) and size > 0 else 0


def _out_of_memory(status: int) -> bool:
    """Whether a child's exit status is the address-space cap ending an allocation outside any
    handler of its own (`EXIT_OUT_OF_MEMORY`), or SIGKILL that this process did not send: the
    kernel's OOM killer. Only the kind is read."""
    return status in (EXIT_OUT_OF_MEMORY, -signal.SIGKILL)


def _answer(line: bytes) -> dict:
    """A child's one JSON line as a dict, or `UploadRejected` for a rejection it says or a
    line that is none."""
    try:
        answer = json.loads(line.decode("utf-8").strip())
    except ValueError:
        raise UploadRejected("unreadable") from None
    if not isinstance(answer, dict):
        raise UploadRejected("unreadable")
    if answer.get("ok") is True and isinstance(answer.get("pages"), int):
        return answer
    code = answer.get("code")
    pages = answer.get("pages")
    raise UploadRejected(
        code if code in REJECTION_STATUS else "unreadable",
        pages if isinstance(pages, int) and not isinstance(pages, bool) else None,
    )


def _pdf_or_reject(data: bytes) -> None:
    if not data:
        raise UploadRejected("empty")
    if not looks_like_pdf(data):
        raise UploadRejected("not_pdf")


def _page_words(allow_image_pages: bool, count_image_pages: bool) -> list[str]:
    """What the child is told of scanned and handwritten pages (`pdf_probe`, module text)."""
    return ["image_pages"] if allow_image_pages else ["count"] if count_image_pages else []


def _probe(
    data: bytes,
    *,
    max_pages: int,
    timeout_s: float,
    allow_image_pages: bool,
    count_image_pages: bool,
) -> tuple[int, ImagePageCount]:
    """The probe child's answer, `(pages, image_pages)`. Raises `UploadRejected`."""
    _pdf_or_reject(data)
    out = _run_child(
        [str(max_pages), *_page_words(allow_image_pages, count_image_pages)], data, timeout_s
    )
    lines = out.decode("utf-8", "replace").strip().splitlines()
    answer = _answer(lines[-1].encode() if lines else b"")
    return answer["pages"], _image_pages(answer)


def _image_pages(answer: dict) -> ImagePageCount:
    """The image pages the page checks counted (none where they were not asked to)."""
    from readablestem.pipeline.page_type import ImagePageCount

    counts = answer.get("image_pages")
    counts = counts if isinstance(counts, dict) else {}

    def count(key: str) -> int:
        value = counts.get(key)
        return value if isinstance(value, int) and not isinstance(value, bool) else 0

    return ImagePageCount(
        max(count("scanned"), 0),
        max(count("handwritten"), 0),
        max(count("unread"), 0),
        max(count("unanalysed"), 0),
    )


class ExtractFailed(Exception):
    """Some pages could not be cut out of a PDF (it is damaged, or the child failed)."""


EXTRACT_TIMEOUT_S = 60.0


def extract_part_isolated(
    data: bytes, pages: list[int], *, shrink: bool = False, timeout_s: float = EXTRACT_TIMEOUT_S
) -> bytes:
    """A new PDF of just the 0-based `pages` of `data` (in that order), cut out in a child
    process like the probe, with the pictures sharper than `pdf_probe.SHRINK_ABOVE_DPI`
    saved at `SHRINK_TO_DPI` when `shrink`. Raises `ExtractFailed`, or `UploadRejected("too_slow")`
    where it took over `timeout_s`. Call it from a worker thread, not the event loop."""
    spec = ",".join(str(p) for p in pages)
    command = [
        sys.executable,
        "-m",
        "readablestem.web.pdf_probe",
        "extract",
        spec,
        "1" if shrink else "0",
    ]
    try:
        env = child_env(moved=isinstance(data, structure_move.Moved))
        completed = sandbox.run_confined(command, env, data, timeout_s)
    except subprocess.TimeoutExpired:
        raise UploadRejected("too_slow") from None
    except OSError:
        raise ExtractFailed from None
    if completed.returncode != 0 or not looks_like_pdf(completed.stdout):
        raise ExtractFailed
    return completed.stdout


OUTLINE_TIMEOUT_S = 15.0


def outline_starts_isolated(data: bytes, *, timeout_s: float = OUTLINE_TIMEOUT_S) -> list[int]:
    """The 0-based pages where the PDF's top-level bookmarks point, read in a child process
    like the probe; empty when it has none or anything goes wrong (the suggestion then cuts
    evenly). Call it from a worker thread, not the event loop."""
    command = [sys.executable, "-m", "readablestem.web.pdf_probe", "outline"]
    try:
        env = child_env(moved=isinstance(data, structure_move.Moved))
        completed = sandbox.run_confined(command, env, data, timeout_s)
        if completed.returncode != 0:
            return []
        answer = json.loads(completed.stdout.decode("utf-8").strip().splitlines()[-1])
        starts = answer["starts"]
        return [p for p in starts if isinstance(p, int)] if isinstance(starts, list) else []
    except (subprocess.TimeoutExpired, OSError, ValueError, KeyError, IndexError):
        return []


# --------------------------------------------------------------------------- Word and PowerPoint

OFFICE_WAIT_S = 5.0  # how long a second conversion waits for the first before "busy"
OFFICE_OVERHEAD_S = 20.0  # the wrapper's own time on top of LibreOffice's
# One LibreOffice at a time per instance: it is the heaviest thing the app starts (hundreds
# of megabytes), and the instance is sized for one.
_OFFICE_SLOT = threading.BoundedSemaphore(1)


def is_office_upload(data: bytes) -> bool:
    """Not a PDF, but a ZIP or an old Office container: it goes to the converter."""
    return not looks_like_pdf(data) and office_convert.looks_like_office(data)


def convert_office_isolated(
    data: bytes, *, soffice: str | None, timeout_s: float = office_convert.DEFAULT_TIMEOUT_S
) -> tuple[bytes, office_convert.Census]:
    """A Word or PowerPoint file as a tagged PDF, made in a child process
    (`web.office_convert`), with the census the child counted in the file (what the PDF route
    does with it), or `UploadRejected` with a category. Call it from a worker thread. The
    caller probes the PDF afterwards like any upload."""
    if soffice is None:
        raise UploadRejected("office_unavailable")
    if not _OFFICE_SLOT.acquire(timeout=OFFICE_WAIT_S):
        raise UploadRejected("office_busy")
    try:
        return _run_office_child(data, soffice, timeout_s)
    finally:
        _OFFICE_SLOT.release()


WORD_CHECK_TIMEOUT_S = 30.0


def check_word_isolated(data: bytes) -> tuple[office_convert.Census, int]:
    """The gate of the Word reader (`source.docx_package.check`) run in a child process, as
    the conversion is: the file's census and the pages it will count as, or `UploadRejected`
    with the category the Office route uses for the same file. Nothing is converted."""
    command = [sys.executable, "-m", "readablestem.web.office_convert", "--check"]
    out = _office_child(command, data, WORD_CHECK_TIMEOUT_S)
    try:
        answer = json.loads(out.partition(b"\n")[0].decode("utf-8"))
    except ValueError:
        raise UploadRejected("office_failed") from None
    if isinstance(answer, dict) and answer.get("ok") is True:
        pages = answer.get("pages")
        try:
            census = office_convert.Census.from_json(answer.get("census"))
        except ValueError:
            raise UploadRejected("office_failed") from None
        if isinstance(pages, int) and not isinstance(pages, bool) and pages >= 1:
            return census, pages
        raise UploadRejected("office_failed")
    code = answer.get("code") if isinstance(answer, dict) else None
    raise UploadRejected(code if code in REJECTION_STATUS else "office_failed")


def _run_office_child(
    data: bytes, soffice: str, timeout_s: float
) -> tuple[bytes, office_convert.Census]:
    command = [sys.executable, "-m", "readablestem.web.office_convert", soffice, str(timeout_s)]
    out = _office_child(command, data, timeout_s + OFFICE_OVERHEAD_S, soffice=soffice)
    header, _, body = out.partition(b"\n")
    try:
        answer = json.loads(header.decode("utf-8"))
    except ValueError:
        raise UploadRejected("office_failed") from None
    if isinstance(answer, dict) and answer.get("ok") is True and body.startswith(b"%PDF-"):
        try:
            return body, office_convert.Census.from_json(answer.get("census"))
        except ValueError:  # a child that sends no census is not the one that was started
            raise UploadRejected("office_failed") from None
    code = answer.get("code") if isinstance(answer, dict) else None
    raise UploadRejected(code if code in REJECTION_STATUS else "office_failed")


# LibreOffice makes its single-instance pipe in /tmp whatever TMPDIR says (sal's pipe code), and
# will not start without it. A confined child that runs it may make a socket there and nothing
# else; it cannot remove the pipe, so its parent does.
_OFFICE_PIPE_DIR = "/tmp"


def _office_pipes() -> set[str]:
    """LibreOffice's pipes in `_OFFICE_PIPE_DIR` that this user owns."""
    found: set[str] = set()
    with contextlib.suppress(OSError), os.scandir(_OFFICE_PIPE_DIR) as entries:
        for entry in entries:
            if not entry.name.startswith("OSL_PIPE_"):
                continue
            with contextlib.suppress(OSError):
                info = entry.stat(follow_symlinks=False)
                if stat.S_ISSOCK(info.st_mode) and info.st_uid == os.getuid():
                    found.add(entry.path)
    return found


def _office_child(
    command: list[str], data: bytes, timeout_s: float, *, soffice: str | None = None
) -> bytes:
    """The stdout of an Office child (`web.office_convert`) given `data`, confined
    (`sandbox.confined`: LibreOffice writes only its private folder; with `soffice`, the program
    it runs, its install is executable and it makes its pipe in `_OFFICE_PIPE_DIR`, removed
    here), in a process group of its own that is ended with it (`sandbox.stop`);
    `UploadRejected("office_failed")` where it cannot start, `"office_slow"` where it does not end
    in `timeout_s`."""
    libreoffice = soffice is not None
    sockets = (_OFFICE_PIPE_DIR,) if libreoffice else ()
    programs = (office_convert.install_folder(soffice),) if soffice is not None else ()
    before = _office_pipes() if libreoffice else set()
    with sandbox.confined(command, child_env(), sockets=sockets, programs=programs) as (argv, env):
        try:
            child = subprocess.Popen(
                argv,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,  # whatever LibreOffice says is discarded, never logged
                env=env,
                start_new_session=True,
            )
        except OSError:
            raise UploadRejected("office_failed") from None
        try:
            out, _ = child.communicate(data, timeout=timeout_s)
        except subprocess.TimeoutExpired:
            raise UploadRejected("office_slow") from None
        except OSError:
            raise UploadRejected("office_failed") from None
        finally:
            sandbox.stop(child, group=True)  # LibreOffice starts helpers
            for pipe in (_office_pipes() - before) if libreoffice else ():
                with contextlib.suppress(OSError):
                    os.unlink(pipe)
    return out

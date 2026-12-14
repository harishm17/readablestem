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
  at once (the limit was set when Cloud Run sent up to 20 at a time); see
  docs/deploy-railway.md, "Request size", for the memory to allow. A batch zip
  (`FEATURE_BATCH_ZIP`, docs/web.md "memory, per request") adds to that the text of its `.tex`
  files (24 MB) and one unpacked document (at most 100 MB, the budget of
  `min(2 x MAX_UPLOAD_MB, MAX_LARGE_UPLOAD_MB)`): about 425 MB a request against 300 MB for a
  plain large upload, so 3 at once stay near 1.3 GB, inside the 2 GB the service is sized at;
  a batch is the largest consumer, by that one document. Over the limit the user
  gets a short "try again in a moment" page before any of the body is read.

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
from collections.abc import AsyncGenerator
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
    ProbeRejected,
    looks_like_pdf,
    probe,
)

if TYPE_CHECKING:
    from readablestem.config import Settings
    from readablestem.pipeline.page_type import ImagePageCount

# Room for the multipart boundaries and the small text fields around the file itself.
FORM_OVERHEAD_BYTES = 64 * 1024
INSPECT_TIMEOUT_S = 30.0
# Files in one upload (each becomes a document of its own; `routes.jobs`).
MAX_FILES_PER_UPLOAD = 10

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


def zip_limits(unpacked_bytes: int | None = None) -> str:
    """What a zip may be, as the pages say it: "20 MB, 100 MB unpacked and 500 files", read
    from the limits the intake enforces (`archive_intake.DEFAULT_LIMITS`); `unpacked_bytes`
    for a zip of documents, whose unpacked size is the request's budget."""
    limits = archive_intake.DEFAULT_LIMITS
    mb = 1024 * 1024
    unpacked = limits.max_unpacked_bytes if unpacked_bytes is None else unpacked_bytes
    return (
        f"{limits.max_zip_bytes // mb} MB, {unpacked // mb} MB unpacked and "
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
    """

    limit: int
    _users: set[str] = field(default_factory=set)
    _lock: threading.Lock = field(default_factory=threading.Lock, repr=False)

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

    @property
    def in_progress(self) -> int:
        with self._lock:
            return len(self._users)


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


def inspect_pdf(data: bytes, *, max_pages: int, allow_image_pages: bool = False) -> int:
    """Return the page count, or raise UploadRejected. In-process: prefer the isolated one."""
    try:
        return probe(data, max_pages=max_pages, allow_image_pages=allow_image_pages)
    except ProbeRejected as exc:
        raise UploadRejected(exc.code, exc.pages) from None


# --------------------------------------------------------------------------- isolation


def inspect_pdf_isolated(
    data: bytes,
    *,
    max_pages: int,
    timeout_s: float = INSPECT_TIMEOUT_S,
    allow_image_pages: bool = False,
) -> int:
    """`inspect_pdf` in a child process (`web.pdf_probe`); a crash or hang is "unreadable".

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
) -> tuple[int, ImagePageCount, bytes]:
    """`inspect_pdf_detail` for an upload, and the upload's bytes: the PDF as MuPDF may run it
    (`core.structure_move`: its structure tree moved to a private key, so no page of it is ever
    run with a tree to walk). Two children, each in its own time: `move` does the checks that
    load no page and writes the moved bytes; the probe then runs the page checks on them (told
    they are moved: the file is moved once), so a file that would take MuPDF long to run never
    reaches a page run with its tree. The time given is shared between them, two thirds to the
    move. The moved bytes are at most
    `structure_move.moved_cap(len(data), max_bytes)` (`max_bytes` is the most a stored file may
    be): over it the upload is "too_large", and the child's output is not read past it. Raises
    `UploadRejected`."""
    started = time.monotonic()
    pages, moved = _move(
        data, max_pages=max_pages, max_bytes=max_bytes, timeout_s=timeout_s * 2 / 3
    )
    left = max(timeout_s - (time.monotonic() - started), 1.0)
    _, found = _probe(
        moved,
        max_pages=max_pages,
        timeout_s=left,
        allow_image_pages=allow_image_pages,
        count_image_pages=count_image_pages,
        moved=True,
    )
    return pages, found, moved


def _run_child(args: list[str], data: bytes, timeout_s: float, *, moved: bool = False) -> bytes:
    """The stdout of a `pdf_probe` child that reads `data`; `UploadRejected("unreadable")` where
    it does not finish in time or cannot start, `"too_large"` where it ran out of memory without
    an answer (`_out_of_memory`). The child is told the bytes are moved where
    `moved` or `data` is `structure_move.Moved`: the server vouches for them."""
    command = [sys.executable, "-m", "readablestem.web.pdf_probe", *args]
    try:
        # no secrets, and confined: no other process's environment, no network. MuPDF's own
        # messages (stderr) are discarded, never logged.
        env = child_env(moved=moved or isinstance(data, structure_move.Moved))
        completed = sandbox.run_confined(command, env, data, timeout_s)
    except (subprocess.TimeoutExpired, OSError):
        raise UploadRejected("unreadable") from None
    if _out_of_memory(completed.returncode):
        raise UploadRejected("too_large")
    return completed.stdout


MOVE_ANSWER_ROOM = 4096  # the line the `move` child answers with, before the moved bytes


def _run_move_child(
    args: list[str], data: bytes, timeout_s: float, max_bytes: int
) -> tuple[bytes, bytes]:
    """`(answer line, moved bytes)` from the `move` child, which is stopped where its output is
    over `max_bytes` (and a line for its answer): `UploadRejected("too_large")`. The bytes are
    read as they come, so nothing over the cap is held here. A child that does not end with exit
    code 0 (it died part-way through its output) gives `UploadRejected("unreadable")`, never
    its bytes; one that ran out of memory without an answer (`_out_of_memory`), "too_large"."""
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
        return _read_moved(child, data, timeout_s, max_bytes)


def _read_moved(
    child: subprocess.Popen[bytes], data: bytes, timeout_s: float, max_bytes: int
) -> tuple[bytes, bytes]:
    fired = threading.Event()

    def expire() -> None:
        fired.set()
        sandbox.stop(child)

    stop = threading.Timer(timeout_s, expire)
    stop.start()

    def feed() -> None:
        try:
            assert child.stdin is not None
            child.stdin.write(data)
            child.stdin.close()
        except (OSError, ValueError):  # the child ended before it read it all
            pass

    feeder = threading.Thread(target=feed, daemon=True)
    feeder.start()
    body = bytearray()
    try:
        assert child.stdout is not None
        line = child.stdout.readline(MOVE_ANSWER_ROOM)
        while chunk := child.stdout.read(1 << 16):
            body += chunk
            if len(body) > max_bytes:
                raise UploadRejected("too_large")
        status = child.wait()
    finally:
        stop.cancel()
        sandbox.stop(child)  # one that is done is not touched; one still running is stopped
        feeder.join()
    if fired.is_set() or status != 0:  # a child that died has not said it all, whatever it said
        raise UploadRejected(
            "too_large" if not fired.is_set() and _out_of_memory(status) else "unreadable"
        )
    return line, bytes(body)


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


def _move(
    data: bytes, *, max_pages: int, max_bytes: int | None, timeout_s: float
) -> tuple[int, bytes]:
    """`(pages, moved bytes)` from the `move` child (`pdf_probe`, module text). Raises
    `UploadRejected`; a child that does not give back a PDF is not trusted, and its output is read
    up to `structure_move.moved_cap` (and a line for its answer) and no further."""
    if not data:
        raise UploadRejected("empty")
    if not looks_like_pdf(data):
        raise UploadRejected("not_pdf")
    cap = structure_move.moved_cap(len(data), max_bytes)
    args = ["move", str(max_pages)] + ([str(max_bytes)] if max_bytes is not None else [])
    first, moved = _run_move_child(args, data, timeout_s, cap)
    answer = _answer(first)
    if not looks_like_pdf(moved):
        raise UploadRejected("unreadable")
    return answer["pages"], moved


def _probe(
    data: bytes,
    *,
    max_pages: int,
    timeout_s: float,
    allow_image_pages: bool,
    count_image_pages: bool,
    moved: bool = False,
) -> tuple[int, ImagePageCount]:
    """The probe child's answer, `(pages, image_pages)`. `moved`: `data` is what the `move` child
    just gave, and the probe does not move it again. Raises `UploadRejected`."""
    if not data:
        raise UploadRejected("empty")
    if not looks_like_pdf(data):
        raise UploadRejected("not_pdf")
    out = _run_child(
        [
            str(max_pages),
            *(["image_pages"] if allow_image_pages else ["count"] if count_image_pages else []),
        ],
        data,
        timeout_s,
        moved=moved,
    )
    lines = out.decode("utf-8", "replace").strip().splitlines()
    answer = _answer(lines[-1].encode() if lines else b"")
    from readablestem.pipeline.page_type import ImagePageCount

    counts = answer.get("image_pages")
    counts = counts if isinstance(counts, dict) else {}

    def count(key: str) -> int:
        value = counts.get(key)
        return value if isinstance(value, int) and not isinstance(value, bool) else 0

    return answer["pages"], ImagePageCount(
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
    saved at `SHRINK_TO_DPI` when `shrink`. Raises `ExtractFailed`. Call it from a worker
    thread, not the event loop."""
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
    except (subprocess.TimeoutExpired, OSError):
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
    `UploadRejected("office_failed")` where it cannot start or does not end in `timeout_s`."""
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
        except (subprocess.TimeoutExpired, OSError):
            raise UploadRejected("office_failed") from None
        finally:
            sandbox.stop(child, group=True)  # LibreOffice starts helpers
            for pipe in (_office_pipes() - before) if libreoffice else ():
                with contextlib.suppress(OSError):
                    os.unlink(pipe)
    return out

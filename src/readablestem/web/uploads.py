"""Upload intake: size limit while streaming, PDF magic bytes, readability and page count.

Uploads are untrusted bytes from the internet, so:

- The size limit is enforced *while the body streams in* (`read_upload_form`), not after
  the whole body has been buffered. A Content-Length over the limit is refused before
  reading anything.
- The file is kept in memory (never spooled to disk; a Word or PowerPoint file is the one
  exception, see `web.office_convert`) and is only stored once every check has passed.
- The PDF is opened in a short-lived child process (`inspect_pdf_isolated`, see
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

import io
import json
import subprocess
import sys
import threading
import unicodedata
from collections.abc import AsyncGenerator
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from starlette.datastructures import UploadFile
from starlette.formparsers import MultiPartException, MultiPartParser
from starlette.requests import Request

from readablestem.core import structure_bound
from readablestem.core.childenv import child_env
from readablestem.source import intake as source_intake
from readablestem.web import archive_intake, office_convert
from readablestem.web.pdf_probe import ProbeRejected, looks_like_pdf, probe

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
    if declared is not None and declared.isdigit() and int(declared) > limit:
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
    pages, found, _ = _probe(
        data,
        max_pages=max_pages,
        timeout_s=timeout_s,
        allow_image_pages=allow_image_pages,
        count_image_pages=count_image_pages,
        structure=False,
    )
    return pages, found


def inspect_upload(
    data: bytes,
    *,
    max_pages: int,
    timeout_s: float = INSPECT_TIMEOUT_S,
    allow_image_pages: bool = False,
    count_image_pages: bool = False,
) -> tuple[int, ImagePageCount, bytes]:
    """`inspect_pdf_detail` for an upload, and the upload's bytes: `data`, or where MuPDF's walk
    of its structure tree would cost a pass more than `core.structure_bound` allows (a render,
    the text layer with its structure, the reader pay it inside MuPDF, where no budget can stop
    it), the PDF without that tree and with the catalog key that makes the conversion say so
    (`pdf_probe.strip_structure`). The walk is counted by the probe's own child, in its own
    time, so a file with no tree pays nothing for it and no second child starts; only a file
    past the bound goes on to `untag`. Raises `UploadRejected("unreadable")` where the walk
    could not be counted in time: a file that cannot be bounded is not read."""
    pages, found, verdict = _probe(
        data,
        max_pages=max_pages,
        timeout_s=timeout_s,
        allow_image_pages=allow_image_pages,
        count_image_pages=count_image_pages,
        structure=True,
    )
    if verdict:
        data = _untag(data, verdict)
    return pages, found, data


def _probe(
    data: bytes,
    *,
    max_pages: int,
    timeout_s: float,
    allow_image_pages: bool,
    count_image_pages: bool,
    structure: bool,
) -> tuple[int, ImagePageCount, str]:
    """The probe child's answer: `(pages, image_pages, structure verdict)`. Raises
    `UploadRejected`."""
    if not data:
        raise UploadRejected("empty")
    if not looks_like_pdf(data):
        raise UploadRejected("not_pdf")
    try:
        completed = subprocess.run(
            [
                sys.executable,
                "-m",
                "readablestem.web.pdf_probe",
                str(max_pages),
                *(["image_pages"] if allow_image_pages else ["count"] if count_image_pages else []),
                *(["structure"] if structure else []),
            ],
            input=data,
            capture_output=True,  # MuPDF's own messages are discarded, never logged
            timeout=timeout_s,
            check=False,
            env=child_env(),  # no keys or secrets for the process that reads the PDF
        )
        answer = json.loads(completed.stdout.decode("utf-8").strip().splitlines()[-1])
    except (subprocess.TimeoutExpired, ValueError, IndexError, OSError):
        raise UploadRejected("unreadable") from None
    if not isinstance(answer, dict):
        raise UploadRejected("unreadable")
    if answer.get("ok") is True and isinstance(answer.get("pages"), int):
        from readablestem.pipeline.page_type import ImagePageCount

        counts = answer.get("image_pages")
        counts = counts if isinstance(counts, dict) else {}

        def count(key: str) -> int:
            value = counts.get(key)
            return value if isinstance(value, int) and not isinstance(value, bool) else 0

        verdict = answer.get("structure", "")
        if structure and verdict not in ("", *structure_bound.REASONS):
            raise UploadRejected("unreadable")  # a child that does not say is not trusted
        return (
            answer["pages"],
            ImagePageCount(
                max(count("scanned"), 0),
                max(count("handwritten"), 0),
                max(count("unread"), 0),
                max(count("unanalysed"), 0),
            ),
            verdict if structure else "",
        )
    code = answer.get("code")
    pages = answer.get("pages")
    raise UploadRejected(
        code if code in REJECTION_STATUS else "unreadable",
        pages if isinstance(pages, int) and not isinstance(pages, bool) else None,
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
    try:
        completed = subprocess.run(
            [
                sys.executable,
                "-m",
                "readablestem.web.pdf_probe",
                "extract",
                spec,
                "1" if shrink else "0",
            ],
            input=data,
            capture_output=True,
            timeout=timeout_s,
            check=False,
            env=child_env(),
        )
    except (subprocess.TimeoutExpired, OSError):
        raise ExtractFailed from None
    if completed.returncode != 0 or not looks_like_pdf(completed.stdout):
        raise ExtractFailed
    return completed.stdout


UNTAG_TIMEOUT_S = 30.0


def _untag(data: bytes, reason: str, *, timeout_s: float = UNTAG_TIMEOUT_S) -> bytes:
    """`data` without its structure tree (`pdf_probe.strip_structure`, a child process like the
    probe), for a file the probe found past the bound. Raises `UploadRejected("unreadable")`."""
    try:
        completed = subprocess.run(
            [sys.executable, "-m", "readablestem.web.pdf_probe", "untag", reason],
            input=data,
            capture_output=True,
            timeout=timeout_s,
            check=False,
            env=child_env(),
        )
    except (subprocess.TimeoutExpired, OSError):
        raise UploadRejected("unreadable") from None
    if completed.returncode != 0 or not looks_like_pdf(completed.stdout):
        raise UploadRejected("unreadable")
    return completed.stdout


OUTLINE_TIMEOUT_S = 15.0


def outline_starts_isolated(data: bytes, *, timeout_s: float = OUTLINE_TIMEOUT_S) -> list[int]:
    """The 0-based pages where the PDF's top-level bookmarks point, read in a child process
    like the probe; empty when it has none or anything goes wrong (the suggestion then cuts
    evenly). Call it from a worker thread, not the event loop."""
    try:
        completed = subprocess.run(
            [sys.executable, "-m", "readablestem.web.pdf_probe", "outline"],
            input=data,
            capture_output=True,
            timeout=timeout_s,
            check=False,
            env=child_env(),
        )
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
    try:
        child = subprocess.Popen(
            [sys.executable, "-m", "readablestem.web.office_convert", "--check"],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            env=child_env(),
            start_new_session=True,
        )
    except OSError:
        raise UploadRejected("office_failed") from None
    try:
        out, _ = child.communicate(data, timeout=WORD_CHECK_TIMEOUT_S)
    except (subprocess.TimeoutExpired, OSError):
        office_convert.kill_group(child)
        raise UploadRejected("office_failed") from None
    finally:
        office_convert.kill_group(child)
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
    try:
        child = subprocess.Popen(
            [sys.executable, "-m", "readablestem.web.office_convert", soffice, str(timeout_s)],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,  # whatever LibreOffice says is discarded, never logged
            env=child_env(),
            start_new_session=True,
        )
    except OSError:
        raise UploadRejected("office_failed") from None
    try:
        out, _ = child.communicate(data, timeout=timeout_s + OFFICE_OVERHEAD_S)
    except (subprocess.TimeoutExpired, OSError):
        office_convert.kill_group(child)
        raise UploadRejected("office_failed") from None
    finally:
        office_convert.kill_group(child)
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

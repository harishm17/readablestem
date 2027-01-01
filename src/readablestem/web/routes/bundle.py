"""Download all: one zip of the finished documents with no decision open (T3-4, `web.bundle`).

`GET /app/download` is every such document of the person, `GET /courses/{id}/download` the
ones converted for one course. Both are plain GETs for the owner, like a single download: no
script is needed, nothing is changed except that downloading restarts the deletion clock of
the documents it took (`retention.restart_clock`, as a single download does), and each
document counts as downloaded for the usage events. A document with decisions still open is
a draft and is left out, with the count in the zip's `contents.txt` and on the page that
offered the link.

Owner only, in every format (G1): the zip is built from the person's own rows
(`documents._live(user.id, ...)`), never from a document shared with them.

`?format=docx` or `?format=epub` makes the zip of Word or EPUB files instead of HTML, with the
same rules; each document counts as downloaded in that file type.

A zip is sent as it is made, one document at a time (`web.bundle`). What can refuse it is known
before its first bytes leave (`_sent`); a failure after them ends the connection with the zip
unfinished, which the browser shows as a failed download, never as a smaller zip.
"""

from __future__ import annotations

import itertools
import json
import logging
from collections import Counter
from collections.abc import Iterator, Sequence
from dataclasses import dataclass

from fastapi import APIRouter, Request
from fastapi.responses import Response, StreamingResponse
from sqlalchemy import select
from sqlalchemy.orm import load_only

from readablestem.pipeline import export_docx, export_epub
from readablestem.web import bundle, documents, drawing, events, notation, output
from readablestem.web.dates import machine_date
from readablestem.web.db import Job, JobStatus, User, session_scope, utcnow
from readablestem.web.deps import (
    JOB_ID,
    AppContext,
    CurrentUser,
    LoginRequired,
    PageError,
    UserDep,
    enforce,
    get_ctx,
)
from readablestem.web.logsafe import log_event
from readablestem.web.routes import exports
from readablestem.web.routes.files import (
    content_disposition,
    current_file,
    download_filename,
    head_reply,
    slug,
)
from readablestem.web.routes.job_access import NOT_FOUND, restart_clocks
from readablestem.web.routes.record import record_of
from readablestem.web.security import VIEW_CSP
from readablestem.web.seo import is_head

logger = logging.getLogger(__name__)
router = APIRouter()


EVERYTHING_NAME = "readablestem-everything.zip"
_FOLDERS = {"html": "html", "docx": "word", "epub": "epub"}
_ENDING = {"html": ".html", "docx": ".docx", "epub": ".epub"}
_ZIP_WORD = {"html": "documents", "docx": "word-documents", "epub": "epub-documents"}
# How often a document asks for its turn to be made as a Word file (`exports.WAIT_S` each) once
# the zip has begun: nothing can be said to the person any more.
BUSY_TRIES = 6


def zip_name(label: str, file_type: str = "html") -> str:
    return f"{slug(label) or 'documents'}-{_ZIP_WORD[file_type]}.zip"


@dataclass
class _Document:
    """One ready document of a person, made for a zip."""

    job_id: str
    source: str  # the uploaded file and the title, as `contents.txt` names them
    base: str  # its file name, without the ending
    files: dict[str, bytes]  # by file type, without those it cannot be made as
    record: bytes  # its review record's CSV, of the same version


class _NotReady(Exception):
    """This document does not go in a zip: a decision is open, or it is being converted again."""


def _ready_only(job: Job, _role: str) -> output.ExportState:
    """The zip's gate for `files.current_file`: a draft stays out (SW21)."""
    state = output.export_state(job)
    if state.key != output.READY:
        raise _NotReady(state.key)
    return state


def _ready_ids(
    ctx: AppContext,
    user: CurrentUser,
    course_id: str | None = None,
    job_ids: list[str] | None = None,
) -> tuple[list[str], int]:
    """The ready documents of `user` (of a course, when given), newest first, and how many are
    held back by a decision still open. One query for the summary columns `output.export_state`
    reads: no document is loaded."""
    with session_scope(ctx.factory) as session:
        rows = session.scalars(
            select(Job)
            .options(
                load_only(Job.id, Job.status, Job.html_stale, Job.html_version, Job.open_decisions)
            )
            .where(
                *documents._live(user.id, utcnow(), course_id, job_ids),
                Job.status == JobStatus.DONE,
            )
            .order_by(Job.created_at.desc(), Job.id)
        ).all()
        made = [job for job in rows if job.html_stale or job.has_html]
        ready = [job.id for job in made if output.export_state(job).key == output.READY]
    return ready, len(made) - len(ready)


def _document(
    ctx: AppContext, user: CurrentUser, job_id: str, file_types: Sequence[str], tries: int
) -> _Document | None:
    """One document in `file_types`, with its review record, all from the same version of it, and
    its deletion clock restarted, as a single download does. None: it was deleted meanwhile. No
    connection is held once it is made."""

    def read(job: Job, _state: output.ExportState) -> tuple[str, bytes]:
        return job.html or "", record_of(ctx, session, job, user).csv()

    with session_scope(ctx.factory) as session:
        try:
            job, _, (html, record) = current_file(ctx, session, job_id, user, _ready_only, read)
        except PageError:  # deleted
            return None
        title = documents.document_title(job).text
        files: dict[str, bytes] = {}
        for file_type in file_types:
            if file_type == "html":
                files[file_type] = html.encode("utf-8")
                continue
            for left in reversed(range(tries)):
                try:
                    files[file_type] = exports.stored_file(
                        lambda: drawing.lent(session),
                        job.id,
                        job.result_version or 0,
                        file_type,
                        html,
                        title,
                    )
                except exports.Busy:
                    if not left:
                        raise
                    continue
                except (export_docx.DocxExportError, export_epub.CanvasExportError) as exc:
                    log_event(
                        logger,
                        "bundle_export_failed",
                        file_type=file_type,
                        code=getattr(exc, "code", "image_type"),
                    )
                break
        if files and not restart_clocks(session, [job], ctx.settings):
            return None
        base = download_filename(job.filename, title, job.id).removesuffix(".html")
        return _Document(job.id, f"from {job.filename} ({title})", base, files, record)


def _documents(
    ctx: AppContext,
    user: CurrentUser,
    job_ids: Sequence[str],
    file_types: Sequence[str],
    out: Counter[str],
) -> Iterator[_Document]:
    """Each of `job_ids` made for a zip when its turn comes, and counted as downloaded. `out`
    counts those left out: "draft", "gone", or the file type a document could not be made as.
    With the account itself deleted this raises: the download must then fail, not end as a whole zip
    of the first few documents."""
    sent = False
    for job_id in job_ids:
        try:
            made = _document(ctx, user, job_id, file_types, BUSY_TRIES if sent else 1)
        except _NotReady as exc:  # since the zip began
            out["draft" if exc.args[0] == output.DRAFT else "gone"] += 1
            continue
        except exports.Busy:
            if sent:
                raise
            raise exports.busy_page() from None
        if made is None:
            with session_scope(ctx.factory) as session:
                if session.get(User, user.id) is None:
                    raise LoginRequired
            out["gone"] += 1
            continue
        out.update(t for t in file_types if t not in made.files)
        if not made.files:
            continue
        for file_type in made.files:
            events.record_download(
                ctx.factory,
                ctx.settings,
                user_id=user.id,
                job_id=job_id,
                open_decisions=0,
                file_type=file_type,
            )
        sent = True
        yield made


def _sent(pieces: Iterator[bytes], name: str) -> Response:
    """The zip, sent as it is made. Its first piece is made here, so a refusal is still a page."""
    first = next(pieces)
    return StreamingResponse(
        itertools.chain([first], pieces),
        media_type="application/zip",
        headers={
            "Content-Disposition": content_disposition(name),
            "Content-Security-Policy": VIEW_CSP,
        },
    )


def _zip_response(
    request: Request,
    user: CurrentUser,
    course_id: str | None,
    label: str,
    file_type: str = "html",
    job_ids: list[str] | None = None,
) -> Response:
    if is_head(request):
        # The zip's name and type; whether anything is ready is known only by going through
        # the documents, which a HEAD does not do (nothing is built, restarted or recorded).
        return head_reply("application/zip", zip_name(label, file_type))
    enforce(request, "zip_user", user.id)  # building a zip is the cost; a HEAD builds none
    ctx = get_ctx(request)
    ready, held_back = _ready_ids(ctx, user, course_id, job_ids)

    def pieces() -> Iterator[bytes]:
        out = Counter(draft=held_back)
        contents = bundle.Contents(file_type)
        with bundle.Zip() as archive:
            for made in _documents(ctx, user, ready, [file_type], out):
                name = made.base + _ENDING[file_type]
                contents.included.append((made.source, name))
                yield archive.add(name, made.files[file_type])
                # Each document's record goes with it (only the owner gets this zip).
                yield archive.add(bundle.record_path(made.base), made.record)
            contents.held_back, contents.failed = out["draft"], out[file_type]
            contents.gone = out["gone"]
            if not contents.included and contents.failed:
                raise PageError(
                    409,
                    "These documents cannot be made in that file type",
                    "None of the ready documents could be made as Word or EPUB files. The HTML "
                    "files are still available. Nothing was downloaded.",
                )
            if not contents.included:
                raise PageError(
                    409,
                    "Nothing to download yet",
                    "None of these documents is ready to download. A document is ready when it "
                    "has finished converting and no question is left to answer. Nothing was "
                    "downloaded.",
                )
            log_event(
                logger,
                "documents_zipped",
                documents=len(contents.included),
                held_back=contents.held_back,
                failed=contents.failed,
                file_type=file_type,
                course=bool(course_id),
            )
            yield archive.add("contents.txt", contents.text())
            yield archive.end()

    return _sent(pieces(), zip_name(label, file_type))


def _courses_json(request: Request, user) -> bytes:
    """The person's courses with their notation."""
    ctx = get_ctx(request)
    courses = []
    with session_scope(ctx.factory) as session:
        for view in notation.list_courses(session, user.id):
            course = notation.owned_course(session, view.id, user.id)
            if course is None:
                continue
            courses.append(
                {
                    "name": view.name,
                    "notation": [
                        {
                            "symbol": e.symbol,
                            "meaning": e.meaning_label,
                            "note": e.note,
                            "source": e.source,
                        }
                        for e in notation.entries(course)
                    ],
                }
            )
    return json.dumps({"courses": courses}, indent=2, ensure_ascii=False).encode("utf-8")


def _account_json(request: Request, user) -> bytes:
    with session_scope(get_ctx(request).factory) as session:
        row = session.get(User, user.id)
        settings = {
            "email": user.email,
            "name": user.name,
            "account_made": machine_date(row.created_at) or None if row is not None else None,
            "keep_new_documents_for_7_days": bool(row is not None and row.keep_week_default),
        }
    return json.dumps(settings, indent=2, ensure_ascii=False).encode("utf-8")


@router.get("/account/export")
def download_everything(request: Request, user: UserDep) -> Response:
    """Everything a person can use again, in one zip: every ready document in each file type,
    the review record of each, their courses with notation and their account settings. Built
    from the same rows and by the same code as "Download all" (`_documents`); owner only,
    like it. A document with a decision still open is left out and counted in `contents.txt`."""
    if is_head(request):
        return head_reply("application/zip", EVERYTHING_NAME)
    enforce(request, "zip_user", user.id)
    ctx = get_ctx(request)
    ready, held_back = _ready_ids(ctx, user)

    def pieces() -> Iterator[bytes]:
        out, count = Counter(draft=held_back), 0
        courses, account = _courses_json(request, user), _account_json(request, user)
        with bundle.Zip() as archive:
            for made in _documents(ctx, user, ready, bundle.FORMATS, out):
                count += 1
                for file_type, raw in made.files.items():
                    name = f"documents/{_FOLDERS[file_type]}/{made.base}{_ENDING[file_type]}"
                    yield archive.add(name, raw)
                yield archive.add(bundle.record_path(made.base), made.record)
            yield archive.add("courses.json", courses)
            yield archive.add("account.json", account)
            notes = []
            if out["draft"]:
                notes.append(
                    f"Not included: {out['draft']} document(s) with questions still to answer."
                )
            notes += [
                f"Not included as {folder}: {out[file_type]} document(s) it cannot be made as."
                for file_type, folder in _FOLDERS.items()
                if out[file_type]
            ]
            if out["gone"]:
                notes.append(bundle.gone_line(out["gone"]))
            log_event(logger, "everything_zipped", documents=count)
            yield archive.add("contents.txt", bundle.everything_text(notes))
            yield archive.end()

    return _sent(pieces(), EVERYTHING_NAME)


@router.get("/app/download")
def download_all(request: Request, user: UserDep, format: str = "html") -> Response:
    """Every ready document of the person, as one zip of HTML files (or, with `?format=docx`
    or `?format=epub`, of Word or EPUB files)."""
    return _zip_response(request, user, None, "my", exports.checked_format(format))


@router.get("/courses/{course_id}/download")
def download_course(
    request: Request, course_id: str, user: UserDep, format: str = "html"
) -> Response:
    """The ready documents converted for one course, as one zip (a 404 for someone else's
    course). `format` is as for `/app/download`."""
    ctx = get_ctx(request)
    if not JOB_ID.match(course_id):
        raise PageError(404, *NOT_FOUND)
    with session_scope(ctx.factory) as session:
        course = notation.owned_course(session, course_id, user.id)
        if course is None:
            raise PageError(404, *NOT_FOUND)
        name = course.name
    return _zip_response(request, user, course_id, name, exports.checked_format(format))

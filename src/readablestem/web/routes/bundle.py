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
same rules and limits plus the Word export's (`web.bundle`, `routes.exports.make_file`); each
document counts as downloaded in that file type.
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass, field

from fastapi import APIRouter, Request
from fastapi.responses import Response
from sqlalchemy import select
from sqlalchemy.orm import load_only

from readablestem.pipeline import export_docx, export_epub
from readablestem.web import bundle, documents, drawing, events, notation, output
from readablestem.web.dates import machine_date
from readablestem.web.db import Job, JobStatus, User, session_scope, utcnow
from readablestem.web.deps import JOB_ID, PageError, UserDep, enforce, get_ctx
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


def zip_name(label: str, file_type: str = "html") -> str:
    return f"{slug(label) or 'documents'}-{_ZIP_WORD[file_type]}.zip"


@dataclass
class _Ready:
    """The ready documents of a person in one file type, made once for a zip."""

    # (uploaded file and title, file name, file), as `contents.txt` names them
    items: list[tuple[str, str, str | bytes]] = field(default_factory=list)
    taken: list[str] = field(default_factory=list)  # job ids, in the order of `items`
    held_back: int = 0  # a decision still open
    failed: int = 0  # could not be made as this file type
    over_cap: int = 0  # ready, but the zip is full
    records: dict[str, bytes] = field(default_factory=dict)  # file name -> its record's CSV


class _NotReady(Exception):
    """This document does not go in a zip: a decision is open, or it is being converted again."""


def _ready_only(job: Job, _role: str) -> output.ExportState:
    """The zip's gate for `files.current_file`: a draft stays out (SW21)."""
    state = output.export_state(job)
    if state.key != output.READY:
        raise _NotReady(state.key)
    return state


def _ready_files(
    request: Request,
    user,
    course_id: str | None,
    file_type: str,
    job_ids: list[str] | None = None,
    *,
    with_records: bool = True,
) -> _Ready:
    """Every ready document of `user` (of a course, when given) as `file_type`, up to the
    zip's cap, each with its review record (`with_records`), made from the same version of the
    document. The deletion clock of each document taken restarts, as a single download's
    does. "Download all" and "Download everything" (`/account/export`) both read this."""
    ctx = get_ctx(request)
    now = utcnow()
    cap = bundle.limit(file_type)
    ready = _Ready()

    def read(job: Job, _state: output.ExportState) -> tuple[str, bytes | None]:
        record = record_of(ctx, session, job, user).csv() if with_records else None
        return job.html or "", record

    with session_scope(ctx.factory) as session:
        # One query for the summary columns `output.export_state` reads (the result and the
        # page are deferred): which are ready, held back or over the cap is known before any
        # document is loaded. Only a document taken is read further, one at a time.
        rows = session.scalars(
            select(Job)
            .options(
                load_only(
                    Job.id,
                    Job.status,
                    Job.html_stale,
                    Job.html_version,
                    Job.open_decisions,
                    # What a document taken reads next: its title, name and deletion clock.
                    Job.filename,
                    Job.title_override,
                    Job.result_title,
                    Job.retention_mode,
                    Job.retain_until,
                )
            )
            .where(*documents._live(user.id, now, course_id, job_ids), Job.status == JobStatus.DONE)
            .order_by(Job.created_at.desc(), Job.id)
        ).all()
        taken: list[Job] = []
        for job in rows:
            if not (job.html_stale or job.has_html):
                continue
            if output.export_state(job).key != output.READY:  # a draft stays out (SW21)
                ready.held_back += 1
                continue
            if len(ready.items) >= cap:  # the zip is full: do not make (or restart) the rest
                ready.over_cap += 1
                continue
            try:
                job, _, (html, record) = current_file(ctx, session, job.id, user, _ready_only, read)
            except _NotReady as exc:  # while its file was made
                ready.held_back += exc.args[0] == output.DRAFT
                continue
            except PageError:  # deleted while its file was made
                continue
            title = documents.document_title(job).text
            name = download_filename(job.filename, title, job.id).removesuffix(".html")
            name += _ENDING[file_type]
            if file_type == "html":
                content: str | bytes = html
            else:
                try:
                    content = exports.stored_file(
                        lambda: drawing.lent(session),
                        job.id,
                        job.result_version or 0,
                        file_type,
                        html,
                        title,
                    )
                except exports.Busy:
                    raise exports.busy_page() from None
                except (export_docx.DocxExportError, export_epub.CanvasExportError) as exc:
                    log_event(
                        logger,
                        "bundle_export_failed",
                        file_type=file_type,
                        code=getattr(exc, "code", "image_type"),
                    )
                    ready.failed += 1
                    continue
            ready.items.append((f"from {job.filename} ({title})", name, content))
            ready.taken.append(job.id)
            if record is not None:
                ready.records[name] = record
            taken.append(job)
        # Once the zip is known to be made: a refusal above ("busy") restarts nothing.
        # One deleted while the others were made is not in the zip.
        there = {job.id for job in restart_clocks(session, taken, ctx.settings)}
        both = [(i, j) for i, j in zip(ready.items, ready.taken, strict=True) if j in there]
        ready.items, ready.taken = [i for i, _ in both], [j for _, j in both]
        ready.records = {i[1]: ready.records[i[1]] for i, _ in both if i[1] in ready.records}
    return ready


def _count_downloads(request: Request, user, job_ids: list[str], file_type: str) -> None:
    ctx = get_ctx(request)
    for job_id in job_ids:
        events.record_download(
            ctx.factory,
            ctx.settings,
            user_id=user.id,
            job_id=job_id,
            open_decisions=0,
            file_type=file_type,
        )


def _zip_response(
    request: Request,
    user,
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
    ready = _ready_files(request, user, course_id, file_type, job_ids)
    made = bundle.build(
        ready.items,
        held_back=ready.held_back,
        failed=ready.failed,
        left_out=ready.over_cap,
        file_type=file_type,
        # Each document's record goes with it (built for the owner: only they get this zip).
        records=ready.records,
    )
    # Only the documents that are in the zip count as downloaded.
    in_zip = {name for _, name in made.included}
    downloaded = [
        j for j, (_, name, _) in zip(ready.taken, ready.items, strict=True) if name in in_zip
    ]
    if not made.included and made.failed:
        raise PageError(
            409,
            "These documents cannot be made in that file type",
            "None of the ready documents could be made as Word or EPUB files. The HTML files "
            "are still available. Nothing was downloaded.",
        )
    if not made.included:
        raise PageError(
            409,
            "Nothing to download yet",
            "None of these documents is ready to download. A document is ready when it has "
            "finished converting and no question is left to answer. Nothing was downloaded.",
        )
    _count_downloads(request, user, downloaded, file_type)
    log_event(
        logger,
        "documents_zipped",
        documents=len(made.included),
        held_back=made.held_back,
        left_out=made.left_out_size,
        failed=made.failed,
        file_type=file_type,
        course=bool(course_id),
    )
    return Response(
        made.data,
        media_type="application/zip",
        headers={
            "Content-Disposition": content_disposition(zip_name(label, file_type)),
            "Content-Security-Policy": VIEW_CSP,
        },
    )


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
    from the same rows and by the same code as "Download all" (`_ready_files`); owner only,
    like it. A document with a decision still open is left out and counted in `contents.txt`."""
    if is_head(request):
        return head_reply("application/zip", EVERYTHING_NAME)
    enforce(request, "zip_user", user.id)
    files: list[tuple[str, bytes]] = []
    notes: list[str] = []
    records: dict[str, bytes] = {}  # by the document's HTML file name
    for file_type in bundle.FORMATS:
        ready = _ready_files(request, user, None, file_type, with_records=file_type == "html")
        folder = _FOLDERS[file_type]
        for _, name, content in ready.items:
            raw = content.encode("utf-8") if isinstance(content, str) else content
            files.append((f"documents/{folder}/{name}", raw))
        _count_downloads(request, user, ready.taken, file_type)
        records |= ready.records
        if ready.held_back and file_type == "html":
            notes.append(
                f"Not included: {ready.held_back} document(s) with questions still to answer."
            )
        if ready.failed:
            notes.append(
                f"Not included as {folder}: {ready.failed} document(s) it cannot be made as."
            )
        if ready.over_cap:
            notes.append(
                f"Not included as {folder}: {ready.over_cap} more document(s), because one zip "
                f"holds at most {bundle.limit(file_type)} of them. Download them one by one."
            )
    files.extend((bundle.record_path(name), record) for name, record in records.items())
    files.append(("courses.json", _courses_json(request, user)))
    files.append(("account.json", _account_json(request, user)))
    log_event(logger, "everything_zipped", documents=len(records))
    return Response(
        bundle.build_everything(files, notes),
        media_type="application/zip",
        headers={
            "Content-Disposition": content_disposition(EVERYTHING_NAME),
            "Content-Security-Policy": VIEW_CSP,
        },
    )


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

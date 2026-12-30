"""The upload page (My documents, `/app`) and taking an upload (`POST /jobs`).

What is refused before anything is read, stored or counted is checked first, in this order:
conversions closed for today, the service's store full, another upload in progress, the rate
limit, the room the person has left, the form's choices. Then each file is checked and placed on
its own (`_Placing`). A refusal is an `UploadRejected` raised where the cause is found and caught
in `_take_upload` or, for one file of several, in `_Placing.place`; `web.refusals` has its status
and its sentence.
"""

from __future__ import annotations

import hashlib
import json
import logging
import time
from collections.abc import Mapping
from dataclasses import asdict, dataclass, replace
from datetime import datetime
from typing import Any

from fastapi import APIRouter, Depends, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse, RedirectResponse, Response
from sqlalchemy.orm import Session

from readablestem.config import Settings
from readablestem.core import sandbox
from readablestem.pipeline import (
    export_docx,
)
from readablestem.pipeline import language as languages
from readablestem.source import envelope as source_envelope
from readablestem.source import intake as source_intake
from readablestem.source import latexml
from readablestem.source import pandoc as pandoc_step
from readablestem.web import (
    access,
    bundle,
    documents,
    events,
    notation,
    office_convert,
    pending,
    poll,
    refusals,
    retention,
    sample,
    shares,
    upload_result,
)
from readablestem.web import storage as stored_bytes
from readablestem.web.database import as_utc, utc_today
from readablestem.web.db import (
    SOURCE_MEDIA_PREFIX,
    Job,
    JobStatus,
    User,
    session_scope,
    utcnow,
)
from readablestem.web.deps import (
    CSRF_FIELD,
    JOB_ID,
    AppContext,
    CsrfFailed,
    CurrentUser,
    PageError,
    UserDep,
    conversions_closed,
    csrf_valid,
    enforce,
    get_ctx,
    give_back,
    limited,
    pages_covered,
    render,
    require_csrf,
)
from readablestem.web.forms import submit_once
from readablestem.web.intake import store_job
from readablestem.web.logsafe import log_event
from readablestem.web.pieces import PIECE_BYTES
from readablestem.web.quota import (
    next_day_start,
    pages_left,
    retry_after,
)
from readablestem.web.refusals import Placed
from readablestem.web.routes.job_access import (
    expired,
)
from readablestem.web.uploads import (
    FORM_OVERHEAD_BYTES,
    INSPECT_TIMEOUT_S,
    Checked,
    ChecksAhead,
    UploadedFile,
    UploadForm,
    UploadRejected,
    check_word_isolated,
    convert_office_isolated,
    inspect_upload,
    is_office_upload,
    looks_like_pdf,
    max_upload_bytes,
    read_upload_form,
    safe_filename,
)

logger = logging.getLogger(__name__)
router = APIRouter()


# What a busy upload gate asks a person to wait.
UPLOAD_BUSY_WAIT_S = 10


def _pending_rows(session: Session, user: CurrentUser, now: datetime) -> list[dict[str, Any]]:
    """Large files waiting for a choice of their pages."""
    return [
        {
            "id": row.id,
            "filename": row.filename,
            "pages": row.pages,
            "size_text": pending.size_text(row.size_bytes),
            "retain_until": as_utc(row.retain_until),
        }
        for row in pending.live(session, user.id, now)
    ]


def app_context(ctx: AppContext, user: CurrentUser) -> dict[str, Any]:
    closed = conversions_closed(ctx, user)
    quota = access.page_quota(ctx.settings, user.access_tier)
    now = utcnow()
    with session_scope(ctx.factory) as session:
        # My documents as a to-do list (web/documents.py); expired jobs count as deleted.
        listing = documents.documents(session, user.id, now=now, budget_closed=closed)
        left = pages_left(session, user.id, quota=quota, day=utc_today())
        covered = pages_covered(ctx, session, user)
        ready = documents.ready_newest_first(listing.rows)
        # The upload form's course choice (notation memory).
        courses = notation.list_courses(session, user.id)
        # The recorded sample document the person already has, if any.
        sample_job = sample.live_sample(session, user.id, now)
        # "Keep my documents for 7 days by default" (Account): the 7-day box starts ticked.
        account = session.get(User, user.id)
        keep_default = bool(account is not None and account.keep_week_default)
        # Documents other people shared with this person's address.
        shared = [
            {
                "id": item.id,
                "title": item.name,
                "role": shares.ROLE_WORDS.get(item.role, item.role),
                "owner": item.owner,
                "course": item.course,
            }
            for item in shares.shared_with(session, user, now)
        ]
        # Those reached through a course grant are listed under the course (and its owner, so
        # two courses with one name stay apart); the rest are listed as before.
        shared_courses: dict[tuple[str, str], list[dict]] = {}
        for row in shared:
            if row["course"]:
                shared_courses.setdefault((row["course"], row["owner"]), []).append(row)
        shared = [row for row in shared if not row["course"]]
        listing.pending = _pending_rows(session, user, now)
    kinds = office_convert.input_kinds(ctx.settings)
    return {
        "documents": listing,
        "shared_documents": shared,
        "shared_courses": [
            {"name": name, "owner": owner, "items": items}
            for (name, owner), items in shared_courses.items()
        ],
        "pages_left": left,
        "page_quota": quota,
        "pages_covered": covered,
        # A new account (open tier) is told its limits are the ones for new accounts.
        "new_account": access.is_open(user.access_tier),
        "spend_closed": closed is not None,
        # Only the pool for new accounts is used up: the notice says so (invited people
        # are unaffected, and never see it).
        "open_pool_closed": closed == "open",
        "own_share_closed": closed == "person",
        # Daily limits and today's budget start again then (shown in local time by app.js).
        "next_reset": next_day_start(now),
        "courses": courses,
        "sample_available": sample.available(),
        "sample_job": sample_job,
        "own_documents": any(not row.is_sample for row in listing.rows),
        "max_files": access.files_per_upload(user.access_tier),
        # The per-person upload rule, said once with the file types (`access`, `abuse`).
        "uploads_per_window": access.uploads_per_window(user.access_tier),
        "upload_window_minutes": access.upload_window_minutes(),
        "upload_limit_mb": ctx.settings.upload_limit_mb,
        "ready_documents": len(ready),
        # What "Download all" holds: the newest `bundle.limit` ready documents (routes/bundle.py
        # takes them in this order); the others are named on the page.
        "zip_rest": ready[bundle.limit("html") :],
        "zip_held_back": sum(
            1 for row in listing.rows if row.status == JobStatus.DONE and row.open_decisions
        ),
        "word_export": export_docx.available(),  # "Download all as Word" needs pandoc
        # Word (.docx) and PowerPoint (.pptx) files are made into a PDF: only the
        # kinds this server converts are named.
        **office_convert.office_context(kinds, ctx.word_source_on),
        # `.tex` files and zips of a LaTeX project are taken (FEATURE_LATEX_SOURCE).
        "latex_source": ctx.latex_source_on,
        "word_source": ctx.word_source_on,
        "keep_default": keep_default,
    }


@router.get("/app")
def app_home(request: Request, user: UserDep, revises: str = "") -> Response:
    ctx = get_ctx(request)
    if revises and _users_revision(ctx, user, revises) and _is_source_job(ctx, revises):
        return _upload_error_page(
            request, user, refusals.refused("", UploadRejected("revise_source"))
        )
    context = app_context(ctx, user)
    if revises:
        context |= revision_context(ctx, user, revises)
    return render(request, "app.html", context)


def revision_context(ctx: AppContext, user: CurrentUser, job_id: str) -> dict[str, Any]:
    """The upload form for a revised version of one of the person's finished documents:
    its title, and its course and exam choice as the form's starting values. Nothing when the
    document is not theirs, is gone or is not finished (a plain upload form, as without the
    link)."""
    if not JOB_ID.match(job_id):
        return {}
    with session_scope(ctx.factory) as session:
        job = session.get(Job, job_id)
        if (
            job is None
            or job.user_id != user.id
            or expired(job)
            or job.status != JobStatus.DONE
            or job.is_sample
        ):
            return {}
        title = documents.document_title(job).text
        return {
            "revises": {"id": job.id, "title": title, "filename": job.filename},
            "chosen_course": job.course_id or "",
            "exam_default": bool(job.exam_mode),
            "language_default": job.language or "",
        }


def _list_page(ctx: AppContext, user: CurrentUser, course_id: str | None) -> str:
    """The page that holds a documents list: the person's own course's, else "My documents".
    A course's address is built from the stored row's id, not from the address asked for."""
    if course_id:
        with session_scope(ctx.factory) as session:
            owned = notation.owned_course(session, course_id, user.id)
            if owned is not None:
                return f"/courses/{owned.id}"
    return "/app"


@router.get("/app/documents")
def app_documents(request: Request, user: UserDep, v: str = "", course: str = "") -> Response:
    """The documents list alone, polled by htmx while a document is waiting or
    converting. 204 (no swap) while nothing changed, so an open tab costs one small
    query every few seconds; when something did, the whole list, with a `<title>` that
    htmx moves into the tab title ("My documents (4 of 6 finished)")."""
    course_id = course if JOB_ID.match(course) else None
    ctx = get_ctx(request)
    if not poll.is_htmx(request):  # opened as a page: the page that holds the list
        return RedirectResponse(_list_page(ctx, user, course_id), status_code=303)
    closed = conversions_closed(ctx, user)
    now = utcnow()
    # The list of one course's documents (the course page) polls with its own id.
    with session_scope(ctx.factory) as session:
        if v and v == documents.list_version(
            session, user.id, now=now, budget_closed=closed, course_id=course_id
        ):
            return Response(status_code=204)
        listing = documents.documents(
            session, user.id, now=now, budget_closed=closed, course_id=course_id
        )
        if not course_id:  # these belong to no course yet
            listing.pending = _pending_rows(session, user, now)
    context: dict[str, Any] = {
        "documents": listing,
        "list_url": f"/app/documents?course={course_id}" if course_id else "/app/documents",
    }
    context["page_title"] = listing.page_title  # htmx moves it into the tab title
    return render(request, "_documents.html", context)


def _upload_error_page(
    request: Request, user: CurrentUser, item: Placed, fields: Mapping[str, str] | None = None
) -> Response:
    """The upload form again with why the upload was refused. Everything the person set
    (`fields`) stays set: only the file has to be chosen again, because a browser cannot keep a
    chosen file across a refused form."""
    ctx = get_ctx(request)
    log_event(logger, "upload_rejected", code=item.code, office=item.office)
    message = refusals.message(item, ctx, user.access_tier)
    context = app_context(ctx, user)
    of_course = item.code == "unknown_course"
    if fields is not None:
        context["form_values"] = form_values(fields)
        context["chosen_course"] = course = fields.get("course") or ""
        revises = fields.get("revises")
        if revises and item.code != "revise_source" and not of_course:
            # the form stays the revised version's
            context |= revision_context(ctx, user, revises) | {"chosen_course": course}
    # With no pages left the form is replaced by a notice (app.html): the summary's link
    # goes there instead of to a file field that is not on the page.
    field_id = "course" if of_course else "upload-closed" if context["pages_left"] == 0 else "pdf"
    # The summary links to the field with a short line; the field says all of it.
    summary = refusals.summary(message) if field_id == "pdf" else message
    # A refused LaTeX upload links to the page that says what each of its messages means.
    help_link = "/help/latex" if item.code.startswith("source_") else ""
    error = {"field_id": field_id, "message": message, "help": help_link}
    context |= {
        "errors": [{"field_id": field_id, "message": summary}],
        "field_errors": {"course" if of_course else "pdf": error},
    }
    headers = {"Retry-After": item.retry_after} if item.retry_after else None
    return render(request, "app.html", context, status_code=item.status, headers=headers)


def chosen_language(fields: Mapping[str, str]) -> str:
    """The upload form's "Language of the document": a tag the job page's control offers
    (`pipeline.language.LANGUAGE_NAMES`), or "" for "Detect it" and for anything else."""
    value = (fields.get("language") or "").strip()
    return value if value in languages.LANGUAGE_NAMES else ""


def form_values(fields: Mapping[str, str]) -> dict[str, Any]:
    """The upload form's options as the person sent them, to show the form again as it was."""
    return {
        "exam": fields.get("exam") == "on",
        "language": chosen_language(fields),
        "keep": fields.get("keep") == "on",
        "share": fields.get("share") == "on",
        "main_file": (fields.get("main_file") or "").strip()[:200],
    }


@router.post("/jobs", dependencies=[limited("upload")])
@submit_once("upload.create", from_form=False)
async def create_job(request: Request, user: UserDep) -> Response:
    ctx = get_ctx(request)
    if (closed := await run_in_threadpool(conversions_closed, ctx, user)) is not None:
        log_event(logger, "upload_rejected", code=CLOSED_CODES[closed])
        raise conversions_paused(closed, kept=False)
    if await run_in_threadpool(_storage_full, ctx):  # before the body is read
        log_event(logger, "upload_rejected", code="storage_full")
        full = refusals.refused("", stored_bytes.StorageFull())
        raise PageError(
            full.status,
            "Uploads are paused while storage catches up",
            refusals.message(full, ctx, user.access_tier),
            headers={"Retry-After": full.retry_after},
        )
    declared = request.headers.get("content-length", "")
    size = int(declared) if declared.isdecimal() else None
    if (refused := await ctx.uploads.admit(user.id, size)) is not None:
        log_event(logger, "upload_rejected", code=f"upload_{refused}")
        raise upload_busy(refused)
    try:
        enforce(
            request, "upload_user", user.id, limit=access.uploads_per_window(user.access_tier)
        )  # before anything is read or any process starts
        request.state.upload_counted, request.state.upload_accepted = 1, 0
        return await _take_upload(request, ctx, user)
    finally:
        ctx.uploads.leave(user.id)
        ctx.pieces.answered(user.id)
        # The per-person rule counts accepted files only: a refusal gives its count back.
        counted = getattr(request.state, "upload_counted", 0)
        accepted = getattr(request.state, "upload_accepted", 0)
        give_back(request, "upload_user", user.id, counted - accepted)


@router.post("/jobs/pieces", dependencies=[limited("upload_pieces"), Depends(require_csrf)])
async def begin_pieces(request: Request, user: UserDep) -> Response:
    """Begin an upload that arrives in pieces (`web.pieces`): `files` is a JSON list of names and
    sizes. 409 for one that has no room there or that `POST /jobs` would refuse before it reads
    the files: the page then sends the form with its files, and that answers."""
    ctx, form = get_ctx(request), await request.form()
    try:
        listed = json.loads(str(form.get("files")))
        files = [(safe_filename(str(name)), int(size)) for name, size in listed]
    except (TypeError, ValueError, OverflowError, RecursionError):
        files = []
    total = sum(size for _, size in files)
    fits = 0 < len(files) <= access.files_per_upload(user.access_tier)
    fits = fits and min(size for _, size in files) >= 0 and total <= ctx.settings.upload_limit_bytes
    if not fits or await run_in_threadpool(_refused_unread, ctx, user, total):
        return JSONResponse({}, status_code=409)
    # An upload over the person's rule is refused now, not when all of it has come. Its form counts.
    enforce(request, "upload_user", user.id, limit=access.uploads_per_window(user.access_tier))
    give_back(request, "upload_user", user.id)
    sent = ctx.pieces.begin(user.id, files, again=bool(form.get("again")))
    if sent is None:
        return JSONResponse({}, status_code=409)
    return JSONResponse({"sent": sent, "piece": PIECE_BYTES})


def _refused_unread(ctx: AppContext, user: CurrentUser, size: int) -> bool:
    if conversions_closed(ctx, user) is not None or _storage_full(ctx):
        return True
    try:
        _check_room(ctx, user, size)
    except UploadRejected:
        return True
    return False


@router.post("/jobs/pieces/{sent}")
async def take_piece(
    request: Request, user: UserDep, sent: str, file: int = 0, at: int = 0
) -> Response:
    """One piece of an upload: the bytes of its file number `file` from `at` on, as the body
    (`RequestSizeLimitMiddleware` bounds it). 404 when there is no such upload any more."""
    if not csrf_valid(request, request.headers.get("x-csrf-token")):
        raise CsrfFailed()
    taken = get_ctx(request).pieces.put(user.id, sent, file, at, await request.body())
    return JSONResponse({}, status_code=404 if taken is None else 200 if taken else 400)


def _storage_full(ctx: AppContext) -> bool:
    with session_scope(ctx.factory) as session:
        return stored_bytes.global_full(session, ctx.settings)


# `deps.conversions_closed` as `upload_rejected` logs it.
CLOSED_CODES = {"daily": "spend_cap", "open": "open_pool", "person": "open_person"}


def conversions_paused(closed: str, *, kept: bool) -> PageError:
    """The page for an upload turned away because no model spend is left today
    (`deps.conversions_closed`): the day's cap, the pool for new accounts or this account's
    share. All reset at the day's start, so the words and `Retry-After` are the time left to it.
    `kept`: the file is still waiting for its pages to be chosen."""
    nothing = "Nothing was started; this file is kept." if kept else "Nothing was uploaded."
    wait = retry_after()
    headers = {"Retry-After": wait.header}
    if closed == "open":
        return PageError(
            503,
            "Conversions for new accounts are paused for today",
            "New accounts have reached today's limit. Uploads from new accounts open again "
            f"{wait.words}. {nothing} "
            "Accounts that were invited are not affected.",
            headers=headers,
        )
    if closed == "person":
        return PageError(
            503,
            "You have reached today's limit for a new account",
            f"Your uploads open again {wait.words}. {nothing}",
            headers=headers,
        )
    return PageError(
        503,
        "Conversions are paused for today",
        f"The service has reached its daily limit. New uploads open again {wait.words}. {nothing}",
        headers=headers,
    )


def upload_busy(refused: str) -> PageError:
    """The page when the upload gate (web/uploads.py) turns someone away: `"busy"` (the
    server is taking as many as it will) or `"own_upload"` (one of theirs is still being
    checked)."""
    wait = retry_after(UPLOAD_BUSY_WAIT_S)
    headers = {"Retry-After": wait.header}
    if refused == "own_upload":
        return PageError(
            429,
            "Another upload of yours is still being checked",
            "A document you uploaded a moment ago, perhaps in another tab, is still being "
            f"checked. Try again {wait.words}: go back and upload this one again. Nothing was "
            "uploaded this time.",
            headers=headers,
        )
    return PageError(
        503,
        "Too many uploads right now",
        "Several documents are being uploaded at this moment. Try again "
        f"{wait.words}: go back and upload again. Nothing was uploaded.",
        headers=headers,
    )


# How long the probes of one upload may take in all: each file has its own 30 s, but ten
# files that hang must not hold the person's upload slot for five minutes, after which Railway
# closes a request that sends nothing (docs/deploy-railway.md, "Request size"). Long enough for
# thirty files of 10 s checked two at once. The time of a check that was run again
# (`ChecksAhead.lost_s`, about 30 s, once an upload) comes on top.
INSPECT_BUDGET_S = 180.0

# Word and PowerPoint files of one upload are made into PDFs one after another, each in the
# time `OFFICE_TIMEOUT_S` allows; together they get this long, so ten slow files cannot hold
# the request for fifteen minutes. A file the time ran out for is refused, not queued.
OFFICE_BUDGET_S = 180.0

# How long an upload that needs the sandbox waits for the start-up probe, which ends about 8 s
# after a start. With `uploads.PLACE_WAIT_S` and `INSPECT_BUDGET_S` it stays under the 5 minutes.
PROBE_WAIT_S = 30.0


@dataclass(frozen=True)
class UploadOptions:
    """What the files of one upload were sent with: the form's choices, checked."""

    mode: str  # how long the documents are kept (`retention.mode_for_upload`)
    course_id: str | None  # one of the person's own courses (its notation is read with the file)
    exam: bool  # "Exam or quiz": figures are described without giving answers
    language: str | None
    revises: str | None  # the document this is a new version of: its decisions are carried over
    main_file: str | None  # of a LaTeX project
    files: int


def _upload_options(ctx: AppContext, user: CurrentUser, form: UploadForm) -> UploadOptions:
    """The form's choices; `UploadRejected` for one that cannot be taken, before any file is
    opened."""
    fields = form.fields
    course_id, revises = fields.get("course") or None, fields.get("revises") or None
    if revises is not None:
        if not _users_revision(ctx, user, revises):
            raise UploadRejected("unknown_revision")
        if _is_source_job(ctx, revises):
            raise UploadRejected("revise_source")
        if len(form.files) > 1:
            raise UploadRejected("revise_one_file")
    if not form.files:
        raise UploadRejected("missing_file")
    if course_id is not None and not _users_course(ctx, user, course_id):
        raise UploadRejected("unknown_course")  # deleted meanwhile, or a changed form
    chosen = form_values(fields)
    return UploadOptions(
        mode=retention.mode_for_upload(keep=chosen["keep"], share=chosen["share"]),
        course_id=course_id,
        exam=chosen["exam"],
        language=chosen["language"] or None,
        revises=revises,
        main_file=chosen["main_file"] or None,
        files=len(form.files),
    )


async def _take_upload(request: Request, ctx: AppContext, user: CurrentUser) -> Response:
    """Read, check and store an upload of one or several files (inside the upload gate)."""
    s = ctx.settings
    filename, fields = "", None
    try:
        declared = request.headers.get("content-length", "")
        if declared.isdecimal():
            # A body that cannot fit what the person may still store is not read. What its length
            # leaves for the files once the form's own fields are taken off, so a file that would
            # have fitted is never turned away.
            await run_in_threadpool(_check_room, ctx, user, int(declared) - FORM_OVERHEAD_BYTES)
        form = await read_upload_form(
            request,
            max_bytes=s.upload_limit_bytes,
            max_total_bytes=s.upload_limit_bytes,
            max_files=access.files_per_upload(user.access_tier),
            body=ctx.uploads.bodies[user.id],
        )
        if not csrf_valid(request, form.fields.get(CSRF_FIELD)):
            raise CsrfFailed()
        if (sent := form.fields.get("sent")) and not form.files:
            if (arrived := ctx.pieces.take(user.id, sent)) is None:
                raise UploadRejected("stalled")
            form.files = arrived
        filename, fields = form.filename, form.fields
        options = await run_in_threadpool(_upload_options, ctx, user, form)
    except UploadRejected as exc:
        item = refusals.refused(filename, exc)
        return await run_in_threadpool(_upload_error_page, request, user, item, fields)
    for _ in form.files[1:]:  # every file after the first is an upload for the rate limits
        enforce(request, "upload_user", user.id, limit=access.uploads_per_window(user.access_tier))
        request.state.upload_counted += 1
    # Before it takes a place: those that wait here keep nobody else's file from being checked.
    if options.revises is None and any(_needs_sandbox(s, file) for file in form.files):
        await ctx.sandbox.answered(PROBE_WAIT_S)
    if not await ctx.uploads.place(user.id):
        log_event(logger, "upload_rejected", code="upload_busy")
        raise upload_busy("busy")
    placed = await run_in_threadpool(_place_files, ctx, user, form.files, options)
    request.state.upload_accepted = sum(1 for item in placed if not item.code)
    if len(placed) > 1:
        return await run_in_threadpool(_results_redirect, ctx, user, placed)
    item = placed[0]
    if item.code:
        return await run_in_threadpool(_upload_error_page, request, user, item, fields)
    page = f"/jobs/{item.job_id}" if item.job_id else f"/uploads/{item.pending_id}"
    return RedirectResponse(page, status_code=303)


def _needs_sandbox(s: Settings, file: UploadedFile) -> bool:
    """Whether `_Placing` would read the file from its source once the sandbox has passed."""
    if s.feature_latex_source and source_intake.kind_of(file.filename, file.data):
        return True
    return s.feature_word_source and file.data.startswith(b"PK\x03\x04")


def _check_room(ctx: AppContext, user: CurrentUser, incoming: int) -> None:
    with session_scope(ctx.factory) as session:
        stored_bytes.check_room(session, ctx.settings, user.id, max(incoming, 0))


def _place_files(
    ctx: AppContext, user: CurrentUser, files: list[UploadedFile], options: UploadOptions
) -> list[Placed]:
    """Check each file and queue it, or keep it for choosing its pages, or say why not.
    A refusal of one file does not stop the others: each is its own document. The files are
    placed in order; the PDFs of an upload of PDFs and LaTeX files are checked a few at once
    (`ChecksAhead`)."""
    s = ctx.settings

    # Scanned and handwritten pages are read like typed ones (ADR 0007): the probe lets them in,
    # and counts them for the document's spend cap. A file longer than one document has no cap yet:
    # each part of it is checked and counted when it is cut (`routes.parts`).
    def check(data: bytes, timeout_s: float) -> Checked:
        return inspect_upload(
            data,
            max_pages=s.source_page_limit,
            timeout_s=timeout_s,
            allow_image_pages=s.feature_image_pages,
            count_to=s.max_pages_per_job,
            max_bytes=s.upload_limit_bytes,
        )

    # A Word or PowerPoint file has steps with their own clocks before (or instead of) the check;
    # checks beside those would take their time, so such an upload has none. A LaTeX file is only
    # looked at (`_Placing._read_latex`).
    checked = [
        file.data
        for file in files
        if not (s.feature_latex_source and source_intake.kind_of(file.filename, file.data))
    ]
    ahead = checked if all(looks_like_pdf(data) for data in checked) else []
    with ChecksAhead(ctx.uploads, ahead, check) as checks:
        placing = _Placing(ctx, user, options, checks)
        return [placing.place(file) for file in files]


@dataclass(frozen=True)
class _Ready:
    """A file that passed its checks, as it will be stored."""

    data: bytes
    pages: int
    source: str = ""  # the kind of a file that is read itself ("tex", "zip", "docx"), else a PDF
    image_pages: bool = False
    large: bool = False  # over one document's size: kept until its pages are chosen
    office: dict | None = None  # the census of a Word or PowerPoint file


class _Placing:
    """The files of one upload being placed, one after the other: what they share is the
    options, the clocks and the files already seen."""

    def __init__(
        self, ctx: AppContext, user: CurrentUser, options: UploadOptions, checks: ChecksAhead
    ) -> None:
        self.ctx, self.user, self.options, self.checks = ctx, user, options, checks
        self.deadline = time.monotonic() + INSPECT_BUDGET_S
        self.office_left = OFFICE_BUDGET_S
        self.seen: set[bytes] = set()

    def place(self, file: UploadedFile) -> Placed:
        s = self.ctx.settings
        latex = s.feature_latex_source and source_intake.kind_of(file.filename, file.data)
        office = not latex and is_office_upload(file.data) and bool(office_convert.input_kinds(s))
        ready = None
        try:
            # A file sent twice in one upload is converted once, so its pages are not counted again.
            digest = hashlib.sha256(file.data).digest()
            if digest in self.seen:
                raise UploadRejected("duplicate_file")
            self.seen.add(digest)
            if latex:
                ready = self._read_latex(file)
            elif s.feature_word_source:
                ready = self._read_word(file)
            ready = ready or self._read_pdf(file, office)
            return self._store(file, ready, office)
        except UploadRejected as exc:
            of_source = ready.source if ready else ""
            item = refusals.refused(file.filename, exc, office=office, estimated=bool(of_source))
            if of_source == "docx" and exc.code == "page_quota":
                item.retry_after = "3600"  # an hour, though its sentence says when the day ends
            return item

    def _read_latex(self, file: UploadedFile) -> _Ready:
        """A `.tex` file or a zip of a project: converted by LaTeXML in a sandbox
        (`readablestem.source`), never a PDF. Its pages are an estimate from the source."""
        if self.options.revises is not None:
            raise UploadRejected("source_revises")
        if not (latexml.installed() and self._sandboxed()):
            raise UploadRejected("source_unavailable")
        try:
            info = source_intake.inspect(
                file.filename,
                file.data,
                main=self.options.main_file,
                max_pages=self.ctx.settings.max_pages_per_job,
            )
        except source_intake.SourceRefused as exc:
            raise UploadRejected(exc.code) from None
        blob = source_envelope.wrap(info.kind, file.filename, info.main, file.data)
        return _Ready(blob, info.pages, info.kind)

    def _read_word(self, file: UploadedFile) -> _Ready | None:
        """A `.docx` the Word reader takes (`source.docx_reader`), or None: the file goes the PDF
        route instead (a revision, a file that is not a Word file, no sandbox or pandoc here, one
        the reader's gate cannot read, or one longer than a job takes, which only the PDF route can
        split; that route has its own gate and says why when it refuses too). Pages are counted
        from the file's characters and pictures (`docx_package.Facts.pages`)."""
        if (
            self.options.revises is not None
            or not file.data.startswith(b"PK\x03\x04")
            or not (pandoc_step.installed() and self._sandboxed())
        ):
            return None
        try:
            census, pages = check_word_isolated(file.data)
        except UploadRejected as exc:
            if exc.code == "office_unsafe":  # unsafe for the reader is unsafe for LibreOffice too
                raise
            return None
        if census.kind != "docx" or pages > self.ctx.settings.max_pages_per_job:
            return None
        blob = source_envelope.wrap("docx", file.filename, None, file.data)
        return _Ready(blob, pages, "docx", office=replace(census, read_from_file=True).to_json())

    def _sandboxed(self) -> bool:
        return sandbox.available() and self.ctx.sandbox.allows_source()

    def _read_pdf(self, file: UploadedFile, office: bool) -> _Ready:
        """A PDF, or the tagged PDF a Word or PowerPoint file is made into first: that is what is
        checked, stored, split into parts and converted from here on."""
        s = self.ctx.settings
        data, census = file.data, None
        if office:
            if self.office_left < 5.0:
                raise UploadRejected("office_budget")
            started = time.monotonic()
            try:
                data, census = convert_office_isolated(
                    data,
                    soffice=office_convert.soffice_command(s.soffice_path),
                    timeout_s=min(s.office_timeout_s, self.office_left),
                )
            finally:
                spent = time.monotonic() - started
                self.office_left -= spent
                self.deadline += spent  # the checks keep their own time
        remaining = self.deadline + self.checks.lost_s - time.monotonic()
        if remaining < 1.0:
            raise UploadRejected("too_slow")  # the files before it took the upload's time
        # The size the limits are judged by is that of the PDF before it is moved (the bytes
        # stored are about as large, and at most `structure_move.moved_cap`).
        size = len(data)
        if size > s.upload_limit_bytes:  # the PDF made from a Word file can be big
            raise UploadRejected("too_large")
        # The PDF is moved first (`core.structure_move`: its structure tree to a private key, so
        # MuPDF never runs a page of it with a tree to walk) and the moved bytes are what is stored.
        pages, found, data = self.checks.take(data, min(INSPECT_TIMEOUT_S, remaining))
        return _Ready(
            data,
            pages,
            image_pages=found.possible,
            large=pages > s.max_pages_per_job or size > max_upload_bytes(s.max_upload_mb),
            office=census.to_json() if census else None,
        )

    def _store(self, file: UploadedFile, ready: _Ready, office: bool) -> Placed:
        """Queue the file as a job; one over a document's size is kept for the person to choose
        its pages (`web.pending`), and nothing of it is converted or counted until they do."""
        ctx, options, pages = self.ctx, self.options, ready.pages
        if ready.large:
            if options.revises is not None:
                raise UploadRejected("revision_too_large", pages)
            with session_scope(ctx.factory) as session:
                pending_id = pending.create(
                    session,
                    ctx.settings,
                    user_id=self.user.id,
                    filename=file.filename,
                    data=ready.data,
                    pages=pages,
                    mode=options.mode,
                    course_id=options.course_id,
                    exam=options.exam,
                    language=options.language,
                    office=ready.office,
                ).id
            log_event(logger, "upload_kept_for_parts", pending_id=pending_id, pages=pages)
            return Placed(file.filename, pages, pending_id=pending_id, office=office)
        source: dict[str, Any] = {"source": ready.source} if ready.source else {}
        job_id = store_job(
            ctx.factory,
            ctx.settings,
            self.user.id,
            file.filename,
            ready.data,
            pages,
            options.mode,
            course_id=options.course_id,
            exam=options.exam,
            language=options.language,
            image_pages=ready.image_pages,
            revises=options.revises,
            now=utcnow(),
            media_type=SOURCE_MEDIA_PREFIX + ready.source if source else "application/pdf",
            office=ready.office,
            moved=not ready.source,  # what `inspect_upload` gave is the move's bytes
        )
        ctx.wake_worker()
        log_event(
            logger,
            "job_created",
            job_id=job_id,
            pages=pages,
            opt_in=options.mode == "dev",
            retention=options.mode,
            files=options.files,
            **source,
        )
        if not ready.source:
            events.record_upload(
                ctx.factory,
                ctx.settings,
                user_id=self.user.id,
                job_id=job_id,
                data=file.data,
                pages=pages,
            )
        return Placed(file.filename, pages, job_id=job_id, office=office)


def _results_redirect(ctx: AppContext, user: CurrentUser, placed: list[Placed]) -> Response:
    """The answer to an upload of several files: the outcome of each is stored for a short
    time (`web.upload_result`) and the person is sent to the page that shows it. A redirect
    and not the page itself, so refreshing the page cannot upload the files again."""
    for item in placed:
        if item.code:
            log_event(logger, "upload_rejected", code=item.code)
    with session_scope(ctx.factory) as session:
        result_id = upload_result.store(session, user.id, [asdict(item) for item in placed])
    return RedirectResponse(f"/app/batch/{result_id}", status_code=303)


def _users_course(ctx: AppContext, user: CurrentUser, course_id: str) -> bool:
    if not JOB_ID.match(course_id):
        return False
    with session_scope(ctx.factory) as session:
        return notation.owned_course(session, course_id, user.id) is not None


def _is_source_job(ctx: AppContext, job_id: str) -> bool:
    """The finished document was read from a source file (`DocumentResult.origin`)."""
    with session_scope(ctx.factory) as session:
        job = session.get(Job, job_id)
        origin = ((job.result_json if job is not None else None) or {}).get("origin", "pdf")
        return origin != "pdf"


def _users_revision(ctx: AppContext, user: CurrentUser, job_id: str) -> bool:
    """The id is one of the person's finished documents that is still kept."""
    if not JOB_ID.match(job_id):
        return False
    with session_scope(ctx.factory) as session:
        job = session.get(Job, job_id)
        return (
            job is not None
            and job.user_id == user.id
            and not expired(job)
            and job.status == JobStatus.DONE
            and not job.is_sample
        )

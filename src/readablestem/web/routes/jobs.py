"""Upload, job status, results (download, sandboxed view, crops) and deletion.

Every /jobs/* route loads the job through `job_access`, which answers 404 for a job that
does not exist *or* belongs to someone it is not shared with, so job ids cannot be probed, and
checks the right the route needs: view, review or owner (`web.shares`).

The job page (`job_page`, docs/web.md "The job page") shows an honest headline, live
progress by step, the before/after card, what the file does not handle, the finish line
and the document language (`web.job_page`). Its routes: the status fragment and the list
of steps, each polled by htmx on its own; a page that asks before a draft is downloaded
while decisions are open; and the language control's POST.
"""

from __future__ import annotations

import contextlib
import hashlib
import logging
import re
import time
import unicodedata
from collections.abc import Callable, Hashable, Mapping
from dataclasses import asdict, dataclass, replace
from datetime import date, datetime
from functools import partial
from pathlib import PurePosixPath
from typing import Annotated, Any, NamedTuple
from urllib.parse import quote

import anyio
from fastapi import APIRouter, Depends, Form, Query, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import RedirectResponse, Response
from pydantic import ValidationError
from sqlalchemy import func, select
from sqlalchemy.exc import TimeoutError as SATimeoutError
from sqlalchemy.orm import Session
from sqlalchemy.orm.attributes import set_committed_value
from sqlalchemy.orm.exc import ObjectDeletedError

from readablestem.config import Settings
from readablestem.core import sandbox, uid
from readablestem.core.types import DocumentResult
from readablestem.pipeline import (
    assemble,
    export_canvas,
    export_cartridge,
    export_docx,
    export_epub,
    figure_images,
    text_pass,
)
from readablestem.pipeline import language as languages
from readablestem.pipeline.figure_images import student_image
from readablestem.source import envelope as source_envelope
from readablestem.source import intake as source_intake
from readablestem.source import latexml
from readablestem.source import pandoc as pandoc_step
from readablestem.web import (
    access,
    bundle,
    documents,
    drafts,
    drawing,
    events,
    export_store,
    notation,
    office_convert,
    output,
    pending,
    poll,
    refusals,
    retention,
    sample,
    shares,
    states,
    upload_result,
    view_pictures,
)
from readablestem.web import combine as combine_rules
from readablestem.web import feedback as feedback_questions
from readablestem.web import job_page as page_rules
from readablestem.web import outcome as outcome_words
from readablestem.web import retry as retry_rules
from readablestem.web import storage as stored_bytes
from readablestem.web.database import as_utc, utc_today
from readablestem.web.dates import time_tag
from readablestem.web.db import (
    SOURCE_MEDIA_PREFIX,
    Blob,
    Job,
    JobStatus,
    User,
    session_scope,
    stored_crops,
    utcnow,
)
from readablestem.web.deps import (
    CSRF_FIELD,
    ELEMENT_ID,
    JOB_ID,
    AppContext,
    CsrfFailed,
    CurrentUser,
    PageError,
    UserDep,
    conversions_closed,
    csrf_valid,
    enforce,
    flash,
    get_ctx,
    give_back,
    limited,
    pages_covered,
    picture_right,
    render,
    require_csrf,
    say_also,
    user_of,
)
from readablestem.web.forms import submit_once
from readablestem.web.health import worker_paused
from readablestem.web.intake import store_job
from readablestem.web.logsafe import log_event, log_exception
from readablestem.web.page_cut import one_page, opening, places
from readablestem.web.quota import (
    give_back_pages,
    next_day_start,
    pages_left,
    part_read_today,
    retry_after,
    try_consume_pages,
)
from readablestem.web.refusals import Placed
from readablestem.web.security import PREVIEW_HEADERS, VIEW_CSP, view_csp
from readablestem.web.seo import is_head
from readablestem.web.shares import OWNER, VIEW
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
)
from readablestem.web.views import JobView, combine_view, job_view, last_decision

logger = logging.getLogger(__name__)
router = APIRouter()

NOT_FOUND = (
    "Page not found",
    # The same words for a document that never existed, one that was deleted and one the
    # person may not open (an access that was removed): the page must not say which.
    "There is no document at this address that this account can open. Check the address and "
    "your account, or ask the sender.",
)


def element_ref(result: DocumentResult, ref: str) -> str:
    """The element id a route works with for `ref`, the id in its address: `ref` itself, or
    the element a stable id of any version names (`core.uid`). A stable id that names no
    element of this document is a 404, never the element nearest to it."""
    if not uid.is_uid(ref):
        return ref
    found = uid.assign(result).resolve(ref)
    if found is None:
        raise PageError(404, *NOT_FOUND)
    return found


# What the owner of a deleted document sees at its old address (UX review MF10).
DELETED = ("This document has been deleted", "This document has been deleted.")
# Opt-in reload interval for the job page without JavaScript: long enough to hear the
# status before the page starts over.
AUTO_RELOAD_S = 15
# What a busy upload gate asks a person to wait.
UPLOAD_BUSY_WAIT_S = 10


def job_access(
    session: Session,
    job_id: str,
    user: CurrentUser,
    need: str = shares.VIEW,
    *,
    lock: bool = False,
    again: bool = False,
) -> Job:
    """The one check of who may use a document (G1). Returns the job, or raises a page.

    `need` is what the request does: `"view"` reads the result (the job page, the student
    preview, downloads, the review record), `"review"` makes review decisions and edits, and
    `"owner"` is everything else (delete, retry, settings, sharing, a revision, combining
    parts). The owner has every right. Someone the owner shared the document with by email
    has the right they were given (`web.shares`), read from the database on every request,
    so a share that was removed stops working at once; with `FEATURE_COURSE_GRANTS` on, so
    does a right the owner of the document's course gave them for the whole course
    (`shares.role_of` is the one place that reads either). Anyone else gets the **same** 404 as
    for an id that does not exist, so job ids cannot be probed. A shared person asking for
    more than they have gets a 403 page that says what they can do.

    A job past its `retain_until` counts as deleted even before the hourly purge removes it,
    so the retention promise does not depend on the scheduler running on time; that holds for
    every right, and the shares go with the job.

    `again`: read the row as it is now, also when the session has read this job before."""
    if need not in shares.RANK:
        raise ValueError(f"unknown access {need!r}")
    if not JOB_ID.match(job_id):
        raise PageError(404, *NOT_FOUND)
    job = session.get(Job, job_id, with_for_update=lock or None, populate_existing=again)
    if job is None:
        raise _missing(session, job_id, user, job)
    if expired(job):  # before any share or course grant is read
        raise _missing(session, job_id, user, job)
    role = shares.role_of(session, job, user)
    if role is None and shares.names_unproved(session, job, user):
        raise PageError(403, *SIGN_IN_AGAIN)
    if role is None:
        raise _missing(session, job_id, user, job)
    if shares.RANK[role] < shares.RANK[need]:
        raise PageError(403, *_TOO_LITTLE[need], context={"job_id": job.id})
    return job


SIGN_IN_AGAIN = (
    "Sign in again to open this document",
    "This document was shared with your email address, but this sign-in did not confirm the "
    "address. Sign out, then sign in again using that address.",
)

_TOO_LITTLE = {
    shares.REVIEW: (
        "You can view this document",
        "The owner shared it with you to read. Only people given the Review right can make "
        "decisions or edits.",
    ),
    shares.OWNER: (
        "Only the owner can do this",
        "This document was shared with you. Its owner is the only one who can delete it, "
        "change its settings, upload a new version or share it.",
    ),
}


def is_owner(job: Job, user: CurrentUser) -> bool:
    return job.user_id == user.id


def role_of(session: Session, job: Job, user: CurrentUser) -> str:
    """This person's right to a job `job_access` already let them see (`shares.role_of`)."""
    return shares.role_of(session, job, user) or VIEW


def restart_owner_clock(
    job: Job, user: CurrentUser, settings, request: Request | None = None
) -> None:
    """Restart the deletion clock (`retention.restart_clock`) when the owner acted. What a
    person the document was shared with does never keeps it longer (G1): retention is the
    owner's choice. With the request, the notice that follows the action says the new time."""
    if is_owner(job, user):
        note = retention.restart_clock_and_say(job, settings)
        if request is not None:
            say_also(request, note)


def restart_clocks(session: Session, jobs: list[Job], settings) -> list[Job]:
    """Those of `jobs` that are still there, read again, with their deletion clocks restarted: a
    file of several documents takes long enough to make for one of them to be deleted."""
    there = set()
    for job in sorted(jobs, key=lambda job: job.id):  # one order, so two requests cannot block
        if session.get(Job, job.id, with_for_update=True, populate_existing=True) is None:
            continue
        if not expired(job):
            retention.restart_clock(job, settings)
            there.add(job)
    return [job for job in jobs if job in there]


def _missing(session: Session, job_id: str, user: CurrentUser, job: Job | None) -> PageError:
    """The 404 for a job that cannot be shown. Its owner learns that it was deleted and
    why (an expired row still waiting for the purge, or the upload in their own usage
    events); anyone else learns nothing, not even that the id exists."""
    if job is not None and job.user_id == user.id:
        deleted_on, created = as_utc(job.retain_until), as_utc(job.created_at)
        kept = retention.span_words(deleted_on - created) if deleted_on and created else ""
        said = retention.deleted_line(deleted_on, created, kept)
        return PageError(404, *DELETED, template="job_deleted.html", context={"deleted_line": said})
    uploaded = events.uploaded_at(session, user.id, job_id) if job is None else None
    if uploaded is not None:
        said = retention.deleted_line(None, uploaded, "")
        return PageError(404, *DELETED, template="job_deleted.html", context={"deleted_line": said})
    return PageError(404, *NOT_FOUND)


def expired(job: Job, now: datetime | None = None) -> bool:
    retain_until = as_utc(job.retain_until)
    return retain_until is not None and retain_until <= (now or utcnow())


def require_done(job: Job) -> None:
    if job.status != JobStatus.DONE or not (job.html_stale or job.has_html):
        raise PageError(
            409,
            "Not ready yet",
            "This document has not finished converting, so there is nothing to show yet.",
            context={"job_id": job.id},
        )


def _out_of_date(job: Job) -> bool:
    """A review write marked the file out of date, or an older renderer made it."""
    if job.html_stale:
        return True
    return job.has_html and (job.html_version or 0) < assemble.RENDER_VERSION


# A render that finds the document changed under it (a review write, a new title, a new
# conversion came meanwhile) is made again from what is stored now, at most this many times in
# all; the last one holds the row, so nothing can change under it.
RENDER_TRIES = 3


def _unchanged(session: Session, job: Job) -> bool:
    """Is the row still as `job` was read?"""
    now = session.execute(
        select(Job.status, Job.attempts, Job.result_version, Job.output_version).where(
            Job.id == job.id
        )
    ).first()
    return now is not None and tuple(now) == output.moves(job)


def _drawn(
    session: Session, job: Job, checked_on: date | None, audience: str = "student"
) -> tuple[str, DocumentResult]:
    """`job`'s page made from its stored result, and that result as the render left it: the one
    place where a request for a file draws it, with no connection held (`web.drawing`). Nothing is
    stored here: the callers ask for the row again before they store or serve."""
    from readablestem.web.review import rerender_job_html

    def stored_page() -> str | None:
        html = job.html  # read in the drawing, only when a picture is not in memory
        drawing.give_back(session)
        return html

    with drawing.turn(session, short=drawing.is_short(session, job)):
        crops, stored, _ = _crops(session, job.id), job.result_json or {}, job.pictures
        drawing.give_back(session)
        result = DocumentResult.model_validate(stored)
        with drafts.cleaned_equations(job.id):
            html = rerender_job_html(
                job, result, crops, checked_on=checked_on, audience=audience, page=stored_page
            )
    return html, result


def _remade(
    ctx: AppContext,
    session: Session,
    job: Job,
    asked: Callable[[], tuple[Job, output.ExportState]],
) -> bool:
    """Make `job`'s HTML file again (`_made_again`), unless another request has just done so. False
    when the caller is to read the job again.

    One request at a time makes a document's file. After its wait each reads the row again
    (`asked`), and finds the file made, or makes it of what is stored by then. After a release with
    a newer renderer, thirty people who opened the same 100 pages together each made them. When too
    many wait already, such a page is served as it is stored: only a file that a review write left
    out of date is refused. Who keeps the row does not wait: the request it would wait for may need
    the row to store the file."""
    if session.info.get(drawing.KEEPS_ROW):
        return _made_again(ctx, session, job)
    try:
        with drafts.alone(session, job.id):
            job, _ = asked()
            if job.status != JobStatus.DONE or not _out_of_date(job):
                return True
            made = _made_again(ctx, session, job)
            session.commit()  # before the next one looks
            return made
    except drawing.NoTurn:
        if job.html_stale:
            raise
        return True


def _made_again(ctx: AppContext, session: Session, job: Job) -> bool:
    """Make `job`'s HTML file from its stored result and store it. False when the row changed
    meanwhile: nothing is stored then.

    The store is one conditional UPDATE, only while the row still says everything the render
    was made from (`output.store_file`)."""
    made_from = output.moves(job)  # before the render
    try:
        with (
            notation.in_force(ctx.factory, ctx.settings, job.id, session),
            figure_images.recorded() as pictures,
        ):
            html, result = _drawn(session, job, last_decision(session, job))
    except (SATimeoutError, ObjectDeletedError):
        raise  # the server is busy, or the document is gone: nothing is wrong with this page
    except Exception as exc:
        if job.html is None or not job.file_current:
            raise  # a review write changed the result: no stored page says what it says
        # Only the renderer is newer (or older: a rollback), or the file has no version line
        # yet. The stored page is still this result's page, so it is served as it was before
        # pages were made again; the failure is ours to read.
        log_exception(logger, "older_page_not_remade", exc, job_id=job.id)
        # The conversion's own page, stored when none could be made, only names its pictures.
        whole = figure_images.filled(job.html, lambda: _crops(session, job.id).values())
        set_committed_value(job, "html", whole)
        return True
    stored = result.model_dump(mode="json", exclude={"html"})
    return output.store_file(session, job, made_from, html, pictures, stored)


class CurrentFile[T](NamedTuple):
    """What `current_file` read of a job: the row, its state, and `read`'s answer."""

    job: Job
    state: output.ExportState
    taken: T


def current_file[T](
    ctx: AppContext,
    session: Session,
    job_id: str,
    user: CurrentUser,
    allow: Callable[[Job, str], output.ExportState],
    read: Callable[[Job, output.ExportState], T],
) -> CurrentFile[T]:
    """The one way a route takes a finished document: brought up to date, allowed, and read,
    all from one version of it.

    `allow(job, role)` is the route's gate (`output.check`, `output.shown`, ...): it returns the
    state or raises the refusal. It is asked before anything is made, so a refusal costs no
    render, and again of the file that was made, so what leaves is what the gate allowed: the
    draft banner, the file's name, the open count, the confirm token and the person's right are
    all of the version served. `read(job, state)` takes what the route needs of it; it may
    render (`served_html`) but not write.

    A review write changes the stored result and only marks the file out of date
    (`Job.html_stale`): a run of clicks costs one render, made here when somebody asks for the
    file or for the checks of it. The student note's date is the day of the last decision, not
    of the render.

    A render holds no lock on the row and no connection (`_drawn`): a dense 100-page document
    takes seconds, a scanned one twenty, and every write to the job would wait that long, and
    every other page of the site once there are ten such renders. A write that comes meanwhile
    wins: the job is read, asked for and made again, and the last of `RENDER_TRIES` holds the
    row, so it always ends with the document as it is. No file of an earlier version is ever
    served. The session's work so far is committed before a render and after it, so call this
    before any write of the route's own.

    A page made by an older renderer is out of date too (`assemble.RENDER_VERSION`, written
    in the page's head): it is made again once from the stored result, so a fix to the
    sheet, the markup or the student words reaches documents converted before it. The
    stored elements and decisions are not touched; the stored checks become those of the
    new page. If that fails, the stored page is served as it is and the failure is logged
    (`older_page_not_remade`): a release must not turn a document that opened into an error."""

    def allowed(job: Job) -> output.ExportState:
        return allow(job, role_of(session, job, user))

    def asked(*, lock: bool = False) -> tuple[Job, output.ExportState]:
        job = job_access(session, job_id, user, VIEW, lock=lock, again=True)
        return job, allowed(job)

    for tries_left in range(RENDER_TRIES, 0, -1):
        last = tries_left == 1
        session.info[drawing.KEEPS_ROW] = last
        job, state = asked(lock=last)
        try:
            if job.status == JobStatus.DONE and _out_of_date(job):
                if not _remade(ctx, session, job, asked):
                    continue
                state = allowed(job)
            taken = read(job, state)
        except ObjectDeletedError:  # deleted while it waited to be drawn: `job_access` says so
            continue
        if last or _unchanged(session, job):
            # A share can be removed, or the document's time end, while the page waits or is drawn.
            job_access(session, job_id, user, VIEW)
            return CurrentFile(job, allowed(job), taken)
    raise RuntimeError("the job's row changed under a lock")


def served_html(ctx: AppContext, session: Session, job: Job, state: output.ExportState) -> str:
    """The HTML as it leaves, for a `job` whose file is up to date (what a route's `read` gives
    `current_file`).

    A finished file is the stored student file as it is. A draft is made again from the stored
    result in the checker's words (`assemble.CHECKER`: "Check it against the original." and
    the like), marked as a draft, and not stored: those sentences are written to the person
    who checks the file, so no stored page, student file or export of one holds them. If the
    page cannot be made again the stored one is served, marked, which has fewer notes and
    no other difference.

    A draft is made once for each version and kept in memory for a few minutes (`web.drafts`),
    by all it is made from: the row's versions (`output.moves`), the renderer's, the count in its
    banner, the day of the last decision, and the job's run options, whose notation is the
    course's and changes with no write to the job."""
    if not state.draft:
        return job.html or ""
    kept = partial(drafts.page_of, session, job.id)
    return _draft(ctx, session, job, state, kept, lambda html: html)


def served_page(
    ctx: AppContext, session: Session, job: Job, state: output.ExportState, page: int
) -> bytes:
    """`served_html` with only what stands on the 0-based `page` of the PDF, as UTF-8. The review
    screen asks for one after the other, so the whole page is kept (`web.drafts`), a finished one
    too, with the places of the PDF's pages in it. The row's large columns are read only when it is
    not. A finished file is kept by the row's versions, its renderer's and `html_stale`: whatever
    writes another one changes one of them (`output.output_changed`, a claim, `_remade`, which after
    a failure stores the right file under the versions of the wrong one)."""

    def find(html: str) -> bytes:
        stored = job.result_json or {}
        drawing.give_back(session)  # a long page takes a moment to read
        first = min((e["page"] for e in stored.get("elements", [])), default=None)
        return places(html, stored.get("source_pages") or [], first)

    def kept(made_from: Hashable, make: Callable[[], str]) -> bytes:
        return one_page(*drafts.page_and_places(session, job.id, made_from, make, find), page)

    def cut(html: str) -> bytes:
        return one_page(html.encode("utf-8"), find(html), page)

    if state.draft:
        return _draft(ctx, session, job, state, kept, cut)
    if session.info.get(drawing.KEEPS_ROW):
        return cut(job.html or "")
    made_from = ("finished", *output.moves(job), job.html_version, job.html_stale)
    return kept(made_from, lambda: job.html or "")


def _draft[T](
    ctx: AppContext,
    session: Session,
    job: Job,
    state: output.ExportState,
    kept: Callable[[Hashable, Callable[[], str]], T],
    whole: Callable[[str], T],
) -> T:
    """The draft `served_html` describes: `kept` takes it from the memory, by all it is made from,
    or has it made; `whole` is given one that is not to be kept."""
    from readablestem.pipeline.assemble import CHECKER

    try:
        checked_on = last_decision(session, job)

        def make() -> str:
            return output.marked(_drawn(session, job, checked_on, CHECKER)[0], state)

        with notation.in_force(ctx.factory, ctx.settings, job.id, session) as options:
            made_from = (
                *output.moves(job),
                assemble.RENDER_VERSION,
                state.open_decisions,
                checked_on,
                None if options is None else options.model_dump_json(),
            )
            # Another request may be drawing it. Who keeps the row does not wait for that: the
            # other may need a connection to end.
            if session.info.get(drawing.KEEPS_ROW):
                return whole(make())
            return kept(made_from, make)
    except (SATimeoutError, ObjectDeletedError):
        raise
    except Exception as exc:
        log_exception(logger, "draft_page_not_remade", exc, job_id=job.id)
    return whole(output.marked(job.html or "", state))


# --------------------------------------------------------------------------- /app


def _pending_rows(session: Session, user: CurrentUser, now: datetime) -> list[dict[str, Any]]:
    """Large files waiting for a choice of their pages (T3-3)."""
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
        # The recorded sample document the person already has, if any (T3-9).
        sample_job = sample.live_sample(session, user.id, now)
        # "Keep my documents for 7 days by default" (Account): the 7-day box starts ticked.
        account = session.get(User, user.id)
        keep_default = bool(account is not None and account.keep_week_default)
        # Documents other people shared with this person's address (G1).
        shared = [
            {
                "id": item.id,
                "title": documents.display_title(
                    item.result_title, item.filename, item.title_override
                ),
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
        # Word (.docx) and PowerPoint (.pptx) files are made into a PDF (T3-30): the kinds
        # installed, named only when converted (ux-instructor row 21).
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
    """The upload form for a revised version of one of the person's finished documents
    (T3-2): its title, and its course and exam choice as the form's starting values.
    Nothing when the document is not theirs, is gone or is not finished (a plain upload
    form, as without the link)."""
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
    # The list of one course's documents (the course page, T3-4) polls with its own id.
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
        # The per-person rule counts accepted files only: a refusal gives its count back.
        counted = getattr(request.state, "upload_counted", 0)
        accepted = getattr(request.state, "upload_accepted", 0)
        give_back(request, "upload_user", user.id, counted - accepted)


def _storage_full(ctx: AppContext) -> bool:
    with session_scope(ctx.factory) as session:
        return stored_bytes.global_full(session, ctx.settings)


# `deps.conversions_closed` as `upload_rejected` logs it.
CLOSED_CODES = {"daily": "spend_cap", "open": "open_pool", "person": "open_person"}


def conversions_paused(closed: str, *, kept: bool) -> PageError:
    """The page for an upload turned away because no model spend is left today
    (`deps.conversions_closed`): the day's cap, the pool for new accounts or this
    account's share. `kept`: the
    file is still waiting for its pages to be chosen. Both reset at the day's start, so the
    words and `Retry-After` are the time left to it."""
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
    placed in order; the checks of an upload of PDFs alone run a few at once (`ChecksAhead`)."""
    s = ctx.settings

    # Scanned and handwritten pages are read like typed ones (ADR 0007): the probe lets them in,
    # and counts them for the document's spend cap.
    def check(data: bytes, timeout_s: float) -> Checked:
        return inspect_upload(
            data,
            max_pages=s.source_page_limit,
            timeout_s=timeout_s,
            allow_image_pages=s.feature_image_pages,
            max_bytes=s.upload_limit_bytes,
        )

    # A Word, PowerPoint or LaTeX file has steps with their own clocks before (or instead of)
    # the check; checks beside those would take their time, so such an upload has none.
    pdfs = [file.data for file in files if looks_like_pdf(file.data)]
    with ChecksAhead(ctx.uploads, pdfs if len(pdfs) == len(files) else [], check) as checks:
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


UPLOAD_RESULT_GONE = (
    "This answer is no longer kept",
    "The answer to an upload is kept for an hour. Your documents are on My documents.",
)


def _job_course(
    request: Request, job_id: str, user: CurrentUser, job: JobView
) -> dict[str, Any] | None:
    """The course the job is read for, for the job page: its id and name, and `applied`, the
    symbols the conversion was handed ("bold d is a vector"; None where no record was kept).
    Only its owner and a person who reviews it get it (`views.audience_of`);
    the owner alone gets the link to the course (`id`)."""
    ctx = get_ctx(request)
    if job.audience == "reader":
        return None
    with session_scope(ctx.factory) as session:
        stored = job_access(session, job_id, user, VIEW)
        course = notation.job_course(session, stored)
    if course is None and job.notation_applied is None:
        return None
    return {
        "id": course.id if course is not None and job.is_owner else None,
        "name": course.name if course is not None else None,
        "applied": job.notation_applied,
    }


def _job_suggestions(request: Request, job_id: str, user: CurrentUser) -> dict[str, Any]:
    """The notation this finished document uses that its course does not have (T3-12),
    for the job page's suggestion form; empty without a course or when there is
    nothing to add."""
    ctx = get_ctx(request)
    with session_scope(ctx.factory) as session:
        job = job_access(session, job_id, user, VIEW)
        course = notation.job_course(session, job) if is_owner(job, user) else None
        if course is None:
            return {}
        rows = notation.course_suggestions(session, course, job)
        if not rows:
            return {}
        return {
            "suggestions": rows,
            "suggest_job": job.id,
            "meanings": notation.MEANINGS,
        }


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


# --------------------------------------------------------------------------- status


def load_job_status(request: Request, job_id: str, user: CurrentUser) -> JobView:
    """The job's view model with the job page's data and its state (`web.states`), from one
    version of the job (`current_file`), whatever state it is in."""
    ctx = get_ctx(request)

    def viewed(job: Job, _state: output.ExportState) -> JobView:
        # Today's budget matters to a waiting job and to the parts listed beside one.
        waits = job.status == JobStatus.QUEUED or bool(job.part_group)
        closed = conversions_closed(ctx, user, session) if waits else None
        return job_view(
            session,
            job,
            with_page=True,
            role=shares.role_of(session, job, user) or VIEW,
            context=states.Context(budget_closed=closed),
            at_once=ctx.settings.conversions_at_once,
        )

    with session_scope(ctx.factory) as session:
        try:
            return current_file(
                ctx, session, job_id, user, lambda job, _role: output.export_state(job), viewed
            ).taken
        except ValidationError:  # a newer version's result, with a change its file does not have
            job = job_access(session, job_id, user, VIEW)
            return viewed(job, output.export_state(job))


def status_context(request: Request, job: JobView) -> dict[str, Any]:
    """What `_job_status.html` needs. `status_version` changes whenever the fragment
    would look different, the state included (htmx polling answers 204 until then)."""
    state = job.state
    assert state is not None  # `load_job_status` always works it out
    version = f"{job.version}-{state.key}"
    # The model provider is not answering right now (T3-1, `web.provider_health`): said on a
    # document that is waiting or converting, and beside "Try again". The status version
    # changes with it, so a page left open hears when it starts and stops.
    down = get_ctx(request).provider_health().is_down()
    if down:
        version += "-down"
    # The worker is stuck or stopped (`health.worker_paused`): said beside a waiting or
    # converting document's state, and heard when it starts and stops, as the provider is.
    paused = not job.finished and worker_paused(get_ctx(request))
    if paused:
        version += "-paused"
    return {
        "job": job,
        "state": state,
        "status_version": version,
        "provider_down": down,
        "paused_sentence": outcome_words.CONVERSIONS_PAUSED if paused else "",
    }


def job_page_context(
    request: Request, job_id: str, user: CurrentUser, job: JobView
) -> dict[str, Any]:
    """Everything the job page prints beyond the status box: the page itself, and the body a
    finished job sends in place of the waiting one (`job_status`)."""
    context = status_context(request, job)
    context["course"] = _job_course(request, job_id, user, job)  # notation memory
    context |= _job_suggestions(request, job_id, user)  # notation found in the document
    context["after_download"] = after_download_state(request, job_id, user)  # ux-a
    context["word_export"] = export_docx.available()  # the Word button needs pandoc
    # How many equations the Word file written for this version has as words, not as Word
    # equations: known once the file was made (`export_store.NOTE_KIND`), said beside its link.
    # None until then; a page opened before that cannot show the number and says so.
    context["word_as_words"] = 0
    context["word_as_words_known"] = True
    if context["word_export"]:
        with session_scope(get_ctx(request).factory) as session:
            counted = export_store.note_of(session, job_id, job.result_version, "docx")
        context["word_as_words"] = counted or 0
        context["word_as_words_known"] = counted is not None
    # A new account's money does not cover the pages: said while the document waits for its first
    # reading (after that, pages are read that cost nothing more, and their number is not known).
    context["part_read"] = ""
    if job.is_owner and job.status == JobStatus.QUEUED and not job.model_calls:
        with session_scope(get_ctx(request).factory) as session:
            covered = pages_covered(get_ctx(request), session, user)
        again = time_tag(next_day_start(utcnow()))
        context["part_read"] = part_read_today(job.page_count, covered, again)
    # When "Keep for 7 days" would delete it (None: the button is not offered). Only a state
    # with something to keep offers it (F-316).
    keeps = job.state is not None and job.state.keeps
    keep_until = retention.keep_offer(job.retention_mode, job.retain_until) if keeps else None
    context["keep_until"] = keep_until
    context["keep_hint"] = retention.keep_hint(keep_until) if keep_until else ""
    context["keep_label"] = retention.keep_label()
    context["retention_soon"] = retention.soon(job.retain_until)
    context["retention_line"] = retention.kept_line(
        get_ctx(request).settings, job.retention_mode, job.retain_until
    )
    return context


@router.get("/jobs/{job_id}")
def job_page(request: Request, job_id: str, user: UserDep, auto: str = "") -> Response:
    """Status page. Without JavaScript it reloads itself only if the user opted in
    (`?auto=1`, offered in a <noscript> link); htmx polls otherwise.

    `state` (`web.states`) is in the context: the status box, the tab title and the next
    steps all print it.
    """
    job = load_job_status(request, job_id, user)
    context = job_page_context(request, job_id, user, job) | {"auto_reload": auto == "1"}
    # A person the document was shared with to read gets their own page, not the owner's
    # (SW16); a reviewer gets the owner's page without the owner's blocks.
    template = "job_reader.html" if job.audience == "reader" else "job.html"
    return render(request, template, context | {"auto_reload_s": AUTO_RELOAD_S})


@router.get("/jobs/{job_id}/status")
def job_status(request: Request, job_id: str, user: UserDep, v: str = "") -> Response:
    """Status fragment polled by htmx (SW8). 204 (no swap) while nothing changed.

    When the job has finished, the answer is the status box and, out of band, the heading
    and `#job-body` of the finished page, so the waiting page becomes the finished one where
    the person is reading: no reload, the focus stays where it was, and the live region
    says the new state once. Without scripts the page's "Refresh the status" link reloads it.
    """
    job = load_job_status(request, job_id, user)
    if redirect := poll.fragment_or_redirect(request, f"/jobs/{job.id}"):  # the stored id
        return redirect
    context = status_context(request, job)
    if v and v == context["status_version"]:
        return Response(status_code=204)
    # htmx sets document.title from a top-level <title> in the fragment.
    context["page_title"] = f"{context['state'].label}: {job.title}"
    if job.finished:
        context = job_page_context(request, job_id, user, job) | {
            "page_title": context["page_title"],
            "oob": True,
            "finished_swap": True,
        }
    return render(request, "_job_status.html", context)


@router.get("/jobs/{job_id}/progress")
def job_progress(request: Request, job_id: str, user: UserDep, v: str = "") -> Response:
    """The list of steps with their counts, polled by htmx outside the status box's live
    region (so a screen reader is not told every element). 204 while unchanged; once the
    job has finished, an empty fragment that stops polling."""
    # The steps need the job's status and progress only: no state, summary or page, so a
    # poll (even of a job that has finished) reads neither the result nor the file.
    ctx = get_ctx(request)
    with session_scope(ctx.factory) as session:
        row = job_access(session, job_id, user, VIEW)
        role = shares.role_of(session, row, user) or VIEW
        job = job_view(session, row, role=role, at_once=ctx.settings.conversions_at_once)
    if redirect := poll.fragment_or_redirect(request, f"/jobs/{job.id}"):  # the stored id
        return redirect
    if v and v == job.progress_version:
        return Response(status_code=204)
    return render(request, "_job_progress.html", {"job": job})


# --------------------------------------------------------------------------- draft


def _draft_target(format: str, course: str) -> tuple[str, str]:
    """The file type and Canvas course number a draft confirm leads on to; anything else is
    the HTML file, without a course."""
    file_type = format if format in events.FORMATS else "html"
    number = course.strip() if file_type == "canvas" else ""
    return file_type, number if number and export_canvas.valid_course_number(number) else ""


@router.get("/jobs/{job_id}/draft")
def draft(
    request: Request, job_id: str, user: UserDep, format: str = "html", course: str = ""
) -> Response:
    """Asked before a draft leaves (MF9, SW21): what students would get, with the review as
    the main way on. Every download of a draft without this page's confirm is sent here
    (`output.check`), with the file type it asked for. With no decision open, the job page's
    finish line. A person who can only view is never offered a draft."""
    job = load_job_status(request, job_id, user)
    if job.state is not None and job.state.key == "newer_version":
        raise PageError(409, job.state.label, outcome_words.NEWER_VERSION,
                        context={"job_id": job_id})  # fmt: skip
    if job.status != JobStatus.DONE or job.page is None:
        raise PageError(409, "Not ready yet", "This document has not finished converting.",
                        context={"job_id": job_id})  # fmt: skip
    decisions = job.page.counts.decisions
    if not decisions:
        return RedirectResponse(f"/jobs/{job.id}#ready", status_code=303)
    if not job.can_review:
        raise PageError(403, *output.DRAFT_NOT_FOR_VIEWERS, context={"job_id": job_id})
    file_type, number = _draft_target(format, course)
    item = f"?item={job.page.first_open}" if job.page.first_open else ""
    context = {
        "job": job,
        "decisions": decisions,
        "draft": job.page.draft,
        "banner": assemble.draft_banner(decisions),
        "review_url": f"/jobs/{job_id}/review{item}",
        "file_type": file_type,
        "course": number,
    }
    return render(request, "job_draft.html", context)


@router.post("/jobs/{job_id}/draft", dependencies=[Depends(require_csrf)])
def confirm_draft(
    request: Request,
    job_id: str,
    user: UserDep,
    format: Annotated[str, Form()] = "html",
    course: Annotated[str, Form()] = "",
) -> Response:
    """ "Download the draft anyway": the one place a confirm token is made (`output`). The
    browser is sent on to the download with it; the token holds for this session, this
    job and its current version, for `output.TOKEN_S` seconds."""
    file_type, number = _draft_target(format, course)
    ctx = get_ctx(request)
    with session_scope(ctx.factory) as session:
        job = job_access(session, job_id, user, VIEW)
        state = output.export_state(job)
        if state.key == output.NOT_AVAILABLE:
            raise PageError(409, *output.NOT_FINISHED, context={"job_id": job_id})
        token = ""
        if state.draft:
            if not output.may_take_draft(role_of(session, job, user)):
                raise PageError(403, *output.DRAFT_NOT_FOR_VIEWERS, context={"job_id": job_id})
            token = output.mint_token(request, job)
        owned_id = job.id  # the redirect is built from the owned row, not the request
    target = output.download_url(owned_id, file_type, token, course=number)
    return RedirectResponse(target, status_code=303)


# --------------------------------------------------------------------------- language


@router.post("/jobs/{job_id}/language", dependencies=[Depends(require_csrf)])
@submit_once("job.language")
def set_language(
    request: Request, job_id: str, user: UserDep, lang: Annotated[str, Form()] = ""
) -> Response:
    """The instructor confirms or changes the document language (lang_source "user"):
    the stored result changes, the notices that asked for it are answered, and the HTML
    file is made again with the new language. Only a language the control offers, or the
    one the document already has, is taken."""
    with session_scope(get_ctx(request).factory) as session:
        job = job_access(session, job_id, user, OWNER, lock=True)
        owned_id = job.id  # the redirect is built from the owned row, not the request
        require_done(job)
        result = DocumentResult.model_validate(job.result_json or {})
        refused = PageError(
            400,
            "Language not changed",
            "Choose the language from the list on the document's page.",
            context={"job_id": job_id},
        )
        if lang not in languages.LANGUAGE_NAMES and lang != result.lang:
            raise refused
        try:
            # The text work's rule: notices answered, passages worked out again.
            result = text_pass.set_document_language(result, lang)
        except ValueError:
            raise refused from None
        crops = _crops(session, job.id)
        from readablestem.web.review import (
            bump_result_version,
            rerender_job_html,
            take_back_reading,
        )

        output.output_changed(job, output.LANGUAGE)  # counted first: the file says its version
        take_back_reading(request, result)  # `store_change`'s rule, before the file is made
        with figure_images.recorded() as pictures, drafts.cleaned_equations(job.id):
            job.html = rerender_job_html(
                job,
                result,
                crops,
                checked_on=last_decision(session, job),
            )
        job.pictures = pictures
        job.result_json = result.model_dump(mode="json", exclude={"html"})
        job.html_stale = False  # made from the stored result, review writes included
        bump_result_version(job)  # review forms open in other tabs are now stale
        say_also(request, retention.restart_clock_and_say(job, get_ctx(request).settings))
    log_event(logger, "language_set", job_id=job_id)
    flash(
        request,
        f"The language is now {page_rules.language_label(result.lang)}. "
        "The HTML file was made again with it.",
        kind="success",
    )
    # No fragment: the confirmation (the flash at the top) takes focus on load, as after
    # any other change; a fragment would scroll past it and keep focus on the page.
    return RedirectResponse(f"/jobs/{owned_id}", status_code=303)


@router.post("/jobs/{job_id}/cut-off", dependencies=[Depends(require_csrf)])
@submit_once("job.cut_off")
def continue_cut_off(request: Request, job_id: str, user: UserDep) -> Response:
    """The owner of a PDF that looks cut off (`file_cut_off`) continues with the pages before the
    empty ones: the notice stops holding the document back and stays, so the job page and the
    student file still say those pages are not in the file. The student file does not change."""
    from readablestem.pipeline import notices as notice_rules

    with session_scope(get_ctx(request).factory) as session:
        job = job_access(session, job_id, user, OWNER, lock=True)
        owned_id = job.id
        require_done(job)
        result = DocumentResult.model_validate(job.result_json or {})
        if not notice_rules.cut_off_pages(result.notices, open_only=True):
            raise PageError(
                409,
                "Nothing to continue",
                "This document is not waiting for an answer about empty pages. It may have been "
                "answered in another tab or window, so there is nothing more to do here.",
                context={"job_id": job_id},
            )
        result = notice_rules.continue_cut_off(result)
        job.result_json = result.model_dump(mode="json", exclude={"html"})
        from readablestem.web.review import bump_result_version

        bump_result_version(job)  # review forms open in other tabs are now stale
        say_also(request, retention.restart_clock_and_say(job, get_ctx(request).settings))
    log_event(logger, "cut_off_continued", job_id=job_id)
    flash(request, "You chose to continue with the pages before the empty ones.", kind="success")
    return RedirectResponse(f"/jobs/{owned_id}", status_code=303)


# --------------------------------------------------------------------------- try again

RETRY_ALREADY = "This document is already waiting or being converted. Nothing was changed."
RETRY_REFUSED = {
    "not_stopped": (
        409,
        "Nothing to try again",
        "This document is not stopped: it has finished completely, so it can be used as it is. "
        "Nothing was changed.",
    ),
    "too_many_active": (
        429,
        "Too many documents in progress",
        "You already have as many documents waiting or being converted as one person may. "
        "Wait for one to finish, then try again. Nothing was changed.",
    ),
    "over_quota": (
        429,
        "Not enough pages left today",
        "This document's pages no longer fit in what is left of today's pages. Try again after "
        "the limit starts again. Nothing was changed.",
    ),
}


@router.post("/jobs/{job_id}/retry", dependencies=[limited("retry"), Depends(require_csrf)])
@submit_once("job.retry")
def retry_job(request: Request, job_id: str, user: UserDep) -> Response:
    """ "Try again" on a stopped or partly converted document (T3-1, `web.retry`): the same
    job goes back in the queue. "Convert it again" on a finished document made by an older
    converter (WS10.15) is the same route, with a spend limit of its own. Nothing is counted
    against the daily pages (this is not an
    upload), the finished steps and the decisions made are kept, and every limit holds: the
    daily budget (a queued job waits for it), the job's own spend caps, the documents
    waiting or converting at once, the tries per job and the rate limit."""
    ctx = get_ctx(request)
    enforce(request, "retry_user", user.id)
    refused = ""
    started = "retry"
    with session_scope(ctx.factory) as session:
        job = job_access(session, job_id, user, OWNER, lock=True)
        owned_id = job.id  # the redirect is built from the owned row, not the request
        others = _active_others(session, user, job)
        # A document canceled before any worker began it had its pages given back: converting
        # it counts them again (a canceled one that had begun kept them counted).
        recount = job.error_code == states.CANCELED and not job.attempts
        try:
            started = retry_rules.start(
                job, active_others=others, max_active=access.files_per_upload(user.access_tier)
            )
        except retry_rules.RetryRefused as exc:
            refused, tries = exc.code, job.retries or 0
            if refused == "not_stopped" and job.status in (JobStatus.QUEUED, JobStatus.RUNNING):
                refused = "already_queued"
        else:
            quota = access.page_quota(ctx.settings, user.access_tier)
            if recount and not try_consume_pages(
                session, user.id, job.page_count, quota=quota, day=utc_today()
            ):
                session.rollback()  # it stays canceled, and nothing was counted
                refused = "over_quota"
            else:
                say_also(request, retention.restart_clock_and_say(job, ctx.settings))
            tries = job.retries or 0
    if refused == "no_tries_left":
        raise PageError(
            409,
            "No more tries",
            f"You have already tried this document {tries} times. Upload the file again as a "
            "new document. Nothing was changed.",
            context={"job_id": job_id},
        )
    if refused == "already_queued":
        # Waiting or converting is what Try again asks for (often a second click): the
        # job page, as the first click got (SW43, "already in that state").
        flash(request, RETRY_ALREADY, undo=False)
        return RedirectResponse(f"/jobs/{owned_id}", status_code=303)
    if refused:
        status, title, message = RETRY_REFUSED[refused]
        raise PageError(status, title, message, context={"job_id": job_id})
    log_event(
        logger, "job_rerun" if started == "rerun" else "job_retried", job_id=job_id, tries=tries
    )
    flash(
        request,
        "Your document is queued again. What was already converted is kept, and nothing "
        "was counted against your daily pages."
        if started == "retry"
        else "Your document is queued to be converted again with the current version. Your "
        "decisions are kept, and nothing was counted against your daily pages.",
        undo=False,
        kind="success",
    )
    return RedirectResponse(f"/jobs/{owned_id}", status_code=303)


def _active_others(session: Session, user: CurrentUser, job: Job) -> int:
    """The person's other documents waiting or converting (`access.files_per_upload` caps them)."""
    return int(
        session.scalar(
            select(func.count())
            .select_from(Job)
            .where(
                Job.user_id == user.id,
                Job.id != job.id,
                Job.status.in_([JobStatus.QUEUED, JobStatus.RUNNING]),
            )
        )
        or 0
    )


@router.post("/jobs/{job_id}/cancel", dependencies=[limited("retry"), Depends(require_csrf)])
@submit_once("job.cancel")
def cancel_job(request: Request, job_id: str, user: UserDep) -> Response:
    """Cancel a document that is waiting or converting (WS11.3a). A document no worker has
    begun stops at once and its pages come back (when they were counted today); one a worker
    has begun is asked to stop, and the worker ends it at its next beat (`web.worker`) with
    nothing returned. Either way the upload is kept: "Convert it" starts it again, or it can be
    deleted. A finished document that was being converted again is finished again, with the file
    it had (`web.retry.stop`)."""
    ctx = get_ctx(request)
    enforce(request, "retry_user", user.id)
    now = utcnow()
    gave_back = False
    at_once = False
    kept_file = False
    with session_scope(ctx.factory) as session:
        job = job_access(session, job_id, user, OWNER, lock=True)
        owned_id = job.id
        if job.status == JobStatus.QUEUED:
            at_once = True
            kept_file = not retry_rules.stop(job, states.CANCELED, now)
            if not job.attempts and utc_today(as_utc(job.created_at)) == utc_today(now):
                gave_back = give_back_pages(session, user.id, job.page_count, day=utc_today(now))
            stopped = True
        elif job.status == JobStatus.RUNNING:
            job.cancel_requested_at = job.cancel_requested_at or now
            stopped = True
        else:
            stopped = False
    if not stopped:
        raise PageError(
            409,
            "Nothing to cancel",
            "This document is not waiting or converting, so there is nothing to stop. It may "
            "have finished or been canceled in another tab or window. Nothing was changed.",
            context={"job_id": job_id},
        )
    log_event(logger, "job_cancel_requested", job_id=owned_id, pages_given_back=gave_back)
    # A converting document stops at its next step, not now: the notice says what is
    # happening (neutral), so it agrees with the status box ("Stopping") until it has.
    if at_once:
        flash(
            request,
            "Canceled. The file from before the new conversion is still here."
            if kept_file
            else "Canceled. Your file is kept; you can convert it later or delete it.",
            undo=False,
            kind="success",
        )
    else:
        flash(request, "Stopping. Your file is kept.", undo=False, kind="info")
    return RedirectResponse(f"/jobs/{owned_id}", status_code=303)


def _crops(session: Session, job_id: str) -> dict[str, bytes]:
    return dict(stored_crops(session, job_id))


# --------------------------------------------------------------------------- results


# Longest title part of a download's file name: long enough to recognise, short enough
# for a course's file list.
MAX_SLUG = 60


def slug(text: str) -> str:
    """'Problem Set 2: Kinematics' -> 'problem-set-2-kinematics'. Letters and digits of
    any script are kept (the download header carries UTF-8); everything else is a hyphen."""
    folded = unicodedata.normalize("NFKC", text).casefold()
    words = re.sub(r"[\W_]+", "-", folded).strip("-")
    if len(words) > MAX_SLUG:
        words = words[:MAX_SLUG].rsplit("-", 1)[0] if "-" in words[:MAX_SLUG] else words[:MAX_SLUG]
    return words


def file_stem(filename: str) -> str:
    """The uploaded file's name without its ending, as a file name can carry it on any system:
    letters and digits of any script, "-" and "_" kept as they are (case too), any other run
    of characters one hyphen. "Lab 3_kinematics.pdf" -> "Lab-3_kinematics"."""
    stem = PurePosixPath(filename or "").stem
    words = re.sub(r"[^\w-]+", "-", unicodedata.normalize("NFKC", stem)).strip("-_")
    if len(words) > MAX_SLUG:
        cut = words[:MAX_SLUG]
        words = cut.rsplit("-", 1)[0] if "-" in cut else cut
    return words


def download_filename(filename: str, title: str, job_id: str, *, extra: str = "") -> str:
    """The uploaded file's name (`file_stem`), so an office files the converted copy next to
    the original, or the title's slug when that name holds no letter or digit, plus the start
    of the id, so two versions of a handout (or two uploads called "source.pdf") never
    overwrite each other in a Downloads folder or a course's files (UX review MF24). Every file
    made from a document is named from this: HTML, Word, EPUB, Canvas, Cartridge, the record
    and the entries of a zip. `extra` follows the name ("-combined")."""
    return f"{file_stem(filename) or slug(title) or 'document'}{extra}-{job_id[:6]}.html"


def content_disposition(filename: str) -> str:
    """attachment with an ASCII fallback plus the RFC 5987 UTF-8 name."""
    ascii_name = "".join(ch if 32 <= ord(ch) < 127 and ch not in '"\\;' else "_" for ch in filename)
    return f"attachment; filename=\"{ascii_name}\"; filename*=UTF-8''{quote(filename, safe='')}"


def head_reply(media_type: str, disposition_name: str) -> Response:
    """The answer to a HEAD request for a download: the status and content headers the GET
    would send and no body (the middleware, `web.seo`, removes it), without a Content-Length,
    which only the built file knows. Nothing is built, the deletion clock is not restarted and
    no download is recorded: a link checker asking what a link is does not take the file. It
    comes after the same access and draft checks as the GET, so those answer as they do for
    a GET (a missing document is a 404, one still converting a 409)."""
    response = Response(
        media_type=media_type,
        headers={
            "Content-Disposition": content_disposition(disposition_name),
            "Content-Security-Policy": VIEW_CSP,
        },
    )
    del response.headers["content-length"]
    return response


@router.get("/jobs/{job_id}/download")
def download(request: Request, job_id: str, user: UserDep) -> Response:
    ctx = get_ctx(request)

    def allow(job: Job, role: str) -> output.ExportState:
        return output.check(request, job, role, "html")

    with session_scope(ctx.factory) as session:
        if is_head(request):  # the headers need the name only, not a re-render
            job = job_access(session, job_id, user, VIEW)
            state = allow(job, role_of(session, job, user))
            title = documents.document_title(job).text
            name = output.file_name(download_filename(job.filename, title, job.id), state)
            return head_reply("text/html; charset=utf-8", name)
        job, state, html = current_file(
            ctx, session, job_id, user, allow, lambda job, st: served_html(ctx, session, job, st)
        )
        title = documents.document_title(job).text
        name = output.file_name(download_filename(job.filename, title, job.id), state)
        still_open = state.open_decisions
        if is_owner(job, user):  # only the owner's use keeps a document longer (G1)
            retention.restart_clock(job, ctx.settings)  # a download is activity (T1-8)
    events.record_download(
        ctx.factory, ctx.settings, user_id=user.id, job_id=job_id, open_decisions=still_open
    )
    return Response(
        html,
        media_type="text/html; charset=utf-8",
        headers={
            "Content-Disposition": content_disposition(name),
            "Content-Security-Policy": VIEW_CSP,
        },
    )


def canvas_filename(base: str) -> str:
    """The Canvas zip's name: the HTML file's name (`base`, without its ending), as a zip."""
    return f"canvas-{base}.zip"


@router.get("/jobs/{job_id}/download/canvas")
def download_canvas(request: Request, job_id: str, user: UserDep, course: str = "") -> Response:
    """The same document for Canvas (pipeline/export_canvas.py): a zip with index.html, its
    pictures as files, and a README; with `course` (the Canvas course number) also a page to
    paste. A GET like the HTML download, for the owner only; no script is needed."""
    number = course.strip() or None
    if number is not None and not export_canvas.valid_course_number(number):
        raise PageError(
            400,
            "Check the course number",
            "A Canvas course number is digits only: it is the number after /courses/ in the "
            "address of your course. Go back and try again, or leave it empty.",
            context={"job_id": job_id},
        )
    ctx = get_ctx(request)
    html, title, job_ref, base, state, version = _canvas_source(
        request, user, job_id, "canvas", number
    )
    name = canvas_filename(base)
    if is_head(request):
        return head_reply("application/zip", output.file_name(name, state))
    data = export_store.get_or_build(
        lambda: session_scope(ctx.factory),
        job_ref,
        version,
        "canvas",
        html,
        title,
        lambda: export_canvas.build_zip(_canvas_export(html, title, job_ref, base, number)),
        options=f"course={number or ''}",
    )
    events.record_download(
        ctx.factory,
        ctx.settings,
        user_id=user.id,
        job_id=job_id,
        open_decisions=state.open_decisions,
        file_type="canvas",
    )
    return Response(
        data,
        media_type="application/zip",
        headers={
            "Content-Disposition": content_disposition(output.file_name(name, state)),
            "Content-Security-Policy": VIEW_CSP,
        },
    )


def cartridge_filename(base: str) -> str:
    """The Common Cartridge's name: the HTML file's name (`base`), with the cartridge ending."""
    return f"{base}.imscc"


@router.get("/jobs/{job_id}/download/cartridge")
def download_cartridge(request: Request, job_id: str, user: UserDep) -> Response:
    """The same document as an IMS Common Cartridge 1.3 package (pipeline/export_cartridge.py),
    which Canvas, Blackboard, Moodle and D2L import. A GET like the other downloads, for the
    owner only."""
    ctx = get_ctx(request)
    html, title, job_ref, base, state, version = _canvas_source(
        request, user, job_id, "cartridge", None
    )
    name = cartridge_filename(base)
    if is_head(request):
        return head_reply("application/zip", output.file_name(name, state))
    data = export_store.get_or_build(
        lambda: session_scope(ctx.factory),
        job_ref,
        version,
        "cartridge",
        html,
        title,
        lambda: export_cartridge.build_cartridge(_canvas_export(html, title, job_ref, base, None)),
    )
    events.record_download(
        ctx.factory,
        ctx.settings,
        user_id=user.id,
        job_id=job_id,
        open_decisions=state.open_decisions,
        file_type="cartridge",
    )
    return Response(
        data,
        media_type="application/zip",
        headers={
            "Content-Disposition": content_disposition(output.file_name(name, state)),
            "Content-Security-Policy": VIEW_CSP,
        },
    )


def _combine_page(request: Request, session: Session, job: Job) -> Response:
    """The combine page for `job`'s source: a row per part with its state and what it still
    needs, and the button to join the ready ones when there are two or more."""
    if not job.part_group:
        raise PageError(
            404,
            "This document is not a part of a larger file",
            "Only the parts of a file converted in parts can be combined.",
            context={"job_id": job.id},
        )
    view = combine_view(session, job)
    first = combine_rules.kept_parts(session, job)
    return render(
        request,
        "combine.html",
        {
            "job_id": job.id,
            "name": combine_rules.title_of(first[0].job if first else job),
            "view": view,
            "word_export": export_docx.available(),
        },
    )


@router.get("/jobs/{job_id}/combine/parts")
def combine_page(request: Request, job_id: str, user: UserDep) -> Response:
    """The parts of this document's source and what each needs before they can be joined.
    Always answers for the owner of a part, even with nothing ready: it is where "Combine
    parts" starts, and where a part with decisions open is sent for them."""
    with session_scope(get_ctx(request).factory) as session:
        job = job_access(session, job_id, user, OWNER)
        return _combine_page(request, session, job)


def combined_filename(first: Job, ref: str) -> str:
    """The joined file's name: the source file's, with "-combined" (`download_filename`)."""
    title = combine_rules.title_of(first)
    return download_filename(combine_rules.source_filename(first), title, ref, extra="-combined")


@router.get("/jobs/{job_id}/combine")
def combine_parts(request: Request, job_id: str, user: UserDep, format: str = "html") -> Response:
    """One HTML file from the finished parts of this document's source that the owner still
    keeps (`web.combine`, `pipeline.combine`). A GET like the other downloads, for the owner
    only, so it needs no CSRF token. It follows "Download all" (`web.routes.bundle`): a part
    with a decision still open is held back, each part that is in the file restarts its
    deletion clock and counts as downloaded. A part the person deleted (or that expired) is
    not in it either, and the file names the pages that are missing. `?format=docx` or
    `?format=epub` gives the same file as Word or EPUB (`routes.exports.make_file`), recorded
    in that file type."""
    from readablestem.web.routes import exports  # exports imports this module

    file_type = exports.checked_format(format)
    ctx = get_ctx(request)
    with session_scope(ctx.factory) as session:
        job = job_access(session, job_id, user, OWNER)
        require_done(job)
        kept = combine_rules.kept_parts(session, job, to_join=True)
        if len(kept) < 2:  # nothing to join yet: the page says what each part still needs
            return _combine_page(request, session, job)
        if is_head(request):  # the name and type only: nothing joined, no clock restarted
            head_name = combined_filename(kept[0].job, job.part_group or job.id)
            if file_type == "html":
                return head_reply("text/html; charset=utf-8", head_name)
            return head_reply(
                exports.media_type(file_type), head_name.removesuffix(".html") + "." + file_type
            )
        name = combined_filename(kept[0].job, job.part_group or job.id)
        media = "text/html; charset=utf-8"
        if file_type != "html":
            name = name.removesuffix(".html") + "." + file_type
            media = exports.media_type(file_type)
        as_read = [output.moves(k.job) for k in kept]
        try:
            body = combine_rules.combined_file(
                session,
                kept,
                file_type,
                make=lambda html, title: exports.make_file(file_type, html, title),
            )
        except combine_rules.combine.CombineError as exc:
            log_event(logger, "combine_failed", code=exc.code)
            raise PageError(
                409,
                "These parts cannot be joined",
                "The parts of this file could not be put together. Each part is still its own "
                "document, and you can download them one by one.",
                context={"job_id": job.id},
            ) from None
        except exports.Busy:
            raise exports.busy_page() from None
        except (export_docx.DocxExportError, export_epub.CanvasExportError) as exc:
            log_event(
                logger,
                "combine_export_failed",
                file_type=file_type,
                code=getattr(exc, "code", "image_type"),
            )
            raise PageError(
                409,
                "These parts cannot be made as that file type",
                "The joined file could not be made as Word or EPUB. The HTML file is still "
                "available, and each part is its own document.",
                context={"job_id": job.id},
            ) from None
        # Joined from the parts as they were read: one deleted or changed since is not joined.
        there = restart_clocks(session, [k.job for k in kept], ctx.settings)
        if [output.moves(job) for job in there] != as_read:
            raise PageError(
                409,
                "The parts changed while they were joined",
                "A part was deleted or changed meanwhile. Nothing was downloaded. Try again to "
                "join the parts as they are now.",
                context={"job_id": job_id},
            )
    for part_id in [k.job.id for k in kept]:
        events.record_download(
            ctx.factory,
            ctx.settings,
            user_id=user.id,
            job_id=part_id,
            open_decisions=0,
            file_type=file_type,
        )
    return Response(
        body,
        media_type=media,
        headers={
            "Content-Disposition": content_disposition(name),
            "Content-Security-Policy": VIEW_CSP,
        },
    )


def export_failed_words(version: str, code: str) -> str:
    """Why a Canvas or EPUB version cannot be made, in words: a picture it cannot hold, or
    (`unreadable_character`) a character that is not text in the built file, which the
    page never holds, so the version is not offered as finished."""
    if code == export_canvas.NOT_TEXT:
        return (
            f"The {version} could not be made from this document. The HTML file is still "
            "available from the document page."
        )
    return (
        f"It has a picture in a form the {version} cannot hold. The HTML file is still "
        "available from the document page."
    )


def _canvas_source(
    request: Request, user: CurrentUser, job_id: str, file_type: str, number: str | None
) -> tuple[str, str, str, str, output.ExportState, int]:
    """(html, title, job id, file name without its ending, state, result version) of the
    finished document for a Canvas
    download: done, up to date, through the draft gate `output.check` (a draft carries its
    banner). The deletion clock restarts, except for a HEAD, which only asks (`head_reply`)."""
    ctx = get_ctx(request)

    def allow(job: Job, role: str) -> output.ExportState:
        return output.check(request, job, role, file_type, course=number or "")

    with session_scope(ctx.factory) as session:
        if is_head(request):  # the headers need the name only, not a re-render
            job = job_access(session, job_id, user, VIEW)
            state = allow(job, role_of(session, job, user))
            title = documents.document_title(job).text
            base = download_filename(job.filename, title, job.id).removesuffix(".html")
            return "", title, job.id, base, state, 0
        job, state, html = current_file(
            ctx, session, job_id, user, allow, lambda job, st: served_html(ctx, session, job, st)
        )
        title = documents.document_title(job).text
        base = download_filename(job.filename, title, job.id).removesuffix(".html")
        job_ref, version = job.id, job.result_version or 0
        if is_owner(job, user):  # only the owner's use keeps a document longer (G1)
            retention.restart_clock(job, ctx.settings)  # a download is activity, as for the HTML
    return html, title, job_ref, base, state, version


def _canvas_export(
    html: str, title: str, job_ref: str, base: str, number: str | None
) -> export_canvas.CanvasExport:
    """The document's HTML exported for Canvas, in a Files folder named like the zip (`base`,
    the uploaded file's name), or from the title when that name has no ASCII letter or digit.
    A picture the export cannot hold is a 409 page, and the HTML file stays available."""
    folder = export_canvas.folder_name(base.removesuffix(f"-{job_ref[:6]}"), job_ref)
    if folder == export_canvas.folder_name("", job_ref):
        folder = export_canvas.folder_name(title, job_ref)
    try:
        return export_canvas.export_canvas(
            html,
            title=title,
            folder=folder,
            course_number=number,
        )
    except export_canvas.CanvasExportError as exc:
        log_event(logger, "canvas_export_failed", code=exc.code)
        raise PageError(
            409,
            "This document cannot be made for Canvas",
            export_failed_words("Canvas version", exc.code),
            context={"job_id": job_ref},
        ) from None


@router.get("/jobs/{job_id}/view")
def view(request: Request, job_id: str, user: UserDep) -> Response:
    """The student page to read. A long one comes with its words first: its large pictures have
    addresses of their own (`web.view_pictures`), good for this person and this document."""
    ctx = get_ctx(request)
    right = picture_right(request, job_id, user)
    where = view_pictures.address(ctx.settings, request.headers.get("host"), job_id, right)
    with session_scope(ctx.factory) as session:
        # The preview can be saved as it is, so a draft says so here as in its download; a
        # reader is never shown one (`output.shown`).
        job, _, page = current_file(
            ctx,
            session,
            job_id,
            user,
            output.shown,
            lambda job, state: (_page_apart if where else served_html)(ctx, session, job, state),
        )
        if output.may_take_draft(role_of(session, job, user) or VIEW):
            job.seen()
    events.record(
        ctx.factory, ctx.settings, user.id, events.HTML_VIEWED, job_ref=job_id, once_per_visit=True
    )
    # The bare HTML under the sandboxing policy: no script, no form, no access to the app.
    policy = VIEW_CSP
    if where is not None and isinstance(page, bytes):
        page, policy = view_pictures.words(page, where), view_csp(where)
    return Response(
        page,
        media_type="text/html; charset=utf-8",
        headers={"Content-Security-Policy": policy},
    )


def _page_apart(
    ctx: AppContext, session: Session, job: Job, state: output.ExportState
) -> bytes | str:
    """`served_html` with its pictures cut out (`view_pictures.words`), or as it is. The stored
    file is read only when no cut of this version is kept."""
    names = ctx.picture_rights.names
    if state.draft:
        page = served_html(ctx, session, job, state)
        drawing.give_back(session)
        made_from = hashlib.blake2b(page.encode("utf-8"), digest_size=16).hexdigest()
        return view_pictures.page_of(
            session, job.id, view_pictures.DRAFT, made_from, lambda: page, names
        )
    if _out_of_date(job):  # it could not be made again: served as `_remade` left it, not stored
        return served_html(ctx, session, job, state)
    return view_pictures.page_of(
        session,
        job.id,
        view_pictures.STORED,
        _stored_as(job),
        lambda: served_html(ctx, session, job, state),
        names,
    )


def _stored_as(job: Job) -> str:
    """What tells one stored file of `job` from every other, without reading it."""
    return repr((*output.moves(job), job.html_version, job.html_stale))


# A page asks for all its pictures at once, a hundred for a long one. They wait for each other here,
# with neither a thread nor a connection, so that other pages are answered between them: with five
# people opening 100 pages each, 40 at a time made "My documents" take twice as long, 2 did not.
PICTURES_AT_ONCE = anyio.CapacityLimiter(2)


@router.get("/jobs/{job_id}/view/{right}/{name}")
async def view_picture(request: Request, job_id: str, right: str, name: str) -> Response:
    """One picture of the page `view` answered with (`web.view_pictures`). That page has no origin,
    so its requests bring no session: `right` says who asks, and that person's session, account and
    access are looked up now, as for the page. Whatever is missing, the answer is the same empty
    404, so an address says nothing about a document to whoever finds it."""
    ctx = get_ctx(request)
    holder = ctx.picture_rights.read(job_id, right)
    found = None
    if holder is not None:
        found = await anyio.to_thread.run_sync(
            _picture_for, ctx, job_id, holder, name, limiter=PICTURES_AT_ONCE
        )
    if found is None:
        return Response(status_code=404)
    media_type, content = found
    return Response(
        content,
        media_type=media_type,
        headers={
            "Cache-Control": "private, no-store",
            # To a browser a page in a sandbox is another site than ours, ours too. So another
            # site that has a good address can show the picture as well; it cannot read it.
            "Cross-Origin-Resource-Policy": "cross-origin",
            "Referrer-Policy": "no-referrer",
        },
    )


def _picture_for(
    ctx: AppContext, job_id: str, holder: view_pictures.Holder, name: str
) -> tuple[str, bytes] | None:
    with contextlib.suppress(PageError, ObjectDeletedError):
        with session_scope(ctx.factory) as session:
            job, drafts = _shown_to(session, job_id, holder)
            made_from = _stored_as(job)
            if found := view_pictures.kept_picture(job.id, name, made_from, drafts=drafts):
                return found
            found = view_pictures.stored_picture(
                session,
                job.id,
                name,
                made_from,
                lambda: job.html or "",
                ctx.picture_rights.names,
            )
        with session_scope(ctx.factory) as session:  # their access may have ended in that wait
            _shown_to(session, job_id, holder)
        return found
    return None


def _shown_to(session: Session, job_id: str, holder: view_pictures.Holder) -> tuple[Job, bool]:
    """The document, if `/view` would show it to them now, and whether they are shown drafts."""
    user = user_of(session, holder)
    if user is None:
        raise PageError(404, *NOT_FOUND)
    job = job_access(session, job_id, user, VIEW)
    role = role_of(session, job, user)
    output.shown(job, role)
    return job, output.may_take_draft(role)


# Text enough to fill the small picture of the student page on the job page, at any width.
PREVIEW_CHARACTERS = 3000


@router.get("/jobs/{job_id}/preview")
def preview(
    request: Request, job_id: str, user: UserDep, page: Annotated[int | None, Query(ge=1)] = None
) -> Response:
    """The student page in a frame of ours, cut from the same HTML as `view`. Drawn by the page,
    not opened by a person, so it is not "looked at" (`Job.seen`), not counted as a view and
    restarts nothing. How the page starts, for the small picture of it on the job page; with
    `page`, only what stands on that page of the PDF, for the review screen's comparison, so that
    the frame holds nothing else to tab through or listen to."""
    ctx = get_ctx(request)

    def read(job: Job, state: output.ExportState) -> str | bytes:
        if page is None:
            return served_html(ctx, session, job, state)
        return served_page(ctx, session, job, state, page - 1)

    with session_scope(ctx.factory) as session:
        html = current_file(ctx, session, job_id, user, output.shown, read).taken
    if isinstance(html, str):
        html = opening(html, PREVIEW_CHARACTERS)
    return Response(html, media_type="text/html; charset=utf-8", headers=PREVIEW_HEADERS)


def after_download_state(
    request: Request, job_id: str, user: CurrentUser
) -> feedback_questions.AfterDownload:
    """What `_after_download.html` shows under the download link (web/feedback.py). The two
    questions are about the owner's own plans to post the file, so only the owner is asked."""
    ctx = get_ctx(request)
    with session_scope(ctx.factory) as session:
        if session.scalar(select(Job.user_id).where(Job.id == job_id)) != user.id:
            return feedback_questions.AfterDownload()
        return feedback_questions.after_download(session, ctx.settings, user.id, job_id)


@router.get("/jobs/{job_id}/crops/{element_id}.png")
def crop(request: Request, job_id: str, element_id: str, user: UserDep, size: str = "") -> Response:
    """The original image of one element, or the smaller picture the student file has of it
    (Listen draws that one beside the transcript): `size=photo` when it is a JPEG there, else
    `size=student`. Any other `size` is the original."""
    if not ELEMENT_ID.match(element_id):
        raise PageError(404, *NOT_FOUND)
    with session_scope(get_ctx(request).factory) as session:
        job = job_access(session, job_id, user, VIEW)
        if uid.is_uid(element_id):  # the result is read only to resolve a stable id
            if not job.result_json:
                raise PageError(404, *NOT_FOUND)
            result = DocumentResult.model_validate(job.result_json)
            element_id = element_ref(result, element_id)
        png = session.scalar(
            select(Blob.content).where(
                Blob.job_id == job.id, Blob.kind == "crop", Blob.element_id == element_id
            )
        )
    if png is None:
        raise PageError(404, *NOT_FOUND)
    mime = "image/png"
    if size in ("student", "photo"):
        mime, png = student_image(png, "photo" if size == "photo" else None)
    return Response(png, media_type=mime)


def _confirm_delete_page(
    request: Request, job_id: str, user: CurrentUser, came_from: str = ""
) -> Response:
    """'Delete <title>?' with what will go: the file, when it was uploaded and how many
    decisions the person made on it. "No, keep it" goes back where they came from (the
    list's Delete links say `from=app`)."""
    with session_scope(get_ctx(request).factory) as session:
        job = job_access(session, job_id, user, OWNER)
        result = job.result_json or {}
        title = documents.document_title(job).text
        decided = documents.decided_by_you(result.get("fixes"))
        filename, uploaded = job.filename, as_utc(job.created_at)
    context = {
        "job_id": job_id,
        "title": title,
        "filename": filename,
        "uploaded": uploaded,
        "decided": decided,
        "back": "/app" if came_from == "app" else f"/jobs/{job_id}",
    }
    return render(request, "delete_confirm.html", context)


@router.get("/jobs/{job_id}/delete")
def confirm_delete(
    request: Request,
    job_id: str,
    user: UserDep,
    came_from: Annotated[str, Query(alias="from")] = "",
) -> Response:
    """The confirmation step on its own: what the Delete links of My documents open (a
    link, so going Back afterwards never offers to send a form again)."""
    return _confirm_delete_page(request, job_id, user, came_from)


@router.post("/jobs/{job_id}/delete", dependencies=[Depends(require_csrf)])
@submit_once("job.delete")
async def delete_job(request: Request, job_id: str, user: UserDep) -> Response:
    """Delete only with `confirm=yes`; any other POST (the "Delete" buttons) gets the
    confirmation page first. Deleting user data cannot be undone, so it is confirmed
    (WCAG 3.3.4), and it works without JavaScript."""
    form = await request.form()
    if form.get("confirm") != "yes":
        return await run_in_threadpool(_confirm_delete_page, request, job_id, user)
    return await run_in_threadpool(_delete_now, request, job_id, user)


def _delete_now(request: Request, job_id: str, user: CurrentUser) -> Response:
    from readablestem.ops.retention import delete_jobs

    with session_scope(get_ctx(request).factory) as session:
        job = job_access(session, job_id, user, OWNER)
        # The page before named the document. A notice lives in the session cookie, which carries
        # no content (`deps.flash`), so the line says only how long it was; and no upload time,
        # which could only be in UTC here and read as another document's.
        pages = f" ({documents.plural(job.page_count, 'page', 'pages')})" if job.page_count else ""
        named = f"The document{pages}"
        # The one supported deletion path: counts the job's categories before deleting.
        delete_jobs(session, [job.id])
        events.forget_upload(session, job_id)  # the file's fingerprint goes with it
    log_event(logger, "job_deleted", job_id=job_id, reason="user")
    flash(request, f"{named} and everything made from it have been deleted.", kind="success")
    return RedirectResponse("/app", status_code=303)

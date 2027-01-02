"""Serving a finished document: the file brought up to date, its downloads, the sandboxed view
with its pictures, the preview, the joined parts and the crops.

Every route reads the document through `current_file`, which draws the file again when its
result or the rendering has changed since it was made, and takes everything from one version.
"""

from __future__ import annotations

import contextlib
import hashlib
import logging
import re
import time
import unicodedata
from collections.abc import Callable, Hashable
from datetime import date
from functools import partial
from pathlib import PurePosixPath
from typing import Annotated, NamedTuple
from urllib.parse import quote

import anyio
from fastapi import APIRouter, Query, Request
from fastapi.responses import Response
from sqlalchemy import select
from sqlalchemy.exc import TimeoutError as SATimeoutError
from sqlalchemy.orm import Session
from sqlalchemy.orm.attributes import set_committed_value
from sqlalchemy.orm.exc import ObjectDeletedError
from starlette.background import BackgroundTask

from readablestem.core import uid
from readablestem.core.types import DocumentResult
from readablestem.pipeline import (
    assemble,
    checked,
    export_canvas,
    export_cartridge,
    export_docx,
    export_epub,
    figure_images,
)
from readablestem.pipeline.figure_images import student_image
from readablestem.web import combine as combine_rules
from readablestem.web import (
    documents,
    drafts,
    drawing,
    events,
    export_store,
    notation,
    output,
    retention,
    view_pictures,
)
from readablestem.web.db import (
    Blob,
    Job,
    JobStatus,
    session_scope,
    stored_crops,
)
from readablestem.web.deps import (
    ELEMENT_ID,
    AppContext,
    CurrentUser,
    PageError,
    UserDep,
    get_ctx,
    picture_right,
    render,
    user_of,
)
from readablestem.web.logsafe import log_event, log_exception
from readablestem.web.page_cut import one_page, opening, places
from readablestem.web.routes.job_access import (
    NOT_FOUND,
    element_ref,
    is_owner,
    job_access,
    require_done,
    restart_clocks,
    role_of,
)
from readablestem.web.security import PREVIEW_HEADERS, VIEW_CSP, view_csp
from readablestem.web.seo import is_head
from readablestem.web.shares import OWNER, VIEW
from readablestem.web.views import combine_view, last_decision

logger = logging.getLogger(__name__)
router = APIRouter()


def _out_of_date(job: Job) -> bool:
    """A review write marked the file out of date, or an older renderer made it."""
    if job.html_stale:
        return True
    return job.has_html and (job.html_version or 0) < assemble.RENDER_VERSION


class FileNeeded(Exception):
    """A draft cannot be shown without the student file (`_can_wait`): make it after all."""


def _can_wait(job: Job) -> bool:
    """Only a review write left the student file out of date, so a draft can be made without it: a
    draft is drawn from the stored result, and its pictures come from the file as it was. Another
    renderer's file, or one with no record of its pictures, is made again first, once, or each
    draft would encode every picture. So is one that nobody has decided anything since
    (`Job.file_current`): when it cannot be made again it is served as it is (`_made_again`)."""
    current_renderer = job.html_version == assemble.RENDER_VERSION
    return bool(not job.file_current and job.pictures and current_renderer)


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
    return output.store_file(session, job, made_from, html, pictures, stored, read=result)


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
    *,
    draft_alone: bool = False,
    older_alone: bool = False,
) -> CurrentFile[T]:
    """The one way a route takes a finished document: brought up to date, allowed, and read,
    all from one version of it.

    `allow(job, role)` is the route's gate (`output.check`, `output.shown`, ...): it returns the
    state or raises the refusal. It is asked before anything is made, so a refusal costs no
    render, and again of the file that was made, so what leaves is what the gate allowed: the
    draft banner, the file's name, the open count, the confirm token and the person's right are
    all of the version served. `read(job, state)` takes what the route needs of it; it may
    render (`served_html`) but not write.

    `draft_alone`: `read` takes nothing of the student file but the draft's page (`served_html`,
    `served_page`), or says that what it takes is of an earlier one (the job page's structure
    checks). The file is then left out of date while questions are open (`_can_wait`), and made
    when the last one is answered: at 100 pages it is more than half of the wait. `older_alone`:
    the same of a finished document, for the page shown while its file is made (`made_next`).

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
            alone = draft_alone if state.draft else older_alone
            left = alone and not last and _can_wait(job)
            if job.status == JobStatus.DONE and _out_of_date(job) and not left:
                if not _remade(ctx, session, job, asked):
                    continue
                state = allowed(job)
            taken = read(job, state)
        except FileNeeded:  # never on the last try, which makes the file
            draft_alone = older_alone = False
            continue
        except ObjectDeletedError:  # deleted while it waited to be drawn: `job_access` says so
            continue
        if last or _unchanged(session, job):
            # A share can be removed, or the document's time end, while the page waits or is drawn.
            job_access(session, job_id, user, VIEW)
            return CurrentFile(job, allowed(job), taken)
    raise RuntimeError("the job's row changed under a lock")


# The file is not made ahead for one who finishes this soon after somebody else: more may follow,
# and a single drawing makes the answers and pages of all of them two to three times slower.
APART_S = 2.0


def _follows_another(ctx: AppContext, job_id: str) -> bool:
    """Did somebody finish another document in the last `APART_S`? Notes `job_id` for the next."""
    now = time.monotonic()
    (other, at), ctx.finished_last = ctx.finished_last, (job_id, now)
    return other != job_id and now - at < APART_S


def made_next(request: Request, job_id: str, user: CurrentUser) -> BackgroundTask:
    """For the page after a change to a finished document (its last answer, a new title): makes the
    file as soon as that page is sent, because most people ask for it next. After the page, not
    beside it: a drawing makes a page beside it take twice as long or more. Whoever asks meanwhile
    waits for this one (`_remade`), and a change that comes meanwhile leaves nothing stored
    (`output.store_file`). Only when nothing else is drawn in this process, and not when several
    people finish together (`APART_S`). What is not made here is made when somebody asks."""
    ctx = get_ctx(request)

    def make() -> None:
        try:
            with session_scope(ctx.factory) as session:

                def asked() -> tuple[Job, output.ExportState]:
                    job = job_access(session, job_id, user, VIEW, again=True)
                    return job, output.export_state(job)

                drawing.never_wait(session)
                job, state = asked()
                if job.status == JobStatus.DONE and not state.draft and _out_of_date(job):
                    _remade(ctx, session, job, asked)
        except (PageError, SATimeoutError, ObjectDeletedError):
            return
        except Exception as exc:  # whoever asks for the file is told
            log_exception(logger, "file_not_made_next", exc, job_id=job_id)

    def unless_busy() -> None:
        if not _follows_another(ctx, job_id) and not drawing.going_on():
            make()

    return BackgroundTask(unless_busy)


def served_html(ctx: AppContext, session: Session, job: Job, state: output.ExportState) -> str:
    """The HTML as it leaves, for a `job` whose file is up to date (what a route's `read` gives
    `current_file`).

    A finished file is the stored student file as it is. A draft is made again from the stored
    result in the checker's words (`assemble.CHECKER`: "Check it against the original." and
    the like), marked as a draft, and not stored: those sentences are written to the person
    who checks the file, so no stored page, student file or export of one holds them. If the
    page cannot be made again the stored one is served, marked, which has fewer notes and
    no other difference; one that is out of date is made again for that (`FileNeeded`).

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
            html, result = _drawn(session, job, checked_on, CHECKER)
            # The render can open or close a question (`decoration.settle`). The banner and the
            # gate count those of the stored result, so that is stored first.
            if _can_wait(job) and checked.open_required(result.fixes) != state.open_decisions:
                raise FileNeeded
            return output.marked(html, state)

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
    except (SATimeoutError, ObjectDeletedError, FileNeeded):
        raise
    except Exception as exc:
        if _can_wait(job):  # the stored page is of an earlier version: never served
            raise FileNeeded from exc
        log_exception(logger, "draft_page_not_remade", exc, job_id=job.id)
    return whole(output.marked(job.html or "", state))


def _crops(session: Session, job_id: str) -> dict[str, bytes]:
    return dict(stored_crops(session, job_id))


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
    overwrite each other in a Downloads folder or a course's files. Every file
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
            ctx,
            session,
            job_id,
            user,
            allow,
            lambda job, st: served_html(ctx, session, job, st),
            draft_alone=True,
        )
        title = documents.document_title(job).text
        name = output.file_name(download_filename(job.filename, title, job.id), state)
        still_open = state.open_decisions
        if is_owner(job, user):  # only the owner's use keeps a document longer
            retention.restart_clock(job, ctx.settings)  # a download is activity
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


@router.get("/jobs/{job_id}/download/canvas")
def download_canvas(request: Request, job_id: str, user: UserDep, course: str = "") -> Response:
    """The same document for Canvas (pipeline/export_canvas.py): a zip with index.html, its
    pictures as files, and a README; with `course` (the Canvas course number) also a page to
    paste. A GET like the HTML download; no script is needed."""
    number = course.strip() or None
    if number is not None and not export_canvas.valid_course_number(number):
        raise PageError(
            400,
            "Check the course number",
            "A Canvas course number is digits only: it is the number after /courses/ in the "
            "address of your course. Go back and try again, or leave it empty.",
            context={"job_id": job_id},
        )
    return _canvas_download(request, user, job_id, "canvas", export_canvas.build_zip, number)


@router.get("/jobs/{job_id}/download/cartridge")
def download_cartridge(request: Request, job_id: str, user: UserDep) -> Response:
    """The same document as an IMS Common Cartridge 1.3 package (pipeline/export_cartridge.py),
    which Canvas, Blackboard, Moodle and D2L import. A GET like the other downloads."""
    return _canvas_download(request, user, job_id, "cartridge", export_cartridge.build_cartridge)


def _canvas_download(
    request: Request,
    user: CurrentUser,
    job_id: str,
    file_type: str,
    build: Callable[[export_canvas.CanvasExport], bytes],
    number: str | None = None,
) -> Response:
    """The document as a file made from its Canvas export, kept for the next download, and named
    like the HTML file."""
    ctx = get_ctx(request)
    html, title, job_ref, base, state, version = _canvas_source(
        request, user, job_id, file_type, number
    )
    name = f"canvas-{base}.zip" if file_type == "canvas" else f"{base}.imscc"
    name = output.file_name(name, state)
    if is_head(request):
        return head_reply("application/zip", name)
    data = export_store.get_or_build(
        lambda: session_scope(ctx.factory),
        job_ref,
        version,
        file_type,
        html,
        title,
        lambda: build(_canvas_export(html, title, job_ref, base, number)),
        # Part of the key a kept file is found by: changed, those kept already are made again.
        options=f"course={number or ''}" if file_type == "canvas" else "",
    )
    events.record_download(
        ctx.factory,
        ctx.settings,
        user_id=user.id,
        job_id=job_id,
        open_decisions=state.open_decisions,
        file_type=file_type,
    )
    return Response(
        data,
        media_type="application/zip",
        headers={
            "Content-Disposition": content_disposition(name),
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
        kept = combine_rules.kept_parts(session, job)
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
        changed = PageError(
            409,
            "The parts changed while they were joined",
            "A part was deleted or changed meanwhile. Nothing was downloaded. Try again to "
            "join the parts as they are now.",
            context={"job_id": job_id},
        )
        try:
            body = combine_rules.combined_file(
                session,
                kept,
                file_type,
                make=lambda html, title: exports.make_file(file_type, html, title),
            )
        except combine_rules.PartsChanged:
            raise changed from None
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
            raise changed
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
            ctx,
            session,
            job_id,
            user,
            allow,
            lambda job, st: served_html(ctx, session, job, st),
            draft_alone=True,
        )
        title = documents.document_title(job).text
        base = download_filename(job.filename, title, job.id).removesuffix(".html")
        job_ref, version = job.id, job.result_version or 0
        if is_owner(job, user):  # only the owner's use keeps a document longer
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
            draft_alone=True,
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
        html = current_file(ctx, session, job_id, user, output.shown, read, draft_alone=True).taken
    if isinstance(html, str):
        html = opening(html, PREVIEW_CHARACTERS)
    return Response(html, media_type="text/html; charset=utf-8", headers=PREVIEW_HEADERS)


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

"""The job page: status, the draft gate, the document's language, trying again, canceling and
deletion.

The job page (`job_page`, docs/web.md "The job page") shows an honest headline, live
progress by step, the before/after card, what the file does not handle, the finish line
and the document language (`web.job_page`). Its routes: the status fragment and the list
of steps, each polled by htmx on its own; a page that asks before a draft is downloaded
while decisions are open; and the language control's POST.
"""

from __future__ import annotations

import logging
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Form, Query, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import RedirectResponse, Response
from pydantic import ValidationError
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from readablestem.core.types import DocumentResult
from readablestem.pipeline import (
    assemble,
    export_canvas,
    export_docx,
    figure_images,
    text_pass,
)
from readablestem.pipeline import language as languages
from readablestem.web import (
    access,
    documents,
    drafts,
    events,
    export_store,
    notation,
    output,
    poll,
    retention,
    shares,
    states,
)
from readablestem.web import feedback as feedback_questions
from readablestem.web import job_page as page_rules
from readablestem.web import outcome as outcome_words
from readablestem.web import retry as retry_rules
from readablestem.web.database import as_utc, utc_today
from readablestem.web.dates import time_tag
from readablestem.web.db import (
    Job,
    JobStatus,
    session_scope,
    utcnow,
)
from readablestem.web.deps import (
    CurrentUser,
    PageError,
    UserDep,
    conversions_closed,
    enforce,
    flash,
    get_ctx,
    limited,
    pages_covered,
    render,
    require_csrf,
    say_also,
)
from readablestem.web.forms import submit_once
from readablestem.web.health import worker_paused
from readablestem.web.logsafe import log_event
from readablestem.web.quota import (
    give_back_pages,
    next_day_start,
    part_read_today,
    try_consume_pages,
)
from readablestem.web.routes.files import (
    FileNeeded,
    _can_wait,
    _crops,
    current_file,
)
from readablestem.web.routes.job_access import (
    is_owner,
    job_access,
    require_done,
    role_of,
)
from readablestem.web.shares import OWNER, VIEW
from readablestem.web.views import JobView, job_view, last_decision

logger = logging.getLogger(__name__)
router = APIRouter()


# Opt-in reload interval for the job page without JavaScript: long enough to hear the
# status before the page starts over.
AUTO_RELOAD_S = 15


def _job_course(
    request: Request, job_id: str, user: CurrentUser, job: JobView
) -> dict[str, Any] | None:
    """The course the job is read for, for the job page: its id and name, and `applied`, the
    symbols the conversion was handed ("bold d is a vector"; None where no record was kept),
    and `hinted`, how many of them the model was sent.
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
        "hinted": job.notation_hinted,
    }


def _job_suggestions(request: Request, job_id: str, user: CurrentUser) -> dict[str, Any]:
    """The notation this finished document uses that its course does not have,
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


def load_job_status(
    request: Request, job_id: str, user: CurrentUser, *, run_checks: bool = False
) -> JobView:
    """The job's view model with the job page's data and its state (`web.states`), from one
    version of the job (`current_file`), whatever state it is in.

    Of the student file the page shows only its structure checks. While questions are open they
    stay those of the last file made, and the page says so (`JobView.checks_older`), unless the
    person asks for them (`run_checks`): the file is made again after each answer otherwise, which
    is most of the wait for the page of a long document."""
    ctx = get_ctx(request)

    def viewed(job: Job, state: output.ExportState) -> JobView:
        # Today's budget matters to a waiting job and to the parts listed beside one.
        waits = job.status == JobStatus.QUEUED or bool(job.part_group)
        closed = conversions_closed(ctx, user, session) if waits else None
        view = job_view(
            session,
            job,
            with_page=True,
            role=shares.role_of(session, job, user) or VIEW,
            context=states.Context(budget_closed=closed),
            at_once=ctx.settings.conversions_at_once,
        )
        # The count stored by an earlier release can differ from this one's. The gate of a download
        # reads the stored one, which is made again with the file.
        if view.page and _can_wait(job) and view.page.counts.decisions != state.open_decisions:
            raise FileNeeded
        return view

    with session_scope(ctx.factory) as session:
        try:
            return current_file(
                ctx,
                session,
                job_id,
                user,
                lambda job, _role: output.export_state(job),
                viewed,
                draft_alone=not run_checks,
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
    # The model provider is not answering right now (`web.provider_health`): said on a
    # document that is waiting or converting, and beside "Try again". The status version
    # changes with it, so a page left open hears when it starts and stops.
    health = get_ctx(request).provider_health()
    down = health.is_slow() if job.status == JobStatus.RUNNING else health.is_down()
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
    context["after_download"] = after_download_state(request, job_id, user)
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
    # with something to keep offers it (F-316), and a document that may wait longer than it is kept:
    # not one whose pages today's money covers in part, which starts in its turn (`part_read`).
    waits = job.status == JobStatus.QUEUED
    long_wait = waits and context["provider_down"]
    keeps = job.state is not None and (job.state.keeps or long_wait)
    keep_until = retention.keep_offer(job.retention_mode, job.retain_until) if keeps else None
    context |= retention.keep_words(keep_until)
    context["retention_soon"] = retention.soon(job.retain_until)
    context["retention_line"] = retention.kept_line(
        get_ctx(request).settings, job.retention_mode, job.retain_until
    )
    if waits:
        line = retention.waiting_line(job.retain_until)
        if job.waits_until is not None:
            line = retention.waiting_kept_line(get_ctx(request).settings, job.waits_until)
        context["retention_line"] = line if keeps else ""
    return context


@router.get("/jobs/{job_id}")
def job_page(
    request: Request, job_id: str, user: UserDep, auto: str = "", checks: str = ""
) -> Response:
    """Status page. Without JavaScript it reloads itself only if the user opted in
    (`?auto=1`, offered in a <noscript> link); htmx polls otherwise.

    `state` (`web.states`) is in the context: the status box, the tab title and the next
    steps all print it. `?checks=1` ("Run them now") runs the structure checks while questions
    are open.
    """
    job = load_job_status(request, job_id, user, run_checks=checks == "1")
    context = job_page_context(request, job_id, user, job) | {"auto_reload": auto == "1"}
    # A person the document was shared with to read gets their own page, not the owner's
    # ; a reviewer gets the owner's page without the owner's blocks.
    template = "job_reader.html" if job.audience == "reader" else "job.html"
    return render(request, template, context | {"auto_reload_s": AUTO_RELOAD_S})


@router.get("/jobs/{job_id}/status")
def job_status(request: Request, job_id: str, user: UserDep, v: str = "") -> Response:
    """Status fragment polled by htmx. 204 (no swap) while nothing changed.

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
    """Asked before a draft leaves: what students would get, with the review as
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


def remake_html(
    session: Session, job: Job, cause: str, result: DocumentResult | None = None
) -> bool:
    """Make the HTML file again with the job's own choices (the caller holds the job), from the
    stored result or from `result`, the stored one with a change. `cause` is one of
    `output.CAUSES`: the change is counted first, so the file is made with its new version id.

    False: only marked out of date, as after an answer. While questions are open nobody is given
    the student file, and the draft is drawn from the stored result: at 77 pages the person waited
    more than a second for a file that the next answer put out of date again."""
    from readablestem.web.review import rerender_job_html

    needed = not output.export_state(job).draft
    output.output_changed(job, cause)
    if needed:
        result = result or DocumentResult.model_validate(job.result_json or {})
        with figure_images.recorded() as pictures, drafts.cleaned_equations(job.id):
            job.html = rerender_job_html(
                job, result, _crops(session, job.id), checked_on=last_decision(session, job)
            )
        job.pictures = pictures
        job.html_stale = False  # made from the stored result, review writes included
    if result is not None:
        # With the static checks of the new file, if one was made (they ran in the render).
        job.result_json = result.model_dump(mode="json", exclude={"html"})
    return needed


@router.post("/jobs/{job_id}/language", dependencies=[Depends(require_csrf)])
@submit_once("job.language")
def set_language(
    request: Request, job_id: str, user: UserDep, lang: Annotated[str, Form()] = ""
) -> Response:
    """The instructor confirms or changes the document language (lang_source "user"):
    the stored result changes, the notices that asked for it are answered, and the HTML
    file is made again with the new language (`remake_html`). Only a language the control
    offers, or the one the document already has, is taken."""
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
        from readablestem.web.review import bump_result_version, take_back_reading

        take_back_reading(request, result)  # `store_change`'s rule, before the file is made
        made = remake_html(session, job, output.LANGUAGE, result)
        bump_result_version(job)  # review forms open in other tabs are now stale
        say_also(request, retention.restart_clock_and_say(job, get_ctx(request).settings))
    log_event(logger, "language_set", job_id=job_id)
    flash(
        request,
        f"The language is now {page_rules.language_label(result.lang)}."
        + (" The HTML file was made again with it." if made else ""),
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


RETRY_ALREADY = "This document is already waiting or being converted. Nothing was changed."

RETRY_REFUSED = {
    "not_stopped": (
        409,
        "Nothing to try again",
        "The document has finished, or its file cannot be converted as it is. Nothing was changed.",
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
    """ "Try again" on a stopped or partly converted document (`web.retry`): the same
    job goes back in the queue. "Convert it again" on a finished document made by an older
    converter is the same route, with a spend limit of its own. Nothing is counted against the
    daily pages (this is not an upload), unless a cancel gave them back. The finished steps and
    the decisions made are kept, and every limit holds: the daily budget (a queued job waits for
    it), the job's own spend caps, the documents waiting or converting at once, the tries per job
    and the rate limit."""
    ctx = get_ctx(request)
    enforce(request, "retry_user", user.id)
    refused = ""
    started = "retry"
    with session_scope(ctx.factory) as session:
        job = job_access(session, job_id, user, OWNER, lock=True)
        owned_id = job.id  # the redirect is built from the owned row, not the request
        others = _active_others(session, user, job)
        # Only pages the cancel gave back are counted again. One canceled after a worker began
        # it, or on a later day than its upload, kept them counted.
        recount = job.error_code == states.CANCELED and retry_rules.gave_pages_back(job)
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
        # job page, as the first click got ("already in that state").
        flash(request, RETRY_ALREADY, undo=False)
        return RedirectResponse(f"/jobs/{owned_id}", status_code=303)
    if refused:
        status, title, message = RETRY_REFUSED[refused]
        raise PageError(status, title, message, context={"job_id": job_id})
    log_event(
        logger, "job_rerun" if started == "rerun" else "job_retried", job_id=job_id, tries=tries
    )
    if recount:
        said = (
            "Your document is queued again. Its pages count toward your daily pages again, "
            "because they were returned when you canceled."
        )
    elif started == "retry":
        said = (
            "Your document is queued again. What was already converted is kept, and nothing "
            "was counted against your daily pages."
        )
    else:
        said = (
            "Your document is queued to be converted again with the current version. Your "
            "decisions are kept, and nothing was counted against your daily pages."
        )
    flash(request, said, undo=False, kind="success")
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
    """Cancel a document that is waiting or converting. A document no worker has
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
            if not job.attempts and utc_today(as_utc(job.created_at)) == utc_today(now):
                gave_back = give_back_pages(session, user.id, job.page_count, day=utc_today(now))
            detail = retry_rules.PAGES_GIVEN_BACK if gave_back else None
            kept_file = not retry_rules.stop(job, states.CANCELED, now, detail)
            retention.after_waiting(job, ctx.settings, now)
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

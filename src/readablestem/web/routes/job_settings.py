"""What the instructor sets on the job page beyond the review: the title students hear (T1-7),
a contact line for the student file's footer (T1-17), that a person read the version against
the original, and keeping the document longer (T1-8).

Each is a POST that is CSRF-checked and owner-only (`job_access(..., "owner")`: a 404 for someone
else's job), except the read-through, which a reviewer may say too. Each works without
JavaScript: it answers with a redirect to the job page and a confirmation, or, when the typed
text cannot be used, the job page again with the error under the field and what was typed still
in it.

Title and contact are stored on the job (`Job.title_override`, `Job.contact_line`) and the
HTML file is made again with them. They are document-derived text: shown to the owner,
never logged (only that the title or the contact line was set).
"""

from __future__ import annotations

import logging
from datetime import date
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import RedirectResponse, Response
from sqlalchemy.orm import Session

from readablestem.core.types import DocumentResult
from readablestem.pipeline import checked, figure_images
from readablestem.web import drafts, output, retention, titles
from readablestem.web import job_page as page_rules
from readablestem.web.db import Job, ReviewEdit, session_scope, utcnow
from readablestem.web.deps import (
    CurrentUser,
    PageError,
    UserDep,
    flash,
    get_ctx,
    render,
    require_csrf,
    say_also,
)
from readablestem.web.forms import changed_since, submit_once
from readablestem.web.intake import MAX_LIVE_JOBS_PER_USER, live_job_count
from readablestem.web.logsafe import log_event
from readablestem.web.review import (
    NOT_READ_ACTION,
    READ_ACTION,
    WHOLE_DOCUMENT,
    WRITE_KEY,
    ReviewStale,
    bump_result_version,
    rerender_job_html,
)
from readablestem.web.routes.edits import STALE_FLASH
from readablestem.web.routes.files import _crops
from readablestem.web.routes.job_access import job_access, require_done, restart_owner_clock
from readablestem.web.routes.jobs import (
    AUTO_RELOAD_S,
    _job_course,
    after_download_state,
    load_job_status,
    status_context,
)
from readablestem.web.routes.review import refuse_stale
from readablestem.web.routes.split import review_url
from readablestem.web.shares import OWNER, REVIEW
from readablestem.web.views import last_decision

logger = logging.getLogger(__name__)
router = APIRouter()


def _job_page_with_errors(
    request: Request,
    job_id: str,
    user: CurrentUser,
    field: str,
    message: str,
    typed: str,
    *,
    was: str = "",
    status: int = 400,
) -> Response:
    """The job page again with `message` under `field` and `typed` kept. `was`: the title form's
    own mark, kept while a newer title has not been shown (`forms.changed_since`)."""
    job = load_job_status(request, job_id, user)
    context: dict[str, Any] = status_context(request, job) | {"auto_reload": False}
    context["course"] = _job_course(request, job_id, user, job)
    context["after_download"] = after_download_state(request, job_id, user)
    context["auto_reload_s"] = AUTO_RELOAD_S
    context["errors"] = [{"field_id": field, "message": message}]
    context["field_errors"] = {field: {"field_id": field, "message": message}}
    context["typed"] = {field: typed}
    context["was"] = was
    return render(request, "job.html", context, status_code=status)


def _remake_html(
    session: Session, job: Job, cause: str, result: DocumentResult | None = None
) -> DocumentResult:
    """Make the HTML file again with the job's own choices (the caller holds the job), from the
    stored result or from `result`, the stored one with a change. `cause` is one of
    `output.CAUSES`: the change is counted first, so the file is made with its new version id."""
    result = result or DocumentResult.model_validate(job.result_json or {})
    output.output_changed(job, cause)
    with figure_images.recorded() as pictures, drafts.cleaned_equations(job.id):
        job.html = rerender_job_html(
            job,
            result,
            _crops(session, job.id),
            checked_on=last_decision(session, job),
        )
    job.pictures = pictures
    # The static checks of the new file replace the stored ones (they ran in the render).
    job.result_json = result.model_dump(mode="json", exclude={"html"})
    job.html_stale = False  # made from the stored result, review writes included
    return result


# --------------------------------------------------------------------------- title


@router.post("/jobs/{job_id}/title", dependencies=[Depends(require_csrf)])
@submit_once("job.title")
def set_title(
    request: Request,
    job_id: str,
    user: UserDep,
    title: Annotated[str, Form()] = "",
    was: Annotated[str, Form()] = "",
) -> Response:
    """The title students hear. Empty, or the title the file would have anyway, means "the
    one read from the PDF" (no choice stored). A title saved after this form was drawn is
    shown first (`was`, `forms.changed_since`); saving again replaces it."""
    ctx = get_ctx(request)
    try:
        typed = titles.clean_title(title)
    except titles.Invalid as exc:
        return _job_page_with_errors(request, job_id, user, "title", str(exc), title, was=was)
    with session_scope(ctx.factory) as session:
        job = job_access(session, job_id, user, OWNER, lock=True)
        owned_id = job.id  # redirects are built from the owned row, not the request
        require_done(job)
        result = DocumentResult.model_validate(job.result_json or {})
        own_title = page_rules.suggested_title(result, job.filename)
        chosen = typed if typed and typed != own_title else None
        # A cleared field is a choice too: say what it does, not "no change" (WCAG 3.3.2).
        # A notice lives in the session cookie, which carries no content (`deps.flash`), so
        # it points at the title box, which shows the title, instead of quoting it.
        saved_form = f"/jobs/{owned_id}/title"
        empty = "" if typed else "An empty title uses the file's own title, now in the title box."
        if chosen == job.title_override:
            same = f"{empty} That is already the title students hear." if empty else ""
            flash(
                request, same or "The title is already set to that.", undo=False, saved=saved_form
            )
            return RedirectResponse(f"/jobs/{owned_id}", status_code=303)
        newer = (job.title_override or own_title) if changed_since(was, job.title_override) else ""
        if not newer:
            job.title_override = chosen
            _remake_html(session, job, output.TITLE)
            say_also(request, retention.restart_clock_and_say(job, ctx.settings))
    if newer:
        message = f"Not saved. The title was changed to “{newer}” since you opened this page. "
        message += "To replace it with the title in this box, save again."
        return _job_page_with_errors(request, job_id, user, "title", message, title, status=409)
    log_event(logger, "title_set", job_id=job_id, own=chosen is not None)
    said = empty or "The title students hear is now the one in the title box."
    flash(
        request,
        f"{said} The HTML file was made again with it.",
        undo=False,
        kind="success",
        saved=saved_form,
    )
    return RedirectResponse(f"/jobs/{owned_id}", status_code=303)


# --------------------------------------------------------------------------- contact


@router.post("/jobs/{job_id}/contact", dependencies=[Depends(require_csrf)])
@submit_once("job.contact")
def set_contact(
    request: Request, job_id: str, user: UserDep, contact: Annotated[str, Form()] = ""
) -> Response:
    """The contact line in the student file's footer: an email or web address, or none."""
    ctx = get_ctx(request)
    try:
        line = titles.clean_contact(contact)
    except titles.Invalid as exc:
        return _job_page_with_errors(request, job_id, user, "contact", str(exc), contact)
    with session_scope(ctx.factory) as session:
        job = job_access(session, job_id, user, OWNER, lock=True)
        owned_id = job.id  # redirects are built from the owned row, not the request
        require_done(job)
        if (line or None) == job.contact_line:
            # An empty field with no line stored is "none" already, not "set to that".
            same = "already set to that." if line else "already empty: the student file has none."
            flash(request, f"The contact line is {same}", undo=False)
            return RedirectResponse(f"/jobs/{owned_id}", status_code=303)
        job.contact_line = line or None
        _remake_html(session, job, output.CONTACT)
        say_also(request, retention.restart_clock_and_say(job, ctx.settings))
    log_event(logger, "contact_set", job_id=job_id, has_contact=bool(line))
    message = (
        "The contact line was added to the student file. The HTML file was made again."
        if line
        else "The contact line was removed from the student file."
    )
    flash(request, message, undo=False, kind="success")
    return RedirectResponse(f"/jobs/{owned_id}", status_code=303)


# --------------------------------------------------------------------------- read through


def _their_day(sent: str) -> date:
    """The date where the person is, as their page sent it, when it can be: within a day of the
    UTC one, which is used otherwise (no JavaScript)."""
    today = utcnow().date()
    try:
        day = date.fromisoformat(sent.strip())
    except ValueError:
        return today
    return day if abs((day - today).days) <= 1 else today


@router.post("/jobs/{job_id}/read-through", dependencies=[Depends(require_csrf)])
@submit_once("job.read_through")
def set_read_through(
    request: Request,
    job_id: str,
    user: UserDep,
    read: Annotated[str, Form()] = "",
    view: Annotated[str, Form()] = "",
    version: Annotated[str, Form()] = "",
    day: Annotated[str, Form()] = "",
) -> Response:
    """The form that says "I have read it against the PDF" (`read` = "yes"), or takes it back: the
    student page opens with "This version has not been reviewed by a person" until somebody decides
    something or says this, and a document with no decision to make has only this. For whoever
    may review it, once no decision is open. A review write like any other: refused from a page
    drawn before the document changed (`version`), recorded with who said it, and any later
    change to the document takes it back (`review.store_change`). `day` is the person's own
    date, set by the page. `view` "review": back to the review screen."""
    ctx = get_ctx(request)
    done = read == "yes"
    with session_scope(ctx.factory) as session:
        job = job_access(session, job_id, user, REVIEW, lock=True)
        back = f"/jobs/{job.id}/review" if view == "review" else f"/jobs/{job.id}"
        require_done(job)
        try:
            refuse_stale(session, job, version)
        except ReviewStale:
            flash(request, STALE_FLASH, undo=False, kind="warning")
            return RedirectResponse(back, status_code=303)
        result = DocumentResult.model_validate(job.result_json or {})
        if done and checked.open_required(result.fixes):
            flash(request, "Answer the open questions first.", undo=False)
            return RedirectResponse(back, status_code=303)
        if done == (result.read_through_on is not None):
            return RedirectResponse(back, status_code=303)
        result.read_through_on = _their_day(day) if done else None
        _remake_html(session, job, output.READ_THROUGH, result)
        session.add(
            ReviewEdit(
                job_id=job.id,
                user_id=user.id,
                element_id=WHOLE_DOCUMENT,
                action=READ_ACTION if done else NOT_READ_ACTION,
                before={},
                after={WRITE_KEY: bump_result_version(job)},
            )
        )
        restart_owner_clock(job, user, ctx.settings, request)
    log_event(logger, "read_through_set", job_id=job_id, read=done)
    said = (
        "Saved. The student page now says that you read it."
        if done
        else "Taken back. The student page no longer says that you read it."
    )
    flash(request, said, undo=False, kind="success")
    return RedirectResponse(back, status_code=303)


# --------------------------------------------------------------------------- keep


@router.post("/jobs/{job_id}/keep", dependencies=[Depends(require_csrf)])
@submit_once("job.keep")
def keep_longer(
    request: Request, job_id: str, user: UserDep, item: Annotated[str, Form()] = ""
) -> Response:
    """ "Keep for 7 days": seven days from now, only the owner sees it. Refused (429, nothing
    changed) when keeping this document would put the person over the number of documents
    they may keep (`MAX_LIVE_JOBS_PER_USER`, the cap the upload also enforces). `item`: the
    question of the review it was pressed under, to come back to."""
    ctx = get_ctx(request)
    with session_scope(ctx.factory) as session:
        job = job_access(session, job_id, user, OWNER, lock=True)
        owned_id = job.id  # the redirect is built from the owned row, not the request
        if retention.can_keep_longer(job):
            others = live_job_count(session, user.id, utcnow(), excluding=job.id)
            if others + 1 > MAX_LIVE_JOBS_PER_USER:
                log_event(logger, "keep_refused", logging.WARNING, job_id=job_id)
                raise PageError(
                    429,
                    "This document was not kept longer",
                    f"You are keeping {others + 1} documents, and the most allowed is "
                    f"{MAX_LIVE_JOBS_PER_USER}. Delete one you no longer need, then choose "
                    f"{retention.keep_label()} again. Nothing was changed.",
                    context={"job_id": job_id},
                )
        changed = retention.keep_seven_more_days(job)
    if changed:
        log_event(logger, "kept_longer", job_id=job_id)
        flash(request, retention.keep_done(), undo=False, kind="success")
    else:
        flash(request, retention.keep_already(), undo=False)
    back = review_url(owned_id, item=item) if item else f"/jobs/{owned_id}"
    return RedirectResponse(back, status_code=303)

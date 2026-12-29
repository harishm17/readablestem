"""Sharing a document with named, signed-in people (G1, `web.shares`).

Three owner-only routes: the page that lists who has access (`GET /jobs/{id}/share`), adding
a person or changing their right (`POST /jobs/{id}/share`), and removing one
(`POST /jobs/{id}/share/{share_id}/revoke`). Both POSTs are CSRF-checked and work without
JavaScript. The Remove button's POST answers with the question "Remove <address>?" and removes
only with `confirm=yes` (as on the course People section and the admin Block), so no address is
in a URL. Nothing is sent to the person: the page shows the document's address for the owner to
copy (a "Copy link" button with script, a selectable field without), and when the document will
be deleted, which ends every share. The address works for nobody who is not signed in with the
shared address.

No address is written to a log, a flash notice (it lives in the session cookie) or an event.
"""

from __future__ import annotations

import logging
from typing import Annotated

from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import RedirectResponse, Response

from readablestem.web import documents, shares
from readablestem.web.db import Job, session_scope
from readablestem.web.deps import (
    PageError,
    UserDep,
    flash,
    get_ctx,
    render,
    require_csrf,
)
from readablestem.web.forms import submit_once
from readablestem.web.logsafe import log_event
from readablestem.web.routes.job_access import NOT_FOUND, job_access, require_done
from readablestem.web.shares import OWNER

logger = logging.getLogger(__name__)
router = APIRouter()


# What the owner is told, by what happened. No address is in a notice (the session cookie
# holds it). "Nothing was sent" is said only when a person was added: the one case where the
# owner has something to do next.
SHARE_OUTCOME = {
    shares.ADDED: (
        "Added with the right to {right}. Nothing was sent: copy the link below and give it "
        "to the person yourself."
    ),
    shares.CHANGED: "Changed. Their right is now {right}. Nothing was sent.",
    shares.UNCHANGED: "No change: that person already has the right to {right}.",
}


def _title(job: Job) -> str:
    return documents.document_title(job).text


def _page(
    request: Request,
    job_id: str,
    title: str,
    *,
    errors: list[dict[str, str]] | None = None,
    typed: str = "",
    typed_role: str = shares.VIEW,
    status_code: int = 200,
) -> Response:
    """The sharing page of a document the caller has loaded as its owner (`title` is read
    before the session closes)."""
    ctx = get_ctx(request)
    with session_scope(ctx.factory) as session:
        rows = shares.shares_of(session, job_id)
        listed = [{"id": r.id, "email": r.email, "role": r.role} for r in rows]
        job = session.get(Job, job_id)
        # The shares go with the document, so its deletion time is the shares' too.
        retain_until = job.retain_until if job is not None else None
        retention_mode = job.retention_mode if job is not None else "day"
        # People who reach it through its course (FEATURE_COURSE_GRANTS), read-only here.
        through = shares.course_people(session, job) if job is not None else None
    context = {
        "job_id": job_id,
        "doc_title": title,
        "shares": listed,
        "address": f"{ctx.settings.base_url.rstrip('/')}/jobs/{job_id}",
        "roles": [(role, shares.ROLE_WORDS[role], shares.ROLE_HELP[role]) for role in shares.ROLES],
        "retain_until": retain_until,
        "retention_mode": retention_mode,
        "max_shares": shares.MAX_SHARES_PER_JOB,
        "errors": errors or [],
        "email_error": next(
            (e["message"] for e in errors or [] if e["field_id"] == "share-email"), ""
        ),
        "role_error": next(
            (e["message"] for e in errors or [] if e["field_id"] == "share-role"), ""
        ),
        "typed": typed,
        "typed_role": typed_role,
        "role_words": shares.ROLE_WORDS,
        "course_people": through,
    }
    return render(request, "share.html", context, status_code=status_code)


def _owned(request: Request, job_id: str, user) -> tuple[str, str]:
    """(id, title) of the owner's finished document; the id is the owned row's."""
    with session_scope(get_ctx(request).factory) as session:
        job = job_access(session, job_id, user, OWNER)
        require_done(job)
        if job.is_sample:
            raise PageError(404, *NOT_FOUND)
        return job.id, _title(job)


@router.get("/jobs/{job_id}/share")
def share_page(request: Request, job_id: str, user: UserDep) -> Response:
    owned_id, title = _owned(request, job_id, user)
    return _page(request, owned_id, title)


@router.post("/jobs/{job_id}/share", dependencies=[Depends(require_csrf)])
@submit_once("share.add")
def add_share(
    request: Request,
    job_id: str,
    user: UserDep,
    email: Annotated[str, Form()] = "",
    role: Annotated[str, Form()] = "",
) -> Response:
    """Give a person access, or change the right they have. A mistake is the page again
    (422) with the reason beside the field and what was typed kept."""
    ctx = get_ctx(request)
    refused = None
    with session_scope(ctx.factory) as session:
        job = job_access(session, job_id, user, OWNER, lock=True)
        owned_id = job.id  # redirects are built from the owned row, not the request
        title = _title(job)
        try:
            row, outcome = shares.share(session, job, user.email, email, role)
            kept_role = row.role
        except shares.ShareError as exc:
            refused = exc
    if refused is not None:  # after the session, as the page opens its own
        log_event(logger, "share_refused", job_id=owned_id, code=refused.code)
        field = "share-role" if refused.code == "bad_role" else "share-email"
        return _page(
            request,
            owned_id,
            title,
            errors=[{"field_id": field, "message": refused.message}],
            typed=email[:320],
            typed_role=role if role in shares.ROLES else shares.VIEW,
            status_code=422,
        )
    log_event(logger, "share_set", job_id=owned_id, role=kept_role)
    flash(
        request,
        SHARE_OUTCOME[outcome].format(right=shares.ROLE_WORDS[kept_role]),
        undo=False,
        kind="info" if outcome == shares.UNCHANGED else "success",
    )
    return RedirectResponse(f"/jobs/{owned_id}/share", status_code=303)


@router.post("/jobs/{job_id}/share/{share_id}/revoke", dependencies=[Depends(require_csrf)])
@submit_once("share.revoke")
def revoke_share(
    request: Request,
    job_id: str,
    share_id: str,
    user: UserDep,
    confirm: Annotated[str, Form()] = "",
) -> Response:
    """Take a person's access away; it stops on their next request. Only with `confirm=yes`:
    the "Remove" button gets the question first, as the answer to this POST."""
    ctx = get_ctx(request)
    with session_scope(ctx.factory) as session:
        job = job_access(session, job_id, user, OWNER, lock=True)
        owned_id = job.id
        row = next((s for s in shares.shares_of(session, owned_id) if s.id == share_id), None)
        if row is not None and confirm != "yes":
            context = {
                "job_id": owned_id,
                "doc_title": _title(job),
                "share_id": row.id,
                "email": row.email,
                "role": shares.ROLE_WORDS[row.role],
            }
            return render(request, "share_remove_confirm.html", context)
        removed = row is not None and shares.revoke(session, owned_id, row.id)
    if removed:
        log_event(logger, "share_revoked", job_id=owned_id)
    # Not there (often a second click on Remove): the access is gone either way, so the
    # answer is the one the first click got (SW43, "already in that state").
    flash(
        request,
        "Access removed. They cannot open this document any more.",
        undo=False,
        kind="success",
    )
    return RedirectResponse(f"/jobs/{owned_id}/share", status_code=303)

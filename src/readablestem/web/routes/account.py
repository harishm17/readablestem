"""Your account: what it is, the limits that apply to it, and deleting it (open sign-up).

`GET /account` shows the address and name we hold, the person's access tier and today's
limits. Deleting the account is a confirmation page (`GET /account/delete`, a link, so Back
never offers to send a form again) and a POST with `confirm=yes` that erases everything of
theirs through `ops.retention.erase_user`, the same path as `readablestem users delete`:
every document with everything derived from it (counted first, so the content-free totals
stay right), review decisions, courses and notation, usage events, sign-in identities,
linked addresses, daily counts, waiting files and the account row. The
person is signed out and the session cleared. What remains holds no content and no link to
them: daily spend and error counts, and the number of accounts made today
(`signup_days`), which is not given back, so making and deleting accounts cannot make room
for more of them.

Signing in again afterwards makes a new, empty account in open mode (and counts as a new
account), and is refused in invitation mode, where deleting removes the person from the
list.
"""

from __future__ import annotations

import logging
import unicodedata
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Form, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import RedirectResponse, Response
from sqlalchemy import func, select

from readablestem.ops.retention import erase_user
from readablestem.web import access, documents, tombstones
from readablestem.web.database import as_utc, utc_today
from readablestem.web.db import Job, User, session_scope, utcnow
from readablestem.web.deps import (
    CurrentUser,
    UserDep,
    flash,
    get_ctx,
    pages_covered,
    render,
    require_csrf,
    require_user,
)
from readablestem.web.forms import submit_once
from readablestem.web.logsafe import log_event
from readablestem.web.quota import next_day_start, pages_left, rereads_used
from readablestem.web.recipients import recipients

logger = logging.getLogger(__name__)
router = APIRouter()

DELETED = "Your account and everything in it have been deleted."


def _context(request: Request, user: CurrentUser) -> dict[str, Any]:
    ctx = get_ctx(request)
    s = ctx.settings
    now = utcnow()
    quota = access.page_quota(s, user.access_tier)
    allowance = access.reread_allowance(s, user.access_tier)
    with session_scope(ctx.factory) as session:
        left = pages_left(session, user.id, quota=quota, day=utc_today(now))
        covered = pages_covered(ctx, session, user)
        rereads = rereads_used(session, user.id, utc_today(now))
        # The same documents storage counts: not the sample, not one past its deletion time.
        documents = int(
            session.scalar(
                select(func.count())
                .select_from(Job)
                .where(
                    Job.user_id == user.id,
                    Job.retain_until > now,
                    Job.is_sample.is_(False),
                )
            )
            or 0
        )
        row = session.get(User, user.id)
        joined = as_utc(row.created_at) if row is not None else None
        keep_default = bool(row is not None and row.keep_week_default)
    return {
        "joined": joined,
        "keep_default": keep_default,
        "tier_open": access.is_open(user.access_tier),
        "page_quota": quota,
        "pages_left": left,
        "pages_covered": covered,
        "reread_allowance": allowance,
        "rereads_used": rereads,
        "documents": documents,
        "name": user.name or "",
        "is_admin": user.is_admin,
        "recipients": recipients(s),
        "signup_open": s.signup_open,
        "next_reset": next_day_start(now),
    }


@router.get("/account")
def account_page(request: Request, user: UserDep) -> Response:
    return render(request, "account.html", _context(request, user))


KEEP_ON = "New uploads now start with “Keep for 7 days” checked."
KEEP_OFF = "New uploads now start with “Keep for 7 days” unchecked."


@router.post("/account/keep-default", dependencies=[Depends(require_csrf)])
@submit_once("account.keep_default")
def save_keep_default(
    request: Request, user: UserDep, keep_default: Annotated[str, Form()] = ""
) -> Response:
    """The "Keep new documents for 7 days by default" setting: remembered on the account, read
    by the upload form (`routes/jobs.app_context`) as the starting state of its 7-day box.
    It changes no document already uploaded."""
    on = keep_default == "on"
    with session_scope(get_ctx(request).factory) as session:
        row = session.get(User, user.id)
        if row is not None:
            row.keep_week_default = on
    flash(request, KEEP_ON if on else KEEP_OFF, undo=False, kind="success")
    return RedirectResponse("/account", status_code=303)  # no fragment: the notice takes focus


MAX_NAME = 200
NAME_SAVED = "Your name is saved."
NAME_CLEARED = "Your name is removed."


@router.post("/account/name", dependencies=[Depends(require_csrf)])
@submit_once("account.name")
def save_name(request: Request, user: UserDep, name: Annotated[str, Form()] = "") -> Response:
    """The name people you share a document with see beside your address (`web.views`). One
    line, at most 200 characters, no control characters; empty removes it."""
    cleaned = " ".join("".join(ch for ch in name if unicodedata.category(ch)[0] != "C").split())
    cleaned = cleaned[:MAX_NAME]
    with session_scope(get_ctx(request).factory) as session:
        row = session.get(User, user.id)
        if row is not None:
            row.name = cleaned or None
    flash(request, NAME_SAVED if cleaned else NAME_CLEARED, undo=False, kind="success")
    return RedirectResponse("/account", status_code=303)


def _ready_documents(request: Request, user: CurrentUser) -> int:
    """How many of the person's documents "Download all" would put in a zip now (finished, no
    decision open), so the confirmation offers the download only when there is one."""
    with session_scope(get_ctx(request).factory) as session:
        listing = documents.documents(session, user.id, now=utcnow(), budget_closed=False)
    return len(listing.group("ready").rows)


def _confirm_page(request: Request, user: CurrentUser) -> Response:
    return render(
        request,
        "account_delete_confirm.html",
        _context(request, user)
        | {
            "invitation_only": not get_ctx(request).settings.signup_open,
            "ready_documents": _ready_documents(request, user),
        },
    )


@router.get("/account/delete")
def confirm_delete(request: Request, user: UserDep) -> Response:
    """The confirmation step on its own: what the "Delete my account" link opens."""
    return _confirm_page(request, user)


@router.post("/account/delete", dependencies=[Depends(require_csrf)])
@submit_once("account.delete")
async def delete_account(request: Request, confirm: Annotated[str, Form()] = "") -> Response:
    """Delete only with `confirm=yes`; any other POST gets the confirmation page first.
    Erasing an account cannot be undone, so it is confirmed (WCAG 3.3.4), and it works
    without JavaScript. The person is looked up here, after `submit_once`, not as a route
    dependency: a second click arrives signed out and gets the "deleted" notice again
    (`web.forms`) instead of the sign-in page."""
    user = await run_in_threadpool(require_user, request)
    if confirm != "yes":
        return await run_in_threadpool(_confirm_page, request, user)
    return await run_in_threadpool(_delete_now, request, user)


def _delete_now(request: Request, user: CurrentUser) -> Response:
    settings = get_ctx(request).settings
    with session_scope(get_ctx(request).factory) as session:
        # What the account used today is kept, under a hash of its address, for the rest of
        # the day (`web.tombstones`): deleting it does not reset the day's limits.
        stats = erase_user(session, user.id, tombstone_key=tombstones.tombstone_key(settings))
    log_event(logger, "account_deleted", jobs=stats.jobs_deleted, tier=user.access_tier)
    request.session.clear()  # signed out; the cookie is signed, so nothing else to end
    request.state.user = None
    flash(request, DELETED, kind="success")
    return RedirectResponse("/", status_code=303)

"""The batch page: what became of the files of one upload, live (`GET /app/batch/{id}`).

An upload of several files is answered by a redirect to this page
(`routes.uploads._results_redirect`). The outcome of each file is stored for an hour under the
person (`web.upload_result`); this page shows each document with its status as it is now, one row
per file in the order they were sent:

- each document with its state (`web.states`): its label, badge and next step, as on My
  documents;
- large files kept for choosing their pages, and files that were not uploaded with the reason;
- a summary line in a polite live region (`#batch-summary`, `role="status"`), which says the
  counts again whenever they change, so a screen reader hears "3 of 5 ready to download" without
  moving;
- when the documents may wait longer than they are kept, the time they are deleted and "Keep for 7
  days" for all of them (`POST /app/batch/{id}/keep`);
- "Download all" (`/app/batch/{id}/download`): one zip of this batch's finished documents with no
  decision still open, offered once nothing is waiting or converting.

While anything is unfinished, htmx polls this address with the version of what it last drew
(`documents.list_version`); an unchanged batch is a 204 and costs one small query. The poll swaps
the rows and the download block and updates the live region in place (out of band: the region
itself is never replaced). Without JavaScript the page is a plain list: reload it.

Owner only: someone else's id, a stale one and a malformed one all answer the same 404.
"""

from __future__ import annotations

import dataclasses
import hashlib
import logging
from datetime import datetime
from typing import Any

from fastapi import APIRouter, Depends, Request
from fastapi.responses import RedirectResponse, Response
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from readablestem.config import Settings
from readablestem.web import documents, retention, states, upload_result
from readablestem.web.database import as_utc
from readablestem.web.dates import time_tag
from readablestem.web.db import Job, session_scope, utcnow
from readablestem.web.deps import (
    JOB_ID,
    PageError,
    UserDep,
    conversions_closed,
    flash,
    get_ctx,
    pages_covered,
    render,
    require_csrf,
)
from readablestem.web.documents import plural
from readablestem.web.forms import submit_once
from readablestem.web.job_page import elapsed_words
from readablestem.web.logsafe import log_event
from readablestem.web.quota import next_day_start, part_read_today
from readablestem.web.refusals import Placed, message
from readablestem.web.routes.bundle import _zip_response

logger = logging.getLogger(__name__)
router = APIRouter()

UPLOAD_RESULT_GONE = (
    "This answer is no longer kept",
    "The answer to an upload is kept for an hour. Your documents are on My documents.",
)


def _batch(request: Request, result_id: str, user) -> tuple[list[Placed], list[str]]:
    """The stored outcomes of this person's upload and the ids of its jobs; the 404 otherwise."""
    if not JOB_ID.match(result_id):
        raise PageError(404, *UPLOAD_RESULT_GONE)
    ctx = get_ctx(request)
    with session_scope(ctx.factory) as session:
        items = upload_result.load(session, user.id, result_id)
    if items is None:
        raise PageError(404, *UPLOAD_RESULT_GONE)
    known = {f.name for f in dataclasses.fields(Placed)}  # another version may have stored more
    placed = [Placed(**{k: v for k, v in item.items() if k in known}) for item in items]
    return placed, [item.job_id for item in placed if item.job_id]


def _word(n: int, one: str, many: str) -> str:
    return f"{n} {one if n == 1 else many}"


def summary(rows: list[dict[str, Any]], kept: int, refused: int) -> str:
    """The batch in one sentence: "5 documents: 2 ready to download, 1 needs review, 1
    converting, 1 waiting." Counts only, no names."""
    states = [r["state"] for r in rows]
    parts = []
    ready = states.count("ready")
    decide = states.count("decide")
    if ready:
        parts.append(f"{ready} ready to download")
    if decide:
        parts.append(f"{decide} {'needs' if decide == 1 else 'need'} review")
    for key, label in (
        ("converting", "converting"),
        ("waiting", "waiting"),
        ("stopped", "stopped"),
        ("canceled", "canceled"),
    ):
        if states.count(key):
            parts.append(f"{states.count(key)} {label}")
    if states.count("deleted"):
        parts.append(f"{states.count('deleted')} deleted")
    text = _word(len(rows), "document", "documents")
    text += ": " + ", ".join(parts) + "." if parts else "."
    extra = []
    if kept:
        extra.append(f"{_word(kept, 'file waits', 'files wait')} for you to choose pages")
    if refused:
        extra.append(f"{_word(refused, 'file was', 'files were')} not uploaded")
    return text + (" " + "; ".join(extra).capitalize() + "." if extra else "")


def _state(state: states.State) -> str:
    """The summary's word for a row, from its state's tone."""
    if state.key == "deleted":
        return "deleted"
    return {
        states.WAITING: "waiting",
        states.WORKING: "converting",
        states.FAILED: "stopped",
        states.OFF: "canceled",
        states.NEEDS_YOU: "decide",
    }.get(state.tone, "ready")


def _deleted(session: Session, ids: list[str]) -> dict[str, states.State]:
    """The state of this batch's documents that are no longer listed: deleted, on the day
    they were if the row is still there (past its time, not yet purged), else just deleted."""
    rows = dict(session.execute(select(Job.id, Job.retain_until).where(Job.id.in_(ids))).all())
    return {
        job_id: states.state_of(
            states.Facts(id=job_id, status="", deleted=True, deleted_on=rows.get(job_id))
        )
        for job_id in ids
    }


def _elapsed(minutes: int) -> str:
    """How long ago the batch was uploaded, in words: "less than a minute", "4 minutes",
    "1 hour 5 minutes" (the job page's words, `job_page.elapsed_words`). The time since the
    upload, not an estimate of what is left."""
    return elapsed_words(minutes * 60)


def _next_step(
    rows: list[dict[str, Any]], choose: list[dict[str, Any]], long_wait: bool
) -> dict[str, str]:
    """What to do next to finish the batch: choose the pages of a large file (nothing of it
    converts before that), wait (nothing yet), review the documents that need decisions (the
    first one), or download; the stopped ones have a line of their own (`_stopped`). `href` and
    `label` are set when there is a link."""
    if choose:
        return {
            "text": f"Nothing of {choose[0]['filename']} is converted until you choose its pages.",
            "href": f"/uploads/{choose[0]['id']}",
            "label": "Choose pages",
        }
    states = [r["state"] for r in rows]
    going = any(s in {"waiting", "converting"} for s in states)
    decide = [r for r in rows if r["state"] == "decide"]
    if going and "stopped" in states and not decide:
        return {"text": "You can leave: the other documents keep converting."}
    if going and long_wait and not decide:  # they can be kept longer: something to do
        return {"text": "You can leave: the documents keep converting."}
    if going and not decide:
        return {"text": "Nothing to do yet: you can leave, and documents keep converting."}
    if decide:
        many = len(decide) > 1
        rest = " The others keep converting." if going else ""
        return {
            "text": f"{_word(len(decide), 'document needs', 'documents need')} review "
            f"before posting.{rest}",
            "href": f"/jobs/{decide[0]['id']}/review",
            "label": "Review the first one" if many else "Review it",
        }
    return {}  # nothing left to do, or only stopped ones: the summary above has said so


def _stopped(rows: list[dict[str, Any]]) -> dict[str, str]:
    """The first stopped document by name, with its page: in thirty rows it is far down."""
    stopped = [r for r in rows if r["state"] == "stopped"]
    if not stopped:
        return {}
    name = stopped[0]["name"]
    text = f"{name} stopped."
    if len(stopped) > 1:
        text = f"{len(stopped)} documents stopped. The first is {name}."
    return {"text": text, "name": name, "href": f"/jobs/{stopped[0]['id']}"}


def _keep(settings: Settings, rows: list[documents.DocumentRow], now: datetime) -> dict[str, Any]:
    """When the first of `rows` is deleted, and "Keep for 7 days" for all of them."""
    until = min(row.retain_until for row in rows if row.retain_until is not None)
    # ("day": of one kept for the developer's 30 days the time itself says that nothing changes)
    offer = retention.keep_offer("day", until, now)
    line = retention.waiting_line(until, len(rows))
    if waits := [row.waits_until for row in rows if row.waits_until is not None]:
        line = retention.waiting_kept_line(settings, min(waits), len(rows))
    return {"line": line, **retention.keep_words(offer)}


def _context(request: Request, result_id: str, user) -> dict[str, Any] | None:
    """Everything the page draws; None when the batch is unchanged since `?v=`."""
    ctx = get_ctx(request)
    placed, ids = _batch(request, result_id, user)
    closed = conversions_closed(ctx, user)
    now = utcnow()
    seen = request.query_params.get("v", "")
    with session_scope(ctx.factory) as session:
        version = documents.list_version(
            session, user.id, now=now, budget_closed=closed, job_ids=ids
        )
        began = as_utc(
            session.scalar(select(func.min(Job.created_at)).where(Job.id.in_(ids))) if ids else None
        )
        minutes = int((now - began).total_seconds() // 60) if began else 0
        # The minute is part of the version, so a batch still converting is drawn again once a
        # minute and "Started 4 minutes ago" is never stale (a finished one is not polled).
        version = hashlib.sha256(f"{version}.{minutes}".encode()).hexdigest()[:16]
        if seen and seen == version and request.headers.get("HX-Request") == "true":
            return None
        listing = documents.documents(session, user.id, now=now, budget_closed=closed, job_ids=ids)
        listed = {row.id for row in listing.rows}
        covered = pages_covered(ctx, session, user)
        gone = _deleted(session, [i for i in ids if i not in listed])
    by_id = {row.id: row for row in listing.rows}
    rows: list[dict[str, Any]] = []
    for item in placed:
        if not item.job_id:
            continue
        row = by_id.get(item.job_id)
        name = row.title if row else item.filename
        state = row.state if row and row.state else gone[item.job_id]
        rows.append(
            {
                "id": item.job_id,
                "name": name,
                # The files as they were sent: this page answers one upload, so their names stay.
                "also": row.filename if row and row.filename != row.name else "",
                "pages": row.page_words if row else plural(item.pages, "page", "pages"),
                "exam_mode": bool(row and row.exam_mode),
                "label": row.label if row else state.label,
                "badge": state.badge,
                "state": _state(state),
                "action": state.primary if row else None,
            }
        )
    choose = [i for i in placed if i.pending_id]
    refused = [{"message": message(i, ctx, user.access_tier)} for i in placed if i.code]
    unfinished = any(r["state"] in {"waiting", "converting"} for r in rows)
    ready = sum(r["state"] == "ready" for r in rows)
    # (of a document read before, or being read, some pages cost nothing more)
    waiting = [r for r in listing.rows if r.state is not None and r.state.key == "waiting"]
    unread = sum(r.pages for r in waiting if not r.begun)
    part_read = part_read_today(unread, covered, time_tag(next_day_start(now)))
    tomorrow = any(r.state is not None and r.state.key == "waiting_reset" for r in listing.rows)
    long_wait = tomorrow or bool(part_read or (waiting and ctx.provider_health().is_down()))
    waiting = [{"id": i.pending_id, "filename": i.filename, "pages": i.pages} for i in choose]
    return {
        "elapsed": _elapsed(minutes) if began else "",
        "next_step": {"text": "", "href": "", "label": "", **_next_step(rows, waiting, long_wait)},
        "stopped": _stopped(rows),
        "result_id": result_id,
        "rows": rows,
        "choose": waiting,
        "refused": refused,
        "received": len(rows) + len(choose),  # a large file kept for its pages is uploaded
        "total": len(placed),
        "summary": summary(rows, len(choose), len(refused)),
        "unfinished": unfinished,
        # A new account's money does not cover the pages still to read: said before it runs out.
        "part_read": part_read,
        "keep": _keep(ctx.settings, listing.rows, now) if long_wait else None,
        "ready": ready,
        "held_back": sum(r["state"] == "decide" for r in rows),
        "version": version,
    }


@router.get("/app/batch/{result_id}")
def batch_page(request: Request, result_id: str, user: UserDep) -> Response:
    """The batch page, or, to htmx's poll, just its rows (204 while nothing changed)."""
    context = _context(request, result_id, user)
    if context is None:
        return Response(status_code=204)
    if request.headers.get("HX-Request") == "true":
        return render(request, "_batch_rows.html", {**context, "oob": True})
    return render(request, "batch.html", context)


@router.post("/app/batch/{result_id}/keep", dependencies=[Depends(require_csrf)])
@submit_once("batch.keep")
def keep_batch(request: Request, result_id: str, user: UserDep) -> Response:
    """ "Keep for 7 days" for every document of this upload that is still here, as
    `job_settings.keep_longer` does for one. All of them count among the documents the person
    keeps already, so no limit is asked again."""
    _, ids = _batch(request, result_id, user)
    now = utcnow()
    with session_scope(get_ctx(request).factory) as session:
        mine = (Job.id.in_(ids), Job.user_id == user.id, Job.retain_until > now)
        jobs = session.scalars(select(Job).where(*mine).order_by(Job.id).with_for_update())
        kept = sum(retention.keep_seven_more_days(job, now) for job in jobs)
    if kept:
        log_event(logger, "batch_kept_longer", documents=kept)
        flash(request, retention.keep_done(kept), undo=False, kind="success")
    return RedirectResponse(f"/app/batch/{result_id}", status_code=303)


@router.get("/app/batch/{result_id}/download")
def batch_download(request: Request, result_id: str, user: UserDep) -> Response:
    """One zip of this batch's finished documents with no decision open (`routes.bundle`).
    The same rules as "Download all", for this batch's documents only."""
    _, ids = _batch(request, result_id, user)
    if not ids:
        raise PageError(404, *UPLOAD_RESULT_GONE)
    return _zip_response(request, user, None, "batch", job_ids=ids)

"""The review record of a finished document (T3-6): a page to print and a CSV, for the
person's accessibility office. For anyone who may open the document (`shares.VIEW`). Both are
GETs that change nothing about the document (a record is made on request from what is stored,
`web.record`, after the HTML file is brought up to date if a review write left it out of
date), so they do not restart the deletion clock and are not rate limited. The words say what
the record is and is not.
"""

from __future__ import annotations

from typing import NamedTuple

from fastapi import APIRouter, Request
from fastapi.responses import Response
from sqlalchemy import select
from sqlalchemy.orm import Session

from readablestem.core.types import DocumentResult
from readablestem.pipeline import checked
from readablestem.web import documents, events, outcome, output, record, shares, states
from readablestem.web.database import as_utc
from readablestem.web.db import Job, ReviewEdit, session_scope, utcnow
from readablestem.web.deps import AppContext, CurrentUser, UserDep, get_ctx, render
from readablestem.web.routes.jobs import (
    content_disposition,
    current_file,
    download_filename,
    require_done,
)
from readablestem.web.shares import REVIEW, VIEW
from readablestem.web.views import audience_of

router = APIRouter()


class Recorded(NamedTuple):
    """A job's record, the base of its file name, and what converting the document has cost in
    all: the owner's only (WS10.9), None for anyone it is shared with."""

    made: record.Record
    name: str
    cost: float | None

    def csv(self) -> bytes:
        """The record as the bytes of its CSV file."""
        # The mark lets Excel read the letters right.
        return ("\ufeff" + record.to_csv(self.made)).encode("utf-8")


def _record(request: Request, job_id: str, user: CurrentUser) -> Recorded:
    """The record of the file as it is now: the automatic checks it lists are that file's, so a
    review write that left the file out of date has it made again (`jobs.current_file`). That
    is not a change to the document, so the deletion clock is not touched."""
    ctx = get_ctx(request)

    def allow(job: Job, _role: str) -> output.ExportState:
        require_done(job)
        return output.export_state(job)

    with session_scope(ctx.factory) as session:
        return current_file(
            ctx,
            session,
            job_id,
            user,
            allow,
            lambda job, _state: record_of(ctx, session, job, user),
        ).taken


def record_of(ctx: AppContext, session: Session, job: Job, user: CurrentUser) -> Recorded:
    """The record of `job`, whose file is up to date (read inside `jobs.current_file`)."""
    result = DocumentResult.model_validate(job.result_json or {})
    edits = list(session.scalars(select(ReviewEdit).where(ReviewEdit.job_id == job.id)))
    is_owner = job.user_id == user.id
    # Who made each edit: the owner, and anyone the document was shared with for review.
    # A person whose account is gone has no edits left (they go with it), so every
    # edit's author is found. The same words name them on the review list
    # (`shares.names_of`).
    people = {e.user_id for e in edits}
    who = shares.names_of(session, job, user, people)
    # The CSV is the downloader's own file: where the page says "you", it says who that is.
    # Only the owner's CSV has the column (`csv_actors`), and the owner already sees every
    # person's address on the review list, so no address reaches anyone it would be new to.
    file_who = shares.names_of(session, job, user, people, you=user.email if is_owner else "you")
    # The one place an address is printed, and only to its owner.
    if is_owner:
        owner = f"{user.name} ({user.email})" if user.name else user.email
    else:
        owner = who.get(job.user_id, "the owner")
    title = documents.document_title(job).text
    role = shares.role_of(session, job, user) or VIEW
    viewer = audience_of(role)
    summary = checked.of_result(result)
    state = states.state_of(
        states.Facts.of(job),
        states.counts_of(summary),
        viewer=viewer,
    )
    made = record.build(
        result=result,
        edits=edits,
        who=who,
        file_who=file_who,
        owner=owner,
        csv_actors=is_owner,
        # Only a person who may open the review screen is given links to it.
        review_url=f"/jobs/{job.id}/review" if shares.RANK[role] >= shares.RANK[REVIEW] else None,
        filename=job.filename,
        title=title,
        # The version the file itself shows ("183ec7-3"): the file is up to date here.
        version=output.version_id(job),
        converted_at=as_utc(job.finished_at),
        made_at=utcnow(),
        title_chosen=bool(job.title_override),
        contact_set=bool(job.contact_line),
        exam_mode=bool(job.exam_mode),
        downloaded_formats=(
            events.downloaded_formats(session, job.id) if ctx.settings.events_enabled else None
        ),
        summary=summary,
        state=state,
        scan_cost=outcome.image_pages_cost_offered(ctx.settings),
    )
    name = download_filename(job.filename, title, job.id).removesuffix(".html")
    cost = job.settled_usd if is_owner else None
    return Recorded(made, f"review-record-{name}", cost)


@router.get("/jobs/{job_id}/record")
def record_page(request: Request, job_id: str, user: UserDep) -> Response:
    made, _, cost = _record(request, job_id, user)
    context = {
        "record": made,
        "cost_usd": cost,
        "job_id": job_id,
        "statement": record.STATEMENT,
        "keep_note": record.KEEP_NOTE,
        "long_when": record.long_when,
    }
    return render(request, "record.html", context)


@router.get("/jobs/{job_id}/record.csv")
def record_csv(request: Request, job_id: str, user: UserDep) -> Response:
    recorded = _record(request, job_id, user)
    return Response(
        recorded.csv(),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": content_disposition(recorded.name + ".csv")},
    )

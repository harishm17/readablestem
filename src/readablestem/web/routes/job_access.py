"""Who may use a document, checked in one place for every route of a job.

Every /jobs/* route loads the job through `job_access`, which answers 404 for a job that
does not exist *or* belongs to someone it is not shared with, so job ids cannot be probed, and
checks the right the route needs: view, review or owner (`web.shares`). Here too: the deletion
clock an owner's action restarts, and the refusal of a document that has not finished.
"""

from __future__ import annotations

from datetime import datetime

from fastapi import Request
from sqlalchemy.orm import Session

from readablestem.core import uid
from readablestem.core.types import DocumentResult
from readablestem.web import (
    events,
    retention,
    shares,
)
from readablestem.web.database import as_utc
from readablestem.web.db import (
    Job,
    JobStatus,
    utcnow,
)
from readablestem.web.deps import (
    JOB_ID,
    CurrentUser,
    PageError,
    say_also,
)
from readablestem.web.shares import VIEW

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


# What the owner of a deleted document sees at its old address.
DELETED = ("This document has been deleted", "This document has been deleted.")


def job_access(
    session: Session,
    job_id: str,
    user: CurrentUser,
    need: str = shares.VIEW,
    *,
    lock: bool = False,
    again: bool = False,
) -> Job:
    """The one check of who may use a document. Returns the job, or raises a page.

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
    person the document was shared with does never keeps it longer: retention is the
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

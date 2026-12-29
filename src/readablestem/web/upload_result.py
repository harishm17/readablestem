"""The answer to an upload of several files, kept for a short time (T3-4).

The upload is a POST. If its answer were the page of what was queued and what was refused,
a refresh would send every file again. So the outcome of each file is stored here, under
the person's id, and the POST answers with a redirect to `GET /app/upload/{id}`; opening
that page again changes nothing.

What is stored is what the page shows: for each file its display name, page count, the job
or large-file id it became, or the refusal category with the numbers its message needs.
The file names are document-derived text, so a row is deleted `KEPT_FOR` after it was made
(`ops.retention.purge_upload_results`) and with the person; it is never in the session
cookie, which carries no file names. Only the person who uploaded can open it.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

from sqlalchemy.orm import Session

from readablestem.web.database import as_utc
from readablestem.web.db import UploadResult, utcnow

KEPT_FOR = timedelta(hours=1)

FIELDS = (
    "filename",
    "pages",
    "job_id",
    "pending_id",
    "code",
    "status",
    "left",
    "retry_after",
    "office",
)


def store(
    session: Session, user_id: str, items: list[dict[str, Any]], now: datetime | None = None
) -> str:
    """Keep the outcomes of one upload for its owner; returns the id for the redirect."""
    moment = now or utcnow()
    row = UploadResult(
        user_id=user_id,
        items=[{key: item.get(key) for key in FIELDS} for item in items],
        created_at=moment,
        retain_until=moment + KEPT_FOR,
    )
    session.add(row)
    session.flush()
    return row.id


def load(
    session: Session, user_id: str, result_id: str, now: datetime | None = None
) -> list[dict[str, Any]] | None:
    """The outcomes stored under `result_id` when they are this person's and not past their
    time; else None (the same answer for someone else's, a missing and an old one)."""
    row = _row(session, user_id, result_id, now)
    if row is None:
        return None
    # (a row from an older release may hold a field that is gone)
    return [{key: item[key] for key in FIELDS if key in item} for item in row.items]


def stored_id(
    session: Session, user_id: str, result_id: str, now: datetime | None = None
) -> str | None:
    """The id of the row `load` would read, as the row has it; None where `load` gives None.
    For a redirect, which is built from what is stored and not from the address asked for."""
    row = _row(session, user_id, result_id, now)
    return None if row is None else row.id


def _row(
    session: Session, user_id: str, result_id: str, now: datetime | None
) -> UploadResult | None:
    row = session.get(UploadResult, result_id)
    if row is None or row.user_id != user_id:
        return None
    until = as_utc(row.retain_until)
    if until is None or until <= (now or utcnow()):
        return None
    return row

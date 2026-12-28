"""Large files waiting for the instructor to choose which pages to convert (T3-3).

A PDF over the page or size limit (`MAX_PAGES_PER_JOB`, `MAX_UPLOAD_MB`) is not turned away.
It is kept for a while as a `PendingUpload`, and the instructor chooses which pages to
convert, in parts that each fit (`web.routes.parts`). Nothing is converted, counted or sent
anywhere until they do: no pages are taken from the daily count when the file is put aside.

What a pending upload is, and is not:

- It holds the uploaded bytes (up to `MAX_LARGE_UPLOAD_MB`), so it is deleted like every
  other copy of a document: `retain_until` is `RETENTION_HOURS` after it was made, the
  hourly purge deletes it (`ops.retention.purge_pending`), "Discard" deletes it at once, and
  erasing the person deletes it.
- It is not a job. It is never queued, never charged to the daily budget, and does not count
  toward the documents a person may keep (`intake.MAX_LIVE_JOBS_PER_USER`); the cap on
  waiting large files is its own (`MAX_PENDING_PER_USER`, because each can be
  `MAX_LARGE_UPLOAD_MB`).
- `done_pages` records which pages were already sent to be converted, so choosing the rest
  later (tomorrow, when the daily pages start again) cannot convert a page twice.
- Where its chapters start is kept in this process's memory (`OUTLINES`), so that the page chooser
  reads the file only the first time it is opened. The file never changes, so its id is the whole
  key. The entry is looked up after the owner check, leaves the memory with the file (`forget`), and
  10 minutes after it was last asked for, as another process may have deleted the file.
"""

from __future__ import annotations

from collections.abc import Iterable
from datetime import datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from readablestem.config import Settings
from readablestem.pipeline.page_type import ImagePageCount
from readablestem.web import storage
from readablestem.web.database import as_utc
from readablestem.web.db import PendingUpload, utcnow
from readablestem.web.page_images import RenderCache

# A large file is up to `MAX_LARGE_UPLOAD_MB`, so only a few wait at once per person.
MAX_PENDING_PER_USER = 2
OUTLINES = RenderCache(256 * 1024, keep_s=10 * 60, from_use=True)  # page numbers: 2 KB at most


def forget(upload_ids: Iterable[str]) -> None:
    """Drop what is kept in memory of these files (they were deleted)."""
    OUTLINES.forget_job(upload_ids)


class TooManyPending(Exception):
    """The person already has `MAX_PENDING_PER_USER` large files waiting."""


def size_text(size_bytes: int) -> str:
    """A file's size for the pages: "84 KB" below 0.1 MB (it used to read "0.0 MB"), else
    "2.4 MB". The one formatter for every place a size is shown."""
    if size_bytes < 0.1 * 1024 * 1024:
        return f"{max(1, round(size_bytes / 1024))} KB"
    return f"{size_bytes / (1024 * 1024):.1f} MB"


def retain_until(settings: Settings, now: datetime | None = None) -> datetime:
    return (now or utcnow()) + timedelta(hours=settings.retention_hours)


def live(session: Session, user_id: str, now: datetime | None = None) -> list[PendingUpload]:
    """The person's large files still waiting (past their deletion time they count as
    deleted before the purge removes them), newest first. Without their bytes
    (`PendingUpload.content` is deferred), so a page that lists them stays quick."""
    moment = now or utcnow()
    rows = session.scalars(
        select(PendingUpload)
        .where(PendingUpload.user_id == user_id, PendingUpload.retain_until > moment)
        .order_by(PendingUpload.created_at.desc(), PendingUpload.id)
    )
    return list(rows)


def create(
    session: Session,
    settings: Settings,
    *,
    user_id: str,
    filename: str,
    data: bytes,
    pages: int,
    mode: str,
    course_id: str | None,
    exam: bool,
    language: str | None = None,
    image_pages: bool = False,
    office: dict | None = None,
    scans: dict | None = None,
    now: datetime | None = None,
) -> PendingUpload:
    """Keep a large file for the person to choose its pages. Raises `TooManyPending`, or
    `storage.StorageRefused` / `storage.StorageFull` (`web.storage`)."""
    moment = now or utcnow()
    waiting = session.scalar(
        select(func.count())
        .select_from(PendingUpload)
        .where(PendingUpload.user_id == user_id, PendingUpload.retain_until > moment)
    )
    if int(waiting or 0) >= MAX_PENDING_PER_USER:
        raise TooManyPending
    storage.check_room(session, settings, user_id, len(data), moment)
    row = PendingUpload(
        user_id=user_id,
        filename=filename,
        pages=pages,
        size_bytes=len(data),
        content=data,
        course_id=course_id,
        exam_mode=exam,
        language=language,
        image_pages=image_pages,
        office_json=office,
        scans_json=scans,
        retention_mode=mode,
        done_pages=[],
        created_at=moment,
        retain_until=retain_until(settings, moment),
    )
    session.add(row)
    session.flush()
    return row


# The key of `scans_json` that says every page is a scan or handwriting: the probe's refusal
# code (`pdf_probe.IMAGE_PAGE_REFUSALS`), kept with the count when such a file is held for the
# person to ask for its pages to be read instead of being refused (ux-instructor row 7).
ONLY_IMAGES = "only"


def image_count(scans: dict | None) -> ImagePageCount:
    """The count of scanned and handwritten pages kept with a held file (`scans_json`)."""
    fields = {"scanned", "handwritten", "unread", "unanalysed"}
    return ImagePageCount(**{k: int(v) for k, v in (scans or {}).items() if k in fields})


def only_images(scans: dict | None) -> str | None:
    """The refusal code of a held file whose every page is a scan or handwriting, else None."""
    code = (scans or {}).get(ONLY_IMAGES)
    return code if isinstance(code, str) else None


def waits_for_scans(settings: Settings, pages: int, scans: dict | None) -> bool:
    """A held file within the limits for one document waits for the person's choice about its
    scanned and handwritten pages, not for parts: most of its pages are such pages (WS7.8), or
    all of them were (`only_images`). The chooser page and the batch page both ask this."""
    count = image_count(scans)
    if not settings.feature_image_pages or not count.possible:
        return False
    return pages <= settings.max_pages_per_job and bool(only_images(scans) or count.mostly(pages))


def is_expired(row: PendingUpload, now: datetime | None = None) -> bool:
    until = as_utc(row.retain_until)
    return until is not None and until <= (now or utcnow())

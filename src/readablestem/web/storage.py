"""How much each person, and the whole service, has stored: the caps on it.

Uploads and what is made from them live in the database (`blobs`, `pending_uploads`, the
job's HTML and result), and the database is on a volume of fixed size. With the upload limits
at 50 and 100 MB one person could fill it, so two limits apply, both counted from what is
stored now (documents past their deletion time do not count; the hourly purge catches up
later):

- per person (`STORAGE_PER_USER_MB` invited, `STORAGE_OPEN_TIER_MB` for accounts made by open
  sign-up): everything of theirs, the uploads kept for choosing pages, the source PDFs, the
  crops and the results. A new upload that would take them over is refused, in the same
  transaction as the job (`intake.store_job`, `pending.create`), with the person's row locked
  on Postgres so two uploads of one person cannot both pass;
- global (`STORAGE_GLOBAL_MAX_MB`): the database itself (`database_bytes`): every table,
  the results, step records and events as well as the uploads, and the documents past their
  time that the purge has not yet deleted. Over it new uploads get a plain 503 until the purge
  has caught up; `/healthz/ops` lists "storage" among the stale names while it is over.

Counts are bytes of content only; nothing here logs a name or a text.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any

from sqlalchemy import JSON, LargeBinary, String, Text, cast, func, select, text
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from readablestem.config import Settings
from readablestem.web import access, carry_snapshot, export_store
from readablestem.web.db import Blob, Job, JobStatus, PendingUpload, StepRecord, User, utcnow
from readablestem.web.uploads import UploadRejected

MB = 1024 * 1024
# How long a refusal for a full store asks a person to wait: purges run hourly, so room is
# expected within the hour. Said and sent by `quota.retry_after`.
FULL_WAIT_S = 3600

# What a stored document is counted as, by the person's figures (`user_bytes` and
# `finished_job_bytes`). `octet_length` and not `length` for text: Postgres unpacks the whole
# HTML to count its characters, but has its bytes from the value's header. `pg_column_size` is
# the compressed size, not this one. SQLite has `octet_length` from 3.43.
_BLOB_BYTES = func.length(Blob.content)
_HTML_BYTES = func.coalesce(func.octet_length(Job.html), 0)
_RESULT_BYTES = func.coalesce(func.octet_length(cast(Job.result_json, Text)), 0)


class StorageRefused(UploadRejected):
    """The upload would take the person over their stored-bytes cap: what they store (rounded
    up) and the cap, in whole megabytes."""

    def __init__(self, used_mb: int, limit_mb: int) -> None:
        super().__init__("storage_user", used_mb, limit_mb)


class StorageFull(UploadRejected):
    """The service as a whole holds as much as it will until the purge frees space."""

    def __init__(self) -> None:
        super().__init__("storage_full")


def _mb_up(n: int) -> int:
    return -(-n // MB)


def user_bytes(session: Session, user_id: str, now: datetime | None = None) -> int:
    """Bytes the person stores: blobs and the HTML and result of their documents not yet past
    deletion, and their kept large files. The sample document is ours and not counted."""
    moment = now or utcnow()
    live = (Job.user_id == user_id, Job.retain_until > moment, Job.is_sample.is_(False))
    blobs = session.scalar(
        select(func.coalesce(func.sum(_BLOB_BYTES), 0))
        .select_from(Blob)
        .join(Job, Job.id == Blob.job_id)
        .where(*live, Blob.kind.not_in((export_store.KIND, export_store.NOTE_KIND)))  # made again
    )
    texts = session.scalar(
        select(func.coalesce(func.sum(_HTML_BYTES + _RESULT_BYTES), 0)).where(*live)
    )
    pending = session.scalar(
        select(func.coalesce(func.sum(PendingUpload.size_bytes), 0)).where(
            PendingUpload.user_id == user_id, PendingUpload.retain_until > moment
        )
    )
    return int(blobs or 0) + int(texts or 0) + int(pending or 0)


# The tables the uploads and what is made from them live in: their large values are counted
# one by one (`database_bytes`).
_UPLOAD_TABLES = (Blob, PendingUpload, Job)


def _large_columns(model: type[Blob] | type[PendingUpload] | type[Job]) -> list[Any]:
    """The columns of a table whose values can be stored out of line (Postgres TOAST)."""
    return [
        column
        for column in model.__table__.columns
        if isinstance(column.type, (Text, LargeBinary, JSON))
        or (isinstance(column.type, String) and column.type.length is None)
    ]


def database_bytes(session: Session) -> int:
    """What the database takes on its volume, less the room it already has for new rows.

    Postgres: `pg_database_size`, every table and index, with the out-of-line part of the
    upload tables counted as the stored size of the values in them now (`pg_column_size`, read
    from each value's header): deleting a document frees room inside those tables that the
    file keeps (a plain `VACUUM` does not shrink it), and new uploads take that room first.
    SQLite: the file, less its free pages."""
    dialect = session.get_bind().dialect.name
    if dialect == "postgresql":
        size = int(session.scalar(text("SELECT pg_database_size(current_database())")) or 0)
        for model in _UPLOAD_TABLES:
            toast = session.scalar(
                text(
                    "SELECT pg_relation_size(reltoastrelid) FROM pg_class "
                    "WHERE oid = to_regclass(:name) AND reltoastrelid <> 0"
                ),
                {"name": model.__tablename__},
            )
            values = sum(
                (func.coalesce(func.pg_column_size(c), 0) for c in _large_columns(model)), start=0
            )
            stored: Any = session.scalar(select(func.coalesce(func.sum(values), 0)))
            size += int(stored or 0) - int(toast or 0)
        return max(size, 0)
    if dialect == "sqlite":
        pages = int(session.scalar(text("PRAGMA page_count")) or 0)
        free = int(session.scalar(text("PRAGMA freelist_count")) or 0)
        return (pages - free) * int(session.scalar(text("PRAGMA page_size")) or 0)
    return 0


def global_full(session: Session, settings: Settings) -> bool:
    return database_bytes(session) >= settings.storage_global_max_mb * MB


def check_global(session: Session, settings: Settings) -> None:
    """Raise `StorageFull` when the service holds its limit."""
    if global_full(session, settings):
        raise StorageFull


def check_room(
    session: Session, settings: Settings, user_id: str, incoming: int, now: datetime | None = None
) -> None:
    """Raise `StorageFull` or `StorageRefused` when `incoming` bytes should not be stored for
    the person. Locks the person's row first (a no-op on SQLite), so two uploads of one
    person are counted one after the other."""
    session.execute(select(User.id).where(User.id == user_id).with_for_update()).first()
    check_global(session, settings)
    cap = access.storage_limit_mb(settings, access.tier_of(session, user_id))
    used = user_bytes(session, user_id, now)
    if used + incoming > cap * MB:
        raise StorageRefused(_mb_up(used), cap)


def report(session: Session, settings: Settings) -> dict[str, int | bool]:
    """For `/healthz/ops`: the database's size and the limit in MB, and whether new uploads
    are refused."""
    total = database_bytes(session)
    return {
        "stored_mb": total // MB,
        "limit_mb": settings.storage_global_max_mb,
        "full": total >= settings.storage_global_max_mb * MB,
    }


# --------------------------------------------------------------------------- measuring


@dataclass(frozen=True)
class JobBytes:
    """What one finished document stores: its upload (the source PDF), its crops, the HTML
    file, the result, the step records "Try again" reuses, what was kept of the earlier version
    for carrying decisions over (`web.carry_snapshot`) and the Word, EPUB and Canvas files kept
    after a download (`web.export_store`; not part of a person's cap). Bytes of content, no
    name."""

    job_id: str
    upload: int
    crops: int
    html: int
    result: int
    steps: int
    exports: int = 0
    carry: int = 0

    @property
    def total(self) -> int:
        return (
            self.upload
            + self.crops
            + self.html
            + self.result
            + self.steps
            + self.exports
            + self.carry
        )


def finished_job_bytes(session: Session) -> list[JobBytes]:
    """The stored bytes of every finished document (`ops storage-report`), counted as
    `user_bytes` counts them, with the step records."""
    jobs = session.execute(
        select(Job.id, _HTML_BYTES, _RESULT_BYTES).where(Job.status == JobStatus.DONE)
    ).all()
    blobs: dict[tuple[str, str], int] = {
        (job_id, kind): int(n or 0)
        for job_id, kind, n in session.execute(
            select(Blob.job_id, Blob.kind, func.sum(_BLOB_BYTES)).group_by(Blob.job_id, Blob.kind)
        )
    }
    steps: dict[str, int] = {
        job_id: int(n or 0)
        for job_id, n in session.execute(
            select(
                StepRecord.job_id, func.sum(func.length(cast(StepRecord.fix_json, Text)))
            ).group_by(StepRecord.job_id)
        )
    }
    return [
        JobBytes(
            job_id,
            upload=blobs.get((job_id, "upload"), 0),
            crops=blobs.get((job_id, "crop"), 0),
            html=int(html),
            result=int(result),
            steps=steps.get(job_id, 0),
            exports=blobs.get((job_id, export_store.KIND), 0),
            carry=blobs.get((job_id, carry_snapshot.KIND), 0),
        )
        for job_id, html, result in jobs
    ]


def table_bytes(session: Session) -> tuple[dict[str, int], int | None]:
    """Bytes on disk of each table with its indexes and out-of-line values, and the database's
    own size figure (Postgres `pg_database_size`; for SQLite the file's pages), both None or
    empty when the database cannot say. On Postgres the catalogs are a row of their own, so
    the rows add up to the database's figure; on SQLite what is in the second and not the
    first is free pages."""
    dialect = session.get_bind().dialect.name
    if dialect == "postgresql":
        tables = {
            name: int(size)
            for name, size in session.execute(
                text(
                    "SELECT c.relname, pg_total_relation_size(c.oid) FROM pg_class c "
                    "JOIN pg_namespace n ON n.oid = c.relnamespace "
                    "WHERE c.relkind = 'r' AND n.nspname = current_schema()"
                )
            )
        }
        # The database's own catalogs (this database's copy; the shared ones are not part of
        # `pg_database_size`), so the tables add up to its figure.
        catalogs = session.scalar(
            text(
                "SELECT sum(pg_total_relation_size(c.oid)) FROM pg_class c "
                "JOIN pg_namespace n ON n.oid = c.relnamespace "
                "WHERE c.relkind = 'r' AND NOT c.relisshared "
                "AND n.nspname IN ('pg_catalog', 'information_schema')"
            )
        )
        if catalogs:
            tables["(database catalogs)"] = int(catalogs)
        return tables, int(session.scalar(text("SELECT pg_database_size(current_database())")) or 0)
    if dialect == "sqlite":
        pages = session.scalar(text("PRAGMA page_count")) or 0
        total = int(pages) * int(session.scalar(text("PRAGMA page_size")) or 0)
        try:
            # dbstat lists every page of every table and index (a build of SQLite without it
            # still gives the file's size above).
            owner = dict(session.execute(text("SELECT name, tbl_name FROM sqlite_master")).all())
            tables: dict[str, int] = {}
            for name, size in session.execute(
                text("SELECT name, SUM(pgsize) FROM dbstat GROUP BY name")
            ):
                table = owner.get(name, name)
                tables[table] = tables.get(table, 0) + int(size)
            return tables, total
        except OperationalError:  # no dbstat in this SQLite build
            return {}, total
    return {}, None

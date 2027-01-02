"""Database schema (SQLAlchemy 2). Postgres in production, SQLite for local dev and tests.

Retention model: everything derived from a user's document (the upload, crops, the
result JSON, the output HTML, review edits, stage progress) hangs off `jobs` and is
deleted with it by `ops.retention`. Tables that survive a job's deletion (`spend_days`,
`spend_holds`, `quota_days`, `signup_days`, `deleted_accounts`, `error_aggregates`, `events`,
`ops_heartbeat`, `erasure_ledger`) hold numbers and category codes only (`deleted_accounts`
a day-long hash of an address, `erasure_ledger` a hash of a user id), never document text.

User content that is not a document (a user's `courses` and their `notation_entries`)
and sign-in data (`auth_identities`) belong to the user: they stay until the user deletes
them or is erased (`ops.retention.erase_user`, which deletes every table that holds a
user id). `events` are pseudonymous usage events (a user id, a name, a code, a number,
a time), content-free by construction: no column can hold text from a document.
"""

from __future__ import annotations

import logging
import time
import uuid
from collections.abc import Callable, Generator, Iterator
from contextlib import contextmanager
from datetime import UTC, date, datetime
from enum import StrEnum
from typing import Any

from sqlalchemy import (
    JSON,
    BindParameter,
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    LargeBinary,
    String,
    Text,
    UniqueConstraint,
    create_engine,
    event,
    false,
    select,
)
from sqlalchemy.engine import Engine
from sqlalchemy.exc import InterfaceError, OperationalError
from sqlalchemy.exc import TimeoutError as SATimeoutError
from sqlalchemy.orm import (
    DeclarativeBase,
    Mapped,
    Session,
    mapped_column,
    relationship,
    sessionmaker,
    undefer,
)
from sqlalchemy.util import LRUCache

from readablestem.core import structure_move
from readablestem.web.logsafe import log_exception

logger = logging.getLogger(__name__)


def utcnow() -> datetime:
    return datetime.now(UTC)


def new_id() -> str:
    return uuid.uuid4().hex


class Base(DeclarativeBase):
    pass


class User(Base):
    __tablename__ = "users"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    email: Mapped[str] = mapped_column(String(320), unique=True, index=True)
    name: Mapped[str | None] = mapped_column(String(200))
    is_allowed: Mapped[bool] = mapped_column(Boolean, default=False)
    is_admin: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    last_login_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Bumped on sign-out and on removal from the allowlist: a session signed with an
    # older value (a copied cookie, another browser) no longer signs anyone in. The
    # server default keeps rows inserted by an older release valid after a rollback.
    session_version: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    # How the person got in (`web.access`): "invited" (an admin allowlisted them, or the
    # command line did) or "open" (they signed themselves up in SIGNUP_MODE=open). It sets the
    # daily limits and which spend pool their conversions use. Whether they may sign in at all
    # is `is_allowed`, in either tier: a blocked person keeps their tier. The server default
    # keeps rows inserted by an older release valid after a rollback.
    access_tier: Mapped[str] = mapped_column(String(8), default="invited", server_default="invited")
    # "Keep new documents for 7 days by default" (Account page): the upload form's 7-day box
    # starts ticked. Each upload still decides (`web.retention.mode_for_upload`); this only
    # sets the box's starting state.
    keep_week_default: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())

    jobs: Mapped[list[Job]] = relationship(back_populates="user")


class JobStatus(StrEnum):
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


class Job(Base):
    __tablename__ = "jobs"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    status: Mapped[str] = mapped_column(String(16), default=JobStatus.QUEUED, index=True)
    # Original filename is document-derived, so it is deleted with the job.
    filename: Mapped[str] = mapped_column(String(255))
    page_count: Mapped[int] = mapped_column(Integer, default=0)
    pages_done: Mapped[int] = mapped_column(Integer, default=0)
    opt_in_retention: Mapped[bool] = mapped_column(Boolean, default=False)
    retain_until: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    # When the job last went into the queue: its upload, "Try again", a re-run, or a stopped
    # worker's job put back. How long it has waited is measured from here (`web.health`, the job
    # page); `started_at` is the last claim, which a job queued again keeps from its earlier
    # run. NULL: a row an older release queued, which counts from its upload.
    queued_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Worker lease: a RUNNING job whose lease expired is requeued (crash recovery).
    lease_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    error_code: Mapped[str | None] = mapped_column(String(64))  # category, never text
    # A source that stopped because it would lose content (`source.report.stop`): the files
    # and commands that stopped it, for its owner's page. Names from the document, so never
    # logged or counted, cleared when the job is tried again, deleted with the job.
    error_detail: Mapped[dict | None] = mapped_column(JSON)
    # What the job has spent and what its calls in flight hold (`web.worker`): `cost_usd` is
    # both, since the caps count both, and `held_usd` the part of it not yet settled. What a
    # page may show as spent is `settled_usd`; what is held is not spent.
    cost_usd: Mapped[float] = mapped_column(Float, default=0.0)
    held_usd: Mapped[float] = mapped_column(Float, default=0.0, server_default="0")
    model_calls: Mapped[int] = mapped_column(Integer, default=0)
    # The two large columns (a long document's result is megabytes of JSON, its page as much
    # HTML) are deferred: reading the row does not load them, the first use of one does (one
    # more query, inside the session). A route that polls or lists a job reads the summary
    # columns below instead. Read them before the session closes, or load them with the row
    # (`sqlalchemy.orm.undefer`): a detached row cannot fetch them.
    result_json: Mapped[dict | None] = mapped_column(JSON, deferred=True)  # without html
    html: Mapped[str | None] = mapped_column(Text, deferred=True)
    # When somebody who can review it first opened the converted file, in the review or the
    # preview; NULL again when a new conversion's result replaces it (`web.states`,
    # "not_checked").
    opened_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    aggregated: Mapped[bool] = mapped_column(Boolean, default=False)  # counted in aggregates
    # The course whose notation the conversion used; a deleted course leaves the job.
    # Named, so the migration can drop it again (SQLite rebuilds the table to do so).
    course_id: Mapped[str | None] = mapped_column(
        ForeignKey("courses.id", ondelete="SET NULL", name="fk_jobs_course_id_courses"),
        index=True,
    )
    # Live progress by stage (`core.types.ProgressEvent` as JSON): content-free.
    progress_json: Mapped[dict | None] = mapped_column(JSON)
    # Bumped by every review write, so a review screen open in an older tab can tell its
    # copy is stale. The server default keeps rows inserted by an older release valid.
    result_version: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    # The identity of the document's output (`web.output.output_changed`): how many changes
    # have reached it, from 1, and when the last one did. Together with the first six
    # characters of the job id they are the version id and date the student file, the job
    # page and the page's head say (`pipeline.assemble.Stamp`). Counted only where something a
    # reader would see changes; a write that leaves the output alone (a share, keeping the
    # document longer) does not count. NULL time: a row from before the column was filled by
    # the migration; one from an older release that inserts a job reads as its finish time.
    output_version: Mapped[int] = mapped_column(Integer, default=1, server_default="1")
    output_changed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # How long the job is kept (`web.retention`): "day" (the default hours), "week" (7
    # days, only its owner sees it) or "dev" (30 days, the developer may look; always
    # with `opt_in_retention`). The clock restarts on activity for "day" and "week".
    retention_mode: Mapped[str] = mapped_column(String(8), default="day", server_default="day")
    # The title the instructor chose for students (`web.titles`), used instead of the one
    # read from the PDF. Document-derived, so deleted with the job.
    title_override: Mapped[str | None] = mapped_column(String(300))
    # A contact line (an email address or web address) the instructor chose for the
    # student file's footer (`web.titles.clean_contact`). Document-derived.
    contact_line: Mapped[str | None] = mapped_column(String(320))
    # The upload form's "Exam or quiz" box: the figure step describes what is shown and
    # never the result (`ConversionOptions.exam_mode`, read by `web.notation.conversion_options`).
    exam_mode: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    # The upload form's "Language of the document": a tag from the control's list
    # (`pipeline.language.LANGUAGE_NAMES`), NULL for "Detect it". It is the document's language,
    # stated (`ConversionOptions.language`, read by `web.notation.conversion_options`).
    language: Mapped[str | None] = mapped_column(String(16))
    # The upload's check found pages that are scanned or handwritten, or could not tell: they are
    # read from a picture of the page (ADR 0007), as in every document, and the job's spend
    # cap allows for it (`web.worker.job_caps`). Until 2026-12-29 it was the upload form's box.
    image_pages: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    # One part of a larger file converted in parts (T3-3, `web.routes.parts`): the id of the
    # waiting file it was cut from (the same for every part, not a foreign key: the waiting
    # file is deleted when its last page has been sent) and the pages it holds ("31-59").
    part_group: Mapped[str | None] = mapped_column(String(32), index=True)
    part_label: Mapped[str | None] = mapped_column(String(64))
    # The sample document (T3-9, `web.sample`): a recorded conversion put in a person's list so
    # they can practise on the review screen before uploading a real file. Outside the quota,
    # the spend and the caps on documents, and outside the usage numbers.
    is_sample: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    # What the documents list needs from `result_json`, kept beside it so the list (polled
    # every few seconds while anything converts) never loads a result's fixes: the decisions
    # still open (a group is one) and the title. Both are set whenever `result_json`
    # is assigned (`_keep_list_facts`); NULL on a row from before they existed, which the
    # list fills in on first sight (`web.documents`). Document-derived: deleted with the job.
    open_decisions: Mapped[int | None] = mapped_column(Integer)
    result_title: Mapped[str | None] = mapped_column(Text)
    # What a finished job's state reads of its result when it has no decision open and no
    # outcome code (`web.states.finished_facts`): so the list, the batch page and the counts
    # name the state without loading the result. Set with the two above when no decision is
    # open; NULL while one is, on a row from before the column and for a result this version
    # cannot read, which `states.load` fills on first sight. Counts, sentences and the language
    # only, never the document's words.
    state_facts: Mapped[dict | None] = mapped_column(JSON)
    # The render version written in `html`'s head (`pipeline.assemble.render_version`), set
    # whenever `html` is assigned (`_keep_html_version`), so "is the page made by an older
    # renderer" and "has a page been made" are answered without loading it. NULL: no page,
    # or a row from before the column, which `has_html` fills in on first sight.
    html_version: Mapped[int | None] = mapped_column(Integer)
    # A review write changes `result_json` at once and the HTML file only when somebody
    # asks for it (download, view, the job page), so a run of review clicks costs one
    # render, not one each (`web.routes.files.current_file`). True: `html` and the checks in
    # `result_json` are from before the last review write.
    html_stale: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    # Which crop each picture inside `html` was made from, by hashes only
    # (`pipeline.figure_images.recorded`), so making the file again takes the pictures that did
    # not change from the file before it. NULL: they are encoded again, once. Deleted with the job.
    pictures: Mapped[dict | None] = mapped_column(JSON, deferred=True)
    # A revised upload (T3-2): the id of the earlier version whose decisions were to be
    # carried over (`web.carry`), not a foreign key (the earlier version may be deleted
    # first), and what happened to them: element ids and counts, never text
    # (`carry.CarryReport.to_json`, with "from_name", the earlier file's name, shown to the
    # owner only). A job converted again that did not keep every decision has one too, with
    # "again". Both document-derived: deleted with the job.
    revises_job_id: Mapped[str | None] = mapped_column(String(32))
    carried_json: Mapped[dict | None] = mapped_column(JSON)
    # "Try again" (T3-1, `web.retry`): how many times the person asked for a stopped or
    # partly converted job to be converted again, and the value of `attempts` when the last
    # one began (a job interrupted `MAX_ATTEMPTS` times since then is failed, as before).
    retries: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    attempts_at_retry: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    # How many times a stopped worker (a deploy) gave this job's running attempt back since the last
    # "Try again": a queued job with a count above 0 was started and put back
    # (`web.states.state_of` reads "restarting"). Capped by `web.worker.GIVE_BACKS_PER_TRY`.
    given_back: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    # A Word or PowerPoint upload (T3-30): the census its preflight counted (what the PDF route
    # did with the file; `web.office_convert.Census.to_json`, counts only). NULL for a PDF.
    office_json: Mapped[dict | None] = mapped_column(JSON)
    # When the owner asked for this document to stop (`POST /jobs/{id}/cancel`). A queued job is
    # stopped by the request itself; a running one is stopped by the worker at its next beat,
    # which ends it with the error code `canceled` (`web.worker.Worker._beat`).
    cancel_requested_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # A finished document converted again because the converter's version moved on (WS10.15,
    # `web.retry`): the `PIPELINE_VERSION` it was last offered and started for (at most once per
    # version), and what the job had spent when that run began. The new run's spend caps count
    # from that spend, so a document that used most of its cap the first time can be read again.
    rerun_version: Mapped[str | None] = mapped_column(String(32))
    cap_base_usd: Mapped[float] = mapped_column(Float, default=0.0, server_default="0")
    cap_base_calls: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    # A finished document converted again keeps its result, crops and file until the new run
    # stores its own. `before_run` is what else the row said of it when the run was asked for
    # (`web.retry.Before`), so a run that ends without a result puts it back (`web.retry.stop`);
    # NULL when no such run is waiting or converting. `unfinished_code` and `unfinished_at` say
    # why and when the last one ended so, until the next begins: the job page's notice.
    before_run: Mapped[dict | None] = mapped_column(JSON)
    unfinished_code: Mapped[str | None] = mapped_column(String(64))  # category, never text
    unfinished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    user: Mapped[User] = relationship(back_populates="jobs")
    blobs: Mapped[list[Blob]] = relationship(
        back_populates="job", cascade="all, delete-orphan", passive_deletes=True
    )
    edits: Mapped[list[ReviewEdit]] = relationship(
        back_populates="job", cascade="all, delete-orphan", passive_deletes=True
    )

    @property
    def settled_usd(self) -> float:
        """What the job has spent: its calls that came back, not what its calls in flight
        hold. It never falls while a job runs, and it is the job's cost when the job ends.
        `held_usd` is the rest of `cost_usd`."""
        return max(0.0, float(self.cost_usd or 0.0) - float(self.held_usd or 0.0))

    def seen(self) -> None:
        """Somebody who can review it has the converted file in front of them (`opened_at`)."""
        if self.opened_at is None and self.status == JobStatus.DONE:
            self.opened_at = utcnow()

    @property
    def file_current(self) -> bool:
        """The stored HTML says what the stored result says, or nobody has decided anything since
        the conversion. A first conversion's file is marked out of date when no page was made
        before it was stored (it is then the conversion's own, without its version line and with
        its pictures only named: `figure_images.filled`), or when something it says, such as the
        title, changed while the page was made (`web.finished_page`). `routes.files.current_file`
        makes it again either way."""
        return not self.html_stale or (self.output_version or 1) == 1

    @property
    def has_html(self) -> bool:
        """A page has been made. Answered from `html_version`; a row from before that column
        is read once and its version stored (the set event)."""
        if self.html_version is not None:
            return True
        if self.html is None:
            return False
        self.html = self.html
        return True


@event.listens_for(Job.result_json, "set")
def _keep_list_facts(target: Job, value: object, _old: object, _initiator: object) -> None:
    """Whenever a result is stored, store the facts the list reads next to it."""
    from readablestem.web import documents, read_results, states

    target.open_decisions, target.result_title = documents.list_facts(
        value,
        getattr(target, "filename", None) or "",
        value.read if isinstance(value, read_results.Stored) else None,
    )
    # Only a result with nothing open has its state read from them; a review click on a
    # document still being decided does not pay for them, and the click that closes the last
    # decision does.
    target.state_facts = None if target.open_decisions else states.finished_facts(value)


@event.listens_for(Job.html, "set")
def _keep_html_version(target: Job, value: object, _old: object, _initiator: object) -> None:
    """Whenever the page is stored, store its render version next to it."""
    from readablestem.pipeline.assemble import render_version

    target.html_version = render_version(value) if isinstance(value, str) else None


# The stored upload of a Word file read from the file itself, a LaTeX file or a project zip has a
# media type that starts with this; its page count is an estimate (`source.intake`).
SOURCE_MEDIA_PREFIX = "application/x-readablestem-"
WORD_SOURCE_MEDIA_TYPE = SOURCE_MEDIA_PREFIX + "docx"


class Blob(Base):
    """Binary content tied to a job: the uploaded PDF and per-element crops (PNG)."""

    __tablename__ = "blobs"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    job_id: Mapped[str] = mapped_column(ForeignKey("jobs.id", ondelete="CASCADE"), index=True)
    kind: Mapped[str] = mapped_column(String(16))  # "upload" | "crop" | "export" | "carry"
    element_id: Mapped[str | None] = mapped_column(String(64))
    media_type: Mapped[str] = mapped_column(String(64))
    content: Mapped[bytes] = mapped_column(LargeBinary)
    # An upload's SHA-256 (hex) where the server wrote it from the bytes `core.structure_move.move`
    # made (`intake.store_job`): the one thing a child is told to skip the move on (`upload_of`).
    # None for every other blob, and for uploads stored before it existed: those are moved again.
    moved_sha256: Mapped[str | None] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    job: Mapped[Job] = relationship(back_populates="blobs")

    __table_args__ = (UniqueConstraint("job_id", "kind", "element_id", name="uq_blob_slot"),)


# Crops read back from the database at once. The driver holds what it fetches and the row made of
# it, and a photographed page's crop is 4 to 8 MB.
CROPS_READ_AT_ONCE = 4


def stored_crops(session: Session, job_id: str) -> Iterator[tuple[str, bytes]]:
    """Each stored picture of a job, `(element id, PNG)`, a few read at a time: all of them can
    be `isolated_convert.MAX_KEPT_BYTES`, and one query for all held them two times more."""
    rows = session.execute(
        select(Blob.element_id, Blob.content)
        .where(Blob.job_id == job_id, Blob.kind == "crop")
        .execution_options(yield_per=CROPS_READ_AT_ONCE)
    )
    for element_id, png in rows:
        if element_id:
            yield element_id, png


def upload_of(session: Session, job_id: str) -> bytes | None:
    """The job's stored upload, or None. Where the server recorded the digest of the bytes
    `structure_move.move` wrote and the stored bytes have it, they come as `structure_move.Moved`:
    a child is told so and does not move them again. Any other bytes come as they are."""
    row = session.execute(
        select(Blob.content, Blob.moved_sha256).where(Blob.job_id == job_id, Blob.kind == "upload")
    ).first()
    if row is None:
        return None
    return structure_move.vouch(bytes(row.content), row.moved_sha256)


class StepRecord(Base):
    """An answer of the model that a job paid for, kept so that no later try pays for it twice
    (T3-1, `web.step_cache`). `input_key` is `models.question.question_key` (the question),
    `element_id` is "q:" and its start, and `fix_json` is the answer with its call record. (Rows a
    release before 2026-12-29 wrote for an element's step, under the element's id, are never read
    again and leave with their job.) Document-derived: deleted with the job."""

    __tablename__ = "step_records"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    job_id: Mapped[str] = mapped_column(ForeignKey("jobs.id", ondelete="CASCADE"), index=True)
    element_id: Mapped[str] = mapped_column(String(64))
    input_key: Mapped[str] = mapped_column(String(64))
    fix_json: Mapped[dict] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    __table_args__ = (UniqueConstraint("job_id", "element_id", name="uq_step_record_slot"),)


class JobCall(Base):
    """One request a job sent to a model, with the page it was about (`core.types.CallFact`,
    kept by `web.step_facts`). Codes, counts, seconds and dollars: no document text and
    nobody's id. The rows of a job are replaced each time it is converted, and deleted
    with it."""

    __tablename__ = "job_calls"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    job_id: Mapped[str] = mapped_column(ForeignKey("jobs.id", ondelete="CASCADE"), index=True)
    seq: Mapped[int] = mapped_column(Integer)  # its place among the job's calls
    step: Mapped[str] = mapped_column(String(32))
    page: Mapped[int | None] = mapped_column(Integer)  # 0-based; NULL: the whole document
    model: Mapped[str] = mapped_column(String(64))
    counted: Mapped[bool] = mapped_column(Boolean)  # in the job's call count
    input_tokens: Mapped[int] = mapped_column(Integer)
    cached_input_tokens: Mapped[int] = mapped_column(Integer)
    cache_creation_input_tokens: Mapped[int] = mapped_column(Integer)
    output_tokens: Mapped[int] = mapped_column(Integer)
    reasoning_tokens: Mapped[int] = mapped_column(Integer)
    cost_usd: Mapped[float] = mapped_column(Float)
    seconds: Mapped[float] = mapped_column(Float)
    attempt: Mapped[int] = mapped_column(Integer)
    is_fallback: Mapped[bool] = mapped_column(Boolean)
    outcome: Mapped[str] = mapped_column(String(32))
    # The part of `cost_usd` charged at the reservation, no usage having come back: a hold,
    # not a cost, so it is totaled apart from settled spend. 0: all of it is measured.
    billed_unseen_usd: Mapped[float] = mapped_column(Float, default=0.0, server_default="0")


class JobStage(Base):
    """The wall time of one stage of a job's last conversion (`core.types.StageFact`). The
    stages of a job do not overlap; `queue_wait` is the time before a worker took it.
    Replaced and deleted like `JobCall`."""

    __tablename__ = "job_stages"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    job_id: Mapped[str] = mapped_column(ForeignKey("jobs.id", ondelete="CASCADE"), index=True)
    seq: Mapped[int] = mapped_column(Integer)  # the order the stages began in
    stage: Mapped[str] = mapped_column(String(32))
    seconds: Mapped[float] = mapped_column(Float)


class JobNotFinished(Base):
    """A step of a job's last conversion that stopped before it had done all of its work
    (`core.types.NotFinished`): the step, the page, why, and how much was done. Codes and
    counts only. Replaced and deleted like `JobCall`."""

    __tablename__ = "job_not_finished"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    job_id: Mapped[str] = mapped_column(ForeignKey("jobs.id", ondelete="CASCADE"), index=True)
    seq: Mapped[int] = mapped_column(Integer)
    step: Mapped[str] = mapped_column(String(32))
    page: Mapped[int | None] = mapped_column(Integer)  # 0-based; NULL: the whole document
    reason: Mapped[str] = mapped_column(String(16))  # a `core.types.NotFinishedReason`
    done: Mapped[int] = mapped_column(Integer)
    total: Mapped[int] = mapped_column(Integer)  # `NotFinished.of`


def db_safe(value: Any) -> Any:
    """`value` with NUL characters removed from every string (keys included).

    Text extracted from a PDF can contain U+0000, which Postgres refuses in text and
    JSON columns. Left in, the result could never be stored.
    """
    if isinstance(value, str):
        return value.replace("\x00", "") if "\x00" in value else value
    if isinstance(value, dict):
        return {db_safe(k): db_safe(v) for k, v in value.items()}
    if isinstance(value, list):
        return [db_safe(v) for v in value]
    return value


class ReviewEdit(Base):
    """A reviewer's decision on one fix. Kept only as long as its job."""

    __tablename__ = "review_edits"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    job_id: Mapped[str] = mapped_column(ForeignKey("jobs.id", ondelete="CASCADE"), index=True)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    element_id: Mapped[str] = mapped_column(String(64))
    action: Mapped[str] = mapped_column(String(16))  # "accept" | "edit" | "reject"
    before: Mapped[dict | None] = mapped_column(JSON)
    after: Mapped[dict | None] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    job: Mapped[Job] = relationship(back_populates="edits")


class JobShare(Base):
    """One document shared with one named person (`web.shares`): the address they must sign
    in with, lower-cased, and what they may do ("view" or "review"). The owner is the only one
    who can add, change or remove a row. There is no expiry of its own: the row goes with the
    document (`ops.retention.delete_jobs`), and a document past its retention time is
    refused to everyone before any share is read (`routes.job_access.job_access`)."""

    __tablename__ = "job_shares"
    __table_args__ = (UniqueConstraint("job_id", "email", name="uq_job_share_person"),)

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    job_id: Mapped[str] = mapped_column(ForeignKey("jobs.id", ondelete="CASCADE"), index=True)
    email: Mapped[str] = mapped_column(String(320), index=True)
    role: Mapped[str] = mapped_column(String(8))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class SpendDay(Base):
    """Global model spend per UTC day. Updated with conditional UPDATEs (see web.spend).

    `open_spent_usd` and `open_held_usd` are the part of `spent_usd` and `held_usd` that
    belongs to jobs of open-tier accounts: the pool `OPEN_TIER_DAILY_SPEND_CAP_USD` limits.
    They are changed by the same statements as the totals, never on their own."""

    __tablename__ = "spend_days"

    day: Mapped[date] = mapped_column(Date, primary_key=True)
    spent_usd: Mapped[float] = mapped_column(Float, default=0.0)
    held_usd: Mapped[float] = mapped_column(Float, default=0.0)
    open_spent_usd: Mapped[float] = mapped_column(Float, default=0.0, server_default="0")
    open_held_usd: Mapped[float] = mapped_column(Float, default=0.0, server_default="0")


class SpendHold(Base):
    """One open reservation of the spend guard (`web.spend`): what a model call holds against
    the day's cap (and the open pool) until it settles. Written in the same transaction as the
    hold on `spend_days`, deleted by the settlement that releases it. It exists so that a hold
    cannot outlive the process that made it: a worker that died leaves rows behind, and the
    worker that comes next releases them (`DbSpendGuard.release_holds`, by job attempt when a
    lease runs out, by age at start-up; a hold with no attempt, one made by a re-read or before
    the column, by age only). `job_id` is a job id but not a foreign key, so
    deleting a job never touches the guard's books. Numbers only."""

    __tablename__ = "spend_holds"

    id: Mapped[str] = mapped_column(String(32), primary_key=True)
    day: Mapped[date] = mapped_column(Date, index=True)
    amount_usd: Mapped[float] = mapped_column(Float)
    in_pool: Mapped[bool] = mapped_column(Boolean, default=False)
    job_id: Mapped[str | None] = mapped_column(String(32), index=True)
    # Which attempt of the job made the hold (the claim's attempt number, the one that fences
    # the result write). A release by job gives back only that attempt's holds, so a dead
    # attempt's cleanup never reaches the holds of the attempt that took the job over. Null:
    # a hold made before this column, or outside an attempt (a re-read); released by age.
    attempt: Mapped[int | None] = mapped_column(Integer)
    # The owner of the job, so the settlement can add the cost to their `quota_days` row. Not a
    # foreign key: a hold must outlive nothing and block nothing, least of all an erasure.
    user_id: Mapped[str | None] = mapped_column(String(32))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, index=True
    )


class DeletedAccount(Base):
    """What an account that was deleted today had used, kept until the day ends so that
    deleting an account and signing up again does not reset the day's limits
    (`web.tombstones`). Keyed by an HMAC of the normalised email address, never the address;
    holds the day's pages and model reads and whether the account took one of the day's
    places for new accounts. Purged after its day (`ops.retention.purge_tombstones`)."""

    __tablename__ = "deleted_accounts"

    email_hash: Mapped[str] = mapped_column(String(64), primary_key=True)
    day: Mapped[date] = mapped_column(Date, primary_key=True, index=True)
    pages: Mapped[int] = mapped_column(Integer, default=0)
    rereads: Mapped[int] = mapped_column(Integer, default=0)
    slot_taken: Mapped[bool] = mapped_column(Boolean, default=False)


class QuotaDay(Base):
    """Pages a user has submitted per UTC day, and the model reads from review they have
    started (`rereads`, counted for every account, limited for open-tier ones: `web.quota`),
    and what their jobs cost that day (`spent_usd`, added by the spend guard when a model call
    settles).
    Deleted with the user; `spend_days` stays the global total."""

    __tablename__ = "quota_days"

    user_id: Mapped[str] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    day: Mapped[date] = mapped_column(Date, primary_key=True)
    pages: Mapped[int] = mapped_column(Integer, default=0)
    rereads: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    spent_usd: Mapped[float] = mapped_column(Float, default=0.0, server_default="0")


class SignupDay(Base):
    """Accounts made by open sign-up per UTC day: a number, nothing about anyone. Added to
    by one conditional UPDATE in the transaction that makes the account
    (`web.quota.try_take_signup`), so `MAX_NEW_ACCOUNTS_PER_DAY` cannot be passed by two
    sign-ups at once. Not given back when an account is deleted: creating and deleting
    accounts must not make room for more."""

    __tablename__ = "signup_days"

    day: Mapped[date] = mapped_column(Date, primary_key=True)
    accounts: Mapped[int] = mapped_column(Integer, default=0)
    # Set by the first refusal of the day, which is the one that logs
    # `signup_cap_reached` (once per day, however many processes see it).
    cap_warned: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())


class OpsHeartbeat(Base):
    """When a scheduled task last finished well: `backup` (the daily dump, verified by a
    restore) and `cron` (the hourly aggregate and purge). `/healthz/ops` reads it and the
    outside check turns a stale one into an email (`web.health.ops_freshness`). A name, a
    time and a short note of counts: no document content."""

    __tablename__ = "ops_heartbeat"

    name: Mapped[str] = mapped_column(String(32), primary_key=True)
    last_ok_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    detail: Mapped[str | None] = mapped_column(Text)


class ErasureLedger(Base):
    """One row per erased account, so a restored backup can have the erasure done again
    (`readablestem ops replay-erasures`). `user_hash` is the SHA-256 of the user id (a random
    128-bit value), so the row says nothing about who the person was. Not deleted with
    anything: that is its purpose."""

    __tablename__ = "erasure_ledger"

    user_hash: Mapped[str] = mapped_column(String(64), primary_key=True)
    erased_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class PendingUpload(Base):
    """A large file kept while the person chooses which of its pages to convert (T3-3,
    `web.pending`). Document content: deleted at `retain_until`, when its last page has been
    sent, by the person, and with the person (`ops.retention`)."""

    __tablename__ = "pending_uploads"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    filename: Mapped[str] = mapped_column(String(255))
    pages: Mapped[int] = mapped_column(Integer)
    size_bytes: Mapped[int] = mapped_column(Integer)
    # The file, up to `MAX_LARGE_UPLOAD_MB`, deferred like `Job.result_json`: listing, checking or
    # deleting a waiting file does not load it. What reads it asks for it with the row
    # (`routes.parts.owned_pending`); a detached row cannot fetch it.
    content: Mapped[bytes] = mapped_column(LargeBinary, deferred=True)
    # The choices made with the upload, applied to every part: the course, exam mode, how
    # long to keep the documents.
    course_id: Mapped[str | None] = mapped_column(
        ForeignKey("courses.id", ondelete="SET NULL", name="fk_pending_uploads_course_id_courses")
    )
    exam_mode: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    language: Mapped[str | None] = mapped_column(String(16))  # as `Job.language`
    # Not written since 2026-12-29, as `scans_json` below: scanned and handwritten pages are always
    # read, so nothing waits for a choice about them. The columns can go in a later migration.
    image_pages: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    retention_mode: Mapped[str] = mapped_column(String(8), default="day", server_default="day")
    # The census of a Word or PowerPoint file made into this PDF (`Job.office_json`), handed to
    # every part cut from it.
    office_json: Mapped[dict | None] = mapped_column(JSON)
    scans_json: Mapped[dict | None] = mapped_column(JSON)
    # The 0-based pages already sent to be converted, so the rest can be chosen later.
    done_pages: Mapped[list] = mapped_column(JSON, default=list)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    retain_until: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)


class UploadResult(Base):
    """What became of each file of an upload of several files (T3-4), kept for a short time
    so the answer is a page that can be opened again (a redirect to
    `GET /app/batch/{id}`) instead of a POST response a refresh would send again. Holds
    file names, so it is document-derived: deleted at `retain_until`, with the person
    (`ops.retention`). `items` is a list of objects (`web.upload_result`)."""

    __tablename__ = "upload_results"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    items: Mapped[list] = mapped_column(JSON, default=list)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    retain_until: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)


class ErrorAggregate(Base):
    """Daily counts by step and category. Written before deletion; never holds text."""

    __tablename__ = "error_aggregates"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    day: Mapped[date] = mapped_column(Date, index=True)
    step: Mapped[str] = mapped_column(String(32))  # "equation" | "figure" | "heading" | "job"
    category: Mapped[str] = mapped_column(String(64))  # e.g. "status:needs_review"
    count: Mapped[int] = mapped_column(Integer, default=0)

    __table_args__ = (UniqueConstraint("day", "step", "category", name="uq_aggregate"),)


class Course(Base):
    """An instructor's course: the home of its notation memory. User content."""

    __tablename__ = "courses"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(200))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    notation: Mapped[list[CourseNotation]] = relationship(
        back_populates="course", cascade="all, delete-orphan", passive_deletes=True
    )


class CourseNotation(Base):
    """One notation entry of a course (`core.types.NotationEntry`). User content.

    `canonical` is `core.notation.canonical_symbol` of `symbol`: one entry per key.
    """

    __tablename__ = "notation_entries"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    course_id: Mapped[str] = mapped_column(ForeignKey("courses.id", ondelete="CASCADE"))
    symbol: Mapped[str] = mapped_column(String(64))
    canonical: Mapped[str] = mapped_column(String(64))
    meaning: Mapped[str] = mapped_column(String(16))  # NotationEntry.meaning
    note: Mapped[str | None] = mapped_column(String(200))
    source: Mapped[str] = mapped_column(String(16))  # "user" | "review" | "document"
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    course: Mapped[Course] = relationship(back_populates="notation")

    __table_args__ = (
        UniqueConstraint("course_id", "canonical", name="uq_notation_course_canonical"),
    )


class CourseGrant(Base):
    """One person's right to read the documents of one course (`web.shares`, WS27.1, behind
    `FEATURE_COURSE_GRANTS`): the address they must sign in with, lower-cased, and what they may
    do ("view" or "review", never more). The course's owner is the only one who can add, change
    or remove a row. A document is covered because its `course_id` is this course, so one added
    later is covered at once and one moved out or whose course is deleted is not. Goes with the
    course (ON DELETE CASCADE, and `notation.delete_course`) and with the person it names
    (`ops.retention.erase_user`)."""

    __tablename__ = "course_grants"
    __table_args__ = (
        UniqueConstraint("course_id", "email", name="uq_course_grant_person"),
        CheckConstraint("role IN ('view', 'review')", name="ck_course_grants_role"),
    )

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    course_id: Mapped[str] = mapped_column(ForeignKey("courses.id", ondelete="CASCADE"), index=True)
    email: Mapped[str] = mapped_column(String(320), index=True)
    role: Mapped[str] = mapped_column(String(8))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class Event(Base):
    """A content-free usage event: who (pseudonymous user id), what (`name`, a code),
    a category `code` and a number `value`, when. `job_ref` is a job id but not a
    foreign key, so a job's events outlive the job (they say nothing about its content).
    Deleted with the user.

    The eight short columns after `value` are filled only on a `decision_outcome` row (what a
    reviewer did, `web.events.add_outcomes`): each holds a code from a closed list that
    `web.events.make` checks, never text, an element id or a page number."""

    __tablename__ = "events"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(32))  # e.g. "download", "feedback"
    job_ref: Mapped[str | None] = mapped_column(String(32))
    code: Mapped[str | None] = mapped_column(String(64))  # category, never text
    value: Mapped[float | None] = mapped_column(Float)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, index=True
    )
    kind: Mapped[str | None] = mapped_column(String(16))
    reason: Mapped[str | None] = mapped_column(String(64))
    outcome: Mapped[str | None] = mapped_column(String(16))
    origin: Mapped[str | None] = mapped_column(String(16))
    source: Mapped[str | None] = mapped_column(String(16))
    mode: Mapped[str | None] = mapped_column(String(16))
    write_mode: Mapped[str | None] = mapped_column(String(16))
    release: Mapped[str | None] = mapped_column(String(40))

    # What `events.outcome_cells` groups by.
    __table_args__ = (Index("ix_events_name_reason_release", "name", "reason", "release"),)


class Report(Base):
    """A problem report to the operator (`web.reports`): where the problem is and what the
    person typed, nothing from the document. Only `kind` "tool" is written so far; the column
    stays so a later kind needs no migration. `job_ref` is a job id but not a foreign key, so
    the report outlives the document (like `events.job_ref`). `item_ref`, `item_kind`, `page`
    and `code` are content-free ids and codes. `text` is what the sender typed (at most
    `reports.MAX_TEXT` characters), plain and shown escaped. Deleted with the sender's account,
    `reports.CLOSED_DAYS` after it is closed and `reports.MAX_DAYS` after it was made
    (`ops.retention`)."""

    __tablename__ = "reports"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    kind: Mapped[str] = mapped_column(String(16), default="tool", server_default="tool")
    from_user_id: Mapped[str] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    job_ref: Mapped[str | None] = mapped_column(String(32))
    item_ref: Mapped[str | None] = mapped_column(String(64))
    item_kind: Mapped[str | None] = mapped_column(String(16))
    page: Mapped[int | None] = mapped_column(Integer)
    code: Mapped[str | None] = mapped_column(String(64))
    pipeline_version: Mapped[str | None] = mapped_column(String(40))
    text: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(8), default="open", server_default="open")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, index=True
    )
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class AuthIdentity(Base):
    """A sign-in identity linked to a user: one per (provider, issuer, subject).

    `provider` is "google" or "microsoft"; `issuer` and `subject` are the ID token's
    `iss` and `sub`; `tenant` the Microsoft directory id (`tid`). `email`, Google only: the
    verified address the identity signed in with; once an address has one, another Google
    `sub` for it is refused. NULL on a Google row: recorded before the address was kept, for a
    user with several addresses; until its account signs in again, a Google `sub` that is not
    one of the user's is refused on all of them (`web.identities.claim_google`). The allowlist
    is still `users.is_allowed`, by email.
    """

    __tablename__ = "auth_identities"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    provider: Mapped[str] = mapped_column(String(16))
    issuer: Mapped[str] = mapped_column(String(255))
    subject: Mapped[str] = mapped_column(String(255))
    tenant: Mapped[str | None] = mapped_column(String(64))
    email: Mapped[str | None] = mapped_column(String(320))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    __table_args__ = (UniqueConstraint("provider", "issuer", "subject", name="uq_auth_identity"),)


class LinkedEmail(Base):
    """Another Google account an admin allowed for one instructor (T3-10).

    Signing in with a verified Google address that is not a user's own, but is linked
    here, signs in the linked user. It adds no person to the allowlist: the user's own
    `is_allowed` decides, on every request, and removing the user ends this too. An address
    belongs to one user at most, and is never also another user's own address
    (`web.linked_emails`).
    """

    __tablename__ = "linked_emails"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    email: Mapped[str] = mapped_column(String(320), unique=True, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class RequestToken(Base):
    """One submitted form, so a repeat of it is answered with what the first one got
    (`web.forms`, the one submit rule). `token` is made from the random value the form was
    drawn with and the fields sent; `route` is the form's key in `web.forms.FORMS`; `outcome`
    the answer: the status, the redirect target and the one-time notices (content-free, like
    every notice), NULL while the request that wrote the row is still finishing. No document
    content.

    Deleted when the person's session ends (sign-out, blocked, removed), with the account,
    and by the hourly purge once older than a session can live. The one row without a user
    is the account deletion's own: it stays until that browser's session would have lapsed,
    so a second click on "Delete my account" lands on the "deleted" notice."""

    __tablename__ = "request_tokens"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    user_id: Mapped[str | None] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    token: Mapped[str] = mapped_column(String(64))
    route: Mapped[str] = mapped_column(String(64))
    outcome: Mapped[dict | None] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, index=True
    )

    __table_args__ = (UniqueConstraint("user_id", "token", name="uq_request_token_user_token"),)


# --------------------------------------------------------------------------- engine


# A text column up to this long holds ids, codes and hashes. The exceptions, a notation entry's
# symbols (64), are never compared or set in a statement: one that did would be kept.
CODE_LENGTH = 64


class StatementCache(LRUCache[Any, Any]):
    """SQLAlchemy's cache of compiled statements, without the ones that hold somebody's text.

    The library keeps the first statement of each form with the values it was sent, for as long
    as the form stays in the cache. So the address in `User.email == email`, or a whole page in
    an UPDATE, stayed in the process after the account or document was deleted. A statement with
    a value of a free-text, JSON or bytes column still runs, but is compiled again each time.
    One written with a named `bindparam`, its value passed beside it, holds nothing and is kept.
    """

    __slots__ = ()

    def __setitem__(self, key: Any, value: Any) -> None:
        if not any(_holds_text(bind) for bind in value.binds.values()):
            super().__setitem__(key, value)


def _holds_text(bind: BindParameter[Any]) -> bool:
    if bind.value is None:
        return False
    if isinstance(bind.type, String):  # Text is one too, with no length
        return bind.type.length is None or bind.type.length > CODE_LENGTH
    return isinstance(bind.type, JSON | LargeBinary)


def make_engine(database_url: str) -> Engine:
    if database_url.startswith("sqlite"):
        if database_url.startswith("sqlite:///") and ":memory:" not in database_url:
            from pathlib import Path

            Path(database_url.removeprefix("sqlite:///")).parent.mkdir(parents=True, exist_ok=True)
        engine = create_engine(
            database_url,
            connect_args={"check_same_thread": False},
            pool_pre_ping=True,
            execution_options={"compiled_cache": StatementCache(500)},
        )

        @event.listens_for(engine, "connect")
        def _sqlite_pragmas(dbapi_conn, _record) -> None:
            cur = dbapi_conn.cursor()
            cur.execute("PRAGMA foreign_keys=ON")
            cur.execute("PRAGMA journal_mode=WAL")
            cur.execute("PRAGMA busy_timeout=5000")
            cur.close()

        # SQLite has no row locks: `with_for_update` is not written, and the driver opens a
        # transaction only at the first write, so two requests could read the same version of a
        # row and both write (one review decision lost). A read that asks for the lock begins
        # the transaction with BEGIN IMMEDIATE instead, which takes the database's write lock
        # (waiting up to busy_timeout): writers that lock a row first run one after the other,
        # as on Postgres. Plain reads still start no transaction, so a page that only reads
        # never waits on a writer.
        @event.listens_for(engine, "before_cursor_execute")
        def _sqlite_row_lock(_conn, cursor, _statement, _params, context, _many) -> None:
            compiled = getattr(context, "compiled", None)
            locks = getattr(getattr(compiled, "statement", None), "_for_update_arg", None)
            if locks is not None and not cursor.connection.in_transaction:
                cursor.execute("BEGIN IMMEDIATE")

        return engine
    # 5 pooled + 5 overflow = at most 10 connections per process. The routes are synchronous
    # (they run in a thread pool), so a burst of requests each hold one while they wait on a
    # query. Railway's Postgres allows 100 connections (default `max_connections`); the one
    # web replica, the cron service for a few seconds an hour and the backup's `psql` stay far
    # under that.
    engine = create_engine(
        database_url,
        pool_pre_ping=True,
        pool_size=5,
        max_overflow=5,
        connect_args=POSTGRES_BOUNDS,
        execution_options={"compiled_cache": StatementCache(500)},
    )

    from psycopg.pq import Format  # loaded with the engine: a server on SQLite does without it

    # The driver asks for every result as text, and Postgres writes a file as text in hex: twice
    # its size, and three times the time to read it. A query that returns a file asks for bytes.
    @event.listens_for(engine, "before_cursor_execute")
    def _files_as_bytes(_conn, cursor, _statement, _params, context, _many) -> None:
        columns = getattr(getattr(context, "compiled", None), "_result_columns", None) or ()
        if any(isinstance(column.type, LargeBinary) for column in columns):
            cursor.format = Format.BINARY

    return engine


# Every wait on Postgres has an end, so a lost connection or a held lock fails the one request
# or job step instead of stopping the worker for good: a connection is given up after 10 s, a
# dead peer (a database restart that left the socket half open) is found by TCP keepalives
# within about a minute, a row lock is waited for 15 s, and a transaction left open and idle
# is ended by the server after 10 minutes. A stalled worker loop is ended by its watchdog
# (`worker.Worker._watch`). No `statement_timeout`: a long report or purge query is allowed.
POSTGRES_BOUNDS: dict[str, object] = {
    "connect_timeout": 10,
    "keepalives_idle": 30,
    "keepalives_interval": 10,
    "keepalives_count": 3,
    "options": "-c lock_timeout=15s -c idle_in_transaction_session_timeout=600s",
}


# `session.info` key under which a session factory says whether course grants count right now
# (`web.shares.role_of`). A factory that says nothing, like the worker's and the commands', has
# no grants in force: the rule fails closed.
COURSE_GRANTS_KEY = "course_grants_in_force"


def make_sessionmaker(
    engine: Engine, *, course_grants: Callable[[], bool] | None = None
) -> sessionmaker[Session]:
    """The session factory. `course_grants` is asked on each access check whether a person's
    course grants count (the app passes its `FEATURE_COURSE_GRANTS` setting, read live)."""
    info = {} if course_grants is None else {COURSE_GRANTS_KEY: course_grants}
    return sessionmaker(engine, expire_on_commit=False, info=info)


def create_all(engine: Engine) -> None:
    """Create tables (dev/tests). Production uses Alembic migrations (migrations/)."""
    Base.metadata.create_all(engine)


@contextmanager
def session_scope(factory: sessionmaker[Session]) -> Generator[Session]:
    session = factory()
    try:
        yield session
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


# How long `write_through` goes on trying: a restart of the database takes seconds.
AWAY_S = 60.0


def write_through[T](
    factory: sessionmaker[Session],
    work: Callable[[Session, bool], T],
    *,
    repeat_unsure: bool = True,
) -> T:
    """`work(session, maybe_saved)` in a transaction of its own, tried again for a minute while the
    database cannot be reached. For what a conversion writes around a model call: a connection
    lost for a second there cost the page, and an answer that was paid for.

    A connection lost in the commit leaves open whether it was saved. The next try is then told
    (`maybe_saved`); with `repeat_unsure=False` there is none, for a write that cannot tell and
    must not be made twice."""
    ends, delay, maybe_saved = time.monotonic() + AWAY_S, 0.5, False
    while True:
        written = False
        try:
            with session_scope(factory) as session:
                result = work(session, maybe_saved)
                written = True
            return result
        except (OperationalError, InterfaceError, SATimeoutError) as exc:
            if time.monotonic() > ends or (written and not repeat_unsure):
                raise
            if delay == 0.5:  # once for each write
                log_exception(logger, "database_write_again", exc)
        maybe_saved = maybe_saved or written
        time.sleep(delay)
        delay = min(2 * delay, 8.0)


@contextmanager
def read_scope(factory: sessionmaker[Session], held: Session | None) -> Generator[Session]:
    """A session for reads of its own. With `held`, the session the caller is working in, it reads
    over that one's connection, and neither writes, commits nor ends anything of `held`'s.

    A request that holds a connection must not ask the pool for a second one: ten such requests
    hold all ten (`make_engine`), and each waits for the others until the pool gives up (30 s),
    with every other page behind them. The objects are read anew, not shared with `held`."""
    if held is None:
        with session_scope(factory) as session:
            yield session
        return
    with Session(held.connection(), join_transaction_mode="rollback_only") as session:
        yield session


# For a query that reads the large columns of every row it returns, or a row handed out of its
# session: `session.get(Job, id, options=LARGE_COLUMNS)`, `select(Job).options(*LARGE_COLUMNS)`.
LARGE_COLUMNS = (undefer(Job.result_json), undefer(Job.html))

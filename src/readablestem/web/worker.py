"""Background worker: claims queued jobs from the database and converts them.

One worker thread runs inside the web process (one replica in production), but the
queue is safe with several workers or instances:

- Claiming is atomic. Postgres: `SELECT ... FOR UPDATE SKIP LOCKED` (two workers never
  wait on, or take, the same row). SQLite: a conditional UPDATE (`... WHERE status =
  'queued'`) whose rowcount says who won. Fresh jobs go before retried ones (fewest
  attempts first); within that people take turns (the owner served least recently first,
  then oldest: `web.fair_queue`), so one person's ten documents never keep another
  person's one waiting behind all of them. A PDF that keeps killing the process cannot jump
  ahead of everyone else's work after each restart. Jobs of someone removed from the
  allowlist are never claimed (removal also stops the ones already queued or running;
  see `web.auth.set_allowed`).
- While less than one model call's worth (`spend.conversion_headroom_usd`; none in offline
  replay) is left under the daily cap, nothing is claimed: queued jobs wait for the next UTC
  day instead of running into a document with every element "not converted". The same for
  the open-tier pool (`OPEN_TIER_DAILY_SPEND_CAP_USD`, `web.spend`) and the jobs of open-tier
  accounts (`web.access`): they wait for the next day while the pool is spent, and the jobs of
  invited people are claimed as before. A job of an open-tier account reserves in the
  pool as well as under the daily cap (`_start_attempt`).
- The conversion runs on its own thread. The worker thread waits for it and extends the
  job's lease (`lease_until`) every `lease_s / 3`. If the process dies, the lease runs
  out and the next worker requeues the job; after `MAX_ATTEMPTS` claims it is failed
  with "lease_expired" instead of retried forever. `Worker.stop` (process shutdown)
  cancels the running attempt, gives its attempt back and ends its lease at once, so another
  instance can requeue the job without waiting for the lease to run out.
- The converter is `web.isolated_convert.convert_isolated`: the conversion runs in a child
  process that this thread's converter call kills when the attempt is cancelled (so a crash,
  an out of memory or a hang in MuPDF fails the job, never the web process; a crash fails it
  at once as "conversion_crashed" or "conversion_oom", with no retry; a child killed from
  outside twice is "conversion_interrupted", offered "Try again"). The conversion thread
  below is that call; model requests, spend reservations, progress and every database write
  stay in this process.
- The finished file is made before the job is done (`_page_ahead`, `web.finished_page`), in
  another child, and stored as current if nothing it says changed meanwhile, so the first
  person to open the document does not wait for it.
- Every job has a time limit (`job_time_limit_s`). Past it the worker stops extending
  the lease, cancels the conversion (which kills the child within a fraction of a second),
  fails the job with "timeout" and moves on to the next job, so one hung document cannot
  hold the only worker thread for ever. A converter that runs in this process (tests, a
  fake) cannot be killed from Python: one stuck inside native code (MuPDF) is abandoned. It
  can no longer spend or store anything, but it keeps its thread until the process
  restarts.
- A conversion is cancelled as soon as this worker no longer owns the job: the user
  deleted it, retention purged it, or another worker requeued it after a lost lease.
  Ownership is checked in the database on every spend reservation (so no further crop
  or text is sent to the model), on every progress callback and on every heartbeat.
  Cancellation raises `JobCancelled` (a `BudgetExceeded`, so the model client and the
  pipeline stop new work the way they do for a spent budget) and the outcome is
  "discarded", not a failure.
- The job caps (`job_caps`: `MAX_USD_PER_JOB` and `MAX_MODEL_CALLS_PER_JOB`, lowered for
  short documents by the per-page allowances) cover the job, not one attempt, and are
  enforced on the job's row: every spend reservation is one conditional UPDATE that adds
  the hold to `jobs.cost_usd` and `jobs.model_calls` only if this attempt still owns the
  job and the totals stay under the caps; settling replaces the hold with the actual
  cost. An attempt that dies mid-call leaves its holds counted (erring on the side of
  spending less, like the daily cap), so a retry never gets more than what is left and
  the job's totals are always current.
- Retention backstop: once an hour the worker loop runs the purge itself
  (`ops.retention.purge_expired`, logged as `purge_done source=worker`). The hourly
  cron (the Railway `cron` service) stays the primary path; this keeps the 24-hour deletion
  promise if it stops (a failed run, a paused service). A backstop run that deletes
  anything logs `purge_backstop_deleted`, which means the scheduler is late.
- Results are stored only if this worker still owns the job (same attempt, still
  running), so a job deleted or requeued meanwhile is never resurrected. If storing
  fails (a database error, after one retry of a transient one) the job is failed with
  "store_failed" rather than left running, which would convert (and pay for) it again.
- Live progress for the job page: the converter's `ProgressEvent`s (stage, done, total,
  counts per kind) are kept per stage and stored on `jobs.progress_json`, throttled
  (`PROGRESS_WRITE_S`), only while this attempt owns the job; a requeued job starts
  again from none.

Failures become `Job.error_code` categories: `LayoutError.code`, "budget_<scope>",
"timeout", "conversion_crashed", "conversion_oom", "conversion_interrupted", "store_failed",
"model_not_configured" or
"internal_error". A finished job
can carry a code too (`result_outcome`): "budget_<scope>" when a spend cap stopped model
work part way (the result is partial), "model_unanswered" when the model service failed for
part of it, "pages_not_converted" when pages (or handwriting on typed pages) were kept as
images. A result with nothing in it fails as "no_content", and one
the upload probe should have refused (every page handwritten or scanned) with
the probe's code ("handwritten", "scanned", ...). Nothing from the document is logged.
"""

from __future__ import annotations

import inspect
import logging
import os
import re
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Any, Protocol

from sqlalchemy import case, delete, select, update
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session, sessionmaker

from readablestem.config import ConfigError, Settings
from readablestem.core.budget import BudgetExceeded, JobBudget, Reservation, SpendGuard
from readablestem.core.types import (
    ConversionOutput,
    DocumentResult,
    NotationEntry,
    ProgressEvent,
    StageFact,
    StepFacts,
    TagFacts,
)
from readablestem.models.base import send_timeout_s
from readablestem.observability.logging import job_log_context
from readablestem.ops import limits
from readablestem.pipeline import page_reader, page_reader_figures, second_look
from readablestem.pipeline import step_facts as pipeline_step_facts
from readablestem.web import (
    access,
    carry_edits,
    carry_snapshot,
    events,
    finished_page,
    office_census,
    outcome,
    provider_health,
    step_facts,
)
from readablestem.web import combine as combine_rules
from readablestem.web import retry as retry_rules
from readablestem.web.carry_snapshot import Earlier
from readablestem.web.database import as_utc, rowcount, utc_today
from readablestem.web.db import (
    Blob,
    Job,
    JobStatus,
    ReviewEdit,
    User,
    session_scope,
    upload_of,
    utcnow,
)
from readablestem.web.fair_queue import claim_order_by
from readablestem.web.isolated_convert import ConversionFailed, convert_isolated, self_check
from readablestem.web.logsafe import log_event, log_exception
from readablestem.web.pdf_probe import IMAGE_PAGE_REFUSALS
from readablestem.web.provider_health import HEALTH
from readablestem.web.quota import give_back_pages
from readablestem.web.spend import DbSpendGuard, conversion_headroom_usd
from readablestem.web.states import CANCELED
from readablestem.web.step_cache import DbStepCache
from readablestem.web.step_cache import forget as forget_steps

if TYPE_CHECKING:
    from readablestem.core.types import ConversionOptions
    from readablestem.models.base import VisionClient
    from readablestem.pipeline.run import ProgressFn, StageProgressFn

logger = logging.getLogger(__name__)

MAX_ATTEMPTS = 3
# How many times a stopped worker may give a job's attempt back before a try (a stop counts
# as a lost attempt after that), so a job that gets its worker stopped every time cannot be
# given back for ever.
GIVE_BACKS_PER_TRY = 3
DEFAULT_LEASE_S = 120.0
# Time limit for one conversion: a base (layout, assembly, a slow start) plus a share per
# page for the model calls, with retries and fallback. Generous for real documents; it is
# there so a hung conversion cannot hold the worker for ever. Not a setting yet; tune it
# here. Measured on 1 vCPU (docs/deploy.md, "Sizing"): 30 dense pages on Claude took 42-51 s
# (1.4-1.7 s a page; 3.6 s a page median and 5.7 at most on OpenAI), so 30 pages get 18
# minutes, 20 times the measurement and 6 times the slowest page rate seen. It was 300 s
# plus 90 s a page (50 minutes for 30 pages), which would hold the only worker that long.
JOB_BASE_S = 180.0
JOB_PER_PAGE_S = 30.0
# After a timeout, how long to wait for the cancelled conversion to wind down before the
# next job starts (PyMuPDF is not thread-safe, so two conversions should not overlap).
TIMEOUT_GRACE_S = 30.0
# One retry of the result write after a transient database error (connection lost,
# database locked) before the job is failed with "store_failed".
STORE_RETRY_DELAY_S = 1.0
# The retention backstop: first run this long after the loop starts, then this often.
PURGE_FIRST_S = 600.0
PURGE_EVERY_S = 3600.0
# How often the watchdog (`Worker._watch`) looks at when the loop last showed life.
WATCH_S = 30.0
DISCARDED = "discarded"
_CODE = re.compile(r"^[a-z][a-z0-9_]{0,47}$")
# Float sums of many small costs drift by ~1e-16; this keeps an exact fit under a cap.
_EPSILON = 1e-9
# Codes a finished (DONE) job can carry; see `result_outcome`.
BUDGET_STOPS = frozenset({"budget_daily", "budget_job_usd", "budget_job_calls"})
SCANNED_PAGES = "scanned_pages"  # before page types: some pages were only scanned images
PAGES_NOT_CONVERTED = "pages_not_converted"
# Live progress is written to the job row at most this often (seconds), apart from a
# stage seen for the first time or just finished (`Worker._stage_progress`). The job page
# polls every 3 s.
PROGRESS_WRITE_S = 2.0


class Converter(Protocol):
    """`pipeline.run.convert_pdf`, or a fake with the same keyword arguments.

    The optional arguments (`options`, `stage_progress`, `concurrency`, `step_cache`,
    `call_observer`, `tag_observer`) are passed
    only when set (`Worker._converter_kwargs`), so a fake without them works in every other case.
    """

    def __call__(
        self,
        pdf_bytes: bytes,
        /,
        *,
        settings: Settings,
        client: VisionClient,
        progress: ProgressFn | None = None,
        options: ConversionOptions | None = None,
        stage_progress: StageProgressFn | None = None,
        concurrency: int = ...,
    ) -> ConversionOutput: ...


ClientFactory = Callable[[Settings, JobBudget], "VisionClient"]


def default_converter() -> Converter:
    """`convert_pdf` run in a child process the worker can kill (`web.isolated_convert`)."""
    return convert_isolated


def default_client_factory(settings: Settings, budget: JobBudget) -> VisionClient:
    """The real model client (WP1), imported only when a job actually runs.

    With FAKE_MODELS=true (dev and test only; `Settings.check_production` refuses it in
    production) the offline client answers instead, still charging `budget`, so the app
    can be tried end to end without an OpenAI key.

    With MODEL_ANSWERS_FILE (dev and test only) the real client sits behind the file of
    recorded answers: a recorded request is answered from it at no cost, any other is asked
    and appended (or, with MODEL_ANSWERS_OFFLINE or past MODEL_ANSWERS_LIVE_USD, refused).
    Conversions and review-screen
    re-reads both come through here, so both are recorded.
    """
    from readablestem import models

    make_vision_client = models.make_vision_client
    client = make_vision_client(settings, budget, fake=settings.fake_models)
    if settings.model_answers_file is None or settings.fake_models:
        return client
    from readablestem.eval.answers import CachedClient

    offline = settings.model_answers_offline
    return CachedClient(
        None if offline else client,
        settings.model_answers_file,
        settings,
        live_limit_usd=settings.model_answers_live_usd,
    )


def error_code_for(exc: BaseException) -> str:
    """Category code for a failed job. Never derived from the exception message."""
    from readablestem.pipeline.layout import LayoutError

    if isinstance(exc, LayoutError):
        code = str(exc.code)
        return code if _CODE.match(code) else "layout_error"
    if isinstance(exc, BudgetExceeded):
        scope = str(exc.scope)
        return f"budget_{scope}" if _CODE.match(scope) else "budget_exceeded"
    if isinstance(exc, ConfigError):  # e.g. no OpenAI key: every job would fail the same way
        return "model_not_configured"
    if isinstance(exc, ConversionFailed):  # the child crashed, ran out of memory or of time
        return exc.code
    return "internal_error"


def result_outcome(result: DocumentResult) -> tuple[JobStatus, str | None]:
    """Status and code for a conversion that returned a result.

    Nothing to convert is a failure: the upload probe's own code when every analysed page
    is certainly handwritten or scanned (`page_type.refusal_code` on the stored page
    types; for a result without them, "scanned" when every page was only a picture of a
    page; not when the image page pass ran, `result.image_pages`: such a PDF was let in to
    be read, and the pages it could not read are kept as images), "no_content" when the
    result has no elements at all. Otherwise the job is done, with a code when it is incomplete:
    the spend cap that stopped model work ("budget_<scope>"), "model_unanswered" when the model
    service failed for part of it, else "pages_not_converted" when pages or handwriting were
    kept as images. A page the probe could not be sure of (a full-page picture with a short
    title, ink not analysed in time) is kept as an image with a decision, never failed.
    """
    from readablestem.pipeline.page_type import KEPT_IMAGE_REASONS, refusal_code

    analysed = {page.page for page in result.stats.per_page}
    image_only = set(result.image_only_pages)
    typed = {t.page for t in result.page_types}
    if result.image_pages is not None:
        pass  # scans were let in and read (ADR 0007): whatever stayed an image is a decision
    elif result.page_types and analysed <= typed:
        refused = refusal_code([t for t in result.page_types if t.page in analysed])
        if refused is not None and refused != "no_content":
            return JobStatus.FAILED, refused
    elif image_only and analysed <= image_only:
        return JobStatus.FAILED, "scanned"
    if not result.elements:
        return JobStatus.FAILED, "no_content"
    if result.stopped_by in BUDGET_STOPS:
        return JobStatus.DONE, result.stopped_by
    parts = {"fixes", "elements", "image_pages", "notices"}
    if outcome.service_stopped(result.model_dump(mode="json", include=parts)):
        return JobStatus.DONE, outcome.MODEL_UNANSWERED
    if any(f.reason in KEPT_IMAGE_REASONS for f in result.fixes):
        return JobStatus.DONE, PAGES_NOT_CONVERTED
    if image_only:  # a result from before page types, without its fixes' reasons
        return JobStatus.DONE, SCANNED_PAGES
    return JobStatus.DONE, None


def job_time_limit_s(page_count: int, settings: Settings) -> float:
    """How long one conversion of `page_count` pages may run before it is stopped. The longest
    one call may take is added for each step that is on whose calls may take minutes (the page
    reader, then its close-ups, then the second look: they follow one another), so that a call
    that hangs costs its own page or figure, never the document."""
    pages = page_count if page_count > 0 else settings.max_pages_per_job
    slow = {
        page_reader: settings.feature_page_reader,
        page_reader_figures: settings.feature_page_reader,
        second_look: settings.feature_second_look,
    }
    calls = sum(
        send_timeout_s(step.TIMEOUT_S, step.MAX_OUTPUT_TOKENS) for step, on in slow.items() if on
    )
    return JOB_BASE_S + calls + JOB_PER_PAGE_S * min(pages, settings.max_pages_per_job)


def job_caps(settings: Settings, page_count: int, image_pages: bool = False) -> tuple[float, int]:
    """(max USD, max model calls) for a whole job of `page_count` pages, all attempts.

    `MAX_USD_PER_JOB` and `MAX_MODEL_CALLS_PER_JOB`, lowered for short documents to the
    per-page allowances times the pages. Without that, one dense page (layout puts no
    limit on figures per page) could use a long document's whole allowance, and a user's
    daily page quota would not bound what they can spend in a day.

    A job that asked for its scanned and handwritten pages to be converted (`Job.image_pages`,
    ADR 0007) reads them with the main model, which costs several times a typed page: its dollar
    cap is `IMAGE_PAGES_USD_PER_PAGE` a page of the document, at most `IMAGE_PAGES_MAX_USD_PER_JOB`,
    when that is more than the ordinary cap. The daily cap and the open-tier pool still bound the
    spend as they do any job's (`_guard_for`).
    """
    pages = page_count if page_count > 0 else settings.max_pages_per_job
    usd = min(settings.max_usd_per_job, pages * settings.max_usd_per_page)
    if settings.image_pages_for(image_pages):
        usd = max(usd, settings.image_pages_estimate(pages))
    return (
        usd,
        min(settings.max_model_calls_per_job, pages * settings.max_model_calls_per_page),
    )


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


def _accepts(function: Callable[..., Any], name: str) -> bool:
    """Whether `function` takes the keyword argument `name` (or any keyword). A callable
    whose signature cannot be read is assumed to take it."""
    try:
        parameters = inspect.signature(function).parameters.values()
    except (TypeError, ValueError):
        return True
    return any(p.name == name or p.kind is inspect.Parameter.VAR_KEYWORD for p in parameters)


class JobCancelled(BudgetExceeded):
    """This worker no longer owns the job (deleted, purged or requeued): stop spending.

    A `BudgetExceeded` with scope "cancelled", so the model client sends nothing and the
    pipeline cancels its queued steps, exactly as when a budget runs out.
    """

    def __init__(self) -> None:
        super().__init__("cancelled", "the document was deleted or taken over by another worker")


@dataclass
class _AttemptBudget(JobBudget):
    """`JobBudget` that also holds every reservation on the job's database row.

    `hold_on_job(amount)` runs first: it adds the hold (and one model call) to the job's
    totals if the job is still this attempt's and stays under its caps, else raises
    `JobCancelled` or `BudgetExceeded`. If the in-memory or the daily cap then refuses,
    `release_on_job(amount)` takes the hold off again. `settle_on_job(delta)` replaces the
    hold with the actual cost.
    """

    hold_on_job: Callable[[float], None] | None = field(default=None, repr=False)
    release_on_job: Callable[[float], None] | None = field(default=None, repr=False)
    # (the call's cost, what it held)
    settle_on_job: Callable[[float, float], None] | None = field(default=None, repr=False)

    def _reserve(self, amount_usd: float) -> Reservation:
        if self.hold_on_job is not None:
            self.hold_on_job(amount_usd)
        try:
            return super()._reserve(amount_usd)
        except BaseException:
            if self.release_on_job is not None:
                self.release_on_job(amount_usd)
            raise

    def settle(self, reservation: Reservation, actual_usd: float) -> None:
        # The job's row first: a call waiting on this settlement (`JobBudget.reserve`) is woken
        # by `super().settle` and must find the row settled.
        if self.settle_on_job is not None:
            self.settle_on_job(max(0.0, actual_usd), reservation.amount_usd)
        super().settle(reservation, actual_usd)


@dataclass(frozen=True)
class Claim:
    job_id: str
    attempt: int
    # When the claim was asked for (`time.monotonic`), the same moment as the job's
    # `started_at`: the job's stages are counted from here, so the claim's own write is
    # inside `start_up`.
    began: float | None = None


@dataclass
class _Attempt:
    """One claim being converted: its budget, the job's caps and spend before it,
    cancellation."""

    claim: Claim
    prior_usd: float
    prior_calls: int
    max_usd: float  # the whole job's caps (every attempt), see `job_caps`
    max_calls: int
    # The spend pool the job's owner draws on (`web.access.spend_pool`): None, or "open".
    pool: str | None = None
    user_id: str | None = None  # the job's owner, whose share of that pool it uses
    budget: JobBudget = field(init=False)
    cancelled: threading.Event = field(default_factory=threading.Event)
    # The finished steps kept for this job (T3-1); None for a converter that takes none.
    step_cache: DbStepCache | None = None
    # When the attempt began and when its conversion ended (`time.monotonic`), and the
    # step facts stored with its result (`Worker._facts`).
    began: float | None = None
    converted: float | None = None
    facts: StepFacts | None = None
    # What reading the file's tags left unsaid, as the conversion last told it (it tells as soon
    # as it knows, so an attempt that fails or is stopped later has it): logged once at the end
    # of the attempt, whatever the end (`Worker.process`).
    tags: TagFacts | None = None
    # The course symbols this attempt's conversion was handed (`_converter_kwargs`), kept with
    # the result (`web.notation.applied_record`). User content: never logged.
    notation: list[NotationEntry] = field(default_factory=list)
    # Whether each region carry-over asks about looks the same in the earlier file and the new
    # one, drawn before the result is stored (`Worker._compare_ahead`), keyed by (page, box).
    compared: dict[tuple[int, carry_edits.Box | None], bool] = field(default_factory=dict)
    # The student file, made before the result is stored (`Worker._page_ahead`), or None.
    page: finished_page.FinishedPage | None = None
    # Where the job page's progress goes, the conversion's and the worker's (`_stage_progress`).
    stage_progress: StageProgressFn | None = None


@dataclass
class _Run:
    """What the conversion thread hands back to the worker thread."""

    output: ConversionOutput | None = None
    error: Exception | None = None


class Worker:
    def __init__(
        self,
        settings: Settings,
        factory: sessionmaker[Session],
        *,
        converter: Converter,
        client_factory: ClientFactory,
        guard: SpendGuard | None = None,
        lease_s: float = DEFAULT_LEASE_S,
        clock: Callable[[], datetime] = utcnow,
        max_job_s: float | None = None,
        timeout_grace_s: float = TIMEOUT_GRACE_S,
        headroom_usd: float | None = None,
        purge: bool = True,
    ) -> None:
        self.settings = settings
        self.factory = factory
        self.converter = converter
        # Where the finished file is made (`_page_ahead`): where the conversion runs.
        self._make_page = (
            finished_page.make_isolated if converter is convert_isolated else finished_page.make
        )
        self.client_factory = client_factory
        self.guard: SpendGuard = guard or DbSpendGuard(
            factory,
            settings.daily_spend_cap_usd,
            open_cap_usd=settings.open_tier_daily_spend_cap_usd,
            open_user_cap_usd=settings.open_tier_user_daily_spend_cap_usd,
        )
        self.lease_s = lease_s
        self.clock = clock
        self.max_job_s = max_job_s  # overrides job_time_limit_s (tests)
        self.timeout_grace_s = timeout_grace_s
        # Less than this left under the daily cap: claim nothing (see the module docstring).
        self.headroom_usd = (
            conversion_headroom_usd(settings) if headroom_usd is None else headroom_usd
        )
        # The dearest reservation any enabled step can hold (steps' own sizes, the optional
        # ones included): what one more concurrent step may need.
        self._largest_usd = limits.largest_reservation_usd(settings)
        self._stop = threading.Event()
        # Set by an upload (`wake`) or by `stop`: ends the idle wait between two polls.
        self._wake = threading.Event()
        self._thread: threading.Thread | None = None
        self._current: _Attempt | None = None
        self._paused = ""  # why no document is claimed just now
        self._next_ask = 0.0  # when a service that is down may be asked again (`provider_closed`)
        # `purge=False`: another slot of the `worker` command runs the retention backstop.
        self._next_purge = time.monotonic() + PURGE_FIRST_S if purge else float("inf")
        # When the loop (or a running conversion's heartbeat) last showed life; /readyz.
        self._seen_at = time.monotonic()
        self._shutdown_thread: threading.Thread | None = None

    # ------------------------------------------------------------------ queue

    def _lease_until(self, now: datetime) -> datetime:
        return now + timedelta(seconds=self.lease_s)

    def requeue_expired(self, now: datetime | None = None) -> tuple[int, int]:
        """Requeue RUNNING jobs whose lease ran out; fail those out of attempts.

        Returns (requeued, failed). The requeue is a conditional UPDATE and the others are
        locked by the read that finds them, so two workers doing this at once cannot
        double-handle a job.
        """
        now = now or self.clock()
        expired = (Job.status == JobStatus.RUNNING, Job.lease_until < now)
        with session_scope(self.factory) as session:
            # The dead attempt is the one the job's counter is at: a claim adds one, and the
            # new attempt does not exist until the requeue below commits.
            gone = {
                row.id: int(row.attempts)
                for row in session.execute(select(Job.id, Job.attempts).where(*expired))
            }
            # Row by row: what each goes back to is its own (`retry.stop`).
            out_of_attempts = session.scalars(
                select(Job)
                .where(*expired, Job.attempts - Job.attempts_at_retry >= MAX_ATTEMPTS)
                .order_by(Job.id)
                .with_for_update()
            ).all()
            for job in out_of_attempts:
                retry_rules.stop(job, "lease_expired", now)
            session.flush()
            failed = len(out_of_attempts)
            requeued = rowcount(
                session.execute(
                    update(Job)
                    .where(*expired, Job.attempts - Job.attempts_at_retry < MAX_ATTEMPTS)
                    .values(
                        status=JobStatus.QUEUED,
                        queued_at=now,
                        lease_until=None,
                        pages_done=0,
                        progress_json=None,
                    )
                    .execution_options(synchronize_session=False)
                )
            )
        if requeued or failed:
            log_event(logger, "leases_expired", logging.WARNING, requeued=requeued, failed=failed)
            # The attempt that held these is dead or overran its lease: its holds go back
            # (a late settlement of one counts its spend and releases nothing more).
            self.release_holds(attempts=gone)
        return requeued, failed

    def pending(self, now: datetime | None = None) -> tuple[bool, bool]:
        """(a job a worker could claim is queued, a running job's lease has run out): one
        read for both, which is all an idle poll costs. The queued test is the one `claim`
        makes (the owner is still on the allowlist)."""
        now = now or self.clock()
        queued = (
            select(Job.id)
            .join(User, User.id == Job.user_id)
            .where(Job.status == JobStatus.QUEUED, User.is_allowed.is_(True))
            .limit(1)
        )
        expired = (
            select(Job.id).where(Job.status == JobStatus.RUNNING, Job.lease_until < now).limit(1)
        )
        with session_scope(self.factory) as session:
            row = session.execute(select(queued.exists(), expired.exists())).one()
        return bool(row[0]), bool(row[1])

    def claim(self, now: datetime | None = None) -> Claim | None:
        """Take the next queued job (`fair_queue`: fewest attempts, then the person served
        least recently, then oldest), or None.

        Only jobs whose owner is still on the allowlist are taken."""
        began = time.monotonic()
        now = now or self.clock()
        claimed = {
            "status": JobStatus.RUNNING,
            "started_at": now,
            "lease_until": self._lease_until(now),
            "attempts": Job.attempts + 1,
            "error_code": None,
            "error_detail": None,
        }
        owners = [User.is_allowed.is_(True)]
        if self.open_pool_closed():  # open-tier jobs wait for the next day; others go on
            owners.append(User.access_tier != access.OPEN)
        elif callable(can_start := getattr(self.guard, "person_can_start", None)):
            owners.append(can_start(self.headroom_usd))  # so do those of one who used their share
        oldest = (
            select(Job.id)
            .join(User, User.id == Job.user_id)
            .where(Job.status == JobStatus.QUEUED, *owners)
            .order_by(*claim_order_by(Job))
            .limit(1)
        )
        for _ in range(5):  # SQLite: lose a race, try the next job
            with session_scope(self.factory) as session:
                postgres = session.get_bind().dialect.name == "postgresql"
                stmt = oldest.with_for_update(skip_locked=True, of=Job) if postgres else oldest
                job_id = session.scalar(stmt)
                if job_id is None:
                    return None
                won = rowcount(
                    session.execute(
                        update(Job)
                        .where(Job.id == job_id, Job.status == JobStatus.QUEUED)
                        .values(**claimed)
                        .execution_options(synchronize_session=False)
                    )
                )
                if won == 1:
                    attempt = session.scalar(select(Job.attempts).where(Job.id == job_id))
                    log_event(logger, "job_claimed", job_id=job_id, attempt=attempt)
                    return Claim(job_id=job_id, attempt=int(attempt or 1), began=began)
        return None

    def budget_closed(self) -> bool:
        """True while not even one model call fits under today's cap."""
        cap_reached = getattr(self.guard, "cap_reached", None)
        if not callable(cap_reached):  # a guard without a snapshot (tests, CLI)
            return False
        return bool(cap_reached(self.headroom_usd))

    def provider_closed(self) -> bool:
        """True while the model service is not answering, or refuses the key or the account
        (`web.provider_health`). Asks it once in `ASK_EVERY_S` whether it is back."""
        if not HEALTH.is_down():
            return False
        if time.monotonic() >= self._next_ask:
            self._next_ask = time.monotonic() + provider_health.ASK_EVERY_S
            try:
                provider_health.ask(self.client_factory, self.settings, self.guard)
            except BudgetExceeded:
                pass  # today's budget is spent: nothing is claimed for that already
            except Exception as exc:
                log_exception(logger, "provider_ask_failed", exc)
                HEALTH.reset()
        return HEALTH.is_down()

    def open_pool_closed(self) -> bool:
        """True while not even one model call fits in the open-tier pool today."""
        cap_reached = getattr(self.guard, "cap_reached", None)
        if not callable(cap_reached) or not _accepts(cap_reached, "pool"):
            return False  # a guard with no pools (tests, CLI)
        return bool(cap_reached(self.headroom_usd, pool=access.POOL_OPEN))

    def _owned(self, claim: Claim):
        """WHERE clause: the job is still running under this claim."""
        return (
            Job.id == claim.job_id,
            Job.status == JobStatus.RUNNING,
            Job.attempts == claim.attempt,
        )

    def extend_lease(self, claim: Claim, *, pages_done: int | None = None) -> bool:
        """Push the lease forward, recording progress. False once this worker no longer
        owns the job."""
        values: dict[str, object] = {"lease_until": self._lease_until(self.clock())}
        if pages_done is not None:
            values["pages_done"] = pages_done
        with session_scope(self.factory) as session:
            return (
                rowcount(
                    session.execute(
                        update(Job)
                        .where(*self._owned(claim))
                        .values(**values)
                        .execution_options(synchronize_session=False)
                    )
                )
                == 1
            )

    # ------------------------------------------------------------------ spend on the job row

    def _hold_on_job(self, attempt: _Attempt, amount_usd: float) -> None:
        """Add one reservation (`amount_usd` and one model call) to the job's totals, or raise.

        One conditional UPDATE: the job must still be running under this attempt, and its
        totals (every attempt's settled spend plus open holds) must stay under the job's
        caps. JobCancelled if the job is no longer ours, BudgetExceeded("job_usd" or
        "job_calls") if a cap would be passed.
        """
        if attempt.cancelled.is_set():
            raise JobCancelled()
        under_caps = [
            Job.cost_usd + amount_usd <= attempt.max_usd + _EPSILON,
            Job.cancel_requested_at.is_(None),  # "Cancel" pressed: no more model calls
            Job.model_calls + 1 <= attempt.max_calls,
        ]
        with session_scope(self.factory) as session:
            won = rowcount(
                session.execute(
                    update(Job)
                    .where(*self._owned(attempt.claim), *under_caps)
                    .values(
                        cost_usd=Job.cost_usd + amount_usd,
                        held_usd=Job.held_usd + amount_usd,
                        model_calls=Job.model_calls + 1,
                    )
                    .execution_options(synchronize_session=False)
                )
            )
            if won == 1:
                return
            row = session.execute(
                select(Job.cost_usd, Job.model_calls, Job.cancel_requested_at).where(
                    *self._owned(attempt.claim)
                )
            ).one_or_none()
        if row is None:
            self._cancel(attempt, "not_owned")
            raise JobCancelled()
        if row.cancel_requested_at is not None:
            self._finish_failed(attempt, CANCELED)
            self._cancel(attempt, "canceled")
            raise JobCancelled()
        if int(row.model_calls or 0) + 1 > attempt.max_calls:
            raise BudgetExceeded("job_calls", f"document call cap {attempt.max_calls} reached")
        raise BudgetExceeded("job_usd", f"document spend cap ${attempt.max_usd:.2f} reached")

    def _adjust_job(
        self, attempt: _Attempt, cost_delta: float, calls_delta: int, held_delta: float = 0.0
    ) -> None:
        """Change the job's totals by a delta (a released hold or a settled call), whoever
        owns the job now: the hold was added to this row. `held_delta` is what leaves the
        row's held part (never below 0: a hold that was already given back). Never raises."""
        if not cost_delta and not calls_delta and not held_delta:
            return
        try:
            with session_scope(self.factory) as session:
                session.execute(
                    update(Job)
                    .where(Job.id == attempt.claim.job_id)
                    .values(
                        cost_usd=Job.cost_usd + cost_delta,
                        held_usd=case(
                            (Job.held_usd + held_delta < 0, 0.0), else_=Job.held_usd + held_delta
                        ),
                        model_calls=Job.model_calls + calls_delta,
                    )
                    .execution_options(synchronize_session=False)
                )
        except Exception as exc:  # the hold stays counted: errs on the side of less spend
            log_exception(logger, "job_spend_update_failed", exc, job_id=attempt.claim.job_id)

    # ------------------------------------------------------------------ one attempt

    def _guard_for(
        self,
        pool: str | None,
        job_id: str | None = None,
        user_id: str | None = None,
        attempt: int | None = None,
    ) -> SpendGuard:
        """The spend guard as attempt `attempt` of job `job_id` of `pool` sees it
        (`DbSpendGuard.scoped`: its holds are in the pool and recorded against the job, the
        attempt and the job's owner `user_id`, whose day's spend the settlements add to); a
        guard with no pools (tests, CLI) is the same for everyone."""
        scoped = getattr(self.guard, "scoped", None)
        return scoped(pool, job_id, user_id, attempt) if callable(scoped) else self.guard

    def release_holds(
        self, *, attempts: dict[str, int] | None = None, older_than_s: float | None = None
    ) -> int:
        """Give back spend holds nobody will settle (`DbSpendGuard.release_holds`): those of
        the job attempts whose lease ran out (job id -> attempt; a later attempt's holds stay;
        a hold with no attempt is not among them), and any older than a job can run. Never
        raises; returns how many were released."""
        release = getattr(self.guard, "release_holds", None)
        if not callable(release):  # a guard with no record of holds (tests, CLI)
            return 0
        try:
            released, dollars = release(attempts=attempts, older_than_s=older_than_s)
        except Exception as exc:  # the holds stay: they err on the side of spending less
            log_exception(logger, "hold_release_failed", exc)
            return 0
        if released:
            log_event(
                logger, "holds_released", logging.WARNING, holds=released, usd=round(dollars, 4)
            )
        return released

    def stale_hold_s(self) -> float:
        """How old a hold must be before it cannot belong to a running call: longer than
        the longest job may run, and than a lease takes to run out."""
        longest = job_time_limit_s(self.settings.max_pages_per_job, self.settings)
        return longest + 2 * self.lease_s + self.timeout_grace_s

    def _start_attempt(
        self,
        claim: Claim,
        prior_usd: float,
        prior_calls: int,
        page_count: int,
        pool: str | None = None,
        image_pages: bool = False,
        user_id: str | None = None,
        base_usd: float = 0.0,
        base_calls: int = 0,
    ) -> _Attempt:
        # The caps count from `base_*`: what the job had spent when a re-run after a new
        # version began (`Job.cap_base_usd`, `web.retry.start`); 0 for any other run.
        max_usd, max_calls = job_caps(self.settings, page_count, image_pages)
        max_usd, max_calls = max_usd + base_usd, max_calls + base_calls
        attempt = _Attempt(
            claim=claim,
            prior_usd=prior_usd,
            prior_calls=prior_calls,
            max_usd=max_usd,
            max_calls=max_calls,
            pool=pool,
            user_id=user_id,
        )
        attempt.budget = _AttemptBudget(
            guard=self._guard_for(pool, claim.job_id, user_id, claim.attempt),
            max_usd=max(0.0, max_usd - prior_usd),
            max_calls=max(0, max_calls - prior_calls),
            hold_on_job=lambda amount: self._hold_on_job(attempt, amount),
            release_on_job=lambda amount: self._adjust_job(attempt, -amount, -1, -amount),
            settle_on_job=lambda actual, held: self._adjust_job(attempt, actual - held, 0, -held),
        )
        return attempt

    def _cancel(self, attempt: _Attempt, reason: str) -> None:
        if not attempt.cancelled.is_set():
            attempt.cancelled.set()
            log_event(logger, "job_cancelled", job_id=attempt.claim.job_id, reason=reason)

    def _beat(self, attempt: _Attempt, *, pages_done: int | None = None) -> None:
        """Extend the lease and record progress; cancel if the job is gone."""
        self._seen_at = time.monotonic()
        try:
            owned = self.extend_lease(attempt.claim, pages_done=pages_done)
        except Exception as exc:  # a missed beat is retried; the lease has slack
            log_exception(logger, "lease_refresh_failed", exc, job_id=attempt.claim.job_id)
            return
        if not owned:
            self._cancel(attempt, "not_owned")
        elif self._cancel_asked(attempt.claim):
            # The owner pressed "Cancel" (`routes.jobs.cancel_job`): end the job as canceled and
            # stop what has not been sent, as for a deleted job. The pages are not returned.
            self._finish_failed(attempt, CANCELED)
            self._cancel(attempt, "canceled")

    def _cancel_asked(self, claim: Claim) -> bool:
        try:
            with session_scope(self.factory) as session:
                return (
                    session.scalar(select(Job.cancel_requested_at).where(*self._owned(claim)))
                    is not None
                )
        except Exception as exc:  # a missed check is made again at the next beat
            log_exception(logger, "cancel_check_failed", exc, job_id=claim.job_id)
            return False

    def _progress(self, attempt: _Attempt) -> ProgressFn:
        """Progress callback. Raising from it aborts `convert_pdf` (queued steps cancelled)."""

        def progress(pages_done: int, pages_total: int) -> None:
            if not attempt.cancelled.is_set():
                self._beat(attempt, pages_done=max(0, min(pages_done, pages_total)))
            if attempt.cancelled.is_set():
                raise JobCancelled()

        return progress

    def _converter_kwargs(self, attempt: _Attempt, limit_s: float | None = None) -> dict[str, Any]:
        """The converter's optional arguments, each passed only when set (`Converter`).

        Content features add theirs here, each in its
        own block: `options` (the job's course notation and what was chosen at upload; with
        none, `convert_pdf` uses the settings alone) and `stage_progress` (live progress by stage).
        """
        kwargs: dict[str, Any] = {}

        # options: the job's course notation and what was chosen at upload; with none,
        # convert_pdf uses the settings alone.
        from readablestem.web import notation

        options = notation.conversion_options(self.factory, self.settings, attempt.claim.job_id)
        if options is not None:
            kwargs["options"] = options
        attempt.notation = list(options.notation) if options is not None else []

        # stage_progress: live progress by stage, stored on the job row for its page
        # (only to a converter that takes it: older fakes and scripts do not).
        attempt.stage_progress = self._stage_progress(attempt)
        if _accepts(self.converter, "stage_progress"):
            kwargs["stage_progress"] = attempt.stage_progress

        # step_cache: the job's finished model steps (T3-1). A try-again asks the model only
        # for what the earlier tries did not finish.
        if _accepts(self.converter, "step_cache"):
            attempt.step_cache = DbStepCache(self.factory, attempt.claim.job_id)
            kwargs["step_cache"] = attempt.step_cache

        # call_observer: how each model request ended, for the status line about the AI
        # service (`web.provider_health`).
        if _accepts(self.converter, "call_observer"):
            kwargs["call_observer"] = HEALTH.record

        # tag_observer: what reading the file's tags left unsaid, kept for the log line of the
        # attempt (`process`).
        if _accepts(self.converter, "tag_observer"):
            kwargs["tag_observer"] = lambda facts: setattr(attempt, "tags", facts)

        # concurrency: `MODEL_CONCURRENCY` steps at once, fewer when what is left of the
        # job's cap or of today's cap could not hold that many reservations.
        if _accepts(self.converter, "concurrency"):
            kwargs["concurrency"] = self._concurrency(attempt)

        # cancelled, limit_s: a converter that runs in a child process (`web.isolated_convert`)
        # kills it as soon as the attempt is cancelled (deleted, taken over, shutdown or past
        # its time limit) and sizes the child's CPU limit from the job's time limit.
        if _accepts(self.converter, "cancelled"):
            kwargs["cancelled"] = attempt.cancelled.is_set
        if limit_s is not None and _accepts(self.converter, "limit_s"):
            kwargs["limit_s"] = limit_s

        # pictures_by_name: the page people get is made here (`_page_ahead`), so the converter's
        # own need not hold its pictures.
        if _accepts(self.converter, "pictures_by_name"):
            kwargs["pictures_by_name"] = True

        return kwargs

    def _concurrency(self, attempt: _Attempt) -> int:
        """Steps this attempt may run at once (`ops.limits.affordable_concurrency`)."""
        from readablestem.ops.limits import affordable_concurrency

        daily_left: float | None = None
        snapshot = getattr(self.guard, "snapshot", None)
        if callable(snapshot):
            try:
                taken = snapshot()
                daily_left = taken.remaining_for(attempt.pool)
                own_left = getattr(self.guard, "left_for_person", None)
                if attempt.pool and attempt.user_id and callable(own_left):
                    own = own_left(attempt.user_id)
                    daily_left = min((x for x in (daily_left, own) if x is not None), default=None)
            except Exception as exc:  # the settings' number is the answer without a snapshot
                log_exception(logger, "concurrency_snapshot_failed", exc)
        return affordable_concurrency(
            self.settings,
            budget_usd=attempt.budget.max_usd,
            daily_left_usd=daily_left,
            largest_usd=self._largest_usd,
        )

    # ------------------------------------------------------------------ live progress

    def _stage_progress(self, attempt: _Attempt) -> StageProgressFn:
        """Receiver for the converter's `ProgressEvent`s (on the conversion thread).

        Keeps the latest event of every stage and stores them on the job as
        `{"stages": {stage: event}}` (`jobs.progress_json`; content-free): a stage seen
        for the first time or just finished at once, anything else at most every
        `PROGRESS_WRITE_S`, so a document with hundreds of equations does not write the
        row hundreds of times. Raises `JobCancelled` once the job is no longer this
        attempt's, which stops the run like the page progress callback does. A failed
        write is logged and skipped: progress is never worth a failed conversion.
        """
        stages: dict[str, dict[str, Any]] = {}
        written = [float("-inf")]

        def stage_progress(event: ProgressEvent) -> None:
            if attempt.cancelled.is_set():
                raise JobCancelled()
            new = event.stage not in stages
            stages[event.stage] = event.model_dump(mode="json")
            finished = event.total > 0 and event.done >= event.total
            now = time.monotonic()
            if not (new or finished) and now - written[0] < PROGRESS_WRITE_S:
                return
            written[0] = now
            try:
                owned = self._write_progress(attempt, {"stages": dict(stages)})
            except Exception as exc:
                log_exception(logger, "progress_write_failed", exc, job_id=attempt.claim.job_id)
                return
            if not owned:
                self._cancel(attempt, "not_owned")
                raise JobCancelled()

        return stage_progress

    def _write_progress(self, attempt: _Attempt, value: dict[str, Any]) -> bool:
        """Store live progress if this attempt still owns the job (False if not)."""
        with session_scope(self.factory) as session:
            return (
                rowcount(
                    session.execute(
                        update(Job)
                        .where(*self._owned(attempt.claim))
                        .values(progress_json=value)
                        .execution_options(synchronize_session=False)
                    )
                )
                == 1
            )

    def _start_conversion(
        self, attempt: _Attempt, pdf: bytes, limit_s: float | None = None
    ) -> tuple[threading.Thread, _Run]:
        run = _Run()

        def target() -> None:
            try:
                # the job's id on every line this conversion logs (and on its pool threads')
                with job_log_context(attempt.claim.job_id):
                    client = self.client_factory(self.settings, attempt.budget)
                    progress = self._progress(attempt)
                    run.output = self.converter(
                        pdf,
                        settings=self.settings,
                        client=client,
                        progress=progress,
                        **self._converter_kwargs(attempt, limit_s),
                    )
            except Exception as exc:  # handed to the worker thread
                run.error = exc

        thread = threading.Thread(target=target, name="readablestem-convert", daemon=True)
        thread.start()
        return thread, run

    def _wait(self, attempt: _Attempt, thread: threading.Thread, limit_s: float) -> bool:
        """Heartbeat until the conversion ends (True) or its time limit passes (False).

        Once the attempt is cancelled the conversion should stop at its next reservation
        or progress call, so it gets only `timeout_grace_s` more."""
        deadline = time.monotonic() + limit_s
        while (remaining := deadline - time.monotonic()) > 0:
            thread.join(timeout=min(self.lease_s / 3, remaining))
            if not thread.is_alive():
                return True
            if attempt.cancelled.is_set():
                deadline = min(deadline, time.monotonic() + self.timeout_grace_s)
            else:
                self._beat(attempt)
        return not thread.is_alive()

    def _time_out(self, attempt: _Attempt, thread: threading.Thread, limit_s: float) -> str:
        job_id = attempt.claim.job_id
        attempt.cancelled.set()  # no more spend; the next progress callback aborts the run
        status = self._finish_failed(attempt, "timeout")
        log_event(logger, "job_timeout", logging.WARNING, job_id=job_id, limit_s=round(limit_s))
        thread.join(timeout=self.timeout_grace_s)
        if thread.is_alive():
            log_event(logger, "conversion_abandoned", logging.ERROR, job_id=job_id)
        return status

    # ------------------------------------------------------------------ processing

    def time_limit_s(self, page_count: int) -> float:
        if self.max_job_s is not None:
            return self.max_job_s
        return job_time_limit_s(page_count, self.settings)

    def process(self, claim: Claim) -> str:
        """Convert one claimed job and store the outcome. Returns the final status
        ("done", "failed") or "discarded" when the job stopped being ours meanwhile."""
        started = claim.began if claim.began is not None else time.monotonic()
        with session_scope(self.factory) as session:
            job = session.execute(
                select(
                    Job.page_count,
                    Job.cost_usd,
                    Job.model_calls,
                    Job.user_id,
                    Job.image_pages,
                    Job.cap_base_usd,
                    Job.cap_base_calls,
                ).where(Job.id == claim.job_id)
            ).one_or_none()
            pool = access.spend_pool(access.tier_of(session, job.user_id)) if job else None
            pdf = upload_of(session, claim.job_id)
        if job is None:  # deleted between claim and start
            log_event(logger, "job_result_discarded", job_id=claim.job_id)
            return DISCARDED
        page_count = int(job.page_count or 0)
        attempt = self._start_attempt(
            claim,
            float(job.cost_usd or 0.0),
            int(job.model_calls or 0),
            page_count,
            pool,
            bool(job.image_pages),
            job.user_id,
            float(job.cap_base_usd or 0.0),
            int(job.cap_base_calls or 0),
        )
        if pdf is None:
            return self._finish_failed(attempt, "upload_missing")
        with session_scope(self.factory) as session:
            # What a dead attempt of this job still held stays in `cost_usd` (it may have been
            # billed) as spend: it is not in flight any more.
            session.execute(
                update(Job)
                .where(Job.id == claim.job_id, Job.held_usd > 0)
                .values(held_usd=0.0)
                .execution_options(synchronize_session=False)
            )
        self._current = attempt
        try:
            return self._convert_and_store(attempt, pdf, page_count, started)
        finally:
            self._current = None
            if attempt.tags is not None:  # one line for the attempt, stored, failed or stopped
                log_event(
                    logger,
                    "job_tags",
                    job_id=claim.job_id,
                    attempt=claim.attempt,  # a retry is told from a duplicate
                    **attempt.tags.model_dump(),
                )
            # Whatever this attempt still holds is over with it (an abandoned conversion
            # thread settles late and its spend still counts). Only this attempt's: when its
            # lease ran out and the job was requeued, a new attempt may already hold its own.
            self.release_holds(attempts={claim.job_id: claim.attempt})

    def _convert_and_store(
        self, attempt: _Attempt, pdf: bytes, page_count: int, started: float
    ) -> str:
        claim = attempt.claim
        limit_s = self.time_limit_s(page_count)
        thread, run = self._start_conversion(attempt, pdf, limit_s)
        finished = self._wait(attempt, thread, limit_s)
        attempt.began, attempt.converted = started, time.monotonic()
        if not finished and not attempt.cancelled.is_set():
            return self._time_out(attempt, thread, limit_s)
        if attempt.cancelled.is_set():  # deleted, purged or requeued: nothing to record
            if not finished:
                log_event(logger, "conversion_abandoned", logging.ERROR, job_id=claim.job_id)
            log_event(logger, "job_result_discarded", job_id=claim.job_id)
            return DISCARDED
        if run.output is None:
            exc = run.error or RuntimeError("conversion ended without a result")
            code = error_code_for(exc)
            log_exception(logger, "job_failed", exc, job_id=claim.job_id, error_code=code)
            detail = exc.detail if isinstance(exc, ConversionFailed) else None
            return self._finish_failed(attempt, code, detail)
        status, code = result_outcome(run.output.result)
        if status == JobStatus.FAILED:
            log_event(logger, "job_failed", job_id=claim.job_id, error_code=code)
            return self._finish_failed(attempt, code or "internal_error")
        if (unfinished := self._cut_short(claim.job_id, run.output.result)) is not None:
            log_event(logger, "job_failed", job_id=claim.job_id, error_code=unfinished)
            return self._finish_failed(attempt, unfinished)
        return self._store(attempt, run.output, time.monotonic() - started)

    def _cut_short(self, job_id: str, result: DocumentResult) -> str | None:
        """Why this run of a document that already has a finished file leaves that file in place
        (`outcome.cut_short`), or None. The steps it finished are kept for the next try."""
        with session_scope(self.factory) as session:
            row = session.execute(
                select(Job.before_run, Job.result_json).where(Job.id == job_id)
            ).one_or_none()
        if row is None or row.before_run is None:
            return None
        return outcome.cut_short(result, row.result_json)

    def _finish_failed(
        self, attempt: _Attempt, code: str, detail: dict[str, Any] | None = None
    ) -> str:
        """End the job's run as failed if this worker still owns it; "discarded" if not. The
        job is then FAILED, or finished again with the file it had before the run (`retry.stop`).
        `detail`: the names that stopped a source (`Job.error_detail`). A file that is only scans
        or handwriting (`IMAGE_PAGE_REFUSALS`) gives its pages back in the same transaction,
        when they were counted today: the upload refuses the same file without counting it when
        its probe can tell in its allowance (`web.quota`). One that has a file keeps its pages
        counted: they paid for that file."""
        with session_scope(self.factory) as session:
            job = session.scalar(select(Job).where(*self._owned(attempt.claim)).with_for_update())
            if job is None:
                return DISCARDED
            job.held_usd = 0.0  # nothing of a stopped job is in flight any more
            if retry_rules.stop(job, code, self.clock(), detail):
                if code in IMAGE_PAGE_REFUSALS:
                    self._give_back_pages(session, job)
                self._end_snapshot(session, job, code)
        return JobStatus.FAILED

    def _end_snapshot(self, session: Session, job: Job, code: str) -> None:
        """A revision that failed in a way no "Try again" is offered for (a file this tool cannot
        convert, or no tries left) will never carry anything onto a version: what was kept of
        the earlier document at its upload is removed. A canceled or retryable one keeps it,
        for "Convert it" and "Try again" read it when the earlier document is gone."""
        if not job.revises_job_id:
            return
        if (
            retry_rules.offer(
                status=JobStatus.FAILED, error_code=code, result_json=None, retries=job.retries or 0
            )
            is None
        ):
            carry_snapshot.drop(session, job.id)

    def _give_back_pages(self, session: Session, job: Job) -> None:
        """The pages of a job the upload could not tell was only scans or handwriting, back on
        the day they were counted (`quota.give_back_pages`): the day of the upload, so a job
        that fails after midnight gives nothing back, as for a canceled one."""
        if utc_today(as_utc(job.created_at)) == utc_today(self.clock()):
            give_back_pages(session, job.user_id, job.page_count, day=utc_today(self.clock()))

    def _store(self, attempt: _Attempt, output: ConversionOutput, seconds: float) -> str:
        job_id = attempt.claim.job_id
        attempt.compared = self._compare_ahead(attempt)
        attempt.page = self._page_ahead(attempt, output)
        self._beat(attempt)  # a Cancel pressed since the last beat ends it here, not as "done"
        try:
            stored = self._write_result_retrying(attempt, output)
        except Exception as exc:
            # Conditional on ownership: a job deleted meanwhile (the usual cause of an
            # IntegrityError here) stays deleted and the result is discarded.
            status = self._finish_failed(attempt, "store_failed")
            if status == JobStatus.FAILED:
                log_exception(logger, "job_store_failed", exc, job_id=job_id)
            else:
                log_event(logger, "job_result_discarded", job_id=job_id)
            return status
        if not stored:
            log_event(logger, "job_result_discarded", job_id=job_id)
            return DISCARDED
        result = output.result
        log_event(
            logger,
            "job_done",
            job_id=job_id,
            outcome=result_outcome(result)[1],
            pages=result.stats.pages,
            fixes=len(result.fixes),
            model_calls=result.stats.model_calls,
            cost_usd=round(result.stats.cost_usd, 6),
            seconds=round(seconds, 2),
        )
        if attempt.facts is not None:
            step_facts.log_job(job_id, result.stats.pages, attempt.facts)
        return JobStatus.DONE

    def _facts(self, attempt: _Attempt, job: Job, output: ConversionOutput) -> StepFacts | None:
        """The conversion's step facts with the worker's own stages around them, or None
        for a conversion that measured nothing (a stand-in converter).

        `queue_wait` is the time from the job's last move into the queue (its upload, a try,
        a stopped worker's job put back) to this claim. `start_up` is the time from
        the claim to the end of the conversion call outside the conversion's own stages:
        the claim's write, starting the process, loading it, and passing the file in and
        the result back. `store` is from the end
        of the conversion to this write."""
        if output.facts is None:
            return None
        before: list[StageFact] = []
        started, queued = as_utc(job.started_at), as_utc(job.queued_at)
        if started is not None and queued is not None:
            waited = (started - queued).total_seconds()
            before.append(StageFact(stage="queue_wait", seconds=round(max(0.0, waited), 4)))
        after: list[StageFact] = []
        if attempt.began is not None and attempt.converted is not None:
            before.append(
                pipeline_step_facts.start_up(output.facts, attempt.converted - attempt.began)
            )
            stored = time.monotonic() - attempt.converted
            after.append(StageFact(stage="store", seconds=round(stored, 4)))
        return output.facts.model_copy(update={"stages": [*before, *output.facts.stages, *after]})

    def _write_result_retrying(self, attempt: _Attempt, output: ConversionOutput) -> bool:
        try:
            return self._write_result(attempt, output)
        except OperationalError as exc:  # transient (connection lost, database locked)
            log_exception(logger, "job_store_retry", exc, job_id=attempt.claim.job_id)
            time.sleep(STORE_RETRY_DELAY_S)
            return self._write_result(attempt, output)

    def _write_result(self, attempt: _Attempt, output: ConversionOutput) -> bool:
        """One transaction: crops, result, html, outcome code, DONE. False if not ours."""
        result = output.result
        _, code = result_outcome(result)
        with session_scope(self.factory) as session:
            job = session.get(Job, attempt.claim.job_id, with_for_update=True)
            if (
                job is None
                or job.status != JobStatus.RUNNING
                or job.attempts != attempt.claim.attempt
            ):
                return False
            self._settle(session, job, attempt, result, output.crops)
            job.opened_at = None  # nobody has seen this one yet
            page = attempt.page
            if page is not None and page.inputs == self._page_inputs(session, job, output.crops):
                # Made from exactly this: stored as `current_file` would store it.
                job.result_json = db_safe(page.result)
                job.html_stale = False
            # Else something it says changed while it was made (a title, the day), or there is no
            # page: what is stored stays marked out of date by `_settle`, and is made again from
            # the stored result on first use, with the pictures the page holds.
            job.html = db_safe(result.html if page is None else page.html)
            job.pictures = None if page is None else page.pictures
            # The row already counts every reservation (`_hold_on_job`). A converter that
            # reports more than went through the budget (a test fake) is counted as well.
            # The steps given back by the cache cost this much when they were first run: it
            # is already on the row, and in the result's totals again.
            cache = attempt.step_cache
            reused_usd = cache.reused_usd if cache is not None else 0.0
            reused_calls = cache.reused_calls if cache is not None else 0
            job.cost_usd = max(
                float(job.cost_usd or 0.0),
                round(attempt.prior_usd + result.stats.cost_usd - reused_usd, 8),
            )
            job.held_usd = 0.0
            job.model_calls = max(
                int(job.model_calls or 0),
                attempt.prior_calls + result.stats.model_calls - reused_calls,
            )
            job.pages_done = job.page_count
            job.status = JobStatus.DONE
            job.error_code = code
            job.before_run = None  # the file from before this run is replaced, in this commit
            attempt.facts = self._facts(attempt, job, output)
            if attempt.facts is not None:
                step_facts.keep(session, job.id, attempt.facts)
            job.finished_at = self.clock()
            job.lease_until = None
            # Finished steps are only kept for a result that "Try again" can still improve.
            if not retry_rules.offer(
                status=JobStatus.DONE,
                error_code=code,
                result_json=job.result_json,
                retries=0,
            ):
                forget_steps(session, job.id)
        if attempt.step_cache is not None:
            attempt.step_cache.log_reuse()
        return True

    def _settle(
        self,
        session: Session,
        job: Job,
        attempt: _Attempt,
        result: DocumentResult,
        crops: dict[str, bytes],
        *,
        ahead: bool = False,
    ) -> None:
        """What the store adds to a conversion, on `result`, `crops` and the job's row: the
        notation record, the crops, the decisions carried from an earlier version, a part's page
        numbers, the Office notices, and the change of its output counted. `ahead`: a look before
        the store, in a session that is thrown away (`_page_ahead`); it writes nothing."""
        from readablestem.web import notation
        from readablestem.web import output as output_rules  # imports the app's deps

        result.notation_applied = notation.applied_record(job, result, attempt.notation)
        # Before its crops are replaced.
        earlier = self._earlier_version(session, job, keep_snapshot=ahead)
        if not ahead:
            session.execute(delete(Blob).where(Blob.job_id == job.id, Blob.kind == "crop"))
            for element_id, png in crops.items():
                session.add(
                    Blob(
                        job_id=job.id,
                        kind="crop",
                        element_id=element_id,
                        media_type="image/png",
                        content=png,
                    )
                )
        if earlier is not None:
            self._carry_decisions(session, job, result, crops, earlier, attempt, ahead=ahead)
        # A part of a longer file: its pages are numbered as in that file.
        combine_rules.number_part_pages(job, result)
        # A Word or PowerPoint upload: what its PDF route left out or kept open (T3-30).
        result.notices = office_census.with_notices(
            result.notices, office_census.parse(job.office_json), result.origin
        )
        job.result_json = db_safe(result.model_dump(mode="json", exclude={"html"}))
        # A job that already had a file (a part tried again, a re-run after a release) has
        # its output changed by this one; the first file is version 1 (WS20.1).
        output_rules.output_changed(
            job, output_rules.RERUN if job.has_html else output_rules.CONVERTED, self.clock()
        )

    # ------------------------------------------------------------------ the finished file

    def _page_ahead(
        self, attempt: _Attempt, output: ConversionOutput
    ) -> finished_page.FinishedPage | None:
        """The student file as the store will want it (`web.finished_page`), made before the
        store's transaction and before the document is called done, so nobody waits for it on the
        first view. The lease is beaten as it goes, often enough that a deleted or canceled job
        ends it within seconds. Never fails the conversion: without a page the first view makes
        it."""
        from readablestem.web import notation

        job_id = attempt.claim.job_id
        beaten = time.monotonic()

        def waiting() -> None:
            nonlocal beaten
            if time.monotonic() - beaten >= min(PROGRESS_WRITE_S, self.lease_s / 3):
                self._beat(attempt)
                beaten = time.monotonic()
            if attempt.cancelled.is_set():
                raise JobCancelled()

        try:
            waiting()
            if attempt.stage_progress is not None:
                attempt.stage_progress(ProgressEvent(stage="finish"))
            # Closed without a commit: what `_settle` changes here is only read.
            with self.factory() as session, session.no_autoflush:
                job = session.get(Job, job_id)
                if job is None:
                    return None
                result, crops = output.result.model_copy(deep=True), dict(output.crops)
                self._settle(session, job, attempt, result, crops, ahead=True)
                inputs = self._page_inputs(session, job, crops, ahead=True)
            return self._make_page(
                inputs,
                notation.conversion_options(self.factory, self.settings, job_id),
                memory_mb=self.settings.conversion_memory_mb,
                waiting=waiting,
            )
        except JobCancelled:
            return None
        except Exception as exc:
            log_exception(logger, "page_ahead_failed", exc, job_id=job_id)
            return None

    def _page_inputs(
        self, session: Session, job: Job, crops: dict[str, bytes], *, ahead: bool = False
    ) -> finished_page.PageInputs:
        """What the file of `job` is made from, once `_settle` has run on it: what
        `routes.jobs._remade` would read of the stored row."""
        from readablestem.web import output as output_rules
        from readablestem.web.views import last_decision

        # A carried decision is recorded with the result: ahead of the store, that is today.
        carried = ahead and any(isinstance(row, ReviewEdit) for row in session.new)
        return finished_page.PageInputs(
            result=job.result_json or {},
            crops=dict(crops),
            title_override=job.title_override,
            contact=job.contact_line,
            filename=job.filename,
            stamp=output_rules.stamp_of(job),
            checked_on=utcnow().date() if carried else last_decision(session, job),
        )

    # ------------------------------------------------------------------ earlier decisions

    def _earlier_version(
        self, session: Session, job: Job, *, keep_snapshot: bool = False
    ) -> Earlier | None:
        """The result whose decisions this one inherits, with its crops, or None.

        A job being tried again inherits from its own earlier result (T3-1: the decisions
        made on a partly converted document survive "Convert the missing parts"). Else the
        earlier version the upload said it revises (T3-2, `web.carry`), if it is still the
        owner's, finished and not past its deletion time. When it is not (deleted, or past
        its time, while this one waited or converted) the snapshot taken at the upload is
        used (`web.carry_snapshot`); it is removed here either way, its use being over, unless
        `keep_snapshot` (a look ahead of the store, `_compare_ahead`)."""
        if (job.retries or job.rerun_version) and job.result_json:
            source, own = job, True
        elif job.revises_job_id:
            source, own = session.get(Job, job.revises_job_id), False
        else:
            return None
        snapshot = None if own else carry_snapshot.peek(session, job.id, remove=not keep_snapshot)
        if (
            source is None
            or source.user_id != job.user_id
            or not source.result_json
            or (not own and source.status != JobStatus.DONE)
            or (retain := as_utc(source.retain_until)) is None
            or retain <= self.clock()
        ):
            return snapshot
        return carry_snapshot.read(session, source, own=own) or snapshot

    def _upload_of(self, session: Session, job_id: str) -> bytes | None:
        return upload_of(session, job_id)

    def _compare_ahead(self, attempt: _Attempt) -> dict[tuple[int, carry_edits.Box | None], bool]:
        """Draw and compare, before the store's transaction, every region carry-over will ask
        about (`carry_edits.regions_compared`), with the lease beaten as it goes: two drawings
        a region for a revised upload, so a long list held the job's row lock for minutes and
        let the lease run out under it. The store looks the answers up and draws only what
        changed meanwhile (`_carry_decisions`). Never fails the conversion: a problem leaves
        the answers to be drawn in the store, as before."""
        answers: dict[tuple[int, carry_edits.Box | None], bool] = {}
        try:
            with session_scope(self.factory) as session:
                job = session.get(Job, attempt.claim.job_id)
                earlier = (
                    None if job is None else self._earlier_version(session, job, keep_snapshot=True)
                )
                if job is None or earlier is None or earlier.own:
                    return answers
                same = self._unchanged(session, job, earlier)
                regions = carry_edits.regions_compared(
                    carry_edits.with_omitted_back(earlier.result)
                )
            beaten = time.monotonic()
            for page, box in regions:
                if attempt.cancelled.is_set():
                    break
                answers[(page, box)] = same(page, box)
                if time.monotonic() - beaten >= self.lease_s / 3:
                    self._beat(attempt)
                    beaten = time.monotonic()
        except Exception as exc:
            log_exception(logger, "carry_compare_failed", exc, job_id=attempt.claim.job_id)
        return answers

    def _unchanged(self, session: Session, job: Job, earlier: Earlier) -> carry_edits.Unchanged:
        """Does a page, or a region of it, look the same in the earlier file and in the new
        one? A try-again is the same file, so yes. Else both are drawn the same way and the
        pictures compared; a file that cannot be read, or a drawing that fails, is "no"."""
        if earlier.own:
            return lambda page, box: True
        new_pdf = self._upload_of(session, job.id)
        if earlier.looks is not None:  # a snapshot: the earlier PDF is not kept with it
            return carry_snapshot.unchanged_after(earlier, new_pdf)
        old_pdf = self._upload_of(session, earlier.source_id)
        if new_pdf is None or old_pdf is None:
            return lambda page, box: False
        if new_pdf == old_pdf:
            return lambda page, box: True
        from readablestem.web import page_images

        def same(page: int, box: tuple[float, float, float, float] | None) -> bool:
            try:
                drawn = [
                    page_images.render_region(
                        pdf,
                        page,
                        zoom=carry_snapshot.COMPARE_ZOOM,
                        max_side=carry_snapshot.COMPARE_MAX_SIDE_PX,
                        clip=box,
                    )
                    for pdf in (old_pdf, new_pdf)
                ]
            except page_images.RenderFailed:
                return False
            return drawn[0] == drawn[1]

        return same

    def _carry_decisions(
        self,
        session: Session,
        job: Job,
        result: DocumentResult,
        crops: dict[str, bytes],
        earlier: Earlier,
        attempt: _Attempt,
        *,
        ahead: bool,
    ) -> None:
        """Put the earlier result's decisions and edits on the new result
        (`carry.carry_decisions`, `carry_edits`). For a
        revised upload, also record a `ReviewEdit` per carried decision and edit and keep
        the report on the job; for a job tried again the decisions already are its own review
        edits, so nothing is recorded. Never fails the conversion: a problem here leaves the
        result as the pipeline made it, with every decision to be made again.

        A result that cannot be made into a file is such a problem. The file made ahead of the
        store proves that it can (`_page_ahead`); without one it is made here, to see."""
        from readablestem.web import carry
        from readablestem.web.review import rerender_job_html

        backup = result.model_copy(deep=True)
        crops_before = dict(crops)
        compared = attempt.compared
        edits = carry_edits.EditsCarried()
        try:
            # The earlier file with its omitted pages back, so what was decided or edited
            # on a page before it was left out is found like anything else.
            old = carry_edits.with_omitted_back(earlier.result)
            drawn: list[carry_edits.Unchanged] = []

            def unchanged(page: int, box: carry_edits.Box | None) -> bool:
                # Drawn ahead (`_compare_ahead`), or now for a region not drawn then.
                if (page, box) in compared:
                    return compared[(page, box)]
                if not drawn:
                    drawn.append(self._unchanged(session, job, earlier))
                return drawn[0](page, box)

            edits = carry_edits.carry_structure(
                old,
                earlier.crops,
                result,
                crops,
                earlier.edits,
                unchanged,
                job_pages=job.page_count or 0,
            )
            crops.update(edits.crops)
            report, changes = carry.carry_decisions(
                old,
                earlier.crops,
                result,
                crops,
                reworded=edits.reworded,
                made=edits.made,
                asked=edits.asked,
            )
            edits.extend(
                carry_edits.carry_omitted(old, result, unchanged, job_pages=job.page_count or 0)
            )
            report.edits = edits.ids
            report.edits_dropped = edits.dropped
            report.edits_not_applied = edits.not_applied
            if (changes or edits.items) and attempt.page is None and not ahead:
                from readablestem.web import notation

                with notation.in_force(self.factory, self.settings, job.id):
                    result.html = rerender_job_html(job, result, crops)
        except Exception as exc:  # the result is as the pipeline made it, with every decision new
            if not ahead:  # the store meets it too, and says it once
                log_exception(logger, "carry_failed", exc, job_id=job.id)
            for name in type(result).model_fields:
                setattr(result, name, getattr(backup, name))
            crops.clear()
            crops.update(crops_before)
            return
        for element_id, png in edits.crops.items():
            session.add(
                Blob(
                    job_id=job.id,
                    kind="crop",
                    element_id=element_id,
                    media_type="image/png",
                    content=png,
                )
            )
        if not earlier.own:
            for change in changes:
                session.add(
                    ReviewEdit(
                        job_id=job.id,
                        user_id=job.user_id,
                        element_id=change.element_id,
                        action=carry.CARRIED_ACTION,
                        before=change.before,
                        after=change.after,
                    )
                )
            for kind, element_id in edits.items:
                # What changed the new result keeps the snapshots a person's own edit keeps, so
                # the next revision reads the edit back (`carry_edits.edit_row`).
                change = edits.changes.get((kind, element_id))
                session.add(
                    ReviewEdit(
                        job_id=job.id,
                        user_id=job.user_id,
                        element_id=element_id,
                        action=carry.CARRIED_ACTION,
                        before=change.before if change else None,
                        after=(change.after if change else {}) | {carry_edits.CARRIED_KEY: kind},
                    )
                )
            job.carried_json = report.to_json() | {"from_name": earlier.name}
        if ahead:
            return
        log_event(
            logger,
            "decisions_carried",
            job_id=job.id,
            source="retry" if earlier.own else "revision",
            carried=len(report.carried),
            changed=len(report.changed) + len(report.suggestion_changed),
            new=len(report.new),
            removed=report.removed,
            edits=len(edits.items),
            edits_dropped=edits.dropped,
        )

    # ------------------------------------------------------------------ loop

    def run_once(self) -> str | None:
        """Requeue expired leases, then claim and process one job. Returns its id.

        Claims nothing while the model service is down (`provider_closed`) or the daily budget
        is spent (`budget_closed`). With nothing queued and no lease run out it does one read and
        returns (`pending`)."""
        now = self.clock()
        queued, expired = self.pending(now)
        if expired:
            queued = self.requeue_expired(now)[0] > 0 or queued
        down = self.provider_closed()  # asked with an empty queue too, so the owner is told
        if not queued:  # an idle poll is this one read: no write, no snapshot, no claim
            return None
        reason = "model_service" if down else "daily_budget" if self.budget_closed() else ""
        if reason != self._paused:
            self._paused = reason
            if reason:
                log_event(logger, "claims_paused", logging.WARNING, reason=reason)
            else:
                log_event(logger, "claims_resumed")
        if reason:
            return None
        claim = self.claim()
        if claim is None:
            return None
        outcome = self.process(claim)
        if outcome in {JobStatus.DONE, JobStatus.FAILED}:  # usage event (web/events.py)
            events.record_finished(self.factory, self.settings, claim.job_id)
        return claim.job_id

    def purge_backstop(self) -> int | None:
        """Run the retention purge if it is due (see the module docstring). Returns the
        jobs deleted, or None when it was not due or failed. Never raises."""
        if time.monotonic() < self._next_purge:
            return None
        self._next_purge = time.monotonic() + PURGE_EVERY_S
        self.release_holds(older_than_s=self.stale_hold_s())
        from readablestem.ops.retention import purge_expired

        try:
            stats = purge_expired(self.factory, self.clock(), source="worker")
        except Exception as exc:
            log_exception(logger, "purge_backstop_failed", exc)
            return None
        if stats.jobs_deleted:
            log_event(
                logger,
                "purge_backstop_deleted",
                logging.WARNING,
                jobs_deleted=stats.jobs_deleted,
            )
        return stats.jobs_deleted

    def _loop(self) -> None:
        while not self._stop.is_set():
            self._seen_at = time.monotonic()
            self.purge_backstop()
            try:
                ran = self.run_once()
            except Exception as exc:  # e.g. database briefly unreachable
                log_exception(logger, "worker_loop_error", exc)
                ran = None
            if ran is None:
                self._wake.wait(self.settings.worker_poll_s)
                self._wake.clear()

    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, name="readablestem-worker", daemon=True)
        self._thread.start()
        log_event(logger, "worker_started")
        if self.settings.env == "prod":
            threading.Thread(target=self._watch, name="readablestem-watchdog", daemon=True).start()
        # Holds left by a process that died (a restart, a crash) are given back now, not at
        # midnight. Those of a job still marked running are released when its lease runs out,
        # by attempt (`release_holds(attempts=...)`), so a hold that has no attempt (made by a
        # 0.5.26 attempt, or by a re-read) is not matched then and waits for its age.
        self.release_holds(older_than_s=self.stale_hold_s())
        # A conversion child that cannot start (a missing library, an unreadable model
        # file) would fail every job as "conversion_unavailable": say so once, now.
        if self.settings.env == "prod" and self.converter is convert_isolated:
            threading.Thread(
                target=self_check, name="readablestem-child-check", daemon=True
            ).start()
        # (Not when conversions run in a child process: it loads its own models, and a copy
        # here would only take memory.)
        if (
            self.settings.env == "prod"
            and self.settings.preload_table_models
            and self.converter is not convert_isolated
        ):
            from readablestem.pipeline import tables

            threading.Thread(
                target=tables.preload, name="readablestem-preload", daemon=True
            ).start()

    def wake(self) -> None:
        """A job was queued: look for it now instead of at the next poll (`worker_poll_s`)."""
        self._wake.set()

    @property
    def alive(self) -> bool:
        """The worker thread is running and has not been told to stop."""
        return self._thread is not None and self._thread.is_alive() and not self._stop.is_set()

    @property
    def draining(self) -> bool:
        """Stop was asked for (SIGTERM or app shutdown): no new job is claimed."""
        return self._stop.is_set()

    def seconds_since_seen(self) -> float:
        """Seconds since the loop last came round or a running conversion last beat. A
        long conversion beats every `lease_s / 3`, so a value past `lease_s` means the
        thread is stuck (a database call that never returns, say)."""
        return time.monotonic() - self._seen_at

    def _watch(self) -> None:
        """End the process when the loop has shown no life for `health.STALLED_AFTER_S` (a
        database call that never returns, say): nothing else would restart it, and the host
        restarts a process that exits. The running job's lease then runs out and it is
        queued again (`requeue_expired`), its finished steps kept. Ends with `stop`."""
        from readablestem.web.health import STALLED_AFTER_S

        while not self._stop.wait(WATCH_S):
            quiet_s = time.monotonic() - self._seen_at
            if quiet_s > STALLED_AFTER_S and not self._stop.is_set():
                log_event(logger, "worker_stalled_exit", logging.CRITICAL, seconds=round(quiet_s))
                logging.shutdown()
                os._exit(1)

    def begin_shutdown(self, timeout: float = 6.0) -> None:
        """Start `stop` on another thread and return at once. Called from the SIGTERM
        handler: the host kills the process a short time after the signal (10 seconds on
        Railway, `drainingSeconds` in .railway/railway.ts; Railway's default is none), so
        the claim loop must stop and the running job's lease must end now, not
        after uvicorn has finished draining connections. Safe to call twice; `stop` is
        idempotent."""
        if self._shutdown_thread is not None:
            return
        self._stop.set()
        self._wake.set()
        self._shutdown_thread = threading.Thread(
            target=self.stop, kwargs={"timeout": timeout}, name="readablestem-shutdown", daemon=True
        )
        self._shutdown_thread.start()

    def stop(self, timeout: float = 10.0) -> None:
        """Stop the loop. A job being converted is cancelled (no more model calls) and its
        lease ended now, so another instance requeues it at once instead of after the
        lease runs out."""
        self._stop.set()
        self._wake.set()
        attempt = self._current
        if attempt is not None:
            self._cancel(attempt, "shutdown")
            try:
                with session_scope(self.factory) as session:
                    session.execute(
                        update(Job)
                        .where(*self._owned(attempt.claim))
                        .values(
                            lease_until=self.clock(),
                            # The attempt was cut short by us, not by the job: it is given back,
                            # or a job met by three deploys would fail (`requeue_expired` counts
                            # `attempts - attempts_at_retry`), and `given_back` says it was
                            # started and put back (the job page reads "restarting"). Only
                            # `GIVE_BACKS_PER_TRY` times: after that the stop counts as a lost
                            # attempt, so a job that makes every worker stop still fails.
                            # `attempts` itself is left alone so each claim keeps its own number
                            # and `_owned` never matches a stopped worker's late write. A crash
                            # never gets here and still counts.
                            attempts_at_retry=Job.attempts_at_retry
                            + case((Job.given_back < GIVE_BACKS_PER_TRY, 1), else_=0),
                            given_back=Job.given_back + 1,
                        )
                        .execution_options(synchronize_session=False)
                    )
            except Exception as exc:  # the lease still runs out on its own
                log_exception(logger, "lease_release_failed", exc, job_id=attempt.claim.job_id)
        if self._thread is not None:
            self._thread.join(timeout=timeout)
        log_event(logger, "worker_stopped")

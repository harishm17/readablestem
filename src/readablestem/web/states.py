"""One job's state, with its words, tone and next step: `state_of` (SW1).

A job's stored facts (its status, error code, retries, open decisions, the outcome codes of
a finished result, the worker's lease) used to be turned into words in a dozen places: the
job page's badge, heading and tab title, the documents list, the batch page, the parts
navigation, the admin queue, the "Try again" box and the review's finish line. One job could
be "Converted", "Finished", "Stopped" and "Waiting" at once, a stopped job said "N decisions
need you", and a job with no tries left still said "use Try again". Every one of those
surfaces now asks `state_of` and prints what it returns; none keeps its own labels, messages
or conditions.

The table (`TABLE`) has one row per key. A row says when it applies (worked out from stored
facts only, in `state_of`), its label, its tone and its next step. Rows that need facts not
stored yet (checks that answer late, the daily reset of pages, the review's page cards) are not
in it; they are added as rows when their facts exist, never as a surface.

Rules the function owns, so no template decides them:

- The decisions sentence is said only for `needs_decisions` (it is that state's message).
- "Keep for 7 days" is offered only for a state with something to keep (`keeps`).
- A stop message mentions "Try again" only when the next step is "Try again": the message and
  the offer come from the same call, which knows the tries left.
- Gap notes ride on a finished job (part of it was not converted) and never hide open
  decisions. A gap with nothing in it (0 of N not converted) is not a gap.
- The word "Converted" is not a state, and "Stopped" is never said of a finished job.

Messages say what happened and what to do, and never quote the document.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Any

from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.orm import Session

from readablestem.core.page_checks import ROWS
from readablestem.core.page_checks import TABLE as CHECK_LINES
from readablestem.core.types import DocumentResult
from readablestem.pipeline import checked, checked_words
from readablestem.pipeline import notices as notice_rules
from readablestem.pipeline.checked import CheckedSummary
from readablestem.web import job_page, strings
from readablestem.web import outcome as words
from readablestem.web.database import as_utc
from readablestem.web.dates import format_day, format_time
from readablestem.web.db import Job, JobStatus, utcnow
from readablestem.web.provider_health import HEALTH

if TYPE_CHECKING:
    from readablestem.config import Settings

# --------------------------------------------------------------------------- the table

# Tones, and the badge class (app.css `status-*`) each one is drawn with. The label always
# says the state in words: the color only repeats it.
WAITING, WORKING, FAILED, NEEDS_YOU, GAPS, DONE, SAMPLE = (
    "waiting",
    "working",
    "failed",
    "needs you",
    "done with gaps",
    "done",
    "sample",
)
BADGES = {
    WAITING: "queued",
    WORKING: "running",
    FAILED: "failed",
    NEEDS_YOU: "decisions",
    GAPS: "partial",
    DONE: "done",
    SAMPLE: "sample",
}

# The groups of the documents list, from the tone, in the order the list and its summary
# line give them: what a person has to act on first.
NEEDS, WORK, READY = "needs", "working", "ready"
GROUPS = {WAITING: WORK, WORKING: WORK, FAILED: NEEDS, NEEDS_YOU: NEEDS, GAPS: READY, DONE: READY}
GROUP_HEADINGS = {NEEDS: "Needs you", WORK: "Working", READY: "Ready"}


@dataclass(frozen=True)
class Row:
    """One row of the table: the label (with `{time}` or `{date}` where the row has one),
    the tone, and whether the job will change by itself no more (`final`)."""

    label: str
    tone: str
    final: bool


TABLE: dict[str, Row] = {
    "waiting": Row("Waiting", WAITING, False),
    "waiting_reset": Row("Waiting until {time}", WAITING, False),
    "converting": Row("Converting", WORKING, False),
    "restarting": Row("Restarting", WORKING, False),
    # The owner pressed "Cancel" on a conversion a worker has begun; it stops at its next step.
    "stopping": Row("Stopping", WORKING, False),
    # Stopped on request (`cancel_job`): the upload is kept, so it can be converted later.
    "canceled": Row("Canceled", WAITING, True),
    "stopped_file": Row("Stopped: this file cannot be converted as it is", FAILED, True),
    "stopped_service": Row("Stopped: not caused by your file", FAILED, True),
    "stopped_no_tries": Row("Stopped", FAILED, True),
    "stopped_limit": Row("Stopped: too large for one conversion", FAILED, True),
    "stopped_unknown": Row("Stopped", FAILED, True),
    "needs_decisions": Row("Needs your decisions", NEEDS_YOU, True),
    # Finished, but the model service or the day's budget stopped before parts of it were read:
    # the owner can have them converted, which comes before any decision about them.
    "not_finished": Row("Not finished", NEEDS_YOU, True),
    # What a reader sees of "needs_decisions": the decisions are the owner's (`views.audience_of`).
    "being_checked": Row("Being checked", NEEDS_YOU, True),
    "partly_converted": Row("Partly converted", GAPS, True),
    "ready": Row("Ready to post", DONE, True),
    # Would be "ready" or "ready_remains", but nobody who can review it has opened its pages or
    # its preview (`jobs.opened_at`): the tool finished, which is not a check.
    "not_checked": Row("Converted, not checked yet", GAPS, True),
    # Finished with no decision open, but some lines hold it until a person has looked
    # (`core.page_checks`, `holds`): the message lists every one. A document already shared
    # stays shared.
    "look_first": Row("Converted: {things} to look at", GAPS, True),
    # Finished with no decision open, but a part is a picture, a page is left out or a
    # structure check failed (or none is stored): "Ready" and what remains (SW7).
    "ready_remains": Row("Ready", GAPS, True),
    # Its stored result holds something this version does not know (the tool was rolled back):
    # the file is served as it was stored, and the review waits for the newer version.
    "newer_version": Row("Converted by a newer version", GAPS, True),
    "sample": Row("Sample", SAMPLE, True),
    "deleted": Row("Deleted on {date}", WAITING, True),
}
# The finished states with no decision open and no gap note: their message is the
# summary's (`pipeline.checked`) and the notices', never a template's.
READY_KEYS = frozenset({"ready", "ready_remains", "look_first", "not_checked"})
# The states that have something to keep, so "Keep for 7 days" is offered (F-316).
KEEPS = READY_KEYS | {"needs_decisions", "not_finished", "partly_converted", "newer_version"}
# Gap notes of parts nobody has read yet, because the service or the day's budget stopped first.
STOPPED_GAPS = frozenset({"service_outage", "stopped_early"})
# Gap notes that converting again cannot close, so the job can still be shared.
FINAL_GAPS = frozenset({"pages_as_pictures", "source_unread"})

# --------------------------------------------------------------------------- stop codes

# The error code of a job its owner stopped (`routes.jobs.cancel_job`, `worker.Worker._beat`).
CANCELED = "canceled"

# Tries a person may ask for on one job (`web.retry`): each costs only what was not
# finished before, but a job that fails the same way four times will not be helped by a fifth.
MAX_RETRIES_PER_JOB = 3

# Stopped by something that is not about the file, and worth trying again.
RETRYABLE_FAILURES = frozenset(c for c, f in words.FAILURES.items() if f.kind == "service")
# Finished jobs that "Convert the missing parts" can complete: stopped early by the day's
# budget (and, read from the result, converted while the model provider was down).
RETRYABLE_STOPS = frozenset({"budget_daily"})
LIMIT_STOPS = frozenset({"budget_job_usd", "budget_job_calls"})

# The words of a stop that can be tried again, said only while it can (F-315).
TRY_AGAIN = "You can use “Try again”: what was already converted is kept."
# The step a conversion stopped in, from its last progress record (F-317).
STEP_WORDS = {
    "layout": "reading the layout of your PDF",
    "pages": "reading the pages",
    "equations": "reading the equations",
    "figures": "describing the figures",
    "tables": "looking at the tables",
    "assemble": "building the HTML file",
    "compare": "comparing the finished pages with the original",
    "checks": "running the structure checks on the HTML file",
}
UNKNOWN_CAUSE = "The tool cannot tell whether your file or the service caused it."

# --------------------------------------------------------------------------- the answer


@dataclass(frozen=True)
class Step:
    """A next step: its words, where it goes, and whether it is a POST form (with the CSRF
    token) rather than a link. `kind` names it for the surfaces that draw it."""

    # "review", "answer", "download", "share", "retry", "missing", "upload", "open", "read_pages"
    kind: str
    label: str
    href: str
    form: bool = False
    explain: str = ""  # what the step will and will not do, said beside a form


@dataclass(frozen=True)
class Gap:
    """A note on a finished job: part of it was not converted. `title` is its short name,
    `text` says what and why, `action` is what can be done about it."""

    # "stopped_early", "too_large", "service_outage", "pages_as_pictures", "source_unread"
    code: str
    title: str
    text: str
    action: Step | None = None


@dataclass(frozen=True)
class State:
    key: str
    label: str
    tone: str
    message: str
    steps: tuple[Step, ...] = ()
    final: bool = True
    gaps: tuple[Gap, ...] = ()
    # The documents list group: from the tone, or for the sample, from the state under it.
    group: str = READY
    tries_left: int = 0
    # "Convert it again with the current version" (`rerun_step`): offered on a finished
    # document made by an older converter, for the owner only.
    rerun: Step | None = None
    # A finished document whose last new conversion did not finish: the notice that says so and
    # that the file is the one from before it, for the owner only. "" for any other.
    unfinished: str = ""

    @property
    def badge(self) -> str:
        return BADGES[self.tone]

    @property
    def primary(self) -> Step | None:
        return self.steps[0] if self.steps else None

    @property
    def keeps(self) -> bool:
        """Something to keep, so "Keep for 7 days" is offered (F-316)."""
        return self.key in KEEPS

    @property
    def asks(self) -> bool:
        """The owner has a question to answer first (`_QUESTIONS`), on the job page."""
        return any(s.kind == "answer" for s in self.steps)

    @property
    def shareable(self) -> bool:
        """Whole enough to give to students: ready (the student page says what is a picture
        or left out, `pipeline.checked`), or partly converted only because pages are kept as
        pictures or a LaTeX source had parts its reader could not read (converting again
        cannot read either); not a job a cap or an outage stopped part way, whose missing
        parts can still be converted."""
        if self.key in READY_KEYS:
            return not self.asks
        return self.key == "partly_converted" and all(g.code in FINAL_GAPS for g in self.gaps)

    @property
    def stopped(self) -> bool:
        return self.tone == FAILED or self.key == "canceled"

    @property
    def working(self) -> bool:
        return self.group == WORK

    @property
    def retry(self) -> Step | None:
        """The "Try again" or "Convert the missing parts" form, if this state offers one."""
        steps = [*self.steps, *(g.action for g in self.gaps if g.action is not None)]
        return next((s for s in steps if s.kind in ("retry", "missing")), None)

    @property
    def read_pages(self) -> Step | None:
        """ "Read the pages" (`read_pages_step`), a gap's action or a stopped job's step."""
        steps = [*self.steps, *(g.action for g in self.gaps if g.action is not None)]
        return next((s for s in steps if s.kind == "read_pages"), None)

    @property
    def task(self) -> str:
        """The heading over a finished job's actions: the task, never the label again (F-415)."""
        return "Review" if any(s.kind == "review" for s in self.steps) else "Download"

    @property
    def download_in_status(self) -> bool:
        """The status box ends with the download button: a finished state that asks the owner
        nothing first (the language and a cut-off file have their question on the page)."""
        return self.key in READY_KEYS | {"partly_converted"} and not self.asks


@dataclass(frozen=True)
class Facts:
    """What `state_of` reads about a job: stored columns, plus the result when a finished
    job has an outcome code or may have been converted during an outage."""

    id: str
    status: str
    error_code: str | None = None
    error_detail: dict[str, Any] | None = None
    result_json: Mapping[str, Any] | None = None
    progress: Mapping[str, Any] | None = None
    retries: int = 0
    attempts: int = 0
    attempts_at_retry: int = 0
    given_back: int = 0
    lease_until: datetime | None = None
    is_sample: bool = False
    opened: bool = False  # somebody who can review it has opened the converted file
    readable: bool = True  # this version can read the stored result
    file_current: bool = True  # its file can be served without that (`Job.file_current`)
    deleted: bool = False
    deleted_on: datetime | None = None
    image_pages: bool = False  # the box "Convert scanned or handwritten pages" was checked
    cancel_requested: bool = False  # the owner asked a running conversion to stop
    rerun_version: str | None = None  # the version a re-run was last started for (WS10.15)
    # Why the last new conversion of this finished document ended without one (`web.retry.stop`)
    unfinished_code: str | None = None

    @classmethod
    def of(cls, job: Job) -> Facts:
        return cls(
            id=job.id,
            status=str(job.status),
            error_code=job.error_code,
            error_detail=job.error_detail,
            # Only a finished job's state reads its result (`gaps_of`): a poll of one that is
            # waiting, converting or stopped does not load it.
            result_json=job.result_json if job.status == JobStatus.DONE else None,
            progress=job.progress_json,
            retries=job.retries or 0,
            attempts=job.attempts or 0,
            attempts_at_retry=job.attempts_at_retry or 0,
            given_back=job.given_back or 0,
            lease_until=job.lease_until,
            is_sample=bool(job.is_sample),
            opened=job.opened_at is not None,
            file_current=job.file_current,
            image_pages=bool(job.image_pages),
            cancel_requested=job.cancel_requested_at is not None,
            rerun_version=job.rerun_version,
            unfinished_code=job.unfinished_code,
        )


@dataclass(frozen=True)
class Context:
    """What is true around the job rather than of it: today's budget is spent, the place in
    the queue (the waiting sentence), the deployment offers to read scanned pages, the time."""

    budget_closed: bool = False
    waiting_line: str = ""
    settings: Settings | None = None
    now: datetime | None = None

    @property
    def image_pages_offered(self) -> bool:
        return self.settings is not None and self.settings.feature_image_pages


@dataclass(frozen=True)
class Counts:
    """The open required decisions of a finished job (a group of repeated headings counted
    once), and what the statement of what was converted, checked and reviewed
    (`pipeline.checked.CheckedSummary`) says of it: `whole`, whether it is ready to post, and
    `remains`, what stands between it and that. `open` is the summary's own count when there
    is one; the documents list passes the stored `jobs.open_decisions` alone for a job with
    decisions open, made by the same function (`core.triage.review_load`). `whole` None: not
    known to be whole (no summary)."""

    open: int = 0
    whole: bool | None = None
    remains: str = ""


def counts_of(summary: CheckedSummary | None) -> Counts:
    """`Counts` from a finished result's summary (`pipeline.checked.of_result`)."""
    if summary is None:
        return Counts()
    return Counts(summary.open_required, summary.ready_to_share, checked_words.remains(summary))


def tries_left(retries: int) -> int:
    return max(0, MAX_RETRIES_PER_JOB - (retries or 0))


def state_of(
    job: Facts,
    counts: Counts | None = None,
    tries: int | None = None,
    viewer: str = "owner",
    context: Context | None = None,
) -> State:
    """The state of a job from its stored facts. `counts` are a finished job's open
    decisions; `tries` the tries left (from `job.retries` when not given); `viewer` is
    "owner", "reviewer" or "reader" (`views.audience_of`: which steps they may take and
    whose words they are told in)."""
    ctx = context or Context()
    counts = counts or Counts()
    left = tries_left(job.retries) if tries is None else max(0, tries)
    if job.deleted:
        return _deleted(job)
    if job.is_sample and job.status == JobStatus.DONE:
        under = _done(job, counts, left, viewer, ctx)
        steps = (Step("open", "Open", f"/jobs/{job.id}"),)
        return _make("sample", under.message, steps, under.gaps, group=under.group)
    if job.status == JobStatus.QUEUED:
        if job.attempts > job.attempts_at_retry or job.given_back:  # started and put back
            return _make("restarting", _restart_message())
        if ctx.budget_closed:
            reset = _next_reset(ctx.now)
            return _make("waiting_reset", words.WAITING_BUDGET, time=format_time(reset))
        if HEALTH.is_down():  # the worker claims nothing until it answers
            return _make("waiting", words.WAITING_SERVICE)
        return _make("waiting", ctx.waiting_line or "Waiting for its turn.")
    if job.status == JobStatus.RUNNING:
        if job.cancel_requested:
            return _make("stopping", "Stopping at the next step. What was not sent will not be.")
        lease = as_utc(job.lease_until)
        if lease is not None and lease < (ctx.now or utcnow()):
            return _make("restarting", _restart_message())
        return _make("converting", job_page.stage_sentence(dict(job.progress or {})))
    if job.status == JobStatus.FAILED:
        return _stopped(job, left, viewer, ctx)
    if not job.readable:
        return _newer_version(job, counts)
    if job.unfinished_code == CANCELED:  # converting what its owner stopped uses no try
        left = max(1, left)
    state = _done(job, counts, left, viewer, ctx)
    if viewer != "owner":
        return state
    again = rerun_step(job) if state.retry is None else None
    return replace(state, rerun=again, unfinished=_unfinished_message(job.unfinished_code))


def _newer_version(job: Facts, counts: Counts) -> State:
    # A draft waits too: the page that asks before one leaves is made from the result.
    takes_file = job.file_current and not counts.open
    return _make(
        "newer_version",
        f"{words.NEWER_VERSION} {words.NEWER_VERSION_FILE}" if takes_file else words.NEWER_VERSION,
        (Step("download", "Download", f"/jobs/{job.id}/download"),) if takes_file else (),
    )


def _unfinished_message(code: str | None) -> str:
    """The notice of a finished document whose last new conversion ended without a result. Its
    cause is said when it was not the file's: a stop message about the file says what to upload
    instead, which is not needed while the earlier file is here."""
    from readablestem.web.views import job_error_message

    if not code:
        return ""
    if code == CANCELED:
        return (
            "You canceled the new conversion of this document. The file from before it is still "
            "here, with your decisions."
        )
    cause = f" {job_error_message(code, with_hint=False)}" if code in RETRYABLE_FAILURES else ""
    return (
        "The new conversion of this document did not finish. The file from before it is still "
        f"here, with your decisions.{cause}"
    )


def _no_more_runs(job: Facts) -> bool:
    """The last new conversion of a finished document failed and no try is left, so another is
    not offered: each one after a failure uses a try (`web.retry.start`)."""
    return job.unfinished_code not in (None, CANCELED) and not tries_left(job.retries)


def _version_key(version: str | None) -> tuple[int, ...] | None:
    """ "0.5.11" as (0, 5, 11); None for a version that is not dotted numbers."""
    parts = (version or "").strip().split(".")
    return tuple(int(p) for p in parts) if parts and all(p.isdecimal() for p in parts) else None


def rerun_step(job: Facts) -> Step | None:
    """The re-run of a finished document made at an older `PIPELINE_VERSION` than the code's
    (WS10.15): a form that puts the same job back in the queue (`web.retry.start`), with a spend
    cap of its own and none of the day's pages. Offered once for each version, and never when
    "Try again" is (a document with parts not converted has that). A re-run that did not finish
    is offered again while a try is left."""
    from readablestem.pipeline.run import PIPELINE_VERSION

    if job.status != JobStatus.DONE or job.deleted or job.is_sample or _no_more_runs(job):
        return None
    if job.rerun_version == PIPELINE_VERSION and not job.unfinished_code:
        return None  # already offered and started for this version
    made = _version_key((job.result_json or {}).get("pipeline_version"))
    now = _version_key(PIPELINE_VERSION)
    if made is None or now is None or made >= now:
        return None
    return Step(
        "rerun",
        "Convert it again",
        f"/jobs/{job.id}/retry",
        form=True,
        explain=(
            "This document was converted before the converter's latest changes. Converting it "
            "again keeps the decisions you made, uses none of your daily pages and has a "
            "spending limit of its own. It can open new decisions. It is offered once for each "
            "version."
        ),
    )


def _make(
    key: str,
    message: str,
    steps: Iterable[Step] = (),
    gaps: Iterable[Gap] = (),
    *,
    group: str | None = None,
    tries: int = 0,
    **fill: str,
) -> State:
    row = TABLE[key]
    return State(
        key=key,
        label=row.label.format(**fill) if fill else row.label,
        tone=row.tone,
        message=message,
        steps=tuple(steps),
        final=row.final,
        gaps=tuple(gaps),
        group=group or GROUPS.get(row.tone, READY),
        tries_left=tries,
    )


def _restart_message() -> str:
    return "The converter was interrupted, and this document is being started again."


def _next_reset(now: datetime | None) -> datetime:
    moment = as_utc(now) or utcnow()
    return (moment + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)


def _deleted(job: Facts) -> State:
    when = as_utc(job.deleted_on)
    upload = Step("upload", "Upload it again", "/app#upload-heading")
    if when is None:  # purged: the date is no longer known
        return State(
            "deleted", "Deleted", WAITING, "This document was deleted.", (upload,), True, (), NEEDS
        )
    return _make(
        "deleted",
        "This document was deleted.",
        (upload,),
        group=NEEDS,
        date=format_day(when, "short"),
    )


# --------------------------------------------------------------------------- stopped


def _retry_step(job: Facts, left: int) -> Step:
    return Step(
        "retry",
        f"Try again ({left} left)",
        f"/jobs/{job.id}/retry",
        form=True,
        explain="Try again puts your document back in the queue. Nothing is counted against "
        "your daily pages, and anything that was already converted is kept.",
    )


def _upload(label: str = "Upload it again") -> Step:
    return Step("upload", label, "/app#upload-heading")


def _stopped(job: Facts, left: int, viewer: str, ctx: Context) -> State:
    from readablestem.web.views import job_error_message, source_stop_message

    code = job.error_code or ""
    owner = viewer == "owner"
    if code == CANCELED:
        return _canceled(job, owner)
    failure = words.FAILURES.get(code)
    kind = failure.kind if failure is not None else None
    if kind == "service":
        cause = job_error_message(code, with_hint=False)
        if left:
            message = job_error_message(code)
            steps = (_retry_step(job, left), _upload()) if owner else ()
            return _make("stopped_service", message, steps, tries=left)
        steps = (_upload("Upload it again as a new document"),) if owner else ()
        return _make("stopped_no_tries", _no_tries(cause, job.retries), steps)
    if kind == "gone":
        steps = (_upload("Upload it again as a new document"),) if owner else ()
        return _make("stopped_no_tries", job_error_message(code), steps)
    if kind == "limit":
        return _make("stopped_limit", job_error_message(code), (_upload(),) if owner else ())
    if kind == "file":
        read = read_pages_step(job, ctx.settings) if owner else None
        message = None
        if ctx.image_pages_offered:
            cost = words.image_pages_cost(ctx.settings) if ctx.settings else ""
            message = words.scans_message(code, cost=cost, read_pages=read is not None)
        message = message or source_stop_message(code, job.error_detail)
        steps = (read, _upload()) if read else (_upload(),) if owner else ()
        return _make("stopped_file", message, steps)
    # An unknown or missing code: say the step it stopped in, and that the cause is not known.
    stage = job_page.current_stage(dict(job.progress or {}))
    parts = [job_error_message(None)]
    if stage in STEP_WORDS:
        parts.append(f"It stopped while {STEP_WORDS[stage]}.")
    parts.append(UNKNOWN_CAUSE)
    if left:
        parts.append(TRY_AGAIN)
        steps = (_retry_step(job, left), _upload()) if owner else ()
        return _make("stopped_unknown", " ".join(parts), steps, tries=left)
    return _make("stopped_unknown", " ".join(parts), (_upload(),) if owner else ())


def _canceled(job: Facts, owner: bool) -> State:
    """Stopped by its owner: the upload is kept, so it can be converted later (no try is used,
    and a conversion that had not begun counted no pages: `retry.start`)."""
    convert = Step(
        "retry",
        "Convert it",
        f"/jobs/{job.id}/retry",
        form=True,
        explain="Converting puts your document back in the queue. It does not use one of the "
        "tries for a document that stopped on its own.",
    )
    message = "You canceled this conversion. Your file is kept, so you can convert it later."
    return _make("canceled", message, (convert, _upload()) if owner else (), group=NEEDS)


def _no_tries(cause: str, retries: int) -> str:
    if not retries:
        return cause
    times = "1 time" if retries == 1 else f"{retries} times"
    return f"{cause} You have already tried this document {times}."


# --------------------------------------------------------------------------- finished


def gaps_of(job: Facts, left: int, viewer: str = "owner", ctx: Context | None = None) -> list[Gap]:
    """The gap notes of a finished job: what of it was not converted, with what to do. A
    gap with nothing in it is not produced (F-319)."""
    code, result = job.error_code, job.result_json
    owner = viewer == "owner"
    missing = (
        Step(
            "missing",
            strings.CONVERT_MISSING_ITEMS,
            f"/jobs/{job.id}/retry",
            form=True,
            explain="Only the items that were not converted are sent again. Nothing is counted "
            "against your daily pages, and your decisions are kept.",
        )
        if left and owner
        else None
    )
    out: list[Gap] = []
    data = dict(result) if result else None
    offered = missing is not None
    if outage := words.outage_message(data, offered=offered):
        out.append(Gap("service_outage", "Service outage", outage, missing))
    if code in RETRYABLE_STOPS and (text := words.budget_message(data, code, offered=offered)):
        out.append(Gap("stopped_early", "Stopped early", text, missing))
    if code in LIMIT_STOPS and (text := words.budget_message(data, code)):
        out.append(Gap("too_large", "Stopped early", text))
    if _keeps_pictures(job) and (text := words.pages_message(data)):
        text, action = _offer(job, data, text, owner, ctx)
        if action is None and missing is not None and words.read_again_pages(data):
            # Pages the job asked to be read that the model did not answer for (ux-instructor
            # row 6): a try asks again for those pages only (`outcome.READ_AGAIN_OUTCOMES`).
            action = replace(
                missing,
                label=READ_AGAIN,
                explain="Only the pages that could not be read are sent again. Nothing is "
                "counted against your daily pages, and your decisions are kept.",
            )
        out.append(Gap("pages_as_pictures", "Pages kept as pictures", text, action))
    if text := words.unread_message(data):
        out.append(Gap(words.SOURCE_UNREAD, "Parts not read", text))
    return out


def _keeps_pictures(job: Facts) -> bool:
    """A finished document that keeps pages as pictures: by its code, or by its result when the
    code says that a stop came first."""
    if job.error_code in words.PAGES_NOT_CONVERTED:
        return True
    return job.error_code == words.MODEL_UNANSWERED and bool(
        words.kept_pages(dict(job.result_json or {}))
    )


# The try that reads again the pages a job asked to be read and could not (`gaps_of`); the
# review card of such pages offers the same form.
READ_AGAIN = "Read the pages again"


def _offer(
    job: Facts, data: dict[str, Any] | None, text: str, owner: bool, ctx: Context | None
) -> tuple[str, Step | None]:
    """The pages note, with the cost of reading them and the way to ask when the deployment
    offers it, the box was not checked and the viewer owns it: the button that reads them
    (`read_pages_step`). The count is `outcome.image_pages_in`."""
    step = read_pages_step(job, ctx.settings if ctx else None) if owner else None
    if step is None:
        return text, None
    assert ctx is not None and ctx.settings is not None
    offer = words.image_pages_offer(words.image_pages_in(data), ctx.settings, listed=True)
    return f"{text} {offer}", step


def read_pages_step(job: Facts, settings: Settings | None) -> Step | None:
    """Reading the scanned and handwritten pages of a document whose box was not checked
    (ux-instructor row 8): a form that puts the same job back in the queue with the box checked
    (`web.retry.read_pages`), from the file it was uploaded with. Offered while the deployment
    offers the box, for a finished document that keeps such pages as pictures, and for one that
    stopped because every page is one (`stopped_for_scans`); once asked, the job has the box
    checked and the offer is gone, unless that run did not finish (`web.retry.stop`). The job
    page, the route and the button read this one rule.

    What it counts follows `web.quota`: a finished document uses none of the day's pages (they
    were counted at the upload, and the file is not uploaded again), as "Convert it again"; one
    that stopped had its pages given back, so they count again, as "Convert it" after a cancel."""
    if settings is None or not settings.feature_image_pages or job.image_pages:
        return None
    if job.deleted or job.is_sample or _no_more_runs(job):
        return None
    if stopped_for_scans(job):
        return Step(
            "read_pages",
            "Read the pages",
            f"/jobs/{job.id}/read-pages",
            form=True,
            explain="Converts this document from the file you uploaded, with its scanned and "
            "handwritten pages read. Its pages count against today's pages, as for an upload.",
        )
    if job.status != JobStatus.DONE or not _keeps_pictures(job):
        return None
    if not words.image_pages_in(dict(job.result_json or {})).possible:
        return None
    return Step(
        "read_pages",
        "Read the pages kept as pictures",
        f"/jobs/{job.id}/read-pages",
        form=True,
        explain="Converts this document again with these pages read. It uses none of your "
        "daily pages, keeps the decisions you made and has a spending limit of its own.",
    )


def stopped_for_scans(job: Facts) -> bool:
    """The conversion stopped because every page is scanned or handwritten (the box was not
    checked): such a job gave its pages back (`worker.Worker._finish_failed`)."""
    return job.status == JobStatus.FAILED and job.error_code in words.IMAGE_PAGE_FAILS


# The lines that hold a document until its owner answers a question on the job page (the language,
# SW20a; a PDF that looks cut off, WS14.5): the words of the step and the heading it goes to. The
# answer takes the line off or sets its review to "none" (`text_pass.set_document_language`,
# `pipeline.notices.continue_cut_off`).
_QUESTIONS = {
    notice_rules.CUT_OFF: ("See the empty pages", "cut-off-heading"),
    **dict.fromkeys(notice_rules.LANGUAGE_CODES, ("Confirm the language", "language-heading")),
}


def _held(result: Mapping[str, Any] | None, owner: bool = True) -> list[str]:
    """The codes of every line of a stored result that holds it (`core.page_checks`, `holds`), the
    questions first. A question is for the owner only. A text notice whose element has the
    decision (`pipeline.notices.text_decisions`) does not hold: that decision is in the
    summary's count, open or made."""
    data = result or {}
    decided = {
        (f.get("element_id"), notice_rules.TEXT_NOTICE_OF[f["reason"]])
        for f in data.get("fixes") or []
        if f.get("reason") in notice_rules.TEXT_NOTICE_OF
    }
    found = {
        n.get("code")
        for n in data.get("notices") or []
        if n.get("review") != "none" and (n.get("element_id"), n.get("code")) not in decided
    }
    held = [r.code for r in ROWS if r.holds and r.code in found]
    asked = [c for c in held if c in _QUESTIONS and owner]
    return asked + [c for c in held if c not in _QUESTIONS]


def _facts_stamp() -> str:
    """The code that makes `finished_facts`: the pipeline and render versions, one of which
    changes with every release that changes a result's summary or its words."""
    from readablestem.pipeline.assemble import RENDER_VERSION
    from readablestem.pipeline.run import PIPELINE_VERSION

    return f"{PIPELINE_VERSION}/{RENDER_VERSION}"


def _facts_current(stored: object) -> bool:
    """`jobs.state_facts` made by this code."""
    return isinstance(stored, dict) and stored.get("by") == _facts_stamp()


def _can_read(result: object) -> bool:
    """This version can read a stored result. One made by this version or an earlier one was
    checked when it was stored; one made by a later version (the tool was rolled back) or by an
    unknown one is checked here."""
    from readablestem.pipeline.run import PIPELINE_VERSION

    version = result.get("pipeline_version") if isinstance(result, dict) else None
    made = _version_key(version) if isinstance(version, str) else None
    now = _version_key(PIPELINE_VERSION)
    if made is not None and now is not None and made <= now:
        return True
    try:
        DocumentResult.model_validate(result)
    except ValidationError:
        return False
    return True


def finished_facts(result: object) -> dict[str, Any] | None:
    """What the state of a finished job with no outcome code reads of its stored result, kept
    in `jobs.state_facts` whenever a result is stored (the `Job.result_json` set event in
    `web.db`): what its summary says (`whole`, `remains`: `counts_of`), the version that made
    it (`rerun_step`) and `plain`, whether none of the result's gap notes or notices has a
    word to add (`gaps_of`, `_held`). A plain result is read by
    `load` from these alone; any other has its result read. `by` names the code that made
    them (`_facts_stamp`): facts made by other code are made again on first sight, so a list
    never shows a sentence or a "Ready to post" that this code would not say. None for a
    result this version cannot read."""
    if not isinstance(result, dict):
        return None
    try:
        counts = counts_of(checked.of_result(DocumentResult.model_validate(result)))
    except ValidationError:
        return None
    version = result.get("pipeline_version")
    return {
        "whole": counts.whole,
        "remains": counts.remains,
        "version": version if isinstance(version, str) else None,
        "by": _facts_stamp(),
        "plain": not (
            words.outage_message(result) or words.unread_message(result) or _held(result)
        ),
    }


def _done(job: Facts, counts: Counts, left: int, viewer: str, ctx: Context | None = None) -> State:
    gaps = gaps_of(job, left, viewer, ctx)
    review = Step("review", "Review", f"/jobs/{job.id}/review")
    download = Step("download", "Download", f"/jobs/{job.id}/download")
    missing = [g for g in gaps if g.code in STOPPED_GAPS and g.action is not None]
    if missing:
        # What was never read is converted first: a decision about it would be made for nothing.
        asks = job_page.open_decisions_line(counts.open, viewer) if counts.open else ""
        assert missing[0].action is not None
        steps = (missing[0].action, review if counts.open else download)
        return _make("not_finished", _said(*(g.text for g in gaps), asks), steps, gaps)
    if counts.open:
        if viewer == "reader":  # a reader gets nothing of it until the owner is done (SW16)
            return _make("being_checked", job_page.OWNER_STILL_CHECKING, (), gaps)
        return _make(
            "needs_decisions", job_page.open_decisions_line(counts.open, viewer), (review,), gaps
        )
    share = Step("share", "Share", f"/jobs/{job.id}#sharing-heading")
    held = _held(job.result_json, owner=viewer == "owner")
    things = list(dict.fromkeys(CHECK_LINES[c].holds for c in held))
    look = ""
    if things:
        which = "this" if len(things) == 1 else "these"
        look = f"Look at {which} before you post it: {'; '.join(things)}."
    if gaps:
        actions = [g.action for g in gaps if g.action is not None]
        steps = (*actions, download) if actions else (download,)
        return _make("partly_converted", _said(*(g.text for g in gaps), look), steps, gaps)
    steps = (download, share) if viewer == "owner" else (download,)
    if things:
        asked = dict.fromkeys(_QUESTIONS[c] for c in held if c in _QUESTIONS)
        answers = [Step("answer", label, f"/jobs/{job.id}#{at}") for label, at in asked]
        return _make(
            "look_first",
            _said(look, counts.remains),
            (*answers, *steps),
            things=checked_words.plural(len(things), "thing"),
        )
    if not job.opened:
        remains = checked_words.READY_ALL if counts.whole else counts.remains
        return _make("not_checked", _said(remains, words.NOT_OPENED), steps)
    if counts.whole:
        return _make("ready", checked_words.READY_ALL, steps)
    # Not known to be whole (no summary), or a part is a picture, a page is left out or a
    # structure check failed: "Ready", and what remains, never "Ready to post".
    return _make("ready_remains", counts.remains, steps)


def _said(*sentences: str) -> str:
    return " ".join(s for s in sentences if s)


# --------------------------------------------------------------------------- loading


# The columns `load` reads; the result only for a finished job that can have a gap note.
_COLUMNS = (
    Job.id,
    Job.status,
    Job.error_code,
    Job.retries,
    Job.attempts,
    Job.attempts_at_retry,
    Job.given_back,
    Job.lease_until,
    Job.is_sample,
    Job.opened_at,
    Job.open_decisions,
    Job.state_facts,
    Job.cancel_requested_at,
)


# One of these changes with every write of a job's result: a decision or an edit, a new run, a
# new title or contact, the page made again.
_WRITES = (Job.result_version, Job.attempts, Job.output_version, Job.html_version, Job.html_stale)


def _drop_late_facts(session: Session, remade: dict[str, tuple[Job, tuple]]) -> None:
    """Store the facts a view made again only on rows that still hold the result they were made
    from: a write that came between has stored its own. The rows stay locked until the view
    ends; one that is being written now is passed over."""
    held = select(Job.id, *_WRITES).where(Job.id.in_(remade)).with_for_update(skip_locked=True)
    same = {row[0]: tuple(row[1:]) for row in session.execute(held)}
    for job_id, (job, read) in remade.items():
        if same.get(job_id) != read:
            session.expire(job)


def _stored_plain(row: Any) -> bool:
    """A finished job whose state needs no result: no outcome code, no decision open, and
    stored facts, made by this code, that say its result has nothing else to word
    (`finished_facts`)."""
    return (
        row.status == JobStatus.DONE
        and not row.error_code
        and not row.open_decisions
        and _facts_current(row.state_facts)
        and bool(row.state_facts.get("plain"))
    )


def load(
    session: Session, job_ids: Iterable[str], *, context: Context | None = None
) -> dict[str, State]:
    """The state of each job, from its columns. A finished job with decisions open needs only
    the stored count. One with no decision open and no outcome code reads the facts stored
    with its result (`finished_facts`), and has its result read only when they say it has a
    gap note or a notice to word; one with an outcome code has its result read, since only
    such a job carries a budget or pages note. A result is read for those words alone: what its
    summary says comes from the stored facts, never from counting every equation again. A
    finished job from before `jobs.open_decisions` or `jobs.state_facts` existed has them filled
    once (the set event, `documents.list_facts`)."""
    ids = list(dict.fromkeys(job_ids))
    if not ids:
        return {}
    rows = session.execute(select(*_COLUMNS).where(Job.id.in_(ids))).all()
    with_result = [
        r.id
        for r in rows
        if r.status == JobStatus.DONE
        and (r.error_code or not r.open_decisions)
        and not _stored_plain(r)
    ]
    results: dict[str, tuple[Any, int | None, bool, Any]] = {}
    remade: dict[str, tuple[Job, tuple]] = {}
    with session.no_autoflush:  # nothing is stored before `_drop_late_facts` has looked
        for job in session.scalars(select(Job).where(Job.id.in_(with_result))):
            # The set event stores the list's facts: for a row from before a column, and for
            # facts another release made. A job with decisions open keeps none, by design, so
            # it is not read again for them on every view.
            if job.open_decisions is None or (
                not job.open_decisions and not _facts_current(job.state_facts)
            ):
                remade[job.id] = (job, tuple(getattr(job, c.key) for c in _WRITES))
                job.result_json = job.result_json
            read = (job.result_json, job.open_decisions, job.file_current, job.state_facts)
            results[job.id] = read
        if remade:
            _drop_late_facts(session, remade)
    out: dict[str, State] = {}
    for r in rows:
        unread = (None, r.open_decisions, True, r.state_facts)
        result, opened, current, stored = results.get(r.id, unread)
        counts = Counts(open=int(opened or 0))
        readable = True
        if result and not opened:
            # Made above when they were missing: only an unreadable result has none.
            readable = _facts_current(stored)
            if readable:
                counts = Counts(0, stored.get("whole"), stored.get("remains") or "")
        elif result:
            readable = _can_read(result)
        elif _stored_plain(r):
            counts = Counts(0, stored.get("whole"), stored.get("remains") or "")
            version = stored.get("version")
            result = {"pipeline_version": version} if version else None
        facts = Facts(
            id=r.id,
            status=str(r.status),
            error_code=r.error_code,
            result_json=result,
            retries=r.retries or 0,
            attempts=r.attempts or 0,
            attempts_at_retry=r.attempts_at_retry or 0,
            given_back=r.given_back or 0,
            lease_until=r.lease_until,
            is_sample=bool(r.is_sample),
            opened=r.opened_at is not None,
            readable=readable,
            file_current=current,
            cancel_requested=r.cancel_requested_at is not None,
        )
        out[r.id] = state_of(facts, counts, context=context)
    return out

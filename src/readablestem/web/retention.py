"""How long a job is kept, and what restarts the clock (T1-8 of the improvements list).

Three choices on the upload form, stored as `Job.retention_mode`:

- `day`: nothing ticked. Deleted `RETENTION_HOURS` (24) after the last activity.
- `week`: "Keep for 7 days". Deleted 7 days after the last activity;
  nobody else looks at it.
- `dev`: "Also let ReadableSTEM look at the results (30 days)". Kept 30 days from upload, and the
  developer may look at the results to find and fix mistakes in the tool
  (`Job.opt_in_retention`, which `ops.export` reads, is true exactly for this mode).

Activity is a review decision, a language, title or contact change, and a download: it moves
`retain_until` to a full window from now for `day` and `week`, never earlier than it was.
`dev` keeps its 30 days from upload, because the developer's permission was given for that
long. "Keep for 7 days" on the job page makes a `day` job a `week` job and starts its
seven days now; for a `dev` job it changes nothing.

A `day` job uploaded from `WAITING_KEPT_FROM` on does not lose its hours while it waits for its
turn or for the next day's money. `keep_waiting`, which runs with every purge, moves the time of
the jobs still queued to a day from now, never past `longest_wait` from the upload, and
`after_waiting` gives a job the full window when its conversion ends. The column is the only
rule: when the pass does not run for a day, a waiting job is deleted as it was before.

The purge (`ops.retention.purge_expired`) deletes by `retain_until` and knows nothing of
modes, so this module is the whole of the behaviour. Functions on the job row; the caller
commits.

This module is also where every sentence about retention is written: the job page's
kept-until line, the notices that name a new time, the expired page, the list's last-hours
mark. The numbers in them come from `Settings` and `WEEK_DAYS`, never from a template.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, time, timedelta
from typing import Any, Literal, Protocol

from markupsafe import Markup
from sqlalchemy import select
from sqlalchemy.orm import Session

from readablestem.config import Settings
from readablestem.web import strings
from readablestem.web.database import as_utc
from readablestem.web.dates import format_when, time_tag
from readablestem.web.db import Job, JobStatus, User, utcnow

Mode = Literal["day", "week", "dev"]
WEEK_DAYS = 7
# The privacy page promises to state a change in what is kept before it takes effect: the day it
# was first stated there, and the first day (UTC) of upload whose documents keep their hours
# while they wait. One uploaded before keeps the time it had.
WAITING_STATED = date(2026, 12, 31)
WAITING_KEPT_FROM = date(2027, 1, 8)
# How far ahead the pass moves the time of a waiting document.
WAITING_STEP = timedelta(hours=24)
# Under this long left, the job page says when it is deleted at the top; with more, the line
# sits in the fold `#settings` (ux-visual-design #3).
SOON = timedelta(hours=6)
# The documents list marks a document as ending soon when this little of its time is left
# (a quarter of the shortest window, `retention_hours` by default).
LAST_HOURS = timedelta(hours=6)
# An action says the new deletion time only when it moved the time by at least this much: a
# run of decisions moves it by seconds each, and a notice under every one would be noise.
WORTH_SAYING = timedelta(hours=1)


def mode_for_upload(*, keep: bool, share: bool) -> Mode:
    """The upload form's two boxes. Letting us look at the results is the longer choice and
    includes keeping the work, whether or not the first box is ticked too."""
    if share:
        return "dev"
    return "week" if keep else "day"


def window(settings: Settings, mode: str) -> timedelta:
    """How long a job of this mode is kept from the last activity (from upload for `dev`)."""
    if mode == "dev":
        return timedelta(days=settings.opt_in_retention_days)
    if mode == "week":
        return timedelta(days=WEEK_DAYS)
    return timedelta(hours=settings.retention_hours)


def retain_until_at_upload(settings: Settings, mode: str, now: datetime) -> datetime:
    return now + window(settings, mode)


def restart_clock(job: Job, settings: Settings, now: datetime | None = None) -> bool:
    """Activity on the job: a full window from now for `day` and `week`. True when
    `retain_until` moved. Never shortens, and never touches a `dev` job."""
    if job.retention_mode == "dev":
        return False
    moment = now or utcnow()
    target = moment + window(settings, job.retention_mode)
    current = as_utc(job.retain_until)
    if current is not None and current >= target:
        return False
    job.retain_until = target
    return True


# --------------------------------------------------------------------------- while a document waits


class Kept(Protocol):
    """What the rules below read of a job: its row, or a list's columns of it."""

    status: Any
    retention_mode: Any
    is_sample: Any
    part_group: Any
    created_at: Any
    retain_until: Any


def waiting_kept() -> bool:
    """Whether a document uploaded now keeps its hours while it waits, as the privacy page says."""
    return datetime.now(UTC).date() >= WAITING_KEPT_FROM


def _keeps_hours(job: Kept) -> bool:
    uploaded = as_utc(job.created_at)
    # The file a part was cut from may have been uploaded a day before (`longest_wait`).
    before = timedelta(days=1 if job.part_group else 0)
    return (
        job.retention_mode == "day"
        and not job.is_sample
        and uploaded is not None
        and (uploaded - before).date() >= WAITING_KEPT_FROM
    )


def longest_wait(job: Kept) -> timedelta:
    """How long after its upload a document that still waits is deleted. A part of a larger file
    has a day less: the file may have been here for one before (`web.pending`)."""
    return timedelta(days=WEEK_DAYS - (1 if job.part_group else 0))


def waits_until(job: Kept) -> datetime | None:
    """When a waiting document is deleted if it still waits then; None for a document that does not
    wait, or whose hours run while it does (`retain_until` is then the time)."""
    uploaded, until = as_utc(job.created_at), as_utc(job.retain_until)
    if job.status != JobStatus.QUEUED or not _keeps_hours(job):
        return None
    if uploaded is None or until is None:
        return None
    return max(until, uploaded + longest_wait(job))


def keep_waiting(session: Session, now: datetime) -> int:
    """Move the time of the documents that still wait to `WAITING_STEP` from now, at most to the end
    of their `longest_wait`. Returns how many moved. Never earlier than it was, and never for one
    whose time is already over: that one is gone for everybody, and the purge deletes it. A row that
    a claim or a click holds at this instant is left for the next pass."""
    ahead = now + WAITING_STEP
    waiting = session.scalars(
        select(Job)
        .where(
            Job.status == JobStatus.QUEUED,
            Job.retention_mode == "day",
            Job.created_at >= datetime.combine(WAITING_KEPT_FROM, time(), UTC),
            Job.retain_until > now,
            Job.retain_until < ahead,
            # Those of a blocked person wait for nothing: no worker takes them.
            Job.user_id.in_(select(User.id).where(User.is_allowed.is_(True))),
        )
        .order_by(Job.id)
        .with_for_update(skip_locked=True)
    )
    moved = 0
    for job in waiting:
        uploaded, until = as_utc(job.created_at), as_utc(job.retain_until)
        if uploaded is None or until is None or not _keeps_hours(job):
            continue
        target = min(ahead, uploaded + longest_wait(job))
        if target > until:
            job.retain_until = target
            moved += 1
    return moved


def after_waiting(job: Job, settings: Settings, now: datetime) -> None:
    """The conversion of `job` ended, with a result or without: a document that kept its hours while
    it waited has all of them from now. One whose time ran out meanwhile stays deleted."""
    until = as_utc(job.retain_until)
    if _keeps_hours(job) and until is not None and until > now:
        job.retain_until = now + window(settings, job.retention_mode)


def can_keep_longer(job: Job) -> bool:
    """The job page offers "Keep for 7 days" unless the developer's 30 days apply."""
    return job.retention_mode != "dev"


def soon(retain_until: datetime | None, now: datetime | None = None) -> bool:
    """Whether the document is deleted in under `SOON` from now."""
    current = as_utc(retain_until)
    return current is not None and current - (now or utcnow()) < SOON


def keep_offer(
    mode: str, retain_until: datetime | None, now: datetime | None = None
) -> datetime | None:
    """When the document would be deleted after "Keep for 7 days" (seven days from now), or
    None when the button would change nothing: the developer's 30 days apply, or the
    document is already kept at least that long (an hour of margin, so a 7-day document
    worked on a moment ago does not offer it again)."""
    if mode == "dev":
        return None
    target = (now or utcnow()) + timedelta(days=WEEK_DAYS)
    current = as_utc(retain_until)
    if current is not None and current >= target - timedelta(hours=1):
        return None
    return target


def keep_seven_more_days(job: Job, now: datetime | None = None) -> bool:
    """ "Keep for 7 days": from now, only the owner sees it. A `day` job becomes a `week`
    job. False (nothing changed) for a `dev` job."""
    if job.retention_mode == "dev":
        return False
    moment = now or utcnow()
    job.retention_mode = "week"
    target = moment + timedelta(days=WEEK_DAYS)
    current = as_utc(job.retain_until)
    if current is None or current < target:
        job.retain_until = target
    return True


# --------------------------------------------------------------------------- the words


def window_words(settings: Settings, mode: str) -> str:
    """How long a document of this mode is kept: "24 hours", "7 days", "30 days"."""
    return span_words(window(settings, mode))


def kept_line(settings: Settings, mode: str, retain_until: datetime | None) -> str:
    """The job page's one line: the day and time the document is deleted, and why."""
    when = time_tag(retain_until, "short")
    if not when:
        return ""
    if mode == "dev":
        return Markup("Deletes {}, {} after upload. Working on it does not change that.").format(
            when, window_words(settings, mode)
        )
    return _after_last_work("Deletes", settings, mode, when) + (
        " Decisions, edits and downloads restart that time. Sharing does not."
    )


def waiting_kept_line(settings: Settings, until: datetime, documents: int = 1) -> str:
    """`waiting_line` for documents that keep their hours while they wait (`waits_until`)."""
    hours, when = window_words(settings, "day"), time_tag(until, "short")
    if documents == 1:
        line = (
            "This document will be deleted {} after it is converted, or {} if it is not "
            "converted by then."
        )
    else:
        line = (
            "Unless you keep it longer, each document will be deleted {} after it is converted, "
            "or {} if it is not converted by then."
        )
    return Markup(line).format(hours, when)


def waiting_line(retain_until: datetime | None, documents: int = 1) -> str:
    """Said where a document waits for more than its turn and its time runs from its upload, so it
    can end before the conversion starts. "" without a time."""
    when = time_tag(retain_until, "short")
    if not when:
        return ""
    if documents == 1:
        return Markup("This document will be deleted {}, even if it is still waiting.").format(when)
    return Markup("These documents will be deleted {}, even if they are still waiting.").format(
        when
    )


def _after_last_work(lead: str, settings: Settings, mode: str, when: Markup) -> Markup:
    return Markup("{} {}, {} after you last work on it.").format(
        lead, when, window_words(settings, mode)
    )


def review_line(settings: Settings, mode: str, retain_until: datetime | None) -> str:
    """The review page's sentence under a question: when the answers go with the document. "" for
    a document its owner chose to keep longer, and when "Keep for 7 days" would change nothing."""
    when = time_tag(retain_until, "short")
    if not when or mode != "day" or keep_offer(mode, retain_until) is None:
        return ""
    lead = "This document and its answers will be deleted on"
    return _after_last_work(lead, settings, mode, when)


def keep_words(until: datetime | None) -> dict[str, Any]:
    """What the "Keep for 7 days" form is drawn from (_job_retention.html). `until`: when it
    would delete the document (`keep_offer`), None when the button is not offered."""
    hint = keep_hint(until) if until else ""
    return {"keep_until": until, "keep_hint": hint, "keep_label": keep_label()}


def keep_hint(until: datetime) -> str:
    """Beside "Keep for 7 days": the time it would be kept until."""
    return Markup("Deletes {} instead.").format(time_tag(until, "short"))


def keep_done(documents: int = 1) -> str:
    """The notice after "Keep for 7 days" worked."""
    if documents > 1:
        return (
            f"{documents} documents will be kept for {WEEK_DAYS} days from now. "
            "Only you and the people you share them with can see them."
        )
    return (
        f"This document will be kept for {WEEK_DAYS} days from now. "
        "Only you and the people you share it with can see it."
    )


def keep_already() -> str:
    """The notice after "Keep for 7 days" when nothing changed."""
    return f"This document is already kept for longer than {WEEK_DAYS} days."


def keep_label() -> str:
    return f"Keep for {WEEK_DAYS} days"


def restart_clock_and_say(job: Job, settings: Settings, now: datetime | None = None) -> str:
    """`restart_clock`, and the sentence that says the new time ("" when nothing moved, or
    it moved by less than `WORTH_SAYING`). The caller puts it in the notice that follows."""
    before = as_utc(job.retain_until)
    if not restart_clock(job, settings, now):
        return ""
    after = as_utc(job.retain_until)
    if after is None or (before is not None and after - before < WORTH_SAYING):
        return ""
    return f"The document is kept for {span_words(after - (now or utcnow()))} from now."


def last_hours_note(retain_until: datetime | None, now: datetime | None = None) -> str:
    """The list's mark on a document in its last hours ("" for any other)."""
    left = _left(retain_until, now)
    if left is None or left > LAST_HOURS:
        return ""
    hours = max(1, -(-int(left.total_seconds()) // 3600))
    return f"Deleted in under {hours} {'hour' if hours == 1 else 'hours'}"


def _left(retain_until: datetime | None, now: datetime | None) -> timedelta | None:
    end = as_utc(retain_until)
    return None if end is None else max(end - (now or utcnow()), timedelta(0))


def span_words(delta: timedelta) -> str:
    """ "24 hours", "30 days": how long a document was kept. "" for no time at all, so a date
    that puts the end before the start (or equal to it) never prints a negative span."""
    hours = round(delta.total_seconds() / 3600)
    if hours < 1:
        return ""
    if hours >= 48 and hours % 24 == 0:
        return f"{hours // 24} days"
    return f"{hours} {'hour' if hours == 1 else 'hours'}"


def deleted_line(deleted_on: datetime | None, uploaded_on: datetime | None, kept: str) -> str:
    """The first sentence of the expired page: what is known of when it went. After the
    purge the row is gone, and only the upload date may be known."""
    if deleted_on is not None:
        after = f", after {kept} in all" if kept else ""
        return f"Deleted automatically on {format_when(deleted_on)}{after}."
    if uploaded_on is not None:
        return (
            f"You uploaded it on {format_when(uploaded_on)}. When it was deleted is not recorded."
        )
    return ""


def rules_line(settings: Settings) -> str:
    """The rules, as the expired page and the limits say them."""
    kept = waiting_kept()
    converted = "they are converted or " if kept else ""
    waiting = (
        f"A document that is still waiting to be converted goes {WEEK_DAYS} days after its upload, "
        "if that is later. "
        if kept
        else ""
    )
    return (
        f"Documents go {window_words(settings, 'day')} after {converted}you last work on them "
        f"({WEEK_DAYS} days if you keep them, {window_words(settings, 'dev')} from upload if "
        f"you {strings.OPT_IN}). {waiting}Files you downloaded are not affected."
    )

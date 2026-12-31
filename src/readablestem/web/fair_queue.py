"""The order queued jobs are taken in, round-robin between people, and which may start beside a
document that is converting.

Without this, one person who queues ten documents is served all ten before the person who
queued one a minute later (oldest first). The order is:

1. fewest attempts (a job requeued after a lost lease, or a PDF that keeps killing the
   process, still goes behind everyone's fresh work),
2. the person served least recently: the owner whose latest job start is oldest (someone
   never served goes first),
3. oldest, then id, which is the old order, so one person alone is served exactly as before.

`Worker.claim` takes the first job in this order (`claim_order_by`, in SQL). The job page's
"documents ahead of yours" must say the same thing, so `queue_order` replays the claims
in Python: after each simulated claim the owner counts as just served, so the next job is
another person's. `tests/test_web_fair_queue.py` checks that the two agree.

Up to four documents convert at once (`CONVERSIONS_AT_ONCE`; `Settings.conversions_at_once` can make
it fewer). With none converting, the first in line starts. Beside a converting one, and with memory
for it (`web.free_memory`), `beside` says which may: at most one long document at a time, and only
when the money all of them may need is free. A third and a fourth start only while all of them read
no more pages at once than two long ones would. A document is passed only when it could not start
now whatever came behind it (a second long one, one whose own account's share or whose pool is
in use), and what it will need stays set aside; it is first in line when the other one ends, so
it does not starve.

A LaTeX file may convert beside one PDF, on either side of it. On a machine with fewer than
`LATEX_PROCESSORS` processors only one of at most `LATEX_BESIDE_PAGES` pages may, and a longer one
converts alone and nobody passes it: LaTeXML has two minutes by the clock, and there a document that
keeps a processor busy leaves it only a part of one. On any machine one that was begun and put back
converts alone: it may have run out of that time beside another (`worker.Worker._again_alone`).
Two files read from their source never convert together: they take one lock (`sandbox.exclusive`),
so the second would hold a place and wait. A Word file read from the file itself converts alone,
on any machine: its sandbox counts this service's threads against a limit worked out when
it starts (docs/security.md, "Landlock backend"), and the threads of a second document leave pandoc
no room for its own (LaTeXML starts none, so nothing beside it can hold it up).

`replay` plays the same rule forward for the place and the wait the job page gives.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any, Protocol

from sqlalchemy import ColumnElement, case, func, select
from sqlalchemy.orm import Session, aliased

from readablestem.web.database import as_utc
from readablestem.web.db import SOURCE_MEDIA_PREFIX, WORD_SOURCE_MEDIA_TYPE, Blob, Job, JobStatus
from readablestem.web.free_memory import processors

# Documents converted at the same time. A conversion mostly waits for the model's replies, and a
# short one has few requests out: several together have no more of them out than two long ones.
CONVERSIONS_AT_ONCE = 4
# The requests of this many documents, `MODEL_CONCURRENCY` each, are the most this service has out
# at once (`isolated_convert.Turns`): what the provider allows the account is not known. So one
# more document starts only while the pages all of them read at the same time stay within that.
FULL_DOCUMENTS = 2
PAGES_AT_ONCE = 16  # of one document (the default and the most of `MODEL_CONCURRENCY`)
# A document of more pages is long. One long document at a time: the other place stays free for
# short ones, and a long photographed document needs 2 GB when it finishes.
LONG_PAGES = 20
# On fewer processors than this a LaTeX file of more than `LATEX_BESIDE_PAGES` pages converts alone.
# LaTeXML keeps one busy, a scan of 100 pages beside it 1.2. The slowest made file of 10 pages took
# 49 s beside such a scan on four, as with nothing beside it, and ran out of its 120 s on two.
# The pages are an estimate from the length of its text (`source.intake.estimate_pages`), a rough
# measure of the work LaTeXML has: real projects of up to 5 pages need at most 11 s of processor. A
# file packed with formulas can need 30 s, and on one processor, beside such a scan, runs out.
LATEX_PROCESSORS = 4
LATEX_BESIDE_PAGES = 5
# A document that may start does so at once, or at the next poll (`worker_poll_s`, 2 s). One still
# waiting beside a free place after this is held back: by the money or by the memory.
HELD_BACK_AFTER = timedelta(seconds=6)


class _Sized(Protocol):
    @property
    def page_count(self) -> int: ...
    @property
    def from_source(self) -> bool: ...
    @property
    def word_source(self) -> bool: ...
    @property
    def put_back(self) -> bool: ...


def is_long(page_count: int) -> bool:
    """(0: the count is not known, so it may be.)"""
    return not 0 < page_count <= LONG_PAGES


def _alone(job: _Sized) -> bool:
    """Whether nothing converts beside it."""
    if job.word_source or not job.from_source:
        return job.word_source
    short = 0 < job.page_count <= LATEX_BESIDE_PAGES
    return job.put_back or (not short and processors() < LATEX_PROCESSORS)


def reads(job: _Sized) -> int:
    """How many of its pages are read at the same time."""
    return PAGES_AT_ONCE if is_long(job.page_count) else min(PAGES_AT_ONCE, job.page_count)


def beside[J: _Sized](
    converting: Sequence[J],
    queued: Iterable[J],
    short_of: Callable[[J, list[J]], str | None],
    here: Sequence[J] | None = None,
) -> J | None:
    """The first of `queued` (in claim order) that may start beside `converting`, or None.
    `short_of(job, others)` names the limit that could not hold the job's need and theirs.
    `here`: those of `converting` in this process, which share its requests (None: all)."""
    if not converting:
        return next(iter(queued), None)
    if any(_alone(job) for job in converting):
        return None
    long_one = any(is_long(job.page_count) for job in converting)
    source = any(job.from_source for job in converting)
    here = converting if here is None else here
    further = len(here) >= FULL_DOCUMENTS
    if further and source:
        return None
    room = FULL_DOCUMENTS * PAGES_AT_ONCE - sum(map(reads, here))
    passed: list[J] = []
    for job in queued:
        if _alone(job) or (further and job.from_source):
            return None
        if not (source and job.from_source) and not (long_one and is_long(job.page_count)):
            if further and reads(job) > room:  # nobody takes the room it waits for
                return None
            limit = short_of(job, [*converting, *passed])
            if limit is None:
                return job
            if limit == "day":  # nor the money
                return None
            room -= reads(job)
        passed.append(job)
    return None


@dataclass(frozen=True)
class Queued:
    """One queued job as the order sees it (ids and counts only)."""

    id: str
    user_id: str
    attempts: int
    created_at: datetime
    page_count: int = 0
    from_source: bool = False
    word_source: bool = False
    queued_at: datetime | None = None
    put_back: bool = False


def from_source() -> ColumnElement[bool]:
    """For a query over `Job`: its upload is read in the source sandbox (LaTeX, or Word itself)."""
    kinds = Blob.media_type.startswith(SOURCE_MEDIA_PREFIX, autoescape=True)
    return _upload_is(kinds).label("from_source")


def word_source() -> ColumnElement[bool]:
    """For a query over `Job`: its upload is a Word file read from the file itself."""
    return _upload_is(Blob.media_type == WORD_SOURCE_MEDIA_TYPE).label("word_source")


def put_back() -> ColumnElement[bool]:
    """For a query over `Job`: an attempt before this one (or before the next, when it is queued)
    was begun and not finished. One a deploy cut short does not count (`Worker._give_back`)."""
    this = case((Job.status == JobStatus.RUNNING, 1), else_=0)
    return (Job.attempts - Job.attempts_at_retry > this).label("put_back")


def _upload_is(kind: ColumnElement[bool]) -> ColumnElement[bool]:
    return select(Blob.id).where(Blob.job_id == Job.id, Blob.kind == "upload", kind).exists()


def last_started(session: Session, user_ids: Iterable[str]) -> dict[str, datetime]:
    """When each of these people's most recent job started (people never served are
    left out)."""
    ids = sorted(set(user_ids))
    if not ids:
        return {}
    rows = session.execute(
        select(Job.user_id, func.max(Job.started_at))
        .where(Job.user_id.in_(ids), Job.started_at.is_not(None))
        .group_by(Job.user_id)
    ).all()
    out: dict[str, datetime] = {}
    for user_id, started in rows:
        when = as_utc(started)
        if when is not None:
            out[user_id] = when
    return out


def claim_order_by(job: Any = Job) -> list[ColumnElement[Any]]:
    """ORDER BY terms for `Worker.claim` over `job` (the `Job` entity of the query)."""
    other = aliased(Job)
    served = (
        select(func.max(other.started_at))
        .where(other.user_id == job.user_id, other.started_at.is_not(None))
        .correlate(job)
        .scalar_subquery()
    )
    return [job.attempts, served.asc().nulls_first(), job.created_at, job.id]


def queue_order(queued: Sequence[Queued], served: dict[str, datetime]) -> list[Queued]:
    """The queued jobs in the order successive claims take them.

    `served` is `last_started` for their owners. Each simulated claim marks its owner as
    served after everyone else, which is the round-robin."""
    pending = list(queued)
    replayed: dict[str, int] = {}  # owner -> turn of their simulated claim

    def key(item: Queued) -> tuple[int, int, float, int, datetime, str]:
        if item.user_id in replayed:  # served in this replay: after every real timestamp
            tier, when, turn = 2, 0.0, replayed[item.user_id]
        elif item.user_id in served:
            tier, when, turn = 1, served[item.user_id].timestamp(), 0
        else:  # never served
            tier, when, turn = 0, 0.0, 0
        return (item.attempts, tier, when, turn, item.created_at, item.id)

    ordered: list[Queued] = []
    while pending:
        best = min(pending, key=key)
        pending.remove(best)
        ordered.append(best)
        replayed[best.user_id] = len(ordered)
    return ordered


def _no_limit(_job: Queued, _others: list[Queued]) -> str | None:
    return None


def replay(
    converting: Sequence[tuple[Queued, int]],
    queued: Sequence[Queued],
    now: datetime,
    at_once: int = CONVERSIONS_AT_ONCE,
) -> list[tuple[Queued, int]]:
    """The queued jobs (in `queue_order`) as they will start, each with the time until it is
    done, counted in pages of one document. `converting`: each job with its pages left.
    `at_once`: `Settings.conversions_at_once`.

    The money and the memory are not worked out here, they are seen: a document that could be
    converting beside the others and still waits (`HELD_BACK_AFTER`) is held back. From then on no
    more convert together than do now."""
    if 0 < len(converting) < at_once:
        may_start = beside([job for job, _ in converting], queued, _no_limit)
        if may_start and now - (may_start.queued_at or may_start.created_at) > HELD_BACK_AFTER:
            at_once = len(converting)
    busy = [(left, job) for job, left in converting]
    waiting, started, pages = list(queued), [], 0
    while waiting:
        job = None
        if len(busy) < at_once:
            job = beside([other for _, other in busy], waiting, _no_limit)
        if job is None:
            pages = min(end for end, _ in busy)
            busy = [(end, other) for end, other in busy if end > pages]
            continue
        waiting.remove(job)
        busy.append((pages + job.page_count, job))
        started.append((job, pages + job.page_count))
    return started

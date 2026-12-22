"""Trying a stopped or partly converted document again (T3-1).

A conversion can stop for reasons that are nobody's fault: the process restarted, the time
limit passed, the day's model budget ran out part way, or the model provider did not answer for
a third of the document. The person should not have to upload the file again, lose the
decisions they made, or pay for the pages a second time.

"Try again" puts the *same* job back in the queue (`start`):

- the upload is not read again by the quota: pages are counted when a file is uploaded, and
  this is not an upload;
- the finished model steps are kept (`web.step_cache`), so the second run asks the model
  only for what was not finished, and spends only on that;
- the decisions made on a partly converted result are kept (`worker.Worker._carry_decisions`
  puts them on the new result, item by item, as for a revised upload);
- every limit still holds: the daily budget (a queued job waits for it), the job's own
  spend caps (they cover all tries together), at most `access.files_per_upload` documents
  waiting or converting, at most `MAX_RETRIES_PER_JOB` tries, and the per-person and
  per-address rate limits on the route.

A finished document that is converted again (a re-run, "Read the pages kept as pictures",
"Convert the missing parts") keeps its file until the new run stores one. A run that ends
without a result (`stop`: a failure, a cancel, lost leases, access removed) puts the job back to
finished with that file, its decisions and the same offer, and a notice that the new run did not
finish. Every such end goes through `stop`.

Which stops can be tried again is decided by the job's state (`web.states`), once, for the
message, the page that shows the button and the route that does the work (`offer`).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import TYPE_CHECKING, Any, TypedDict

from readablestem.web import states
from readablestem.web.db import Job, JobStatus, utcnow

if TYPE_CHECKING:
    from readablestem.config import Settings

# The tries and the codes worth trying again are the state table's (`web.states`): the
# message, the offer and this route read the same rows.
MAX_RETRIES_PER_JOB = states.MAX_RETRIES_PER_JOB
RETRYABLE_FAILURES = states.RETRYABLE_FAILURES
RETRYABLE_STOPS = states.RETRYABLE_STOPS


@dataclass(frozen=True)
class Offer:
    """The button on the job page: what it says and what it will and will not do."""

    label: str
    explain: str
    tries_left: int


def offer(
    *,
    status: str,
    error_code: str | None,
    result_json: dict[str, Any] | None,
    retries: int,
    unfinished_code: str | None = None,
) -> Offer | None:
    """The "Try again" offer for a job, or None when trying again cannot help (a file this
    tool cannot convert, no tries left, or the job is not stopped). The job's state says it
    (`states.State.retry`), so the offer and the stop message cannot disagree."""
    facts = states.Facts(
        id="",
        status=status,
        error_code=error_code,
        result_json=result_json,
        retries=retries,
        unfinished_code=unfinished_code,
    )
    step = states.state_of(facts).retry
    if step is None:
        return None
    return Offer(step.label, step.explain, states.tries_left(retries))


class RetryRefused(Exception):
    """The job cannot be tried again now. `code` is a category."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


def start(job: Job, *, active_others: int, max_active: int) -> str:
    """Put `job` back in the queue (the caller holds the row's lock and commits). Returns
    "retry", or "rerun" for a finished document made by an older converter
    (`states.rerun_step`).

    A re-run is not a try after a failure: it uses no try, and its spend caps count from what
    the job had spent when it began (`Job.cap_base_usd`), so a document that used most of its
    cap the first time can be read again. It is offered once for each version
    (`Job.rerun_version`). When the last run did not finish, the earlier file is still here and
    asking again is a try after a failure: it uses a try and shares that run's caps (`_own_cap`).

    Raises `RetryRefused`: "not_stopped" (nothing to try again), "no_tries_left" or
    "too_many_active" (the person already has `max_active` documents waiting or converting).
    """
    rerun = False
    if (
        offer(
            status=str(job.status),
            error_code=job.error_code,
            result_json=job.result_json,
            retries=job.retries or 0,
            unfinished_code=job.unfinished_code,
        )
        is None
    ):
        if states.rerun_step(states.Facts.of(job)) is None:
            refused = (
                "no_tries_left" if (job.retries or 0) >= MAX_RETRIES_PER_JOB else "not_stopped"
            )
            raise RetryRefused(refused)
        rerun = True
    if active_others >= max_active:
        raise RetryRefused("too_many_active")
    # Converting what its owner stopped is not a try after a failure.
    canceled = states.CANCELED in (job.error_code, job.unfinished_code)
    if not canceled and (not rerun or job.unfinished_code):
        job.retries = (job.retries or 0) + 1
    if rerun:
        _own_cap(job)
    _requeue(job)
    return "rerun" if rerun else "retry"


def read_pages(job: Job, settings: Settings, *, active_others: int, max_active: int) -> None:
    """Put `job` back in the queue with its box "Convert scanned or handwritten pages" checked
    (`states.read_pages_step`, ux-instructor row 8); the caller holds the row's lock, counts the
    pages of a job that stopped for its scans (`states.stopped_for_scans`: they were given back)
    and commits. Like a re-run: no try is used, the decisions made are kept (the job inherits
    from its own result, `worker.Worker._earlier_version`) and the spend caps count from what
    the job had spent, with the larger cap of a job that reads such pages (`worker.job_caps`).
    Once asked the job has the box checked, so it cannot be asked twice, unless the run did
    not finish: the box is then as it was, and asking again uses a try, as a re-run does.

    Raises `RetryRefused`: "not_offered" or "too_many_active"."""
    if states.read_pages_step(states.Facts.of(job), settings) is None:
        raise RetryRefused("not_offered")
    if active_others >= max_active:
        raise RetryRefused("too_many_active")
    if job.unfinished_code and job.unfinished_code != states.CANCELED:
        job.retries = (job.retries or 0) + 1
    _own_cap(job)
    _requeue(job)
    job.image_pages = True


class Before(TypedDict):
    """`Job.before_run`: what a finished job's row said that a new run overwrites. Its result,
    crops, file and decisions are not in it: nothing touches those until the run stores its own
    (`worker.Worker._write_result`, one transaction)."""

    error_code: str | None
    finished_at: str | None
    image_pages: bool


def stop(job: Job, code: str, now: datetime, detail: dict[str, Any] | None = None) -> bool:
    """End the waiting or running `job` without a result, for the reason `code` (the caller
    holds the row's lock and commits). True when the job is now stopped; False when the run
    began from a finished document, which is finished again as it was, with the reason kept
    for its notice (`Job.unfinished_code`). What was spent and the pages counted stay."""
    job.lease_until = None
    before = job.before_run
    if before is None:
        job.status = JobStatus.FAILED
        job.error_code = code
        job.error_detail = detail
        job.finished_at = now
        return True
    finished = before["finished_at"]
    job.status = JobStatus.DONE
    job.error_code = before["error_code"]
    job.error_detail = None
    job.finished_at = datetime.fromisoformat(finished) if finished else None
    job.image_pages = before["image_pages"]
    job.pages_done = job.page_count
    job.progress_json = None
    job.cancel_requested_at = None
    job.before_run = None
    job.unfinished_code = code
    job.unfinished_at = now
    return False


def _requeue(job: Job) -> None:
    if job.status == JobStatus.DONE:
        finished = job.finished_at
        job.before_run = dict(
            Before(
                error_code=job.error_code,
                finished_at=finished.isoformat() if finished else None,
                image_pages=bool(job.image_pages),
            )
        )
    job.unfinished_code = None
    job.unfinished_at = None
    job.status = JobStatus.QUEUED
    job.queued_at = utcnow()
    job.error_code = None
    job.cancel_requested_at = None
    job.error_detail = None
    job.finished_at = None
    job.lease_until = None
    job.pages_done = 0
    job.progress_json = None
    job.attempts_at_retry = job.attempts or 0
    job.given_back = 0


def _own_cap(job: Job) -> None:
    """A run that is not a try after a failure: converted at the current version, with spend
    caps that count from what the job had spent (`Job.cap_base_usd`). After a run at this
    version that did not finish they keep counting from that run's start, so asking again and
    again cannot spend more than one run may."""
    from readablestem.pipeline.run import PIPELINE_VERSION

    if job.unfinished_code and job.rerun_version == PIPELINE_VERSION:
        return
    job.rerun_version = PIPELINE_VERSION
    job.cap_base_usd = float(job.cost_usd or 0.0)
    job.cap_base_calls = int(job.model_calls or 0)

"""The finished model steps of a job, kept in the database (T3-1).

A conversion that stops half way (the process restarted, the time limit passed, the model
provider did not answer for the last third of the document) has already paid for the
equations, figures and tables it finished. `DbStepCache` is the `pipeline.run.StepCache`
the worker hands to the converter: it writes each finished step's `Fix` to `step_records`
as the step ends, and when the same job is converted again it gives those back, so "Try
again" asks the model only for what is missing and spends only on that.

A record is used only under the key it was made with (`pipeline.run.step_key`): the same
element, picture, nearby text, options, behaviour settings and conversion code. A document
that changed, a different course notation, another model or a new release finds nothing and
asks again. Failures a new try could change (the service did not answer, a budget ran out)
are never stored (`run.reusable`).

The passes that ask about a whole page (the page order, pages read from a
picture) have no element to hang a fix on. Each of their answers is kept as it came, in a
record whose slot is `ANSWER_SLOT` plus the start of the question's key
(`models.question.question_key`), and given back to the same question on the next try. The
key is the question and nothing else, so the answer is read again by whatever code the next
try runs. Only what was stored before this try began is given back. These answers stay when the
job finishes (`forget`), from the day the privacy page gives for it (`ANSWERS_KEPT_FROM`):
"Convert it again" on a finished document asks only the questions that changed.

The cache never fails a conversion: a read or write that raises is logged by type and
counts as a miss. Nothing here is logged with content. Records are document-derived and
leave with the job.
"""

from __future__ import annotations

import logging
import threading
from datetime import UTC, date, datetime

from pydantic import ValidationError
from sqlalchemy import delete, select
from sqlalchemy.orm import Session, sessionmaker

from readablestem.core.types import Element, Fix, ModelCall
from readablestem.web.db import StepRecord, db_safe, session_scope
from readablestem.web.logsafe import log_event, log_exception

logger = logging.getLogger(__name__)

# The slot (`StepRecord.element_id`) of a page-level answer: this, then the first
# characters of its key. No element id starts with it.
ANSWER_SLOT = "q:"

# The privacy page promises to state a change in what is stored before it takes effect: the day
# it was first stated there, and the first day (UTC) a finished document keeps its page answers.
ANSWERS_KEPT_STATED = date(2026, 12, 28)
ANSWERS_KEPT_FROM = date(2027, 1, 4)


def answers_kept() -> bool:
    """Whether a document that finishes now keeps its page answers. The privacy page says which."""
    return datetime.now(UTC).date() >= ANSWERS_KEPT_FROM


def _slot(key: str) -> str:
    return ANSWER_SLOT + key[:62]


class DbStepCache:
    """`StepCache` over `step_records` for one job.

    The job's records are read once, on first use. `store` replaces the element's record.
    `reused_usd` and `reused_calls` are what the steps given back cost when they were
    first run: the worker takes them off the new result's totals, since that spend is
    already on the job.
    """

    def __init__(self, factory: sessionmaker[Session], job_id: str) -> None:
        self._factory = factory
        self._job_id = job_id
        self._lock = threading.Lock()
        self._loaded: dict[str, tuple[str, dict]] | None = None
        self.reused = 0
        self.reused_usd = 0.0
        self.reused_calls = 0

    def _records(self) -> dict[str, tuple[str, dict]]:
        if self._loaded is None:
            try:
                with session_scope(self._factory) as session:
                    rows = session.execute(
                        select(
                            StepRecord.element_id, StepRecord.input_key, StepRecord.fix_json
                        ).where(StepRecord.job_id == self._job_id)
                    ).all()
                self._loaded = {r.element_id: (r.input_key, r.fix_json) for r in rows}
            except Exception as exc:  # no records: every step is asked
                log_exception(logger, "step_cache_read_failed", exc, job_id=self._job_id)
                self._loaded = {}
        return self._loaded

    def lookup(self, element: Element, key: str) -> Fix | None:
        with self._lock:
            found = self._records().get(element.id)
        if found is None or found[0] != key:
            return None
        try:
            fix = Fix.model_validate(found[1])
        except ValidationError:  # written by a release this one cannot read
            return None
        if fix.element_id != element.id or fix.kind != element.kind:
            return None
        with self._lock:
            self.reused += 1
            self.reused_usd += fix.cost_usd
            self.reused_calls += sum(1 for c in fix.calls if not c.shared)
        return fix

    def store(self, element: Element, key: str, fix: Fix) -> None:
        payload = fix.model_dump(mode="json")
        try:
            with session_scope(self._factory) as session:
                session.execute(
                    delete(StepRecord).where(
                        StepRecord.job_id == self._job_id, StepRecord.element_id == element.id
                    )
                )
                session.add(
                    StepRecord(
                        job_id=self._job_id,
                        element_id=element.id,
                        input_key=key,
                        fix_json=db_safe(payload),
                    )
                )
        except Exception as exc:  # the job may have been deleted meanwhile; never fatal
            log_exception(logger, "step_cache_write_failed", exc, job_id=self._job_id)
            return
        with self._lock:
            self._records()[element.id] = (key, payload)

    def answer(self, key: str) -> dict | None:
        with self._lock:
            found = self._records().get(_slot(key))
        if found is None or found[0] != key:
            return None
        row = found[1]
        try:
            call = ModelCall.model_validate(row["call"])
        except (KeyError, TypeError, ValidationError):  # written by another release
            return None
        with self._lock:
            self.reused += 1
            self.reused_usd += call.cost_usd
            self.reused_calls += 1
        return row

    def keep(self, key: str, row: dict) -> None:
        # (Not added to what `answer` reads: a request this run repeats is asked again.)
        slot = _slot(key)
        try:
            with session_scope(self._factory) as session:
                session.execute(
                    delete(StepRecord).where(
                        StepRecord.job_id == self._job_id, StepRecord.element_id == slot
                    )
                )
                session.add(
                    StepRecord(
                        job_id=self._job_id,
                        element_id=slot,
                        input_key=key,
                        fix_json=db_safe(row),
                    )
                )
        except Exception as exc:  # the job may have been deleted meanwhile; never fatal
            log_exception(logger, "step_cache_write_failed", exc, job_id=self._job_id)

    def log_reuse(self) -> None:
        if self.reused:
            log_event(
                logger,
                "steps_reused",
                job_id=self._job_id,
                steps=self.reused,
                saved_usd=round(self.reused_usd, 6),
            )


def forget(session: Session, job_id: str) -> None:
    """Delete the element steps of a job that finished with nothing left to try again. Its
    page-level answers stay until the document is deleted (`ops.retention.delete_jobs`): they are
    paid for, and good for any later conversion of the document that asks the same question. (A
    step's `Fix` is good for this release's code only.) Before `ANSWERS_KEPT_FROM` they go too."""
    records = delete(StepRecord).where(StepRecord.job_id == job_id)
    if answers_kept():
        records = records.where(StepRecord.element_id.not_like(f"{ANSWER_SLOT}%"))
    session.execute(records)

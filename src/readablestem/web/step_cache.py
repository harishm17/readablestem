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
try runs. What a try kept itself is not given back to it, only what was stored before it began or
by the try before it since: a server that is being replaced goes on taking the answers to what it
had sent, and keeps them for the job (`keep_late`) while the next one converts it. These answers
stay when the job finishes (`forget`), from the day the privacy page gives for it
(`ANSWERS_KEPT_FROM`): "Convert it again" on a finished document asks only the questions that
changed.

From that day a conversion (`DbStepCache(other_documents=True)`, the worker's) also looks for a
question in the person's other finished documents (`_in_other_documents`), so a corrected file
uploaded again asks only for the pages that changed. The answer is copied to the new job, where it
costs nothing (`ModelCall.given_again`), and leaves with it like any other. The very file they
already have here is read afresh (`_same_file_kept`): uploading it again is how a person asks for
another reading.

The cache never fails a conversion: a read or write that raises is logged by type and
counts as a miss. Nothing here is logged with content. Records are document-derived and
leave with the job.
"""

from __future__ import annotations

import logging
import threading
from datetime import UTC, date, datetime

from pydantic import ValidationError
from sqlalchemy import ColumnElement, delete, func, select
from sqlalchemy.orm import Session, aliased, sessionmaker

from readablestem.core.types import Element, Fix, ModelCall
from readablestem.web.db import Blob, Job, JobStatus, StepRecord, db_safe, session_scope, utcnow
from readablestem.web.logsafe import log_event, log_exception

logger = logging.getLogger(__name__)

# The slot (`StepRecord.element_id`) of a page-level answer: this, then the first
# characters of its key. No element id starts with it.
ANSWER_SLOT = "q:"

# The privacy page promises to state a change in what is stored before it takes effect: the day
# it was first stated there, and the first day (UTC) a finished document keeps its page answers.
ANSWERS_KEPT_STATED = date(2026, 12, 28)
ANSWERS_KEPT_FROM = date(2027, 1, 4)
# The day the page first said that another document with the same page takes a copy from then on.
ANSWERS_COPIED_STATED = date(2026, 12, 29)


def answers_kept() -> bool:
    """Whether a document that finishes now keeps its page answers. The privacy page says which."""
    return datetime.now(UTC).date() >= ANSWERS_KEPT_FROM


def _slot(key: str) -> str:
    return ANSWER_SLOT + key[:62]


def _another_kept(other: type[Job], this: type[Job]) -> tuple[ColumnElement[bool], ...]:
    """`other` is another document of `this` job's owner: still kept, not the sample."""
    return (
        other.user_id == this.user_id,
        other.id != this.id,
        other.is_sample.is_(False),
        other.retain_until > utcnow(),
    )


class DbStepCache:
    """`StepCache` over `step_records` for one job.

    The job's records are read once, on first use. `store` replaces the element's record.
    `reused_usd` and `reused_calls` are what the steps given back cost when they were
    first run: the worker takes them off the new result's totals, since that spend is
    already on the job. An answer another document paid for adds nothing to either.
    `other_documents`: a page-level question this job has no record of is looked for in the
    other documents of the same person, unless one of them is this very file.
    """

    def __init__(
        self, factory: sessionmaker[Session], job_id: str, *, other_documents: bool = False
    ) -> None:
        self._factory = factory
        self._job_id = job_id
        self._other_documents = other_documents
        self._others_lock = threading.Lock()
        self._same_file: bool | None = None  # not looked at yet
        self._lock = threading.Lock()
        self._loaded: dict[str, tuple[str, dict]] | None = None
        self._kept: set[str] = set()  # the slots this run kept an answer in
        self.reused = 0
        self.from_others = 0  # of them, answers of the person's other documents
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

    def _stored_since(self, slot: str) -> tuple[str, dict] | None:
        """The record in `slot` now, if the attempt before this one has stored it since the
        records were read (`keep_late`)."""
        try:
            with session_scope(self._factory) as session:
                row = session.execute(
                    select(StepRecord.input_key, StepRecord.fix_json).where(
                        StepRecord.job_id == self._job_id, StepRecord.element_id == slot
                    )
                ).one_or_none()
        except Exception as exc:  # the question is asked
            log_exception(logger, "step_cache_read_failed", exc, job_id=self._job_id)
            return None
        return None if row is None else (row.input_key, row.fix_json)

    def answer(self, key: str) -> dict | None:
        slot = _slot(key)
        with self._lock:
            found, asked_before = self._records().get(slot), slot in self._kept
        if found is None and not asked_before:
            found = self._stored_since(slot)
        own = found is not None and found[0] == key
        # (An own record that is no answer, `{}`, ends the search: the question is asked.)
        row = found[1] if found is not None and own else self._in_other_documents(key)
        try:
            call = ModelCall.model_validate(row["call"]) if row else None
        except (KeyError, TypeError, ValidationError):  # written by another release
            call = None
        if row is None or call is None:
            return None
        if not own:
            call = call.given_again()
            row = {"payload": row.get("payload"), "call": call.model_dump(mode="json")}
            self.keep(key, row)
        with self._lock:
            self.reused += 1
            self.from_others += not own
            self.reused_usd += call.cost_usd
            self.reused_calls += not call.shared
        return row

    def _in_other_documents(self, key: str) -> dict | None:
        """The newest record of this question among the other documents of this job's owner:
        finished, still kept, not the sample. A copy is not copied again: an answer goes with the
        document that asked for it and those that took it from there. None before
        `ANSWERS_KEPT_FROM`, and where one of the documents is the same file."""
        if not self._other_documents or not answers_kept() or self._same_file_kept():
            return None
        this, other = aliased(Job), aliased(Job)
        try:
            with session_scope(self._factory) as session:
                return session.scalar(
                    select(StepRecord.fix_json)
                    .join(other, other.id == StepRecord.job_id)
                    .join(this, this.id == self._job_id)
                    .where(
                        *_another_kept(other, this),
                        other.status == JobStatus.DONE,
                        StepRecord.element_id == _slot(key),
                        StepRecord.input_key == key,
                        StepRecord.fix_json["call"]["shared"].as_boolean().is_not(True),
                    )
                    .order_by(StepRecord.created_at.desc())
                    .limit(1)
                )
        except Exception as exc:  # the question is asked
            log_exception(logger, "step_cache_read_failed", exc, job_id=self._job_id)
            return None

    def _same_file_kept(self) -> bool:
        """Whether another kept document, finished or not, was made from the bytes this job was:
        looked at once a conversion, and compared in the database, where only a file of the same
        length is read."""
        with self._others_lock:
            if self._same_file is None:
                this, other, theirs = aliased(Job), aliased(Job), aliased(Blob)
                mine = (Blob.job_id == self._job_id, Blob.kind == "upload")
                # (This job's file is a value here, not a join: Postgres may join on `content` by
                # hashing it, which reads every stored upload.)
                length = select(func.length(Blob.content)).where(*mine).scalar_subquery()
                content = select(Blob.content).where(*mine).scalar_subquery()
                query = (
                    select(other.id)
                    .join(this, this.id == self._job_id)
                    .join(theirs, (theirs.job_id == other.id) & (theirs.kind == "upload"))
                    .where(
                        *_another_kept(other, this),
                        other.status != JobStatus.FAILED,
                        func.length(theirs.content) == length,
                        theirs.content == content,
                    )
                    .limit(1)
                )
                try:
                    with session_scope(self._factory) as session:
                        self._same_file = session.scalar(query) is not None
                except Exception as exc:  # not known: every question is asked
                    log_exception(logger, "step_cache_read_failed", exc, job_id=self._job_id)
                    self._same_file = True
            return self._same_file

    def keep(self, key: str, row: dict) -> None:
        # (Not added to what `answer` reads: a request this run repeats is asked again. Except
        # that an answer nothing could be made of is not given twice in one run.)
        slot = _slot(key)
        with self._lock:
            self._kept.add(slot)
            if not row:
                self._records()[slot] = (key, row)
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

    def keep_late(self, key: str, row: dict) -> None:
        """Keep an answer that arrived after its conversion was stopped, for the attempt that
        takes the job over. Only while the job is waiting or being converted (one that was
        deleted or has ended meanwhile gets nothing), and never over a record that is there
        already."""
        slot = _slot(key)
        try:
            with session_scope(self._factory) as session:
                # (locked, so that the job cannot end or be deleted around the record; not against
                # the next server's own record for this job, `keep`, which would wait for this one)
                lock = select(Job.status).where(Job.id == self._job_id)
                status = session.scalar(lock.with_for_update(key_share=True))
                there = select(StepRecord.id).where(
                    StepRecord.job_id == self._job_id, StepRecord.element_id == slot
                )
                if status not in (JobStatus.QUEUED, JobStatus.RUNNING) or session.scalar(there):
                    return
                session.add(
                    StepRecord(
                        job_id=self._job_id, element_id=slot, input_key=key, fix_json=db_safe(row)
                    )
                )
        except Exception as exc:  # the question is asked again
            log_exception(logger, "step_cache_write_failed", exc, job_id=self._job_id)

    def log_reuse(self) -> None:
        if self.reused:
            log_event(
                logger,
                "steps_reused",
                job_id=self._job_id,
                steps=self.reused,
                from_other_documents=self.from_others,
                saved_usd=round(self.reused_usd, 6),
            )


def forget(session: Session, job_id: str) -> None:
    """Delete the element steps of a job that finished with nothing left to try again. Its
    page-level answers stay until the document is deleted (`ops.retention.delete_jobs`): they are
    paid for, and good for any later conversion that asks the same question, of this document or
    of another of the same person. (A
    step's `Fix` is good for this release's code only.) Before `ANSWERS_KEPT_FROM` they go too."""
    records = delete(StepRecord).where(StepRecord.job_id == job_id)
    if answers_kept():
        records = records.where(StepRecord.element_id.not_like(f"{ANSWER_SLOT}%"))
    session.execute(records)

"""Course notation in the web app: courses, their entries, and what the upload form, the
worker and the review screen need from them.

A course belongs to one user (`courses.user_id`), and
every lookup goes through `owned_course`, so another user's course is "not found".
Courses and entries are user content: course names, symbols and notes never go into
logs or events (ids and counts only), and they are erased with the user
(`ops.retention.erase_user`).

- Entries are typed on the course page in any spelling `core.notation.canonical_symbol`
  understands ("bold d", `\\mathbf{d}`, the styled letter, "double-struck R"); a symbol it
  does not understand is refused with examples of what works. One entry per symbol.
- The worker loads the job's course notation into the run's `ConversionOptions`
  (`conversion_options`); the pipeline reads it (`pipeline.notation_memory`).
- The course page and the job page suggest the notation the course's documents use
  (`course_suggestions`, `pipeline.notation_suggest`, source "document"): the instructor
  ticks what to keep and what each means; nothing is added without that (`add_suggested`).
- The review screen shows the entries that concern the equation on screen
  (`card_notation`) and, after a decision that settled a styled letter, offers to
  remember it for the course (`remember_offer`, source "review").
"""

from __future__ import annotations

import json
import unicodedata
from collections.abc import Generator, Iterable
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime

from sqlalchemy import Text, cast, delete, func, select, update
from sqlalchemy.orm import Session, sessionmaker

from readablestem.config import Settings
from readablestem.core.mathchars import STYLE_GROUPS, base_char, char_variant
from readablestem.core.notation import MAX_SYMBOL_CHARS, canonical_from_parts, canonical_symbol
from readablestem.core.types import (
    AppliedSymbol,
    ConversionOptions,
    DocumentResult,
    Element,
    Fix,
    Kind,
    NotationEntry,
    Status,
)
from readablestem.observability.logging import job_log_context
from readablestem.pipeline import notation_memory, notation_suggest
from readablestem.web.db import (
    Course,
    CourseGrant,
    CourseNotation,
    Job,
    JobStatus,
    ReviewEdit,
    utcnow,
)
from readablestem.web.page_images import RenderCache

MAX_NAME_CHARS = 200  # courses.name
MAX_NOTE_CHARS = 200  # notation_entries.note
MAX_COURSES = 50  # per user
MAX_ENTRIES = 200  # per course
SUGGESTION_DOCUMENTS = 5  # the course's latest finished documents read for suggestions

# The meanings an entry can have (`core.types.NotationMeaning`), as the form lists them.
MEANINGS: dict[str, str] = {
    "vector": "A vector",
    "matrix": "A matrix",
    "set": "A set",
    "operator": "An operator",
    "constant": "A constant",
    "unit": "A unit",
    "other": "Something else",
}
SYMBOL_EXAMPLES = (
    "“bold d”, “\\mathbf{d}”, “\U0001d41d”, “bold omega”, “double-struck R” or “v with an arrow”"
)
# A small starter set for an empty course, offered as editable rows (`add_starter`):
# the symbols most STEM courses write bold. The instructor ticks the ones the course uses and can
# change each symbol and its meaning; nothing is added until they press the button.
STARTER: tuple[tuple[str, str], ...] = (
    ("bold v", "vector"),
    ("bold a", "vector"),
    ("bold F", "vector"),
    ("bold r", "vector"),
    ("bold A", "matrix"),
    ("bold B", "matrix"),
)
MAX_ATTACH = 50  # documents added to a course at once
# What a decision that settled a style suggests the letter means.
_REMEMBERED_MEANING = {"bold": "vector", "double-struck": "set"}


# --------------------------------------------------------------------------- errors


@dataclass(frozen=True)
class FieldError:
    field_id: str  # the form control the error summary links to
    message: str


class NotationInvalid(Exception):
    """A course or entry form that was not saved. Messages never repeat what was typed."""

    def __init__(self, errors: list[FieldError], values: dict[str, str] | None = None) -> None:
        super().__init__("; ".join(e.message for e in errors))
        self.errors = errors
        self.values = values or {}


# --------------------------------------------------------------------------- views


@dataclass(frozen=True)
class CourseView:
    id: str
    name: str
    entries: int
    documents: int = 0  # live documents converted for or added to the course


@dataclass(frozen=True)
class EntryView:
    id: str
    symbol: str  # as the instructor wrote it
    canonical: str  # the styled letter itself
    words: str  # "bold d"
    latex: str | None
    meaning: str
    meaning_label: str
    note: str | None
    source: str  # "user", "review" or "document"

    @property
    def phrase(self) -> str:
        return notation_memory.phrase(self.canonical, self.meaning)


def _entry_view(row: CourseNotation) -> EntryView:
    return EntryView(
        id=row.id,
        symbol=row.symbol,
        canonical=row.canonical,
        words=notation_memory.describe(row.canonical),
        latex=notation_memory.latex_of(row.canonical),
        meaning=row.meaning,
        meaning_label=MEANINGS.get(row.meaning, row.meaning),
        note=row.note,
        source=row.source,
    )


def owned_course(session: Session, course_id: str, user_id: str) -> Course | None:
    """The user's course, or None (also for someone else's: ids cannot be probed)."""
    course = session.get(Course, course_id)
    return course if course is not None and course.user_id == user_id else None


def list_courses(session: Session, user_id: str, now: datetime | None = None) -> list[CourseView]:
    """The user's courses, by name, with how many symbols and live documents each has."""
    counts = (
        select(CourseNotation.course_id, func.count().label("n"))
        .group_by(CourseNotation.course_id)
        .subquery()
    )
    docs = (
        select(Job.course_id, func.count().label("n"))
        .where(Job.user_id == user_id, Job.retain_until > (now or utcnow()))
        .group_by(Job.course_id)
        .subquery()
    )
    rows = session.execute(
        select(Course.id, Course.name, func.coalesce(counts.c.n, 0), func.coalesce(docs.c.n, 0))
        .outerjoin(counts, counts.c.course_id == Course.id)
        .outerjoin(docs, docs.c.course_id == Course.id)
        .where(Course.user_id == user_id)
        .order_by(func.lower(Course.name), Course.created_at)
    ).all()
    return [CourseView(id=r[0], name=r[1], entries=int(r[2]), documents=int(r[3])) for r in rows]


def entries(course: Course) -> list[EntryView]:
    """A course's entries in the order they read best: by letter, then by style."""
    rows = sorted(course.notation, key=lambda r: (_sort_key(r.canonical), r.created_at))
    return [_entry_view(r) for r in rows]


def _sort_key(canonical: str) -> tuple[str, str]:
    first = unicodedata.normalize("NFD", canonical)[:1]
    return base_char(unicodedata.normalize("NFC", first)).casefold(), canonical


# --------------------------------------------------------------------------- validation


def clean_name(name: str, *, field_id: str = "name") -> str:
    """A course name: one line, 1 to MAX_NAME_CHARS characters."""
    cleaned = " ".join("".join(ch for ch in name if unicodedata.category(ch)[0] != "C").split())
    if not cleaned:
        raise NotationInvalid([FieldError(field_id, "Enter a name for the course.")])
    if len(cleaned) > MAX_NAME_CHARS:
        message = f"Keep the course name to {MAX_NAME_CHARS} characters or fewer."
        raise NotationInvalid([FieldError(field_id, message)], {field_id: cleaned})
    return cleaned


@dataclass(frozen=True)
class EntryInput:
    symbol: str
    canonical: str
    meaning: str
    note: str | None


def parse_entry(symbol: str, meaning: str, note: str) -> EntryInput:
    """Check an entry form. Raises NotationInvalid with every problem at once."""
    symbol = " ".join(symbol.split())
    note_text = " ".join(note.split())
    values = {"symbol": symbol, "meaning": meaning, "note": note_text}
    errors: list[FieldError] = []
    canonical = None
    if not symbol:
        errors.append(FieldError("symbol", f"Enter a symbol, for example {SYMBOL_EXAMPLES}."))
    elif len(symbol) > MAX_SYMBOL_CHARS:
        message = f"Keep the symbol to {MAX_SYMBOL_CHARS} characters or fewer."
        errors.append(FieldError("symbol", message))
    else:
        canonical = canonical_symbol(symbol)
        if canonical is None:
            message = (
                "That symbol was not recognized. Write one symbol another way, "
                "for example “bold d” or “\\mathbf{d}”."
            )
            errors.append(FieldError("symbol", message))
    if meaning not in MEANINGS:
        errors.append(FieldError("meaning", "Choose what the symbol means."))
    if len(note_text) > MAX_NOTE_CHARS:
        message = f"Keep the note to {MAX_NOTE_CHARS} characters or fewer."
        errors.append(FieldError("note", message))
    if errors or canonical is None:
        raise NotationInvalid(errors, values)
    return EntryInput(symbol, canonical, meaning, note_text or None)


# --------------------------------------------------------------------------- writes


def create_course(session: Session, user_id: str, name: str) -> Course:
    name = clean_name(name)
    count = session.scalar(select(func.count()).where(Course.user_id == user_id)) or 0
    if count >= MAX_COURSES:
        message = f"You can keep up to {MAX_COURSES} courses. Delete one you no longer use first."
        raise NotationInvalid([FieldError("name", message)], {"name": name})
    _refuse_same_name(session, user_id, name, field_id="name")
    course = Course(user_id=user_id, name=name)
    session.add(course)
    session.flush()
    return course


def rename_course(session: Session, course: Course, name: str) -> None:
    name = clean_name(name, field_id="rename")
    _refuse_same_name(session, course.user_id, name, field_id="rename", other_than=course.id)
    course.name = name


def course_named(session: Session, user_id: str, name: str) -> str | None:
    """The id of the owner's course with this name (as `create_course` compares names), if
    any: a second click on Add course finds the course the first one made (SW43)."""
    try:
        name = clean_name(name)
    except NotationInvalid:
        return None
    return session.scalar(
        select(Course.id)
        .where(Course.user_id == user_id, func.lower(Course.name) == name.lower())
        .limit(1)
    )


def same_entry(course: Course, entry: EntryInput) -> CourseNotation | None:
    """The course's entry that says exactly what `entry` says (symbol, meaning and note):
    a second click on Add made it already (SW43)."""
    row = _existing(course, entry.canonical)
    if row is None or (row.meaning, row.note or "") != (entry.meaning, entry.note or ""):
        return None
    return row


def _refuse_same_name(
    session: Session, user_id: str, name: str, *, field_id: str, other_than: str | None = None
) -> None:
    query = select(Course.id).where(
        Course.user_id == user_id, func.lower(Course.name) == name.lower()
    )
    if other_than is not None:
        query = query.where(Course.id != other_than)
    if session.scalar(query.limit(1)) is not None:
        message = "You already have a course with this name. Choose another name."
        raise NotationInvalid([FieldError(field_id, message)], {field_id: name})


def delete_course(session: Session, course: Course) -> None:
    """The course, its entries and the people it was open to. Jobs that used it keep their
    results and lose only the link (as the foreign key's ON DELETE SET NULL does, done here
    explicitly), so no grant covers them any more."""
    session.execute(update(Job).where(Job.course_id == course.id).values(course_id=None))
    session.execute(delete(CourseNotation).where(CourseNotation.course_id == course.id))
    session.execute(delete(CourseGrant).where(CourseGrant.course_id == course.id))
    session.delete(course)


def _existing(
    course: Course, canonical: str, other_than: str | None = None
) -> CourseNotation | None:
    return next(
        (r for r in course.notation if r.canonical == canonical and r.id != other_than), None
    )


def add_entry(session: Session, course: Course, entry: EntryInput, *, source: str = "user") -> None:
    if len(course.notation) >= MAX_ENTRIES:
        message = f"A course can keep up to {MAX_ENTRIES} symbols. Remove one first."
        raise NotationInvalid([FieldError("symbol", message)], _values(entry))
    same = _existing(course, entry.canonical)
    if same is not None:
        message = (
            f"This course already has {notation_memory.describe(entry.canonical)}. "
            "Edit that entry instead."
        )
        raise NotationInvalid([FieldError("symbol", message)], _values(entry))
    session.add(
        CourseNotation(
            course_id=course.id,
            symbol=entry.symbol,
            canonical=entry.canonical,
            meaning=entry.meaning,
            note=entry.note,
            source=source,
        )
    )
    session.flush()


def update_entry(session: Session, course: Course, row: CourseNotation, entry: EntryInput) -> None:
    if _existing(course, entry.canonical, other_than=row.id) is not None:
        message = (
            f"This course already has {notation_memory.describe(entry.canonical)} in another "
            "entry. Edit or remove that one instead."
        )
        raise NotationInvalid([FieldError("symbol", message)], _values(entry))
    row.symbol, row.canonical = entry.symbol, entry.canonical
    row.meaning, row.note = entry.meaning, entry.note
    session.flush()


def _values(entry: EntryInput) -> dict[str, str]:
    return {"symbol": entry.symbol, "meaning": entry.meaning, "note": entry.note or ""}


def add_starter(
    session: Session, course: Course, rows: list[tuple[str, str]]
) -> tuple[list[str], list[str]]:
    """Add the starter rows the instructor ticked, each as typed: (symbol, meaning). Returns
    (what was added, as phrases; the symbols as typed that could not be added: not a symbol this
    tool reads, already in the course, or no room). Nothing here is added unasked."""
    added: list[str] = []
    refused: list[str] = []
    for symbol, meaning in rows:
        try:
            entry = parse_entry(symbol, meaning, "")
            add_entry(session, course, entry)
        except NotationInvalid:
            refused.append(" ".join(symbol.split())[:MAX_SYMBOL_CHARS] or "(empty)")
            continue
        added.append(notation_memory.phrase(entry.canonical, entry.meaning))
    return added, refused


def attach_documents(
    session: Session, course: Course, job_ids: list[str], now: datetime | None = None
) -> int:
    """Put the owner's finished documents that belong to no course yet into `course` (they are
    listed under it, and their review screen and edit checks use its notation). Not redone:
    the conversion they have was made without it. A document that is not the owner's, is not
    finished, is a sample, has passed its deletion time or already has a course is skipped.
    Returns how many were added."""
    moment = now or utcnow()
    if not job_ids:
        return 0
    result = session.execute(
        update(Job)
        .where(
            Job.id.in_(job_ids[:MAX_ATTACH]),
            Job.user_id == course.user_id,
            Job.course_id.is_(None),
            Job.status == JobStatus.DONE,
            Job.is_sample.is_(False),
            Job.retain_until > moment,
        )
        .values(course_id=course.id)
    )
    return int(getattr(result, "rowcount", 0) or 0)


# --------------------------------------------------------------------------- suggestions


@dataclass(frozen=True)
class SuggestionView:
    """One symbol a course's documents use, for the suggestion form."""

    canonical: str
    words: str  # "bold d"
    latex: str | None
    meaning: str  # the guess
    where: str  # "2 equations, first on page 3"


def _where(found: notation_suggest.Suggestion) -> str:
    uses = "1 equation" if found.count == 1 else f"{found.count} equations"
    return f"{uses}, first on page {found.page}"


def _views(found: list[notation_suggest.Suggestion]) -> list[SuggestionView]:
    return [SuggestionView(s.canonical, s.words, s.latex, s.meaning, _where(s)) for s in found]


# What each document uses is kept in memory by all that a change of its result changes, so a write
# has to tell nobody: a course page would otherwise read its latest results at every view. It is
# looked up only for the documents of a course the route has checked, leaves `KEEP_S` after it was
# last asked for, and at once when the document is deleted in this process (`forget_job`).
KEEP_S = 10 * 60
USED = RenderCache(1024 * 1024, keep_s=KEEP_S, from_use=True)  # 1 to 10 KB for a document
# `result_version` is a review write and `output_version` any other new file of the document. The
# last two are for the file made again, which can change the result and neither count.
_MADE_FROM = (
    Job.id,
    Job.attempts,
    Job.result_version,
    Job.output_version,
    Job.html_stale,
    Job.html_version,
)


def forget_job(job_ids: Iterable[str]) -> None:
    """Drop what is kept of these jobs (they were deleted or expired)."""
    USED.forget_job(job_ids)


def _used_in(session: Session, job_id: str, made_from: tuple) -> notation_suggest.Used:
    kept = USED.get(job_id, made_from, "used")
    if kept is not None:
        return {key: (count, page) for key, (count, page) in json.loads(kept).items()}
    # Read with the text, in one statement: the result may have changed since `made_from` was.
    text = cast(Job.result_json, Text).label("text")
    row = session.execute(select(*_MADE_FROM, text).where(Job.id == job_id)).one_or_none()
    if row is None:
        return {}
    try:
        used = notation_suggest.used_in(row.text or "")
    except ValueError:  # a result that no longer validates: nothing to read from it
        used = {}
    USED.drop_job(job_id)
    USED.put(job_id, tuple(row)[:-1], "used", json.dumps(used).encode())
    return used


def course_suggestions(
    session: Session, course: Course, job: Job | None = None
) -> list[SuggestionView]:
    """The notation the course's documents use that the course does not have yet: those of
    `job` when given (one of the course's), else the course's latest finished documents.
    Empty with the feature off or when the course has no room left."""
    if len(course.notation) >= MAX_ENTRIES:
        return []
    asked = select(*_MADE_FROM).where(
        Job.course_id == course.id, Job.status == JobStatus.DONE, Job.result_json.is_not(None)
    )
    if job is not None:
        asked = asked.where(Job.id == job.id)
    else:
        asked = asked.order_by(Job.created_at.desc()).limit(SUGGESTION_DOCUMENTS)
    used = [_used_in(session, row.id, tuple(row)) for row in session.execute(asked).all()]
    known = {r.canonical for r in course.notation}
    room = MAX_ENTRIES - len(course.notation)
    found = notation_suggest.suggest(used, known=known, limit=room)
    return _views(found[: notation_suggest.MAX_SUGGESTIONS])


def add_suggested(
    session: Session,
    course: Course,
    offered: list[SuggestionView],
    picks: dict[str, str],
) -> tuple[list[str], int]:
    """Add the ticked suggestions to the course (source "document"). `picks` maps a ticked
    key to the meaning the instructor chose; a key that was not offered, or a meaning that
    is not one of `MEANINGS`, is skipped. Returns (what was added, as phrases; how many
    ticked ones were skipped)."""
    offered_keys = {view.canonical for view in offered}
    added: list[str] = []
    skipped = 0
    for key, meaning in picks.items():
        if key not in offered_keys or meaning not in MEANINGS:
            skipped += 1
            continue
        entry = EntryInput(
            symbol=notation_memory.describe(key), canonical=key, meaning=meaning, note=None
        )
        try:
            add_entry(session, course, entry, source="document")
        except NotationInvalid:  # added meanwhile, or the course is full
            skipped += 1
            continue
        added.append(notation_memory.phrase(key, meaning))
    return added, skipped


# --------------------------------------------------------------------------- conversion


def notation_entries(rows: Iterable[CourseNotation]) -> list[NotationEntry]:
    """Stored rows as the pipeline's entries (rows that no longer validate are skipped)."""
    out = []
    for row in rows:
        values = {
            "symbol": row.symbol,
            "canonical": row.canonical,
            "meaning": row.meaning,
            "note": row.note,
            "source": row.source,
        }
        try:
            out.append(NotationEntry.model_validate(values))
        except ValueError:
            continue
    return out


def conversion_options(
    factory: sessionmaker[Session], settings: Settings, job_id: str, held: Session | None = None
) -> ConversionOptions | None:
    """The job's run options: its course notation (when the feature is on and the course
    has entries), its exam choice (`Job.exam_mode`, the upload form's box), its language
    (`Job.language`, the form's select) and whether its
    scanned and handwritten pages are converted (`Job.image_pages`, the form's other box; the
    feature flag only offers it, so a job that did not ask for it never has it). None when
    the job has neither a course, nor an exam, nor a language, and the settings' own flags are
    what it needs. `held`: the session the caller has open, if it has one (`db.read_scope`)."""
    from readablestem.web.db import read_scope

    with read_scope(factory, held) as session:
        job = session.get(Job, job_id)
        if job is None:
            return None
        exam = bool(job.exam_mode)
        chosen = job.language or None
        image_pages = settings.image_pages_for(job.image_pages)
        found: list[NotationEntry] = []
        if job.course_id is not None:
            course = owned_course(session, job.course_id, job.user_id)
            if course is not None:
                found = notation_entries(course.notation)
    if (
        not found
        and not exam
        and not chosen
        and not image_pages
        and not settings.feature_image_pages
    ):
        return None
    options = ConversionOptions.from_settings(settings)
    return options.model_copy(
        update={
            "notation": found,
            "exam_mode": exam,
            "image_pages": image_pages,
            "language": chosen,
        }
    )


def applied_record(
    job: Job, result: DocumentResult, handed: Iterable[NotationEntry]
) -> list[AppliedSymbol] | None:
    """What to keep with a finished conversion of the symbols it was handed (`handed`: the
    entries the worker passed to the pipeline, `conversion_options`): each one's key and
    meaning, nothing else. None where no course notation was in play: the feature is off, the
    job has no course, or the document is not a PDF (a source file never gets the course's
    list). An empty list says the course had no symbols then. User content: it is stored with
    the result, deleted with the job and never logged."""
    if job.course_id is None or result.origin != "pdf":
        return None
    return [AppliedSymbol(canonical=e.canonical, meaning=e.meaning) for e in handed]


def applied_phrases(record: list[AppliedSymbol] | None) -> list[str] | None:
    """The record kept with a result (`applied_record`) as the job page lists it, "bold d is
    a vector"; None when there is no record (never a guess from the course as it is now)."""
    if record is None:
        return None
    return [notation_memory.phrase(symbol.canonical, symbol.meaning) for symbol in record]


@contextmanager
def in_force(
    factory: sessionmaker[Session], settings: Settings, job_id: str, held: Session | None = None
) -> Generator[ConversionOptions | None]:
    """The job's course notation in force (`pipeline.options`) for checks run outside a
    conversion: a reviewer's equation edit is checked with the same course evidence as
    the model's proposal was (`web.edit_check`). Nothing changes without one. Gives the
    options now in force; None: the settings' own. `held`: as `conversion_options` takes it.

    It is also where the web process says which job it is running pipeline code for: every
    site that runs a step or a check on a job's elements outside the worker (a re-read, a
    decision's checks, a page view's rendering) is inside it, so the job's id is on every line
    that code logs, `core.triage`'s report of a pair the closed list does not hold among them."""
    with job_log_context(job_id):
        found = conversion_options(factory, settings, job_id, held)
        if found is None:
            yield None
            return
        from readablestem.pipeline import options

        with options.using(found):
            yield found


def job_course(session: Session, job: Job) -> Course | None:
    """The course a job was converted for (only one of its owner's)."""
    if job.course_id is None:
        return None
    return owned_course(session, job.course_id, job.user_id)


# --------------------------------------------------------------------------- review


@dataclass(frozen=True)
class RememberOffer:
    """ "Remember for Physics 1: bold ω is a vector" after a decision."""

    course_id: str
    course_name: str
    symbol: str  # the notation key
    meaning: str

    @property
    def phrase(self) -> str:
        return notation_memory.phrase(self.symbol, self.meaning)


@dataclass
class CardNotation:
    """What the course notation says about the equation on screen."""

    course_name: str
    lines: list[str] = field(default_factory=list)  # "bold d is a vector"
    # Letters the course writes bold that this PDF's text cannot show bold, plain in the
    # proposal: why the style check asked (`equation_step._course_bold_unseen`).
    unseen: list[str] = field(default_factory=list)


def _bold_and_styled(mathml: str | None) -> dict[str, str]:
    """Letters a MathML proposal uses as a bold or double-struck variable, by key."""
    if not mathml:
        return {}
    from readablestem.pipeline.equation_step import _mathml_letters

    try:
        letters = _mathml_letters(mathml)
    except Exception:  # a stored proposal that no longer parses: nothing to offer
        return {}
    out = {}
    for letter, found in letters.items():
        if not letter.isalpha():
            continue
        if found.var_bold:
            key = canonical_from_parts(letter, "bold")
            if key is not None:
                out[key] = "bold"
        if found.styled["double-struck"]:
            key = canonical_from_parts(letter, "double-struck")
            if key is not None:
                out[key] = "double-struck"
    return out


def settled_symbols(element: Element | None, fix: Fix, edit: ReviewEdit | None) -> list[str]:
    """Styled letters a reviewer's decision settled, as notation keys.

    An edit: the bold or double-struck letters of the new LaTeX that the proposal before
    it did not have (the review screen's "Use bold ω" is such an edit). An accept: the
    bold or double-struck letters of a proposal that carries the failed style check
    (`style_mismatch`) that the PDF's text layer does not show in that style. A style
    difference is a note since 2026-12-05 (`core.triage.REASONS`), so a proposal reaches an
    accept only when a person opens its note and accepts it, not because it asked
    (`course_notation_mismatch` is on a letter the course's notation has settled already, and
    accepting it learns nothing new). The loop learns from edits and from
    those accepts."""
    if fix.kind is not Kind.EQUATION or fix.equation is None or edit is None:
        return []
    from readablestem.pipeline.equation_step import evidence

    after = _bold_and_styled(fix.equation.mathml)
    if edit.action == "edit" and fix.status is Status.EDITED:
        before_eq = (edit.before or {}).get("equation") or {}
        before = _bold_and_styled(before_eq.get("mathml") if isinstance(before_eq, dict) else None)
        return [key for key in after if key not in before]
    if edit.action == "accept" and fix.status is Status.ACCEPTED:
        asked = any(not c.passed and c.code == "style_mismatch" for c in fix.checks)
        if not asked:
            return []
        layer = evidence(element).text if element is not None else ""
        shown = {
            canonical_from_parts(base_char(ch), char_variant(ch))
            for ch in layer or ""
            if char_variant(ch) is not None
        }
        return [key for key in after if key not in shown]
    return []


def remember_offer(
    session: Session, job: Job, result: DocumentResult, element_id: str
) -> RememberOffer | None:
    """After a decision on `element_id`: the first styled letter it settled that the
    job's course does not have yet, as an offer to remember it; else None."""
    course = job_course(session, job)
    fix = result.fix_for(element_id)
    if course is None or fix is None:
        return None
    edit = session.scalar(
        select(ReviewEdit)
        .where(ReviewEdit.job_id == job.id, ReviewEdit.element_id == element_id)
        .order_by(ReviewEdit.created_at.desc(), ReviewEdit.id.desc())
        .limit(1)
    )
    element = next((e for e in result.elements if e.id == element_id), None)
    known = {r.canonical for r in course.notation}
    for key in settled_symbols(element, fix, edit):
        if key in known or len(course.notation) >= MAX_ENTRIES:
            continue
        group = STYLE_GROUPS.get(char_variant(key) or "", "")
        meaning = _REMEMBERED_MEANING.get(group)
        if meaning is not None:
            return RememberOffer(course.id, course.name, key, meaning)
    return None


def card_notation(
    session: Session, job: Job, element: Element | None, fix: Fix | None
) -> CardNotation | None:
    """The course entries about the letters of an equation (in its PDF text or its
    proposal), for its review card; None without a course, entries or a match."""
    if fix is None or fix.kind is not Kind.EQUATION:
        return None
    course = job_course(session, job)
    if course is None or not course.notation:
        return None
    from readablestem.pipeline.equation_step import (
        _course_bold_unseen,
        _layer_letters,
        _mathml_letters,
        evidence,
    )

    text = (evidence(element).text if element is not None else None) or ""
    try:
        proposal = _mathml_letters(fix.equation.mathml) if fix.equation else {}
    except Exception:  # a stored proposal that no longer parses
        proposal = {}
    letters = {base_char(ch) for ch in text if ch.isalpha()} | set(proposal)
    card = CardNotation(course.name)
    card.lines = [
        view.phrase
        for view in entries(course)
        if notation_memory.base_letter(view.canonical) in letters
    ]
    if not card.lines:
        return None
    if text:
        layer = _layer_letters(text, (element.regular_letters if element else None) or "")
        course_bold = notation_memory.course_bold_letters(notation_entries(course.notation))
        card.unseen = sorted(
            letter
            for letter in _course_bold_unseen(layer, course_bold)
            if letter in proposal
            and proposal[letter].var_plain
            and not (proposal[letter].var_bold or proposal[letter].other_bold)
        )
    return card

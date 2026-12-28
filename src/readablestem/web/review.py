"""Reviewer decisions on fixes: accept, edit or reject, applied to a `DocumentResult`.

The web route owns the transaction; this module owns the rules:

- accept: only a fix with a proposal that passed every error-level check (an abstained
  fix has nothing to accept, and an invalid proposal must be edited, which re-validates
  it; the reviewer can also keep the original by rejecting it), and never with a field
  of the form changed from the proposal (the change would be dropped silently: the
  reviewer is asked to save it or undo it),
- edit: the reviewer's LaTeX / alt text / heading level (and a figure's long
  description, `pipeline.figure_details`) goes through the same cleaning
  and deterministic validators as model output (`equation_step.clean_latex`,
  `validate.clean_alt`, `pipeline.validate`) before it is stored; error-level failures
  are shown back to the reviewer, nothing is saved. LaTeX also gets the proposal's
  checks against the PDF's own text (`web.edit_check`: symbols, a vector's bold,
  signs): an edit that differs there where it changes the meaning is not used unless
  the reviewer chooses "Use my edit anyway" (`anyway`). An edit that changes nothing is
  refused too ("Nothing changed"), so it is never counted as a correction. A heading
  level the output's outline repair would change (one that skips a level after the
  heading before it) is refused, with the levels that fit; so is accepting a proposed
  level the repair would change (after a heading before it was rejected or changed),
- reject: the original stays in the document, flagged.

Every decision the pipeline asks for is
meaning-level ("Review tiers"), so each is opened and decided on its own; repeated
headings are already one decision (`apply_group`).

A table is edited one change at a time (`edit_table`, the "tables" section below): use
the grid read from the PDF (`Element.table`), make the first row or column a header or
not, or change one cell's text (a maths cell's LaTeX goes through an equation's edit
checks, `web.edit_check.check_cell_edit`, against the PDF's text in that cell: one that
differs where it changes the meaning is used only with "Use my edit anyway"). Each is
refused, with nothing saved, when it would leave the grid with a
structural problem it did not have (`core.types.grid_problems`).

A heading decision can change the level the output writes for later headings (the
children of a rejected heading move up together). Stored levels are not rewritten, so
restoring the heading puts them back; instead `heading_places` tells the review screen
the level each heading is written at, and `ReviewChange.moved` names the other headings
a decision moved.

It also decides the order of the review screen. A reviewer's time should go where the
risk is, so fixes are grouped by kind (equations, then figures, then tables, then
headings); within a
group the ones still waiting for a decision come first, in page and reading order, then
the ones accepted with an optional note (`Fix.review == "optional"`), then the ones
already accepted or decided (both collapsed on the page).

Decisions, not fixes, are what a reviewer makes: repeated headings that share a
`Fix.group_key` (`pipeline.heading_step`) are one decision. `apply_group` keeps them all
as headings, gives them all one level, or makes them all bold text, in one transaction.

Every review write counts itself on the job (`bump_result_version`, `jobs.result_version`),
and every decision form carries the number its page was drawn at. A write that acts on one
item (or on the members of a group) is refused only when a write since then touched one of
those (`routes.review.refuse_stale`, read from the `ReviewEdit` rows that record each write's
number); a write that depends on the whole document (Undo, a page edit that moves other
elements) is refused when anything changed (`is_stale`). Either way, the write is made on the
newest stored result, never on the copy the page was drawn from.

Validators, speech and the HTML assembler are looked up on their modules at call time,
so tests (and other work packages' stubs) can be swapped in with monkeypatch.
"""

from __future__ import annotations

import logging
import re
from collections import Counter
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date
from typing import TYPE_CHECKING, Any

from readablestem.core import inline, triage
from readablestem.core.types import (
    CELL_PART_MARKS,
    KEPT_ORIGINAL_STATUSES,
    PENDING_STATUSES,
    CellPart,
    Check,
    DocumentResult,
    Element,
    EquationFix,
    Fact,
    FigureFix,
    Fix,
    HeadingFix,
    Kind,
    Note,
    Status,
    TableCell,
    TableFix,
    TableGrid,
    grid_problems,
)
from readablestem.pipeline.assemble import equation_number
from readablestem.pipeline.notices import TEXT_DECISION_KINDS, TEXT_NOTICE_OF
from readablestem.pipeline.page_type import KEPT_IMAGE_REASONS, KEPT_PAGE_REASONS
from readablestem.pipeline.speech import SPEECH_VERSION
from readablestem.web import reading_chips
from readablestem.web.db import db_safe
from readablestem.web.messages import explain_check

if TYPE_CHECKING:
    from fastapi import Request

    from readablestem.pipeline.assemble import Stamp
    from readablestem.web.db import Job
    from readablestem.web.page_edits import StructureChange

logger = logging.getLogger(__name__)

ACTIONS = ("accept", "edit", "reject")
STATUS_FOR_ACTION = {"accept": Status.ACCEPTED, "edit": Status.EDITED, "reject": Status.REJECTED}
# A figure's alt text saved without deciding (the form's "Save for later"): posted as its
# own action, applied as an edit that leaves a waiting item waiting (`apply_review(keep_open)`).
SAVE_ONLY = "save"
_TICKED = {"on", "true", "1"}
# "Keep without a description" is the one choice that takes a description away from students
# who use a screen reader, so it is made with a tick box, not by one click.
FIGURE_KEEP_ACK = (
    "Check the box to confirm. Students who use a screen reader will get no description of "
    "this figure."
)
# "Describe it in words" on an item kept as a picture (T3-16): the text becomes the image's
# alt text after the same checks as any alt text (`describe_in_words`).
DESCRIBE = "describe"
# "Ask the model to read it again" and "Not an equation" on an equation card (WS8.5, WS4.5):
# structural writes of the decision route (`routes.edits.read_again`, `not_an_equation`),
# undone as one entry.
REREAD = "reread"
OTHER_READING = "other_reading"  # the other reading of a symbol, in every place of a group
NOT_EQUATION = "not_equation"
# The `ReviewEdit.action` of those two writes: Undo of one lands on the item, not on the page tools.
ITEM_WRITES = frozenset({"read_again", NOT_EQUATION})
MAX_LATEX_CHARS = 5000
TEXT_EDIT_ELSEWHERE = (
    "Change the words of this text with “Change the words” on the page, then choose Looks right; "
    "or keep it as a picture."
)
MAX_ALT_CHARS = 1000

# Review screen groups, in priority order, and the slug each has in URLs and anchors.
# A wrong table changes what a student reads as much as a wrong figure description, so
# tables come before headings.
GROUP_SLUGS = {
    Kind.EQUATION: "equations",
    Kind.FIGURE: "figures",
    Kind.TABLE: "tables",
    Kind.HEADING: "headings",
    # Text with a decision of its own: read from a picture of a scanned or handwritten page
    # (ADR 0007), or a paragraph or list item layout doubts (`pipeline.notices.text_decisions`).
    # Accept it; a scanned page's text can also be kept as the picture. Its words are
    # changed in the split view (`web.page_edits.edit_text`).
    Kind.PARAGRAPH: "text",
    Kind.LIST_ITEM: "list-items",
}
GROUP_KINDS = tuple(GROUP_SLUGS)
# The kinds whose proposal is the element's own text.
TEXT_FIX_KINDS = TEXT_DECISION_KINDS
# Waiting for a decision: a proposal to check, or nothing usable (the reviewer can write
# one, or reject to confirm the original stays).
PENDING = PENDING_STATUSES
NOT_CONVERTED = frozenset({Status.FAILED, Status.ABSTAINED})


@dataclass
class FieldError:
    field_id: str  # id of the form control, for the error summary link
    message: str


class ReviewInvalid(Exception):
    """The reviewer's input was not saved. Messages are shown to that reviewer only and
    never logged; they may name what was typed (an unknown command), never other content."""

    def __init__(self, errors: list[FieldError], values: dict[str, str] | None = None) -> None:
        super().__init__("review input rejected")
        self.errors = errors
        self.values = values or {}  # the reviewer's input, re-shown in the form
        # The edit was refused only because it differs from the PDF where that changes the
        # meaning: the form offers "Use my edit anyway" (`apply_review(..., anyway=True)`).
        self.override = False
        # The id of the job row the write found for its owner, set by the writer
        # (`routes/edits.write_review`, `write_structure`) once the ownership check has
        # passed: a redirect after a refusal is built from it, never from the request.
        self.job_id = ""


class ReviewStale(Exception):
    """The form was drawn before a review write that matters to it (another tab, window or
    person): nothing is applied (`is_stale`, `routes.review.refuse_stale`)."""

    def __init__(self, job_id: str, changed: Sequence[str] = ()) -> None:
        super().__init__("review form out of date")
        self.job_id = job_id  # the owned job row's id, as on `ReviewInvalid`
        # The elements the write acts on that changed after the page was drawn, when that is
        # what refused it (empty: the document changed in a way that touches every item).
        self.changed = list(changed)


# --------------------------------------------------------------------------- versions

_VERSION = re.compile(r"[0-9]{1,9}")  # ASCII digits only, like _LEVEL


def bump_result_version(job: Job) -> int:
    """Count one more review write on the job (`jobs.result_version`) and return the new
    number. Called inside the write's transaction, after the job row was locked, so two
    writes never share a number; the forms of the page drawn after it carry it."""
    job.result_version = (job.result_version or 0) + 1
    return job.result_version


READ_TAKEN_BACK = "The student page no longer says it was read against the original."


def store_change(
    request: Request,
    job: Job,
    result: DocumentResult,
    changes: Sequence[ReviewChange | StructureChange],
) -> int:
    """Store the result a review write or a page edit has changed (`changes`), and count the
    write (its number is returned). Every such write goes through here, because a change to what
    students get takes back "I have read it against the PDF" (nobody has read this version), and
    the write's notice says so; "Looks right" on an optional note changes nothing they get. The
    caller has marked the file out of date (`output.output_changed`)."""
    if not all(isinstance(c, ReviewChange) and c.same_content for c in changes):
        take_back_reading(request, result)
    job.result_json = db_safe(result.model_dump(mode="json", exclude={"html"}))
    return bump_result_version(job)


def take_back_reading(request: Request, result: DocumentResult) -> None:
    """The document is about to change: nobody has read the new version."""
    from readablestem.web.deps import say_also

    if result.read_through_on is not None:
        result.read_through_on = None
        say_also(request, READ_TAKEN_BACK)


def is_stale(current: int | None, sent: str) -> bool:
    """A form drawn at another version than the job's now. A form without the field (a
    page opened before the guard existed, a script) is not stale: the guard is there for
    tabs left open, not as a lock."""
    sent = sent.strip()
    if not sent:
        return False
    return not _VERSION.fullmatch(sent) or int(sent) != (current or 0)


@dataclass
class ReviewChange:
    fix: Fix
    action: str
    before: dict[str, Any]
    after: dict[str, Any]
    warnings: list[Check] = field(default_factory=list)
    # Other headings the output now writes at a different level (reading order).
    moved: list[str] = field(default_factory=list)
    # What an edit changed, when "edited" alone does not say (a table: which cell, which
    # headers). Positions and fixed words only, never the document's text.
    note: str = ""
    # An edit used although it differs from the PDF where it changes the meaning.
    anyway: bool = False
    # A figure's text saved without deciding ("Save for later"): the item still waits.
    kept_open: bool = False
    # What the same edit changed in another fix: a table cell and the equation behind it are one
    # reading (`pipeline.table_math`), so editing one writes the other. Recorded and undone with it.
    also: list[ReviewChange] = field(default_factory=list)

    @property
    def checked_note(self) -> bool:
        """An optional note the tool accepted, now checked by a person ("Looks right")."""
        return (
            self.action == "accept"
            and self.before.get("status") == Status.ACCEPTED.value
            and not self.before.get("reviewed")
        )

    @property
    def same_content(self) -> bool:
        """Students get the same: a person only looked at what was there, or undid that."""
        kept = (SNAPSHOT_FIELDS | LATER_SNAPSHOT_FIELDS) - {"checks", "reviewed"}
        return all(self.before.get(name) == self.after.get(name) for name in kept)

    @property
    def element_id(self) -> str:
        return self.fix.element_id

    @property
    def every(self) -> list[ReviewChange]:
        """This change and the ones it wrote through to."""
        return [self, *self.also]


@dataclass
class FixGroup:
    """One kind's fixes as the review screen shows them."""

    kind: Kind
    pending: list[Fix]  # waiting for a decision, page and reading order
    done: list[Fix]  # accepted (no note), edited or rejected, page and reading order
    optional: list[Fix] = field(default_factory=list)  # accepted with an optional note
    name: str = ""  # a slug of its own ("pages": the figures that are kept images)

    @property
    def slug(self) -> str:
        return self.name or GROUP_SLUGS[self.kind]

    @property
    def units(self) -> list[list[Fix]]:
        """The decisions waiting: one per fix, one per group (`Fix.group_key`), the
        higher risk bands first (`triage.risk_rank`), each band in page order."""
        return sorted(triage.units(self.pending), key=lambda unit: triage.risk_rank(unit[0]))


# --------------------------------------------------------------------------- order


def needs_attention(status: Status | str) -> bool:
    return Status(status) in PENDING


def kind_for_slug(slug: str) -> Kind | None:
    return next((kind for kind, s in GROUP_SLUGS.items() if s == slug), None)


def _positions(result: DocumentResult) -> dict[str, tuple[int, int, int]]:
    """element_id -> (group rank, page, reading order): the review screen's sort key."""
    elements = {e.id: e for e in result.elements}
    far = 1 << 30  # a fix whose element is missing goes last in its group
    out = {}
    for fix in result.fixes:
        if fix.kind not in GROUP_SLUGS:
            continue
        element = elements.get(fix.element_id)
        page, order = (element.page, element.order) if element else (far, far)
        out[fix.element_id] = (GROUP_KINDS.index(fix.kind), page, order)
    return out


KEPT_IMAGES_SLUG = "pages"


def kept_images_apart(groups: list[FixGroup]) -> list[FixGroup]:
    """The figure group split in two for the list view: the figures, then the pages and
    handwriting kept as pictures (`is_kept_image`), which are not figures in words."""
    out: list[FixGroup] = []
    for group in groups:
        if group.kind is not Kind.FIGURE:
            out.append(group)
            continue
        for name, kept in (("", False), (KEPT_IMAGES_SLUG, True)):
            part = FixGroup(
                group.kind,
                pending=[f for f in group.pending if is_kept_image(f) is kept],
                done=[f for f in group.done if is_kept_image(f) is kept],
                optional=[f for f in group.optional if is_kept_image(f) is kept],
                name=name,
            )
            if part.pending or part.done or part.optional:
                out.append(part)
    return out


def group_fixes(result: DocumentResult) -> list[FixGroup]:
    """Non-empty groups in priority order (equations, figures, tables, headings, text, list
    items). Places decided together are listed together, under the kind of the first one: a
    paragraph and the list items after it can be one decision."""
    position = _positions(result)
    first_of: dict[str, Kind] = {}
    for f in sorted(
        (f for f in result.fixes if is_same_group_key(f.group_key or "")),
        key=lambda f: position[f.element_id][1:],
    ):
        first_of.setdefault(f.group_key or "", f.kind)
    groups = []
    for kind in GROUP_KINDS:
        fixes = sorted(
            (f for f in result.fixes if first_of.get(f.group_key or "", f.kind) is kind),
            key=lambda f: position[f.element_id][1:],
        )
        if fixes:
            pending = [f for f in fixes if f.status in PENDING]
            optional = [f for f in fixes if f.status not in PENDING and f.optional_note]
            done = [f for f in fixes if f.status not in PENDING and not f.optional_note]
            groups.append(FixGroup(kind, pending, done, optional))
    return groups


def item_numbers(result: DocumentResult) -> dict[str, int]:
    """element_id -> 1-based number within its kind, in reading order. Stable while the
    reviewer works (unlike a position in the review order, which changes after every
    decision), so "Equation 3" means the same equation in every message. Equations that are
    named by their printed number (`_printed_equations`) are counted after the others."""
    position = _positions(result)
    printed = _printed_equations(result)
    numbers: dict[str, int] = {}
    for kind in GROUP_KINDS:
        ordered = sorted(
            (f.element_id for f in result.fixes if f.kind is kind and not is_kept_image(f)),
            key=lambda element_id: (element_id in printed, position[element_id]),
        )
        numbers.update({element_id: i for i, element_id in enumerate(ordered, start=1)})
    # A page kept as a picture is named by its page (`item_labels`), not as a figure.
    numbers.update({f.element_id: 0 for f in result.fixes if is_kept_image(f)})
    return numbers


# "Table 4" (or "Table 2.1") at the start of a table's caption, as printed.
_PRINTED_TABLE_NUMBER = re.compile(r"\s*table\s+(\d+(?:[.\-]\d+)*[a-z]?)\b", re.IGNORECASE)


def item_labels(result: DocumentResult) -> dict[str, str]:
    """element_id -> the item's name in messages ("Equation 3", "Table 4"). Numbers count
    within a kind (`item_numbers`), except where the document prints its own. Tables carry the
    number their captions print when every table has a "Table N" caption and no two share one:
    a table the detector missed would otherwise shift every number, and the card titled
    "Table 3" would show the caption "Table 4". An equation carries its printed number
    ("Equation 2.4"), and the others are then "Unnumbered equation 3"."""
    from readablestem.web.messages import KIND_LABELS

    numbers = item_numbers(result)
    labels: dict[str, str] = _kept_image_labels(result)
    for fix in result.fixes:
        if fix.element_id in numbers and fix.element_id not in labels:
            kind = KIND_LABELS.get(fix.kind, fix.kind.value.title())
            labels[fix.element_id] = f"{kind} {numbers[fix.element_id]}"
    if numbered := _printed_equations(result):
        for fix in result.fixes:
            if fix.kind is Kind.EQUATION and not is_kept_image(fix):
                number = numbered.get(fix.element_id)
                labels[fix.element_id] = (
                    f"Equation {number}"
                    if number
                    else f"Unnumbered equation {numbers[fix.element_id]}"
                )
    captions = {e.id: e.caption for e in result.elements if e.kind is Kind.TABLE}
    printed: dict[str, str] = {}
    for fix in result.fixes:
        if fix.kind is not Kind.TABLE or fix.element_id in printed:
            continue
        found = _PRINTED_TABLE_NUMBER.match(captions.get(fix.element_id) or "")
        if found is None:
            return labels  # one without: ordinals for all, so no two names clash
        printed[fix.element_id] = found.group(1)
    if len(set(printed.values())) == len(printed):
        labels.update({eid: f"Table {number}" for eid, number in printed.items()})
    return labels


# One printed number, with a letter or a prime at most: not "(1) (2)", and not "*".
_ONE_NUMBER = re.compile(r"[^\s()\[\],;]*\d[^\s()\[\],;]*")


def _printed_equations(result: DocumentResult) -> dict[str, str]:
    """element_id -> the number printed beside the equation ("2.4"). Empty when two equations
    share one (chapters joined in one file): a name must mean one item."""
    shown = {f.element_id for f in result.fixes if f.kind is Kind.EQUATION and not is_kept_image(f)}
    printed = {
        e.id: number
        for e in result.elements
        if e.id in shown
        and (number := equation_number(e.equation_label))
        and _ONE_NUMBER.fullmatch(number)
    }
    return printed if len(set(printed.values())) == len(printed) else {}


def _kept_image_labels(result: DocumentResult) -> dict[str, str]:
    """ "Page 3" for a page kept as a picture; "Handwriting on page 3" for handwriting on a
    typed page ("Handwriting 2 on page 3" when there is more than one there)."""
    page_of = {e.id: e.page + 1 for e in result.elements}
    kept = [f for f in result.fixes if is_kept_image(f) and f.element_id in page_of]
    labels: dict[str, str] = {}
    regions: dict[int, list[str]] = {}
    for fix in kept:
        page = page_of[fix.element_id]
        if fix.reason in KEPT_PAGE_REASONS:
            labels[fix.element_id] = f"Page {page}"
        else:
            regions.setdefault(page, []).append(fix.element_id)
    position = _positions(result)
    for page, ids in regions.items():
        ids.sort(key=position.__getitem__)
        for n, element_id in enumerate(ids, start=1):
            which = f" {n}" if len(ids) > 1 else ""
            labels[element_id] = f"Handwriting{which} on page {page}"
    return labels


def next_to_review(result: DocumentResult, element_id: str) -> str | None:
    """The first decision still waiting after `element_id` in review order, wrapping
    round to the first one; None when nothing is left. A group is one decision, named by
    its first member still waiting (`review_anchor` finds its card).

    After one member of a group was decided on its own, the rest of its group is still
    the decision at hand, so that comes first."""
    position = _positions(result)
    fix = result.fix_for(element_id)
    own_group = fix.group_key if fix is not None else None
    if own_group:
        rest = [
            f.element_id
            for f in group_members(result, own_group)
            if f.pending and f.element_id != element_id
        ]
        if rest:
            return rest[0]
    heads = [
        unit[0].element_id
        for g in group_fixes(result)
        for unit in g.units
        if unit[0].element_id != element_id
    ]

    def place(eid: str) -> tuple[int, int, int, int] | None:
        """Where an element stands in the walk: its kind section, its risk band, then
        its page and reading order."""
        at, member = position.get(eid), result.fix_for(eid)
        return None if at is None or member is None else (at[0], triage.risk_rank(member), *at[1:])

    here = place(element_id)
    later = [e for e in heads if here is not None and (place(e) or here) > here]
    remaining = later or heads
    return remaining[0] if remaining else None


def next_note(result: DocumentResult, element_id: str, *, same_page: bool) -> str | None:
    """The next optional note nobody has checked after `element_id` in page and reading
    order, wrapping round (`same_page`: on its page only); None when none is left. Where a
    reviewer lands after deciding something that was not a decision: among the notes."""
    elements = {e.id: e for e in result.elements}
    here = elements.get(element_id)

    def place(fix: Fix) -> tuple[int, int] | None:
        element = elements.get(fix.element_id)
        return None if element is None else (element.page, element.order)

    notes = sorted(
        (
            (at, f.element_id)
            for f in result.fixes
            if f.optional_note
            and f.kind in GROUP_KINDS
            and f.element_id != element_id
            and (at := place(f)) is not None
            and (not same_page or here is None or at[0] == here.page)
        ),
    )
    if not notes:
        return None
    start = (here.page, here.order) if here is not None else (-1, -1)
    return next((eid for at, eid in notes if at > start), notes[0][1])


def review_anchor(result: DocumentResult, element_id: str) -> str:
    """The id of the card that shows this fix on the review screen while it waits: its
    own, or its group's."""
    fix = result.fix_for(element_id)
    if fix is not None and fix.group_key and fix.pending:
        return group_anchor(fix.group_key)
    return f"item-{element_id}"


def group_anchor(group_key: str) -> str:
    return f"group-card-{group_key}"


# --------------------------------------------------------------------------- one fix


def has_proposal(fix: Fix) -> bool:
    # A paragraph's or list item's proposal is its text, which lives on its element (ADR 0007).
    # A figure's is its alt text, or the word that it is decorative: one with neither (the
    # reader wrote nothing) has nothing to accept. Accepted, it reached students as a picture
    # marked "Not converted" without the tick box "Keep without a description" asks for.
    if fix.figure is not None and not (fix.figure.alt.strip() or fix.figure.decorative):
        return False
    return fix.kind in TEXT_FIX_KINDS or any(
        p is not None for p in (fix.equation, fix.figure, fix.heading, fix.table)
    )


def can_accept(fix: Fix) -> bool:
    """Only a proposal that passed every error-level check may be accepted as it is;
    anything else goes through "Save changes", which validates it again. So does a figure whose
    copy of the picture is lost or unreliable (`figure_details.writing_lost_open`): what it holds
    is the model's uncorrected reading, for a person to correct."""
    from readablestem.pipeline import figure_details

    return (
        has_proposal(fix)
        and not _blocking(fix.checks)
        and not figure_details.writing_lost_open(fix.checks)
    )


SNAPSHOT_FIELDS = frozenset(
    {"status", "equation", "figure", "heading", "table", "checks", "reviewed"}
)
# Fields added to snapshots later: a snapshot without one is still restorable, and puts
# back that field's default (`described` was not there before T3-16: None).
LATER_SNAPSHOT_FIELDS = frozenset({"described", "by_hand"})
# Beside the fields, a ReviewEdit's `after` holds the review version its write made (a
# number), so the edits of one write can be found again (`undo_last`), and `True` under
# ANYWAY_KEY for an edit used although it differs from the PDF (`apply_review`).
WRITE_KEY = "write"
ANYWAY_KEY = "anyway"
# Also `True` in `after`, for the record (T3-6): a decision made as one of many clean tables
# accepted in one action (T3-11), and a table cell the model read at the person's request.
BULK_KEY = "bulk"
MODEL_READ_KEY = "model_read"
# `True` in `after` of an edit made by pressing one of the choices for a doubtful symbol on the
# card (`web.reading_chips`; the name is kept for stored rows): the form says so
# (`CHOICE_ORIGIN`) and the LaTeX must be one the card offered, so the mark is a fact about the
# edit and not a label a form can put on any text.
CHOICE_KEY = "second_reader_choice"
CHOICE_ORIGIN = "second_reader_choice"
# The same for the other reading of an equation (`EquationFix.other_latex`: the crop's or the
# page reader's): the whole reading or one of its symbols, offered by
# `reading_chips.other_reading_for`. (The names say "witness" for the stored rows' sake: the
# page witness that first made such a reading is gone.)
WITNESS_KEY = "page_witness_choice"
WITNESS_ORIGIN = "page_witness_choice"
# Whose reading it was (`EquationFix.other_source`), in `after` beside `WITNESS_KEY`: the choice of
# the reader's reading over the crop's is told from the crop's by this, not by the key.
OTHER_SOURCE_KEY = "other_source"
# A symbol changed in many equations at once from the Symbols screen (`web.inventory`): the
# ReviewEdit's action, and the mark in its `after` (what was changed to what, in how many
# equations) that lets the record show the write as one row.
RELABEL_ACTION = "relabel"
INVENTORY_KEY = "symbol_inventory"
# A `before` that holds a structural snapshot instead of a fix's (`web.page_edits.capture`).
STRUCTURE_KEY = "structure"
CHOICE_ORIGINS = {CHOICE_ORIGIN: CHOICE_KEY, WITNESS_ORIGIN: WITNESS_KEY}


def snapshot(fix: Fix) -> dict[str, Any]:
    """What a ReviewEdit stores as before/after (deleted with the job): everything a
    decision can change, so `undo_last` can put it back. Snapshots stored before the
    checks and `reviewed` were in them cannot be undone."""
    return fix.model_dump(mode="json", include=set(SNAPSHOT_FIELDS | LATER_SNAPSHOT_FIELDS))


def field_id(prefix: str, element_id: str) -> str:
    return f"{prefix}-{element_id}"


def offered_latex(
    element: Element | None,
    fix: Fix,
    origin: str = CHOICE_ORIGIN,
) -> set[str]:
    """The whole LaTeX each choice on the card would give for the form's `origin`: a second
    reader's (none unless the choices are for the fix's current reading:
    `ReadingAlternatives.latex`) or the other reading of the fix."""
    if origin == WITNESS_ORIGIN:
        return reading_chips.offered_other_latex(fix)
    reading = element.alternatives if element is not None else None
    if reading is None or fix.equation is None or fix.equation.latex != reading.latex:
        return set()
    return {
        reading.apply_all(),  # (one answer for every place of a page: `apply_to_waiting`)
        *(
            reading.apply(i, j)
            for i, symbol in enumerate(reading.symbols)
            for j in range(len(symbol.options))
        ),
    }


def apply_review(
    result: DocumentResult,
    element_id: str,
    action: str,
    form: Mapping[str, str],
    *,
    anyway: bool = False,
    through: bool = True,
    keep_open: bool = False,
) -> ReviewChange:
    """Apply one decision to `result` in place. Raises LookupError or ReviewInvalid.

    `keep_open`: a figure's alt text saved without deciding (the figure form's "Save for
    later"): the same edit and checks as "Save changes", but an item still waiting keeps
    waiting, so the reviewer can come back and accept it.

    `anyway`: the reviewer chose "Use my edit anyway" for LaTeX that differs from the
    PDF's text where it changes the meaning (`web.edit_check`); the failed checks stay
    on the fix, and `ReviewChange.anyway` says so."""
    fix = result.fix_for(element_id)
    if fix is None:
        raise LookupError(element_id)
    if action == DESCRIBE:
        return describe_in_words(result, fix, form)
    if is_kept_image(fix) and action != "reject":
        # A page (or handwriting) kept as a picture has one decision, keep it: alt text or
        # "decorative" would take its "Not converted" mark, or the page, from students.
        raise ReviewInvalid([FieldError(field_id("actions", element_id), KEPT_IMAGE_ONLY)])
    if action not in ACTIONS or (keep_open and (action != "edit" or fix.kind is not Kind.FIGURE)):
        raise ReviewInvalid([FieldError(field_id("actions", element_id), "Choose an action.")])
    if keep_open and not fix.pending:
        # "Save for later" keeps a waiting figure waiting; a decided one has nothing to keep
        # open (the card does not offer it), so a stale or hand-made form would leave a decision
        # open on a fix nobody is asked about (review 210 L1).
        raise ReviewInvalid([FieldError(field_id("actions", element_id), NOT_WAITING)])
    # Students who use a screen reader get nothing for this figure: say so before it is kept
    # that way (the figure form's tick box; a form without it is refused).
    keeps_bare = action == "reject" and fix.kind is Kind.FIGURE and not is_kept_image(fix)
    if keeps_bare and form.get("acknowledge") not in _TICKED:
        raise ReviewInvalid([FieldError(field_id("acknowledge", element_id), FIGURE_KEEP_ACK)])
    element = next((e for e in result.elements if e.id == element_id), None)
    if action == "reject" and reject_keeps(result.origin, fix, element) == "nothing":
        # Not offered on the card; a stored or hand-made form is refused the same way.
        raise ReviewInvalid([FieldError(field_id("actions", element_id), NOTHING_TO_KEEP)])
    before = snapshot(fix)
    chosen_from = fix.equation.other_source if fix.equation else None
    origin = form.get("origin", "")
    offered = (
        offered_latex(element, fix, origin)
        if action == "edit" and origin in CHOICE_ORIGINS
        else set()
    )
    warnings: list[Check] = []
    note = ""
    if action == "accept" and not has_proposal(fix):
        message = "Nothing was read here to keep. Edit it, or keep the original."
        if fix.kind is Kind.TABLE:
            message = NO_TABLE_TO_ACCEPT
        elif fix.figure is not None:
            message = (
                "There is no description to accept. Write one, or keep the figure without one."
            )
        raise ReviewInvalid([FieldError(field_id("actions", element_id), message)])
    if action == "accept" and not can_accept(fix):
        message = "This failed a required check, so it cannot be kept as it is. "
        message += "Edit it, or reject it to keep the original."
        raise ReviewInvalid([FieldError(field_id("actions", element_id), message)])
    if action == "accept" and headers_required(fix):
        raise ReviewInvalid([FieldError(field_id("actions", element_id), NO_HEADERS_TO_ACCEPT)])
    if action == "accept" and fix.heading is not None:
        _refuse_moved_level(result, element_id, fix.heading.level, then="then Save changes")
    if action == "accept":
        _refuse_unsaved_change(fix, form)
    # Only a heading decision can move other headings: the outline before it, to compare.
    places = heading_places(result) if fix.kind is Kind.HEADING else {}
    overridden = False
    waited = fix.pending
    status = STATUS_FOR_ACTION[action]
    if keep_open:
        status = fix.status  # saved, and still waiting for its decision
    if action == "edit" and fix.kind is Kind.TABLE:
        warnings, note = edit_table(fix, element, form, anyway=anyway)
        overridden = anyway and any(c.code in triage.MEANING_CODES for c in warnings)
        # A table already accepted is not asked about again because the PDF has no text to hold
        # it against: that was so before, and no edit can change it.
        clearable = [c for c in warnings if waited or c.code not in NOTHING_TO_COMPARE]
        if table_still_open(clearable, element_id):
            # A table is changed one cell or setting at a time: while a required check
            # still fails (a header problem, a cell unlike the PDF, flattened maths), the
            # change is saved and the decision stays open, so one edit cannot settle a
            # table that is still wrong. Accept (or Keep as picture) decides it.
            status = Status.NEEDS_REVIEW
    elif action == "edit":
        had_values = fix.figure is not None and fix.figure.data_table is not None
        warnings = _edit(result, fix, element, form, anyway=anyway, keep_open=keep_open)
        if had_values and fix.figure is not None and fix.figure.data_table is None:
            note = DATA_TABLE_REMOVED
        overridden = anyway and any(c.code in triage.MEANING_CODES for c in warnings)
    fix.status = status
    fix.by_hand = fix.by_hand or action == "edit"
    if status in {Status.ACCEPTED, Status.EDITED}:
        fix.described = None  # converted now: a description of the image is not used
    # A reviewer's Accept is not the pipeline's automatic one; an open table is undecided.
    fix.reviewed = status not in PENDING
    if fix.reviewed and status is not Status.REJECTED and fix.figure and fix.figure.decorative:
        # A person decided it is decoration: the evidence for its empty alt text (WS6.4).
        from readablestem.pipeline import decoration

        fix.figure = fix.figure.model_copy(update={"decoration": decoration.PERSON})
    _recount(result)
    after = snapshot(fix)
    if overridden:
        after[ANYWAY_KEY] = True  # the ReviewEdit records the explicit choice
    if offered and fix.equation is not None and fix.equation.latex in offered:
        after[CHOICE_ORIGINS[origin]] = True
        if origin == WITNESS_ORIGIN and chosen_from is not None:
            after[OTHER_SOURCE_KEY] = chosen_from
    made = ReviewChange(
        fix=fix,
        action=action,
        before=before,
        after=after,
        warnings=warnings,
        moved=_moved_by(places, heading_places(result), element_id) if places else [],
        note=note,
        anyway=overridden,
        kept_open=keep_open and status in PENDING,
    )
    if through and action == "edit":
        made.also = _written_through(result, fix, element, form)
    return made


def _written_through(
    result: DocumentResult,
    fix: Fix,
    element: Element | None,
    form: Mapping[str, str],
) -> list[ReviewChange]:
    """A table cell and the equation behind it (`TableCell.equation_id`) are one reading: the
    edit of one is written to the other, with the same checks, as its own recorded change, so the
    cell, the equation, the page and Undo always agree."""
    from readablestem.pipeline import table_math

    if fix.kind is Kind.TABLE and form.get("change") == "cell":
        if element is None or element.table is None or fix.table is None:
            return []
        if not (_INDEX.fullmatch(form.get("row", "")) and _INDEX.fullmatch(form.get("col", ""))):
            return []
        cell = find_cell(fix.table.grid, int(form["row"]), int(form["col"]))
        tied = table_math.cell_equations(fix.table.grid, element.table)
        eq_id = tied.get((cell.row, cell.col)) if cell is not None else None
        eq_fix = result.fix_for(eq_id) if eq_id else None
        if cell is None or not cell.latex or eq_id is None or eq_fix is None:
            return []
        if eq_fix.equation is not None and _same_text(cell.latex, eq_fix.equation.latex):
            return []
        return [
            apply_review(result, eq_id, "edit", {"latex": cell.latex}, anyway=True, through=False)
        ]
    if fix.kind is Kind.EQUATION and fix.equation is not None:
        tie = table_math.tie_of(result.elements, fix.element_id)
        table_fix = result.fix_for(tie[0].id) if tie else None
        if tie is None or table_fix is None or table_fix.table is None or tie[0].table is None:
            return []
        cell = table_math.cell_for(table_fix.table.grid, tie[0].table, tie[1])
        if cell is None or (cell.latex, cell.mathml) == (fix.equation.latex, fix.equation.mathml):
            return []
        before = snapshot(table_fix)
        cells = [
            c.model_copy(update={"latex": fix.equation.latex, "mathml": fix.equation.mathml})
            if c is cell
            else c
            for c in table_fix.table.grid.cells
        ]
        grid = table_fix.table.grid.model_copy(update={"cells": cells})
        table_fix.table = table_fix.table.model_copy(update={"grid": grid})
        return [
            ReviewChange(
                fix=table_fix,
                action="edit",
                before=before,
                after=snapshot(table_fix),
                note=f"row {cell.row + 1}, column {cell.col + 1}, from its equation",
            )
        ]
    return []


SAVE_CHANGES = "Save changes"  # the save button of every card
UNSAVED = "Choose {save} to use your change, or {undo} to keep it as it was."


def _unsaved(undo: str) -> str:
    """`UNSAVED`, naming the save button the cards show."""
    return UNSAVED.format(save=SAVE_CHANGES, undo=undo)


def _same_text(typed: str, stored: str) -> bool:
    """A textarea sends its line breaks as CRLF, and may gain blanks at either end."""
    return typed.replace("\r\n", "\n").strip() == stored.replace("\r\n", "\n").strip()


def _refuse_unsaved_change(fix: Fix, form: Mapping[str, str]) -> None:
    """Raise ReviewInvalid when "Looks right" comes with a field changed from the proposal.

    Accepting and saving share one form, so the fields always come with Accept; Accept
    keeps the proposal and never reads them. A reviewer who typed a correction and then
    pressed Accept out of habit would lose it without a word (and with it the fix the
    screen asked for), so that is refused with the change kept in the field. Only fields
    the form sent are compared: a POST without them (the list view's tests, scripts)
    accepts as before. Raises nothing for an unchanged form."""
    eid = fix.element_id
    if fix.equation is not None and "latex" in form:
        typed = form["latex"]
        if not _same_text(typed, fix.equation.latex):
            message = "You changed the LaTeX. " + _unsaved("undo it")
            raise ReviewInvalid([FieldError(field_id("latex", eid), message)], {"latex": typed})
    if fix.figure is not None and "alt" in form:
        from readablestem.pipeline import validate

        alt = validate.clean_alt(form["alt"])
        decorative = form.get("decorative") in {"on", "true", "1"}
        values = {"alt": alt, "decorative": "on" if decorative else "", **_details_values(form)}
        if decorative != fix.figure.decorative:
            message = "You changed “Decorative”. " + _unsaved("change it back")
            raise ReviewInvalid([FieldError(field_id("decorative", eid), message)], values)
        if not decorative and alt != validate.clean_alt(fix.figure.alt):
            message = "You changed the alt text. " + _unsaved("undo it")
            raise ReviewInvalid([FieldError(field_id("alt", eid), message)], values)
        _refuse_unsaved_details(fix, form, values)
    if fix.heading is not None and "level" in form and form["level"] != str(fix.heading.level):
        message = "You changed the level. " + _unsaved("set it back")
        raise ReviewInvalid([FieldError(field_id("level", eid), message)], {"level": form["level"]})


def _moved_by(
    before: Mapping[str, HeadingPlace], after: Mapping[str, HeadingPlace], element_id: str
) -> list[str]:
    """Headings other than `element_id` written as headings before and after a decision,
    at a different level."""
    return [
        eid
        for eid, place in after.items()
        if eid != element_id
        and eid in before
        and before[eid].in_document
        and place.in_document
        and before[eid].written != place.written
    ]


def _recount(result: DocumentResult) -> None:
    result.stats.by_status = dict(Counter(f.status.value for f in result.fixes))


def _edit(
    result: DocumentResult,
    fix: Fix,
    element: Element | None,
    form: Mapping[str, str],
    *,
    anyway: bool = False,
    keep_open: bool = False,
) -> list[Check]:
    if fix.kind is Kind.EQUATION:
        return _edit_equation(fix, element, form, anyway=anyway)
    if fix.kind is Kind.FIGURE:
        return _edit_figure(fix, element, form, keep_open=keep_open)
    if fix.kind is Kind.HEADING:
        return _edit_heading(result, fix, element, form)
    if fix.kind in TEXT_FIX_KINDS:
        raise ReviewInvalid([FieldError(field_id("actions", fix.element_id), TEXT_EDIT_ELSEWHERE)])
    raise ReviewInvalid([FieldError(field_id("actions", fix.element_id), "This cannot be edited.")])


def _blocking(checks: list[Check]) -> list[Check]:
    return [c for c in checks if not c.passed and c.severity == "error"]


def plain_failed(checks: list[Check]) -> str:
    """The reviewer-facing sentences for failed checks, without codes (those stay in the
    "Details" of the item, for bug reports)."""
    return " ".join(explain_check(c).text for c in checks)


def _refuse_no_op(
    fix: Fix, fid: str, what: str, values: dict[str, str], *, deciding: bool = True
) -> None:
    """Saving a field as it was is not a correction: say so instead of recording one (it
    would also count as an edit in ops). A rejected fix is the exception: saving its
    proposal unchanged puts it back in the document. So does a figure with an open
    `picture_writing_lost` decision when the save decides (`deciding`, "Save changes"): its
    text, saved as it is, is the reviewer's own (it has been validated again) and closes the
    decision. "Save for later" decides nothing, so unchanged it is refused as any other."""
    from readablestem.pipeline import figure_details

    if fix.status is Status.REJECTED or (deciding and figure_details.writing_lost_open(fix.checks)):
        return
    if figure_details.writing_lost_open(fix.checks):
        message = LOST_UNCHANGED
    elif fix.pending and can_accept(fix):
        message = (
            f"Nothing changed. Choose Looks right to keep it as it is, or change the {what} first."
        )
    else:
        message = f"Nothing changed: this is the {what} it already has."
    raise ReviewInvalid([FieldError(fid, message)], values)


def _edit_equation(
    fix: Fix, element: Element | None, form: Mapping[str, str], *, anyway: bool = False
) -> list[Check]:
    from readablestem.web import edit_check

    fid = field_id("latex", fix.element_id)
    typed = form.get("latex", "").strip()
    values = {"latex": typed}  # re-shown as typed when it is refused
    if len(typed) > MAX_LATEX_CHARS:
        raise ReviewInvalid(
            [FieldError(fid, f"Keep the LaTeX under {MAX_LATEX_CHARS} characters.")], values
        )
    # The cleaning model output gets ("$v = at$" loses its dollars, a bare "%" is escaped
    # instead of silently dropping the rest of the line), then the proposal's checks.
    checked = edit_check.check_equation_edit(element, fix, typed)
    if checked.empty:
        raise ReviewInvalid([FieldError(fid, "Enter the LaTeX for this equation.")], values)
    if checked.unchanged:
        _refuse_no_op(fix, fid, "LaTeX", values)
    if checked.mathml is None:
        raise ReviewInvalid([FieldError(fid, edit_check.blocking_message(checked))], values)
    if checked.meaning and not anyway:
        refused = ReviewInvalid([FieldError(fid, edit_check.meaning_message(checked))], values)
        refused.override = True
        raise refused
    fix.equation = EquationFix(
        latex=checked.latex,
        mathml=checked.mathml,
        speech=checked.speech,
        speech_version=SPEECH_VERSION,
        display=checked.display,
    )
    fix.checks = checked.checks
    return [c for c in fix.checks if not c.passed]


def _edit_figure(
    fix: Fix, element: Element | None, form: Mapping[str, str], *, keep_open: bool = False
) -> list[Check]:
    from readablestem.pipeline import validate

    fid = field_id("alt", fix.element_id)
    # What is stored is exactly what check_alt judges: invisible format characters (bidi
    # controls, zero-width spaces) removed and whitespace collapsed, as for model output.
    alt = validate.clean_alt(form.get("alt", ""))
    decorative = form.get("decorative") in {"on", "true", "1"}
    values = {"alt": alt, "decorative": "on" if decorative else "", **_details_values(form)}
    if (
        fix.figure is not None
        and decorative == fix.figure.decorative
        and (decorative or alt == validate.clean_alt(fix.figure.alt))
        and not _details_changed(fix, form)
    ):
        _refuse_no_op(fix, fid, "alt text", values, deciding=not keep_open)
    if decorative:
        alt = ""
    elif not alt:
        raise ReviewInvalid(
            [FieldError(fid, "Enter alt text, or mark the figure as decorative.")], values
        )
    if len(alt) > MAX_ALT_CHARS:
        raise ReviewInvalid(
            [FieldError(fid, f"Keep the alt text under {MAX_ALT_CHARS} characters.")], values
        )
    checks = list(
        validate.check_alt(alt, decorative=decorative, caption=element.caption if element else None)
    )
    if failed := _blocking(checks):
        long = any(c.code == "too_long" for c in failed)
        now = f" It has {len(alt)} characters now." if long else ""
        raise ReviewInvalid(
            [FieldError(fid, f"Your alt text was not saved. {plain_failed(failed)}{now}")], values
        )
    details, detail_checks = _edited_details(
        fix, form, values, decorative=decorative, keep_open=keep_open
    )
    if fix.figure is None:
        fix.figure = FigureFix(alt=alt, decorative=decorative, **details)
    else:  # everything the edit does not touch (role, needs, the basis of a value) stays
        fix.figure = fix.figure.model_copy(
            update={"alt": alt, "decorative": decorative, "decoration": None, **details}
        )
    fix.checks = checks + detail_checks
    return [c for c in checks if not c.passed]


# --------------------------------------------------------------------------- describe

DESCRIBE_FIRST = (
    "Keep it as a picture first: a description in words is for an item shown as a picture."
)
DESCRIBE_EMPTY = "Write a description of it in words, or leave it as it is."


def can_describe(fix: Fix) -> bool:
    """An item shown as a picture that a description in words can stand for (T3-16): an
    equation or a table whose original is kept (the reviewer's choice, or nothing usable
    was made), or a page or handwriting kept as a picture. A figure has alt text of its
    own."""
    if fix.kind in {Kind.EQUATION, Kind.TABLE}:
        return fix.status in KEPT_ORIGINAL_STATUSES
    return is_kept_image(fix)


def describe_in_words(result: DocumentResult, fix: Fix, form: Mapping[str, str]) -> ReviewChange:
    """ "Describe it in words": the text becomes the alt text of the image the item is kept
    as. It is cleaned and checked exactly like a figure's alt text (invisible format
    characters out, whitespace collapsed, `validate.check_alt`: length, no "image of", no
    file name, no address or markup, not a placeholder), and written escaped like every
    alt text. Describing an item that waits for a decision keeps it as a picture (it is
    the decision); an empty box takes a description away again. Raises ReviewInvalid."""
    from readablestem.pipeline import validate

    fid = field_id("description", fix.element_id)
    text = validate.clean_alt(form.get("description", ""))
    values = {"description": text}
    if not can_describe(fix):
        raise ReviewInvalid([FieldError(fid, DESCRIBE_FIRST)], values)
    current = fix.described or ""
    if text == current:
        message = DESCRIBE_EMPTY if not text else "Nothing changed: this is the description it has."
        raise ReviewInvalid([FieldError(fid, message)], values)
    if len(text) > MAX_ALT_CHARS:
        message = f"Keep the description under {MAX_ALT_CHARS} characters."
        raise ReviewInvalid([FieldError(fid, message)], values)
    warnings: list[Check] = []
    if text:
        checks = validate.check_alt(text, decorative=False)
        if failed := _blocking(checks):
            message = "Your description was not saved. " + plain_failed(failed)
            raise ReviewInvalid([FieldError(fid, message)], values)
        warnings = [c for c in checks if not c.passed]
    before = snapshot(fix)
    fix.described = text or None
    if text and fix.status is not Status.REJECTED:
        fix.status = Status.REJECTED  # described = kept as a picture, by the reviewer
        fix.reviewed = True
    _recount(result)
    return ReviewChange(
        fix=fix, action=DESCRIBE, before=before, after=snapshot(fix), warnings=warnings
    )


# A figure's long description, facts and chart data table (the page reader writes them too;
# `pipeline.figure_details`). The split view's figure card sends `long_description` and
# `facts` when the figure has them, and the `remove_data_table` checkbox when it has a table;
# a form without them (the list view) keeps all of them as they are, so an alt-text edit there
# never loses them.
_CHECKED = frozenset({"on", "true", "1"})
_TYPED_MARK = re.compile(r"^( *)[-*] (?=\S)", re.MULTILINE)


def typed_list(text: str) -> str:
    """A long description as typed, its list items marked the way they are stored: a person
    starts one with a hyphen or an asterisk. Text with program code in it is left alone."""
    from readablestem.pipeline import figure_details

    if figure_details.CODE_FENCE in text:
        return text
    return _TYPED_MARK.sub(rf"\1{figure_details.LIST_MARK}", text)


LONG_TOO_LONG = "Keep the longer description under {limit:,} characters."
FACTS_TOO_LONG = "Keep the list of facts under {limit:,} characters."
TOO_MANY_FORMULAS = "Not saved: use at most {limit} formulas here."
LOST_UNCHANGED = (
    "Nothing changed. Correct the long description, then choose \u201cSave changes\u201d."
)
NOT_WAITING = "This figure is already answered. Choose \u201cSave changes\u201d to change it."
LOST_NEEDS_TEXT = "The long description is missing from this form: reload the page and try again."
LOST_UNCLEAR = (
    "Not saved: the long description still has [unclear] in it. Write what the picture says "
    "there, or remove the mark."
)
LONG_BAD_MATHS = (
    "The longer description was not saved: a formula between \\( and \\) could not be read "
    "as maths. Check its LaTeX."
)
FACTS_BAD_MATHS = (
    "The facts were not saved: a formula between \\( and \\) could not be read as maths. "
    "Check its LaTeX."
)


def _details_values(form: Mapping[str, str]) -> dict[str, str]:
    """The reviewer's long description, facts and table choice, re-shown when a form is
    refused."""
    values: dict[str, str] = {}
    for name in ("long_description", "facts"):
        if name in form:
            values[name] = form[name].replace("\r\n", "\n")
    if form.get("remove_data_table") in _CHECKED:
        values["remove_data_table"] = "on"
    return values


def facts_text(figure: FigureFix) -> str:
    """The facts as the card's box shows them: one to a line, in their own words."""
    return "\n".join(f.text for f in figure.facts)


def _notes_after(notes: Sequence[Note], old: str, new: str) -> list[Note]:
    """A cell's transcriber's notes after its words were retyped: a note keeps its place by
    the words that stay (the start and the end of the cell as before), and one inside what was
    changed goes to the end of the new words (`inline.point_moved`)."""
    head = 0
    while head < min(len(old), len(new)) and old[head] == new[head]:
        head += 1
    tail = 0
    while tail < min(len(old), len(new)) - head and old[-1 - tail] == new[-1 - tail]:
        tail += 1
    shift = len(new) - len(old)

    def move(a: int, b: int) -> tuple[int, int] | None:
        if b <= head:
            return a, b
        if a >= len(old) - tail:
            return a + shift, b + shift
        return None

    moved = (inline.point_moved(move, n.at, len(new)) for n in notes)
    return [
        n.model_copy(update={"at": at})
        for n, at in zip(notes, moved, strict=True)
        if at is not None
    ]


# The marks on a part of a maths cell that say something of its words: struck, by hand.
_CELL_MARK_WORDS = {"deleted": "struck out", "handwritten": "handwritten"}


def _parts_kept(parts: Sequence[CellPart], rest: str, *, last: bool) -> tuple[int, int, str]:
    """The parts of a maths cell that `rest`, its new LaTeX, still begins and ends with, as the
    places of the first and one past the last that changed, and what stands there now. `last`:
    looked for from the end first."""
    from readablestem.pipeline.equation_step import read_latex

    head, tail = 0, len(parts)
    for end in (last, not last):
        while head < tail:
            words = read_latex(parts[tail - 1 if end else head].latex)
            if not (rest.endswith(words) if end else rest.startswith(words)):
                break
            left = rest[: len(rest) - len(words)] if end else rest[len(words) :]
            joint = (left[-1:], words[:1]) if end else (words[-1:], left[:1])
            if all(ch.isalnum() for ch in joint):  # (`5` is no part of `54`)
                break
            rest = left.rstrip() if end else left.lstrip()
            head, tail = (head, tail - 1) if end else (head + 1, tail)
    return head, tail, rest


def _parts_after(parts: Sequence[CellPart], latex: str) -> tuple[list[CellPart], set[str]]:
    """A maths cell's marked parts (`TableCell.parts`) after its LaTeX was retyped, and the
    words for the marks that came off (`_CELL_MARK_WORDS`): the parts before and after the change
    stay, and what was typed between them has the marks that all it replaces had. Where the
    words kept may be one part or another (`5` typed for a struck 5 and a 5), no mark is kept."""
    from readablestem.pipeline.equation_step import read_latex

    if not parts:
        return [], set()
    head, tail, rest = _parts_kept(parts, latex.strip(), last=False)
    changed = parts[head:tail]
    shared = [k for k in CELL_PART_MARKS if changed and all(k in p.marks for p in changed)]
    middle = [CellPart(latex=rest, marks=shared)] if rest else []
    kept = [*parts[:head], *middle, *parts[tail:]]
    unclear = (head, tail, rest) != _parts_kept(parts, latex.strip(), last=True)
    if unclear or read_latex(" ".join(p.latex for p in kept)) != latex:
        kept, changed, shared = [], list(parts), []
    lost = {k for p in changed for k in p.marks if k not in shared}
    return (
        kept if any(p.marks for p in kept) else [],
        {_CELL_MARK_WORDS[k] for k in lost if k in _CELL_MARK_WORDS},
    )


def _typed_facts(old: FigureFix, typed: str) -> list[Fact]:
    """The facts a reviewer's lines make: a line that is a fact's own words keeps its kind and
    basis (the same words twice keep the facts in order, one each); any other line is the
    reviewer's own reading, a fact they wrote ("reviewed"). A line is matched by its words
    only: deleting or adding a line never moves another fact's basis onto the wrong fact."""
    from readablestem.pipeline import figure_details

    lines = [line for line in figure_details.clean_long_description(typed).split("\n") if line]
    waiting: dict[str, list[Fact]] = {}
    for fact in old.facts:
        waiting.setdefault(fact.text, []).append(fact)
    return [
        waiting[line].pop(0) if waiting.get(line) else Fact(text=line, kind=None, basis="reviewed")
        for line in lines
    ]


def _details_changed(fix: Fix, form: Mapping[str, str]) -> bool:
    """The form changes the long description or the facts or removes the data table, so
    saving it is a change even when the alt text stays as it was (`_refuse_no_op`)."""
    from readablestem.pipeline import figure_details

    figure = fix.figure
    if figure is None:
        return False
    if "long_description" in form:
        typed = figure_details.clean_long_description(form["long_description"])
        if typed != (figure.long_description or ""):
            return True
    if "facts" in form and [f.text for f in _typed_facts(figure, form["facts"])] != [
        f.text for f in figure.facts
    ]:
        return True
    return form.get("remove_data_table") in _CHECKED and figure.data_table is not None


def _refuse_unsaved_details(fix: Fix, form: Mapping[str, str], values: dict[str, str]) -> None:
    """Accept with the long description or the facts changed, or "Remove the data table"
    ticked, would drop the change silently: refused like a changed alt text."""
    from readablestem.pipeline import figure_details

    figure, eid = fix.figure, fix.element_id
    if figure is None:
        return
    if "long_description" in form:
        typed = figure_details.clean_long_description(form["long_description"])
        if typed != (figure.long_description or ""):
            message = "You changed the longer description. " + _unsaved("undo it")
            raise ReviewInvalid([FieldError(field_id("longdesc", eid), message)], values)
    if "facts" in form and [f.text for f in _typed_facts(figure, form["facts"])] != [
        f.text for f in figure.facts
    ]:
        message = "You changed the facts. " + _unsaved("undo it")
        raise ReviewInvalid([FieldError(field_id("facts", eid), message)], values)
    if form.get("remove_data_table") in _CHECKED and figure.data_table is not None:
        message = "You chose to remove the data table. " + _unsaved("uncheck it")
        raise ReviewInvalid([FieldError(field_id("datatable", eid), message)], values)


def _edited_details(
    fix: Fix,
    form: Mapping[str, str],
    values: dict[str, str],
    *,
    decorative: bool,
    keep_open: bool = False,
) -> tuple[dict[str, Any], list[Check]]:
    """What an edited figure changes besides its alt text (`FigureFix` fields) and the checks
    that stay with it. A decorative figure keeps none of it (it is hidden from screen
    readers). The long description and the facts are cleaned like the model's lines
    (`figure_details`) and may hold lists ("• ") and maths between `\\( \\)`, which must read
    as maths; markup in them is only words (written escaped, as every text is), and the cap is
    far above any description. An empty one removes it. The data table cannot be edited, only
    removed; when it stays, so do its `figure.data_values` and `figure.values_checked` checks
    (where its values came from is still true), and a figure the reader said a description
    cannot be enough for keeps that decision. A figure with an open `picture_writing_lost`
    decision is closed only by a deciding save (`keep_open` false, "Save changes"), which
    needs the long description in the form and no `[unclear]` left in it; "Save for later"
    saves the text and keeps the decision open (its check stays on the fix)."""
    from readablestem.pipeline import figure_details, figure_step

    old = fix.figure
    if old is None:
        return {}, []
    if decorative:
        return {
            "needs": None,
            "enough": True,
            "long_description": None,
            "transcribed": False,
            "facts": [],
            "data_table": None,
            "more_tables": [],
            "data_basis": None,
            "colour_only": False,
        }, []
    update: dict[str, Any] = {}
    lost = figure_details.writing_lost_open(fix.checks)
    deciding = lost and not keep_open
    fid = field_id("longdesc", fix.element_id)
    if deciding and "long_description" not in form:
        # (a form with no such field would close the decision on a text nobody saw)
        raise ReviewInvalid([FieldError(fid, LOST_NEEDS_TEXT)], values)
    if "long_description" in form or lost:
        # An open `picture_writing_lost` decision has its text checked even when the form leaves
        # it as it was: a deciding save closes it, so it is the reviewer's own text.
        text = figure_details.clean_long_description(
            form.get("long_description", old.long_description or "")
        )
        if len(text) > figure_details.LONG_REVIEW_MAX_CHARS:
            message = LONG_TOO_LONG.format(limit=figure_details.LONG_REVIEW_MAX_CHARS)
            raise ReviewInvalid([FieldError(fid, message)], values)
        if figure_details.too_many_formulas(text):
            message = TOO_MANY_FORMULAS.format(limit=figure_details.MAX_FORMULAS)
            raise ReviewInvalid([FieldError(fid, message)], values)
        if figure_details.unconverted_maths(text):
            raise ReviewInvalid([FieldError(fid, LONG_BAD_MATHS)], values)
        if deciding and figure_step.UNCLEAR in text.lower():
            raise ReviewInvalid([FieldError(fid, LOST_UNCLEAR)], values)
        update["long_description"] = text or None
        if lost or text != (old.long_description or ""):
            # A reviewer's own text for a picture of writing is its text (what the page's
            # figure notice asks for); emptied, there is none. An alt-only edit leaves it as
            # it was, so a description the page reader wrote stays one.
            update["transcribed"] = bool(text) and old.role in figure_step.WRITING_ROLES
    if "facts" in form:
        fid = field_id("facts", fix.element_id)
        if len(form["facts"]) > figure_details.LONG_REVIEW_MAX_CHARS:
            message = FACTS_TOO_LONG.format(limit=figure_details.LONG_REVIEW_MAX_CHARS)
            raise ReviewInvalid([FieldError(fid, message)], values)
        if figure_details.too_many_formulas(form["facts"]):
            message = TOO_MANY_FORMULAS.format(limit=figure_details.MAX_FORMULAS)
            raise ReviewInvalid([FieldError(fid, message)], values)
        facts = _typed_facts(old, form["facts"])
        if any(figure_details.unconverted_maths(f.text) for f in facts):
            raise ReviewInvalid([FieldError(fid, FACTS_BAD_MATHS)], values)
        update["facts"] = facts
    if form.get("remove_data_table") in _CHECKED:
        update["data_table"] = None
        update["more_tables"] = []
        update["data_basis"] = None
    table_kept = update.get("data_table", old.data_table) is not None
    where_from = {"figure.data_values", "figure.values_checked"}
    checks = [c for c in fix.checks if c.name in where_from] if table_kept else []
    if not old.enough:
        checks += [c for c in fix.checks if c.name == figure_details.NOT_ENOUGH_CHECK]
    if lost and keep_open:
        checks += [c for c in fix.checks if figure_details.writing_lost_open([c])]
    return update, checks


_LEVEL = re.compile(r"[1-6]")  # ASCII only: "²".isdigit() is True, int("²") fails


def heading_level_written(result: DocumentResult, element_id: str, level: int) -> int:
    """The level the output would show for this heading if it were given `level`.

    The assembler repairs the outline (`assemble.Outline`): a heading more than one
    level below the heading still open before it is moved up. Accepting such a level
    would store one level and show another, so review refuses it.
    """
    from readablestem.pipeline import assemble

    outline = assemble.outline_before(result.elements, result.fixes, element_id)
    return outline.would_write(level)


@dataclass(frozen=True)
class HeadingPlace:
    """One heading's place in the output's outline (`assemble.Outline`)."""

    highest: int  # levels 1 to this are written as they are after the heading before it
    level: int | None  # the fix's level; None without a proposal
    written: int | None  # what the output makes of `level` here (or would, if accepted)
    in_document: bool  # written as a heading now, not as a paragraph (rejected, failed)

    @property
    def moved(self) -> bool:
        """The output writes (or would write) another level than the fix's."""
        return self.level is not None and self.written != self.level

    @property
    def suggested(self) -> int | None:
        """The level to offer for this heading: the fix's, or when the output moves it,
        the level it is written at if that level keeps its place (else the deepest that
        does)."""
        if self.level is None or self.written is None:
            return self.level
        return min(self.written, self.highest) if self.moved else self.level


def heading_places(result: DocumentResult) -> dict[str, HeadingPlace]:
    """element_id -> its place, for every heading element. One pass in reading order,
    the way `assemble.render_html` writes the headings (the first fix for an id wins)."""
    from readablestem.pipeline import assemble

    first: dict[str, Fix] = {}
    for fix in result.fixes:
        first.setdefault(fix.element_id, fix)
    outline = assemble.Outline()
    places: dict[str, HeadingPlace] = {}
    for element in sorted(result.elements, key=lambda e: e.order):
        if element.kind is not Kind.HEADING:
            continue
        fix = first.get(element.id)
        level, _ = assemble.heading_parts(element, fix)
        stored = fix.heading.level if fix is not None and fix.heading is not None else None
        if element.id not in places:  # a repeated id (a layout bug): the first one
            places[element.id] = HeadingPlace(
                highest=max(n for n in range(1, 7) if outline.would_write(n) == n),
                level=stored,
                written=None if stored is None else outline.would_write(stored),
                in_document=level is not None,
            )
        if level is not None:
            outline.write(level)
    return places


def heading_levels_that_fit(result: DocumentResult, element_id: str) -> list[int]:
    """Levels the output keeps as they are for this heading: always 1 to n (n is at
    least 1; the first heading may take any level)."""
    return [
        level for level in range(1, 7) if heading_level_written(result, element_id, level) == level
    ]


def _refuse_moved_level(
    result: DocumentResult,
    element_id: str,
    level: int,
    *,
    then: str = "",
    values: dict[str, str] | None = None,
) -> None:
    """Raise ReviewInvalid, on the level select, when the output would write `level` as
    another level for this heading; `then` is what to do after choosing one that fits."""
    written = heading_level_written(result, element_id, level)
    if written == level:
        return
    highest = max(heading_levels_that_fit(result, element_id))
    message = (
        f"Level {level} would skip a level after the heading before it, so the "
        f"document would show it as level {written}. Choose a level from 1 to "
        f"{highest}{', ' + then if then else ''}, or change the heading before it first."
    )
    raise ReviewInvalid([FieldError(field_id("level", element_id), message)], values)


def _edit_heading(
    result: DocumentResult, fix: Fix, element: Element | None, form: Mapping[str, str]
) -> list[Check]:
    fid = field_id("level", fix.element_id)
    raw = form.get("level", "")
    if not _LEVEL.fullmatch(raw):
        raise ReviewInvalid(
            [FieldError(fid, "Choose a heading level from 1 to 6.")], {"level": raw}
        )
    level = int(raw)
    _refuse_moved_level(result, fix.element_id, level, values={"level": raw})
    if fix.heading is not None and fix.heading.level == level:
        _refuse_no_op(fix, fid, "level", {"level": raw})
    if fix.heading is not None:
        text = fix.heading.text
    else:
        text = (element.text if element else None) or ""
    fix.heading = HeadingFix(level=level, text=text)
    return []


# --------------------------------------------------------------------------- groups

# The three kinds of `Fix.group_key` (element ids start with "p").
GROUP_PREFIX = "hg-"  # repeated headings, in a stored result
PAGE_GROUP_PREFIX = "pg-"  # pipeline.run.PAGE_GROUP_PREFIX


def is_group_key(target: str) -> bool:
    """A group of repeated headings."""
    return target.startswith(GROUP_PREFIX)


def is_page_group_key(target: str) -> bool:
    """Pages (or handwriting) kept as pictures for one reason."""
    return target.startswith(PAGE_GROUP_PREFIX)


def is_same_group_key(target: str) -> bool:
    """Places of one page with the same doubt and the same answer (`triage.join_places`)."""
    return target.startswith(triage.SAME_GROUP_PREFIX)


def names_group(target: str) -> bool:
    return is_group_key(target) or is_page_group_key(target) or is_same_group_key(target)


def group_members(result: DocumentResult, group_key: str) -> list[Fix]:
    """Every fix of one group, in reading order."""
    position = _positions(result)
    members = [f for f in result.fixes if f.group_key == group_key]
    return sorted(members, key=lambda f: position[f.element_id][1:])


@dataclass
class GroupOutcome:
    changes: list[ReviewChange]
    left: list[Fix]  # members still waiting (each has to be decided on its own)


def apply_group(
    result: DocumentResult,
    group_key: str,
    action: str,
    form: Mapping[str, str],
    *,
    every: bool = False,
) -> GroupOutcome:
    """One decision for every heading of a group still waiting, in reading order:

    - accept: keep each as a heading at its proposed level (one the output would write
      at another level is left waiting);
    - edit: give each the level in `form["level"]`; refused as a whole (nothing saved) if
      the output would move that level for any of them;
    - reject: make each plain bold text (not a heading).

    With `every`, the decision is made again for every heading of the group, decided or
    not (the review screen's "Change all 11" on a decided group): a heading already in
    that state is left as it is, and one the output would move is left as it was
    (`left`).

    Raises LookupError for an unknown group and ReviewInvalid for a bad level.
    """
    found = group_members(result, group_key)
    if not found:
        raise LookupError(group_key)
    members = [f for f in found if every or f.pending]
    fid = field_id("group-level", group_key)
    if action not in ACTIONS:
        raise ReviewInvalid([FieldError(field_id("group-actions", group_key), "Choose an action.")])
    level = None
    if action == "edit":
        raw = form.get("level", "")
        if not _LEVEL.fullmatch(raw):
            raise ReviewInvalid([FieldError(fid, "Choose a heading level from 1 to 6.")])
        level = int(raw)
    changes: list[ReviewChange] = []
    left: list[Fix] = []
    for fix in members:
        before = snapshot(fix)
        if every and _already(fix, action, level):
            continue
        if action == "accept":
            if not can_accept(fix) or fix.heading is None:
                left.append(fix)
                continue
            if heading_level_written(result, fix.element_id, fix.heading.level) != (
                fix.heading.level
            ):
                left.append(fix)
                continue
        elif action == "edit" and level is not None:
            written = heading_level_written(result, fix.element_id, level)
            if written != level:
                highest = max(heading_levels_that_fit(result, fix.element_id))
                message = (
                    f"Level {level} would skip a level after the heading before one of "
                    f"these, so the document would show it as level {written}. Choose a "
                    f"level from 1 to {highest} for all of them, or answer them one by one."
                )
                raise ReviewInvalid([FieldError(fid, message)], {"level": raw})
            text = fix.heading.text if fix.heading is not None else ""
            fix.heading = HeadingFix(level=level, text=text)
        fix.status = STATUS_FOR_ACTION[action]
        fix.reviewed = True
        changes.append(ReviewChange(fix=fix, action=action, before=before, after=snapshot(fix)))
    if changes:
        _recount(result)
    return GroupOutcome(changes, left)


# --------------------------------------------------------------------------- kept images

# Pages and handwriting the pipeline kept as pictures before any model work
# (pipeline.page_type; there is no handwriting or scan conversion). The fixes with one
# reason share a group key ("pg-" + the first one's element id, pipeline.run) and are one
# decision: keep them as pictures, marked "Not converted". A kept image has no proposal,
# so the decision is the same as "Keep as picture" (reject) on each of them.
KEPT_IMAGE_ONLY = (
    "This stays a picture of the original, marked “Not converted”: there is nothing else "
    "to choose for it."
)


# --------------------------------------------------------------------------- what reject keeps

# Kinds whose "reject" keeps the original as a picture (`assemble.original`).
KEPT_AS_PICTURE = frozenset({Kind.EQUATION, Kind.TABLE, Kind.PARAGRAPH})
NOTHING_TO_KEEP = (
    "There is no picture of the original to keep for this item, so it cannot be kept as "
    "one: edit it or accept it."
)


def reject_keeps(origin: str, fix: Fix, element: Element | None) -> str:
    """What "reject" would leave in the student file for an item that keeps its original:
    "picture" (a PDF's crop), "written" (a LaTeX source's own text, shown as it was written)
    or "nothing" (no picture and no text: the file would say only that the original is not
    available, so the choice is not offered and a posted one is refused). "" for every other
    kind. A source has no page pictures until its witness gives them (plan WS18.4)."""
    if fix.kind in TEXT_DECISION_KINDS and fix.reason in TEXT_NOTICE_OF:
        # A doubt about the words of a text layer, on a paragraph or a list item: no picture
        # is made of it, and the words stay as the PDF has them whichever way it is decided,
        # so "keep the original" would give students the same file as "Looks right".
        return "nothing"
    if fix.kind not in KEPT_AS_PICTURE:
        return ""
    if origin == "pdf":
        return "picture" if element is None or triage.has_picture(element, fix) else "nothing"
    return "written" if element is not None and (element.text or "").strip() else "nothing"


def is_kept_image(fix: Fix) -> bool:
    """A page (or a region of handwriting) kept as a picture before any model work."""
    return fix.kind is Kind.FIGURE and fix.reason in KEPT_IMAGE_REASONS


def doubt_shared(result: DocumentResult, group_key: str) -> reading_chips.SharedDoubt | None:
    """The symbols the waiting places of a group are all unsure of; None for any other group."""
    elements = {e.id: e for e in result.elements}
    waiting = [f for f in group_members(result, group_key) if f.pending]
    return reading_chips.shared_doubt((f, elements.get(f.element_id)) for f in waiting)


def _use_other(result: DocumentResult, fix: Fix) -> list[ReviewChange]:
    """The place with the other reading of each doubted symbol, as an ordinary edit; nothing when
    the edit is refused, so the place is still asked about on its own."""
    element = next((e for e in result.elements if e.id == fix.element_id), None)
    if element is None or element.alternatives is None:
        return []
    form = {"latex": element.alternatives.apply_all(), "origin": CHOICE_ORIGIN}
    try:
        return apply_review(result, fix.element_id, "edit", form).every
    except ReviewInvalid:
        return []


def apply_to_waiting(
    result: DocumentResult, group_key: str, *, other: bool = False
) -> GroupOutcome:
    """The one answer of a group for every place of it still waiting: kept images are kept as
    they are, marked "Not converted" (each one's "Keep as picture"), and places with the same
    doubt are accepted, or with `other` get the other reading of the symbols they are all unsure
    of (`doubt_shared`). One that cannot be answered so is left waiting. Raises LookupError for an
    unknown group."""
    members = group_members(result, group_key)
    if not members:
        raise LookupError(group_key)
    waiting = [f for f in members if f.pending]
    if other:
        changes = [change for f in waiting for change in _use_other(result, f)]
        left = [f for f in waiting if f.pending]
        for fix in left:  # the one answer cannot be given here: a question of its own
            fix.group_key = None
        return GroupOutcome(changes, left)
    if is_page_group_key(group_key):
        taken, action = waiting, "reject"
    else:
        taken, action = [f for f in waiting if can_accept(f)], "accept"
    changes = [apply_review(result, f.element_id, action, {}) for f in taken]
    return GroupOutcome(changes, [f for f in waiting if f not in taken])


def _already(fix: Fix, action: str, level: int | None) -> bool:
    """The heading is already where this group decision would put it."""
    if action == "reject":
        return fix.status is Status.REJECTED
    if action == "accept":
        return fix.status in {Status.ACCEPTED, Status.EDITED}  # a heading, at a level
    return (
        fix.status in {Status.ACCEPTED, Status.EDITED}
        and fix.heading is not None
        and fix.heading.level == level
    )


# --------------------------------------------------------------------------- tables

# The changes a table edit can make (the form's `change` field).
TABLE_CHANGES = ("cell", "headers", "use_local", "not_a_table")
NOT_A_TABLE_NOTE = "It is now written as text, one cell after another, not as a table."
NO_TEXT_GRID = (
    "There is no text to write for this grid (it has none, or holds math the PDF gives flat). "
    "Keep the picture instead."
)
DATA_TABLE_REMOVED = "The data table is removed."
USE_LOCAL_NOTE = "The table now has the PDF's own rows and columns."
MAX_CELL_CHARS = 1000
NO_TABLE_TO_ACCEPT = (
    "There is no rebuilt table to accept. Use the grid read from the PDF, if there is one, "
    "or keep the picture."
)
NO_HEADERS_TO_ACCEPT = (
    "No cell of this table is a header, so it cannot be accepted as it is. Choose the first "
    "row, the first column or both as headers, or say that the grid is not a table."
)


def headers_required(fix: Fix) -> bool:
    """A data table of at least two rows in which no cell is a header (WS5.2): it is never
    accepted as it is, whatever else the checks found. A person chooses the header row, the
    header column or both, or says the grid is not a table."""
    grid = fix.table.grid if fix.table is not None else None
    return (
        grid is not None
        and grid.is_data
        and grid.rows >= 2
        and any(c.code == "no_headers" for c in fix.failed_checks)
    )


# What each `core.types.grid_problems` code means, for the table card and for an edit
# that is refused. Positions and fixed words only.
GRID_PROBLEM_SENTENCES = {
    "no_cells": "The table has no cells.",
    "cell_out_of_bounds": "A cell reaches past the edge of the table.",
    "cells_overlap": "Two cells cover the same place in the table.",
    "grid_hole": "There is a gap in the table where no cell is.",
    "headers_cover_table": "The headers would cover the whole table, leaving no row or "
    "column for data.",
    "header_span_into_body": "A cell in the header row reaches down into the rows below it.",
    "header_below_body": "A column header sits below the header rows.",
    "data_in_header_rows": "A cell in the header row is not marked as a header.",
    "data_in_header_cols": "A cell in the header column is not marked as a header.",
}


def grid_problem_sentence(code: str) -> str:
    return GRID_PROBLEM_SENTENCES.get(code, "The table's grid has a problem.")


def usable_local_grid(element: Element | None) -> TableGrid | None:
    """The grid layout read from the PDF's own words and lines (`Element.table`), when it
    could be used as it is: a data table with cells and no structural problem."""
    grid = element.table if element is not None else None
    if grid is None or not grid.is_data or not grid.cells or grid_problems(grid):
        return None
    return grid


def first_row_is_header(grid: TableGrid) -> bool:
    return grid.header_rows > 0


def first_col_is_header(grid: TableGrid) -> bool:
    """The output makes the first column's body cells row headers: `header_cols` says so,
    or every non-empty one of them already is one (a model may mark the cells and not
    the count)."""
    if grid.header_cols > 0:
        return True
    firsts = [c for c in _first_col_body(grid) if not c.is_empty]
    return bool(firsts) and all(c.header == "row" for c in firsts)


def _first_col_body(grid: TableGrid) -> list[TableCell]:
    """Cells anchored in the first column below the header rows, other than section
    headings (a row header across the whole width)."""
    return [
        c
        for c in grid.cells
        if c.col == 0 and c.row >= grid.header_rows and not (c.header and c.col_span >= grid.cols)
    ]


def with_header_row(grid: TableGrid, on: bool) -> TableGrid:
    """The grid with its first row as the column headers, or with no header rows (every
    column header becomes a data cell)."""
    if on == first_row_is_header(grid):
        return grid
    cells = [c.model_copy() for c in grid.cells]
    for cell in cells:
        if on and cell.row == 0 and cell.header is None:
            cell.header = "col"
        elif not on and cell.header == "col":
            cell.header = None
    return grid.model_copy(update={"cells": cells, "header_rows": 1 if on else 0})


def with_header_col(grid: TableGrid, on: bool) -> TableGrid:
    """The grid with its first column as row headers (below the header rows), or with
    none (those cells become data cells; section headings stay)."""
    if on == first_col_is_header(grid):
        return grid
    first = {id(c) for c in _first_col_body(grid)}
    cells = []
    for cell in grid.cells:
        copy = cell.model_copy()
        if id(cell) in first:
            if on and copy.header is None:
                copy.header = "row"
            elif not on and copy.header == "row":
                copy.header = None
        cells.append(copy)
    return grid.model_copy(update={"cells": cells, "header_cols": 1 if on else 0})


def cell_label(cell: TableCell) -> str:
    """Where a cell is, 1-based ("Row 2, column 3"), with the rows or columns it spans."""
    rows = f"row {cell.row + 1}"
    if cell.row_span > 1:
        rows = f"rows {cell.row + 1} to {cell.row + cell.row_span}"
    cols = f"column {cell.col + 1}"
    if cell.col_span > 1:
        cols = f"columns {cell.col + 1} to {cell.col + cell.col_span}"
    return f"{rows}, {cols}".capitalize()


def is_maths_cell(grid: TableGrid, cell: TableCell) -> bool:
    """Edited as LaTeX: a maths cell, or a cell of the grid read from the PDF that holds
    flattened maths (`assemble_tables.flattened_cells`)."""
    from readablestem.pipeline.assemble_tables import flattened_cells

    return cell.latex is not None or any(c is cell for c in flattened_cells(grid))


def find_cell(grid: TableGrid, row: int, col: int) -> TableCell | None:
    """The cell anchored at (row, col), 0-based; the first one when a broken grid has two."""
    return next((c for c in grid.cells if c.row == row and c.col == col), None)


_INDEX = re.compile(r"[0-9]{1,4}")  # ASCII digits only, as for heading levels


def edit_table(
    fix: Fix, element: Element | None, form: Mapping[str, str], *, anyway: bool = False
) -> tuple[list[Check], str]:
    """Apply one table edit (`form["change"]`, one of TABLE_CHANGES) to `fix.table`.
    Returns (failed checks to warn about, what changed in words). Raises ReviewInvalid,
    with nothing changed, for an edit the page never offers or one that fails a check.
    `anyway`: a maths cell's LaTeX that differs from the PDF where it changes the
    meaning is used ("Use my edit anyway"), as for an equation."""
    eid = fix.element_id
    change = form.get("change", "")
    if change == "use_local":
        grid = usable_local_grid(element)
        if grid is None:
            message = "There is no grid read from the PDF that could be used for this table."
            raise ReviewInvalid([FieldError(field_id("actions", eid), message)])
        found = any(c.header for c in grid.cells)
        source = "layout" if found else "none"
        fix.table = TableFix(grid=grid.model_copy(deep=True, update={"header_source": source}))
        fix.checks = table_checks(fix.table.grid, element)
        failed = [c for c in fix.checks if not c.passed]
        return failed, USE_LOCAL_NOTE
    if change == "not_a_table":
        grid = grid_as_text(fix, element)
        if grid is None:
            raise ReviewInvalid([FieldError(field_id("actions", eid), NO_TEXT_GRID)])
        fix.table = TableFix(grid=grid)
        fix.checks = []  # the reviewer's own answer: nothing left to check against
        return [], NOT_A_TABLE_NOTE
    if fix.table is None:
        message = (
            "There is no rebuilt table to change. Use the grid read from the PDF, if there "
            "is one, or keep the picture."
        )
        raise ReviewInvalid([FieldError(field_id("actions", eid), message)])
    if not fix.table.grid.is_data and change in {"headers", "cell"}:
        message = (
            "This table is written as text, not as a table. To change it, use the grid read "
            "from the PDF first."
        )
        raise ReviewInvalid([FieldError(field_id("actions", eid), message)])
    if change == "headers":
        return _edit_headers(fix, fix.table.grid, element, form)
    if change == "cell":
        return _edit_cell(fix, fix.table.grid, element, form, anyway=anyway)
    raise ReviewInvalid([FieldError(field_id("actions", eid), "Choose what to change.")])


def grid_as_text(fix: Fix, element: Element | None) -> TableGrid | None:
    """The grid to write as text when the reviewer says "this grid is not a table": what the
    table step writes for a grid it judged not to be data (`table_step.text_grid`: the grid
    read from the PDF's own words, `is_data` False), else the proposal's grid written the
    same way. None when it has no text, holds maths the PDF gives flat (written out, that
    would read as something else), or is already written as text."""
    from readablestem.pipeline import table_step

    if (
        fix.table is not None
        and not fix.table.grid.is_data
        and fix.status not in KEPT_ORIGINAL_STATUSES
    ):
        return None
    if element is not None:
        local = table_step.text_grid(element)
        if local is not None:
            return local
    if fix.table is None:
        return None
    grid = fix.table.grid.model_copy(update={"is_data": False})
    from readablestem.pipeline.assemble_tables import flattened_cells

    if flattened_cells(grid) or not any(c.text.strip() for c in grid.cells):
        return None
    return grid


def cell_region(
    fix: Fix, element: Element, row: str, col: str
) -> tuple[TableGrid, TableCell, tuple[float, float, float, float]] | str:
    """The (grid, cell, box on the page) to read, or a sentence saying why not. The cell
    must be a maths cell of the proposal with a place on the page: its own box, else the
    box of the cell of the grid read from the PDF that stands in its place."""
    if fix.table is None or not fix.table.grid.is_data:
        return "This table has no cells to read."
    if not (row.isascii() and row.isdigit() and col.isascii() and col.isdigit()):
        return "That cell is not in the table any more. Choose it again from the list."
    grid = fix.table.grid
    cell = find_cell(grid, int(row), int(col))
    if cell is None:
        return "That cell is not in the table any more. Choose it again from the list."
    if not is_maths_cell(grid, cell):
        return "Only a cell that holds math is read as an equation."
    box = cell.bbox
    if box is None and element.table is not None:
        from readablestem.pipeline.table_step import cells_behind

        box = next(
            (b[0].bbox for c, b in cells_behind(grid, element.table) if c is cell and b), None
        )
    if box is None:
        return "This cell has no place on the page to read from. Type the LaTeX yourself."
    return grid, cell, box


# The checks of a table that say only that the PDF has no text to compare it with.
NOTHING_TO_COMPARE = frozenset({"no_pdf_text", "no_text_layer"})


def table_still_open(failed: list[Check], element_id: str) -> bool:
    """After a table edit: does a required-tier check still fail (anything but the table
    step's notes)? Then the decision stays open (`apply_review`). `element_id` is the table, for
    the log line of a check the closed list does not hold."""
    return any(triage.asks_check(Kind.TABLE, c, element_id=element_id) for c in failed)


def table_checks(grid: TableGrid, element: Element | None) -> list[Check]:
    """The table step's own checks of a grid against the PDF, run again after a change, so
    the card shows what is still wrong with the table as it is now (a cell put right
    clears its finding; one still wrong keeps it).

    They are `pipeline.table_step.table_checks(grid, element)` (the grid's structure and
    headers, agreement with the grid read from the PDF, the cells' words, the maths
    cells), pure functions of the stored grid and element, looked up at call time like
    the other validators. A table whose element is gone has none; structural problems
    are refused by the edit itself either way (`_refuse_new_problems`).
    """
    from readablestem.pipeline import table_step

    if element is None:
        return []
    return list(table_step.table_checks(grid, element))


def _refuse_new_problems(
    before: TableGrid, after: TableGrid, fid: str, what: str, values: dict[str, str]
) -> None:
    """Raise ReviewInvalid when `after` has a structural problem `before` did not have
    (one the proposal already had is left for the reviewer to judge)."""
    new = [p for p in grid_problems(after) if p not in grid_problems(before)]
    if new:
        sentences = " ".join(grid_problem_sentence(p) for p in new)
        message = f"{what} not saved. {sentences} ({'; '.join(new)})"
        raise ReviewInvalid([FieldError(fid, message)], values)


def _edit_headers(
    fix: Fix, grid: TableGrid, element: Element | None, form: Mapping[str, str]
) -> tuple[list[Check], str]:
    fid = field_id("header-row", fix.element_id)
    row = form.get("header_row") in {"on", "true", "1"}
    col = form.get("header_col") in {"on", "true", "1"}
    values = {"header_row": "on" if row else "", "header_col": "on" if col else ""}
    if row == first_row_is_header(grid) and col == first_col_is_header(grid):
        message = "The headers are already like that. Check or uncheck a box, then Save headers."
        raise ReviewInvalid([FieldError(fid, message)], values)
    edited = with_header_col(with_header_row(grid, row), col)
    _refuse_new_problems(grid, edited, fid, "The headers were", values)
    chosen = any(c.header for c in edited.cells)  # a person unticking both leaves no header
    edited = edited.model_copy(update={"header_source": "reviewer" if chosen else "none"})
    fix.table = TableFix(grid=edited)
    fix.checks = table_checks(edited, element)
    first_row = "The first row is a header" if row else "The first row is not a header"
    first_col = "the first column is a header" if col else "the first column is not a header"
    return [c for c in fix.checks if not c.passed], f"{first_row}, and {first_col}."


def _edit_cell(
    fix: Fix,
    grid: TableGrid,
    element: Element | None,
    form: Mapping[str, str],
    *,
    anyway: bool = False,
) -> tuple[list[Check], str]:
    from readablestem.pipeline import table_step, validate
    from readablestem.web import edit_check

    eid = fix.element_id
    fid = field_id("cell", eid)
    raw_row, raw_col = form.get("row", ""), form.get("col", "")
    typed = form.get("cell", "")
    values = {"row": raw_row, "col": raw_col, "cell": typed}
    cell = None
    if _INDEX.fullmatch(raw_row) and _INDEX.fullmatch(raw_col):
        cell = find_cell(grid, int(raw_row), int(raw_col))
    if cell is None:
        message = "That cell is not in the table any more. Choose it again from the list."
        raise ReviewInvalid([FieldError(field_id("cell-pick", eid), message)])
    edited = cell.model_copy()
    checks: list[Check] = []
    lost: set[str] = set()
    if is_maths_cell(grid, cell):
        # A maths cell: its LaTeX goes through an equation's edit checks, against the
        # PDF's text in that cell (web.edit_check): one that differs where it changes
        # the meaning is used only with "Use my edit anyway". A cell of the grid read
        # from the PDF whose maths its text gives flat is one too: it is written as
        # LaTeX (the PDF's text stays, for the checks).
        if len(typed) > MAX_LATEX_CHARS:
            message = f"Keep the LaTeX under {MAX_LATEX_CHARS} characters."
            raise ReviewInvalid([FieldError(fid, message)], values)
        layer = table_step.cell_text_layer(grid, cell, element)
        checked = edit_check.check_cell_edit(layer, typed, current=cell.latex)
        if checked.empty:
            raise ReviewInvalid([FieldError(fid, "Enter the LaTeX for this cell.")], values)
        if checked.mathml is None:
            message = edit_check.blocking_message(checked)
            raise ReviewInvalid([FieldError(fid, message)], values)
        if checked.unchanged:
            raise ReviewInvalid(
                [FieldError(fid, "This is the LaTeX the cell has already.")], values
            )
        if checked.meaning and not anyway:
            refused = ReviewInvalid([FieldError(fid, edit_check.meaning_message(checked))], values)
            refused.override = True
            raise refused
        edited.latex, edited.mathml = checked.latex, checked.mathml
        edited.parts, lost = _parts_after(cell.parts, checked.latex)
        checks = checked.checks
    else:
        # What is stored is what is shown: invisible format characters (bidi controls,
        # zero-width spaces) removed and whitespace collapsed, as for alt text.
        text = validate.clean_alt(typed)
        if len(text) > MAX_CELL_CHARS:
            message = f"Keep the text of one cell under {MAX_CELL_CHARS} characters."
            raise ReviewInvalid([FieldError(fid, message)], values)
        if text == cell.text:
            raise ReviewInvalid([FieldError(fid, "This is the text the cell has already.")], values)
        edited.runs = []  # the source's bold, italic and links belonged to the old words
        edited.links = []
        edited.script_runs = []
        edited.notes = _notes_after(cell.notes, cell.text, text)
        edited.text = text
    # Text typed into an empty cell of the header rows or column is a header too.
    if edited.header is None and not edited.is_empty:
        if edited.row < grid.header_rows:
            edited.header = "col"
        elif edited.col < grid.header_cols:
            edited.header = "row"
    cells = [edited if c is cell else c for c in grid.cells]
    after = grid.model_copy(update={"cells": cells})
    _refuse_new_problems(grid, after, fid, "The cell was", values)
    fix.table = TableFix(grid=after)
    fix.checks = checks + table_checks(after, element)
    off = "".join(f" It is no longer marked as {how}." for how in sorted(lost))
    return [c for c in fix.checks if not c.passed], f"{cell_label(cell)} changed.{off}"


# --------------------------------------------------------------------------- clean tables

NO_CLEAN_TABLES = "No table is waiting with nothing wrong found in it."


def is_image_page_item(element: Element | None) -> bool:
    """Read from an image of a scanned or handwritten page (ADR 0007, point 12: every such
    equation and table is a decision of its own, never part of a bulk accept)."""
    from readablestem.core.types import IMAGE_PAGE_REASON

    return element is not None and IMAGE_PAGE_REASON in element.reasons


def asked_in_a_high_band(fix: Fix) -> bool:
    """The decision was asked in band 1, 2 or 3 (`triage.risk_rank`: nothing usable was made,
    what a student reads may be wrong, or the order of a page): a person decides it, whatever
    its checks say now. The band is fixed when the decision is asked, so a reading made again
    that passes every check still has the band of the failure that led to it."""
    return triage.risk_rank(fix) <= triage.STOP_AFTER_BAND


def is_clean_table(fix: Fix, element: Element | None = None) -> bool:
    """A table that waits for a decision although nothing was found wrong with it (the model
    was not sure enough of it to accept it): a data table with a proposal, no failed check
    of any kind, no structural problem and no maths the PDF gives flat. Accepting it is the
    answer. A table with a finding, a table kept as a picture and a table written as text
    are each their own decision."""
    from readablestem.pipeline.assemble_tables import flattened_cells

    if fix.kind is not Kind.TABLE or fix.status is not Status.NEEDS_REVIEW:
        return False
    if is_image_page_item(element) or asked_in_a_high_band(fix):
        return False  # read from a picture of a page, or a decision of bands 1 to 3
    table = fix.table
    return (
        table is not None
        and table.grid.is_data
        and can_accept(fix)
        and not fix.failed_checks
        and not grid_problems(table.grid)
        and not flattened_cells(table.grid)
    )


def reading_order(result: DocumentResult, fixes: list[Fix]) -> list[Fix]:
    """`fixes` in the review's order: page, then reading order within the page."""
    position = _positions(result)
    far = (1 << 30, 1 << 30, 1 << 30)
    return sorted(fixes, key=lambda f: position.get(f.element_id, far))


def clean_tables(result: DocumentResult) -> list[Fix]:
    """The clean tables still waiting, in page and reading order."""
    position = _positions(result)
    elements = {e.id: e for e in result.elements}
    found = [f for f in result.fixes if is_clean_table(f, elements.get(f.element_id))]
    return sorted(found, key=lambda f: position.get(f.element_id, (1 << 30, 1 << 30, 1 << 30)))


def accept_clean_tables(result: DocumentResult) -> list[ReviewChange]:
    """Accept every clean table at once (T3-11): one ordinary "Accept" per table, so each is
    recorded and can be undone together. Raises ReviewInvalid when there is none."""
    waiting = clean_tables(result)
    if not waiting:
        raise ReviewInvalid([FieldError(field_id("tables", "accept"), NO_CLEAN_TABLES)])
    return [apply_review(result, fix.element_id, "accept", {}) for fix in waiting]


# --------------------------------------------------------------------------- undo

UNDO_ACTION = "undo"  # ReviewEdit.action of an undo (a write of its own)
# "I have read it against the PDF", said and taken back (`routes.job_settings`): writes about the
# whole document, recorded under `WHOLE_DOCUMENT`. They decide no item.
READ_ACTION, NOT_READ_ACTION = "read_through", "not_read_through"
READ_ACTIONS = frozenset({READ_ACTION, NOT_READ_ACTION})
WHOLE_DOCUMENT = "document"


def restorable(before: object) -> bool:
    """A `before` snapshot `undo_last` can put back: it has every field a decision can
    change (snapshots stored before the checks were in them do not), or it is a structural
    snapshot (`web.page_edits`)."""
    return isinstance(before, Mapping) and (
        before.keys() >= SNAPSHOT_FIELDS or isinstance(before.get(STRUCTURE_KEY), Mapping)
    )


def undo_last(
    result: DocumentResult, edits: list[tuple[str, Mapping[str, Any]]]
) -> list[ReviewChange | StructureChange]:
    """Put back, in place, what one write changed: `edits` are its ReviewEdits as
    (element id, before snapshot). One ReviewChange per fix (action "undo"). Raises
    LookupError when a fix is gone or a snapshot cannot be put back; nothing is changed
    then (the route's transaction is rolled back)."""
    changes: list[ReviewChange | StructureChange] = []
    for element_id, before in edits:
        if not restorable(before):
            raise LookupError(element_id)
        if isinstance(before.get(STRUCTURE_KEY), Mapping):
            from readablestem.web import page_edits

            try:
                changes.append(page_edits.undo(result, element_id, dict(before[STRUCTURE_KEY])))
            except (ValueError, KeyError, TypeError):
                raise LookupError(element_id) from None
            continue
        fix = result.fix_for(element_id)
        if fix is None:
            raise LookupError(element_id)
        current = snapshot(fix)
        merged = (
            fix.model_dump(mode="json")
            | {name: before[name] for name in SNAPSHOT_FIELDS}
            | {
                name: before.get(name, Fix.model_fields[name].default)
                for name in LATER_SNAPSHOT_FIELDS
            }
        )
        restored = Fix.model_validate(merged)
        for name in SNAPSHOT_FIELDS | LATER_SNAPSHOT_FIELDS:
            setattr(fix, name, getattr(restored, name))
        changes.append(
            ReviewChange(fix=fix, action=UNDO_ACTION, before=current, after=snapshot(fix))
        )
    if changes:
        _recount(result)
    return changes


# --------------------------------------------------------------------------- output


def rerender_html(
    result: DocumentResult,
    crops: dict[str, bytes],
    *,
    checked_on: date | None = None,
    title_override: str | None = None,
    contact: str | None = None,
    filename: str = "",
    audience: str = "student",
    stamp: Stamp | None = None,
    notice: str | None = None,
) -> str:
    """The output HTML after a review decision, from the same assembler the pipeline uses.
    `audience` "checker" makes a draft's page in the checker's words (`assemble.CHECKER`);
    it is never stored.

    The static checks of the new HTML replace `result.html_checks`, so the job page lists
    the checks of the file the user downloads, not of the one before the review. A draft's
    page is never stored, so it is not checked.
    `checked_on` is the day of the last decision for the student note ("Your instructor
    reviewed ... on ..."); None writes no date, because a day nobody recorded is not one
    to claim (decisions carried from an earlier conversion have none).
    """
    from readablestem.pipeline import assemble, checked, decoration, html_checks
    from readablestem.pipeline.speech import refresh_readings

    # A reading made by older speech rules is made again from its MathML, so the file says
    # what the review screen and Listen say (`speech.reading_for`).
    refresh_readings(result)
    # Empty alt text only for decoration with evidence (WS6.4), also for a result stored
    # before the rule: a figure its page writes as "Figure not described" waits for its
    # decision. A person's decision is never changed; a settled result is left as it is.
    first: dict[str, Fix] = {}
    for fix in result.fixes:
        first.setdefault(fix.element_id, fix)
    if decoration.settle(result.elements, first, crops, kept=assemble.KEPT_IMAGE_WORDS):
        _recount(result)
    # The instructor's choices are passed only when there are any, so a file made without
    # them is made exactly as before.
    chosen: dict[str, Any] = {}
    if title_override:
        chosen |= {"title_set": True}
    if contact:
        chosen |= {"contact": contact}
    html = assemble.render_html(
        origin=result.origin,
        unread=checked.unread_of(result),
        cut_off_pages=checked.cut_off_of(result),
        title=title_override or result.title,
        filename=filename,
        audience=audience,
        stamp=stamp,
        pipeline_version=result.pipeline_version,
        **chosen,
        lang=result.lang,
        elements=result.elements,
        fixes=result.fixes,
        crops=crops,
        source_note=None,
        notice=notice,
        checked_on=checked_on,
        pages=result.stats.pages or None,
        page_labels=result.page_labels,
        pdf_pages=dict(enumerate(result.source_pages)),
        footnote_ids=[
            n.element_id for n in result.notices if n.code == "footnote" and n.element_id
        ],
        read_on=result.read_through_on,
        **({"omitted_pages": result.omitted_pages} if result.omitted else {}),
        **({"left_out_blocks": result.left_out_block_pages} if result.left_out_blocks else {}),
    )
    if audience != assemble.CHECKER:
        result.html_checks = html_checks.static_checks(html)
    return html


def rerender_job_html(
    job: Job,
    result: DocumentResult,
    crops: dict[str, bytes],
    *,
    checked_on: date | None = None,
    audience: str = "student",
    page: Callable[[], str | None] | None = None,
) -> str:
    """`rerender_html` with the job's own choices for the student file: the title the
    instructor set and the contact line (T1-7, T1-17), and the job's
    version id and date (`output.stamp_of`, WS20.1): the file says which version of the
    document it is, whoever asks for it and whenever.

    The pictures that did not change since the stored file was made are taken from that file
    (`figure_images.take_back`), not encoded again, unless another renderer made it. `page`
    reads that file, for a caller with something to do after the read (`routes.jobs._drawn`)."""
    from readablestem.pipeline import assemble, figure_images
    from readablestem.web import output

    if job.html_version == assemble.RENDER_VERSION and job.pictures:
        figure_images.take_back(job.pictures, page or (lambda: job.html), crops.values())
    return rerender_html(
        result,
        crops,
        checked_on=checked_on,
        title_override=job.title_override,
        contact=job.contact_line,
        filename=job.filename,
        audience=audience,
        stamp=output.stamp_of(job),
    )

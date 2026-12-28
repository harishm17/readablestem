"""Review decisions (the POST route both review views share) and the list view of every
item ("All items as a list", `/jobs/{id}/review/list`). The main review screen, one
decision at a time beside the page it is on, is `routes/split.py`.

Every decision form carries a hidden `view` field: "list" from the list view, "split"
from the review screen (the default). After a decision the reviewer goes back to the view
the form was on: the list's next card (`#item-<id>`), or the review screen's next open
decision (`?item=<key>`). A refused edit re-shows the same view with the error.

The list view:

Layout (see `web.review` for the rules), in three sections:

1. "Needs your decision (N)": equations, then figures, then tables, then headings, each
   listing the fixes still waiting (page and reading order). Repeated headings that share a
   `Fix.group_key` are one card with one decision for all of them ("Apply to all 11",
   "Make all 11 bold text", or one level for all); their own cards are folded inside it.
   Places of a page with the same doubt and the same answer are one card too
   (`SameGroupView`): it shows each place, one accept takes the ones still waiting.
   N counts decisions, so such a group counts once. There is no unconditional bulk accept:
   every decision asked for is meaning-level, so each is opened (`web.review`). The
   exceptions are explicit and shown before they are done: "Accept all N clean tables"
   (T3-11, `routes/edits.py`) and, with a page that lists them first, equations whose
   checks passed and figures with generated alt text (`web.bulk_accept`, `routes/bulk.py`).
   "Needs your decision" can be narrowed by kind and page (`filter_decisions`).
2. "Optional items (M)": fixes accepted automatically with a note (a cosmetic style
   difference, a heading with weak evidence, a long alt text), folded away in a
   <details>, each note in plain English. Nothing there blocks "done"; each can still be
   edited or rejected.
3. "Accepted or decided": everything else, folded away.

A decision is one transaction: lock the job row, apply the decision to the stored result
(`web.review`), store a `ReviewEdit` per changed fix, re-render the output HTML once with
the pipeline's assembler, count the write (`jobs.result_version`), save. If any step
fails nothing changes. Every form carries the version its page was drawn at (`version`):
one drawn before the last write (a tab left open while the document was changed in
another) is refused with a 409 and the decision as it is now. Without JavaScript
each button is a normal form POST that redirects to the next decision still waiting
(`#item-<id>`, or `#group-card-<key>` for a heading group), where a notice links back to
the one just changed.
"""

from __future__ import annotations

import logging
from collections import Counter
from collections.abc import Callable, Collection, Mapping, Sequence
from dataclasses import dataclass, field, replace
from functools import cached_property
from typing import Annotated, Any
from urllib.parse import parse_qsl, urlencode

from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import RedirectResponse, Response
from markupsafe import Markup
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from readablestem.core import triage
from readablestem.core.types import (
    INLINE_MARKER_RE,
    Check,
    DocumentResult,
    Element,
    Fix,
    Kind,
    PageFinding,
    Status,
)
from readablestem.pipeline import checked_words, page_type, table_math
from readablestem.pipeline.layout import CROP_PAD, REASON_LARGER_FONT
from readablestem.pipeline.notices import TEXT_DECISION_KINDS, TEXT_NOTICE_OF
from readablestem.pipeline.speech import refresh_readings
from readablestem.pipeline.validate import ALT_MAX_CHARS
from readablestem.web import (
    bulk_accept,
    events,
    evidence,
    heading_groups,
    inventory,
    listen,
    notation,
    notice_places,
    outcome,
    outcomes,
    output,
    page_edits,
    page_images,
    queue,
    shares,
    strings,
)
from readablestem.web.compare import (
    compare_equation,
    is_omitted_writing,
    region_pixels,
    suggest_fix,
)
from readablestem.web.db import Blob, Job, ReviewEdit, session_scope
from readablestem.web.deps import (
    ELEMENT_ID,
    JOB_ID,
    CurrentUser,
    PageError,
    SentFields,
    UserDep,
    flash,
    get_ctx,
    pop_flash,
    render,
    require_csrf,
)
from readablestem.web.forms import submit_once
from readablestem.web.job_page import join_words, word_kind
from readablestem.web.logsafe import log_event
from readablestem.web.mathml import try_sanitize_mathml
from readablestem.web.messages import (
    KIND_LABELS,
    NOTE_LABEL,
    Explained,
    confidence_label,
    explain_check,
    explain_reason,
    severity_label,
    source_item_notes,
)
from readablestem.web.page_edits import StructureChange
from readablestem.web.reading_chips import SharedDoubt, other_reading_for
from readablestem.web.review import (
    DESCRIBE,
    GROUP_SLUGS,
    ITEM_WRITES,
    KEPT_IMAGES_SLUG,
    NOT_CONVERTED,
    NOT_EQUATION,
    NOTHING_TO_COMPARE,
    OTHER_READING,
    READ_ACTIONS,
    REREAD,
    SAVE_CHANGES,
    SAVE_ONLY,
    STATUS_FOR_ACTION,
    TABLE_CHANGES,
    TEXT_FIX_KINDS,
    UNDO_ACTION,
    USE_LOCAL_NOTE,
    WRITE_KEY,
    FieldError,
    FixGroup,
    GroupOutcome,
    HeadingPlace,
    ReviewChange,
    ReviewInvalid,
    ReviewStale,
    apply_group,
    apply_review,
    apply_to_waiting,
    can_accept,
    can_describe,
    clean_tables,
    doubt_shared,
    facts_text,
    group_anchor,
    group_fixes,
    group_members,
    has_proposal,
    heading_level_written,
    heading_places,
    is_group_key,
    is_kept_image,
    is_page_group_key,
    is_same_group_key,
    is_stale,
    item_labels,
    item_numbers,
    kept_images_apart,
    kind_for_slug,
    names_group,
    needs_attention,
    next_note,
    next_to_review,
    reject_keeps,
    restorable,
    review_anchor,
    store_change,
    typed_list,
    undo_last,
)
from readablestem.web.routes.jobs import (
    NOT_FOUND,
    element_ref,
    job_access,
    require_done,
    restart_owner_clock,
)
from readablestem.web.shares import REVIEW
from readablestem.web.states import READ_AGAIN, Facts, read_pages_step
from readablestem.web.table_card import TableCard, table_card
from readablestem.web.views import (
    DECISION_NOUNS,
    CropSizes,
    JobView,
    crop_sizes,
    decisions_label,
    fix_status_label,
    job_view,
)

logger = logging.getLogger(__name__)
router = APIRouter()

DONE_MESSAGES = {
    "accept": "Kept as it is.",
    "edit": "Saved. Students get this version.",
    "reject": "The original from the PDF is kept in the document.",
    DESCRIBE: "Your description is now the alt text of the picture: students using a screen "
    "reader hear it.",
}
STYLE_SAVED = "Saved: "  # "Saved: bold d.", for the question "Should the d be bold here?"
DESCRIPTION_REMOVED = "The description was taken away."
# A figure's text: "Save changes" settles it; "Save for later" keeps it waiting.
FIGURE_SAVED_ACCEPTED = "Saved. Students get your description."
FIGURE_SAVED_DECORATIVE = "Saved as decoration: screen readers skip it."
FIGURE_SAVED_OPEN = (
    "Saved for later. This figure still needs your answer: choose Looks right when the "
    "alt text is right."
)
# ... and the same for writing the reading left out (`compare.is_omitted_writing`).
WRITING_SAVED_ACCEPTED = "Saved. Students now hear your words for this writing."
WRITING_SAVED_OPEN = (
    "Saved for later. This writing still needs your answer: choose Looks right when your "
    "words are right."
)
# A table edit: the decision stays open while a required check fails (web.review
# `table_still_open`), and the grid read from the PDF is not checked against itself.
TABLE_OPEN = (
    "Saved. A check still finds something wrong with this table, so it waits for your answer."
)
TABLE_OPEN_NO_TEXT = (
    "Saved. The PDF has no text to check this table against. Compare the rest with the picture, "
    "then choose Looks right."
)
USE_LOCAL_DONE = "Compare it with the picture. Its words could not be checked automatically."
EDIT_ANYWAY = "edit_anyway"  # the action of "Use my edit anyway"
# What the words of a text decision are called on its card: the text layer's, not a picture's.
TEXT_LAYER_LABEL = "Text as the PDF gives it"
LOOKS_RIGHT = "Looks right"
TEXT_AS_PDF = "Looks right: students get the text as the PDF has it."
KEEP_AS_HEADING = "Keep as heading"
KEEP_MARKED = "Keep it marked [illegible]"  # accepting words nobody has read yet
NOTE_CHECKED = "Checked: students get it as it is."
NOTE_CHECK_NOTE = "This records that you checked it. Students get it as it is."
ANYWAY_DONE = "Your edit was saved as you wrote it, although it differs from the PDF."


@dataclass(frozen=True)
class RejectWords:
    """ "Reject" named for what it does to this kind of item (UX review MF14): the
    button, the line under it, the notice after it and the item's state after it."""

    button: str
    consequence: str
    done: str
    state: str


REJECT_WORDS = {
    Kind.EQUATION: RejectWords(
        strings.KEEP_AS_IMAGE,
        "Students see a picture. Screen readers read the characters the PDF holds for it, "
        "and warn first where fractions and exponents may run together.",
        "Kept as a picture of the original. Screen readers will hear the characters the PDF "
        "holds for the equation, with a warning first where fractions and exponents may "
        "run together.",
        strings.KEPT_AS_IMAGE,
    ),
    # A table's image is kept, marked "not converted" (when there was no proposal, there
    # is nothing else to keep).
    Kind.TABLE: RejectWords(
        strings.KEEP_AS_IMAGE,
        "Students see a picture marked “Not converted”; screen readers get no table.",
        "The picture of the table is kept in the document, marked “Not converted”.",
        strings.KEPT_AS_IMAGE,
    ),
    # Text read from a picture of a scanned or handwritten page (ADR 0007).
    Kind.PARAGRAPH: RejectWords(
        strings.KEEP_AS_IMAGE,
        "Students see a picture marked “Not converted”; screen readers get no text.",
        "The text is kept as a picture of the original, marked “Not converted”.",
        strings.KEPT_AS_IMAGE,
    ),
    Kind.FIGURE: RejectWords(
        strings.KEEP_WITHOUT_DESCRIPTION,
        "The figure stays, marked “Needs a description”; screen readers get no description.",
        "Kept without a description, marked “Needs a description”.",
        strings.KEPT_WITHOUT_DESCRIPTION,
    ),
}
BOLD_TEXT_WORDS = RejectWords(
    "Make bold text",
    "It stays in bold, but screen readers no longer list it as a heading.",
    "Made bold text, not a heading.",
    strings.MADE_BOLD_TEXT,
)
PLAIN_TEXT_WORDS = RejectWords(
    "Make plain text",
    "It stays as text, but screen readers no longer list it as a heading.",
    "Made plain text, not a heading.",
    strings.MADE_PLAIN_TEXT,
)
OTHER_WORDS = RejectWords(
    strings.KEEP_ORIGINAL,
    "The PDF's original stays, marked for a later look.",
    DONE_MESSAGES["reject"],
    strings.KEPT_ORIGINAL,
)


# A formula of a LaTeX source with no picture to keep (`web.review.reject_keeps`): its
# LaTeX stays as it was written, marked for a later look.
AS_WRITTEN_WORDS = RejectWords(
    strings.LEAVE_AS_WRITTEN,
    "Students see the LaTeX as it was written, marked “Not converted”.",
    "Left as written, marked “Not converted”.",
    strings.LEFT_AS_WRITTEN,
)


# Words no picture was stored of (`strings.KEPT_AS_TEXT`).
AS_TEXT_WORDS = RejectWords(
    strings.KEEP_ORIGINAL,
    "No picture of it was stored, so students see the text.",
    "No picture of it was stored, so students see the text.",
    strings.KEPT_AS_TEXT,
)


# A page (or handwriting) kept as a picture before any model work (pipeline.page_type).
KEPT_IMAGE_WORDS = RejectWords(
    strings.KEEP_AS_IMAGE,
    "Students see a picture marked “Not converted”; screen readers hear only that.",
    "Kept as a picture, marked “Not converted”.",
    strings.KEPT_AS_IMAGE,
)

# Writing the reading left out, kept as the picture of it (`compare.is_omitted_writing`):
# students get the picture marked "Not converted", and a screen reader says only that.
OMITTED_WRITING_WORDS = RejectWords(
    strings.KEEP_AS_IMAGE,
    "Students see this part of the page as a picture marked “Not converted”; a screen "
    "reader says only that it is not converted, not what it says.",
    "Kept as a picture, marked “Not converted”.",
    strings.KEPT_AS_IMAGE,
)

# A page that could not be drawn (`page_not_rendered`): there is no picture, only a note.
NOT_RENDERED_WORDS = RejectWords(
    strings.KEEP_AS_NOTE,
    "Students see a note that the page could not be shown, marked “Not converted”.",
    "Kept as a note, marked “Not converted”.",
    strings.KEPT_AS_NOTE,
)


def reject_words(
    kind: Kind, element: Element | None, fix: Fix | None = None, origin: str = "pdf"
) -> RejectWords:
    """What rejecting does here. A heading becomes a paragraph, bold when its line is
    bold in the PDF (as `assemble` writes it); a page kept as a picture stays one; a source's
    formula with no picture stays as written."""
    if fix is not None and is_kept_image(fix):
        return NOT_RENDERED_WORDS if fix.reason == "page_not_rendered" else KEPT_IMAGE_WORDS
    keeps = reject_keeps(origin, fix, element) if fix is not None else ""
    if keeps == "written":
        return AS_WRITTEN_WORDS
    if keeps == "nothing" and kind is Kind.PARAGRAPH:
        return AS_TEXT_WORDS
    if kind is Kind.FIGURE and is_omitted_writing(element):
        return OMITTED_WRITING_WORDS
    if kind is Kind.HEADING:
        return BOLD_TEXT_WORDS if element is not None and element.bold else PLAIN_TEXT_WORDS
    return REJECT_WORDS.get(kind, OTHER_WORDS)


def status_words(fix: Fix, element: Element | None, origin: str = "pdf") -> str:
    """The item's state in words, a reviewer's "Reject" named for what it did."""
    if fix.status is Status.REJECTED:
        if fix.described:
            return strings.KEPT_DESCRIBED
        return reject_words(fix.kind, element, fix, origin).state
    return fix_status_label(fix)


def done_message(change: ReviewChange, element: Element | None, origin: str = "pdf") -> str:
    """What the notice after one decision says (content-free: it lives in the session)."""
    if change.action == "reject":
        return reject_words(change.fix.kind, element, change.fix, origin).done
    if change.action == DESCRIBE and not change.fix.described:
        return DESCRIPTION_REMOVED
    if change.anyway:
        return ANYWAY_DONE
    if change.checked_note:
        return NOTE_CHECKED
    writing = is_omitted_writing(element)
    if change.kept_open:
        return WRITING_SAVED_OPEN if writing else FIGURE_SAVED_OPEN
    message = DONE_MESSAGES.get(change.action, "Done.")
    if change.action == "edit" and change.fix.kind is Kind.FIGURE:
        message = WRITING_SAVED_ACCEPTED if writing else FIGURE_SAVED_ACCEPTED
        if change.fix.figure is not None and change.fix.figure.decorative:
            message = FIGURE_SAVED_DECORATIVE
        elif change.note:
            message = f"{message} {change.note}"
            return message
    if change.action == "edit" and change.fix.kind is Kind.TABLE:
        if change.fix.pending:
            asks = [c for c in change.fix.failed_checks if triage.asks_check(Kind.TABLE, c)]
            alone = all(c.code in NOTHING_TO_COMPARE for c in asks)
            message = TABLE_OPEN_NO_TEXT if alone else TABLE_OPEN
        elif change.note == USE_LOCAL_NOTE:
            message = USE_LOCAL_DONE
    if change.note:  # what a table edit changed ("Row 2, column 3 changed.")
        message = f"{change.note} {message}"
    if change.warnings:
        n = len(change.warnings)
        message += f" {n} {'check has' if n == 1 else 'checks have'} a warning about it."
    return message


# A flash whose target starts with this belongs to a group (a bulk action), not to one fix.
GROUP_FLASH = "group:"
# ... and this one to the card of a group of fixes (`Fix.group_key`): a group decision.
HEADING_GROUP_FLASH = "heading-group:"
# ... and this one to the Symbols screen (`routes/inventory.py`): a symbol changed in many
# equations at once. `SYMBOLS_VIEW` is the `view` its Undo form sends, to come back to it.
SYMBOLS_FLASH = "symbols"
SYMBOLS_VIEW = "symbols"
# The list view's own section for pages and handwriting kept as pictures
# (`web.review.kept_images_apart`): figures in the data, not in words.
KEPT_IMAGE_NOUNS = {
    "page": ("page kept as a picture", "pages kept as pictures"),
    "handwriting": ("piece of handwriting kept as a picture", "handwriting kept as pictures"),
    "both": ("page or handwriting kept as a picture", "pages and handwriting kept as pictures"),
}


def counted(n: int, kind: Kind) -> str:
    """'1 figure', '6 equations'."""
    one, many = DECISION_NOUNS[kind]
    return f"{n} {one if n == 1 else many}"


@dataclass
class CheckView:
    text: str  # sentence for the reviewer (web.messages)
    code: str  # "name: code", shown small for debugging
    severity: str  # "Must be fixed", "Worth a look", or "Note" on an optional item


@dataclass
class Notice:
    message: str
    label: str | None = None  # the fix it is about, e.g. "Equation 3 on page 2"
    href: str | None = None  # link to that fix
    element_id: str = ""  # that fix's id (app.js forgets a draft of it kept in this tab)
    kind: str = "info"  # what it says: "success" (a decision was saved), "warning" or "info"


STALE_TITLE = "Your choice was not saved"
STALE_MESSAGE = "This document was changed in another tab or window after this page was opened."
STALE_ITEM_MESSAGE = "This item was changed in another tab or window after this page was opened."
STALE_MEMBERS_MESSAGE = "{names} changed in another tab or window after this page was opened."
# The one next step, last in the box: the page below is drawn from the document as it is now.
STALE_NEXT = "Look at what has changed, then choose again if you still want to."
NAMED_AT_MOST = 3


@dataclass
class StaleNotice:
    """A refused write from an out-of-date page (`web.review.is_stale`)."""

    title: str
    message: str
    now: str  # what comes after the message: what the item is now ("Equation 1 is now: accepted
    # by you."), that what was typed is kept, and the next step; the template writes it as is
    href: str  # the page as it is now, by GET (reloading the POST would only re-send it)
    kept: bool = False  # what was typed is back in its field (which is then open)


STALE_KEPT = "What you typed is kept below."


def stale_notice(
    result: DocumentResult,
    numbers: dict[str, int],
    target: str,
    href: str,
    typed: Mapping[str, str] | None = None,
    changed: Sequence[str] = (),
) -> StaleNotice:
    fix = result.fix_for(target) if not names_group(target) else None
    now = ""
    if fix is not None and fix.kind in DECISION_NOUNS:
        label = item_labels(result).get(
            fix.element_id, f"{KIND_LABELS[fix.kind]} {numbers.get(fix.element_id, 0)}"
        )
        element = next((e for e in result.elements if e.id == target), None)
        now = f"{label} is now: {status_words(fix, element, result.origin).lower()}."
    kept = any((value or "").strip() for value in (typed or {}).values())
    message = STALE_MESSAGE
    if changed and fix is not None:
        message = STALE_ITEM_MESSAGE
    elif changed:
        labels = item_labels(result)
        names = [labels.get(c, "An item") for c in changed]
        more = len(names) - NAMED_AT_MOST
        listed = ", ".join(names[:NAMED_AT_MOST]) + (f" and {more} more" if more > 0 else "")
        message = STALE_MEMBERS_MESSAGE.format(names=listed)
    after = " ".join(part for part in (now, STALE_KEPT if kept else "", STALE_NEXT) if part)
    return StaleNotice(STALE_TITLE, message, after, href, kept)


def _stale_anchor(result: DocumentResult, target: str) -> str:
    if names_group(target):
        return group_anchor(target)
    if kind_for_slug(target) is not None:
        return f"group-{target}"
    return review_anchor(result, target)


@dataclass
class ReviewItem:
    element_id: str
    kind: str
    label: str  # "Equation 3": number within its kind, in reading order
    page: int  # 1-based; 0 when the element is missing
    status: str
    status_label: str
    pending: bool
    confidence_label: str
    checks: list[CheckView]
    reason: Explained | None
    crop_url: str | None
    mathml: Markup | None
    speech: str | None
    alt: str | None
    decorative: bool
    caption: str | None
    heading_level: int | None
    heading_text: str | None
    # Headings: levels 1 to this one keep their place in the outline (web.review).
    heading_max_level: int | None
    # Headings the outline repair moves: the level the output writes instead, and
    # whether it is written as a heading now (else it would be, if accepted again).
    heading_shown: int | None
    heading_in_document: bool
    can_accept: bool
    values: dict[str, str]
    # The size in CSS pixels the stored crop is shown at (`crop_shown_size`: from its
    # element's box, one scale for every crop), so the page keeps room for it before it loads;
    # None when there is no crop.
    crop_size: tuple[int, int] | None = None
    optional: bool = False  # accepted automatically with optional notes (`checks`)
    errors: dict[str, str] = field(default_factory=dict)  # field prefix -> message
    notices: list[Notice] = field(default_factory=list)  # changes elsewhere, shown above
    changed: list[str] = field(default_factory=list)  # changes to this fix, shown inside
    # The form comes back with the reviewer's own change in a field (a refused Accept or
    # edit): "Save changes" is then the main button.
    edited: bool = False
    # Tables: the proposal as the student would get it, and what can be changed.
    table: TableCard | None = None
    # Figures with long descriptions on: the proposal's long description, and its chart
    # data table as HTML (`table_html`, captioned like the student file's) with the id
    # prefix its caption id starts with. None when the figure has none.
    long_description: str | None = None
    # The facts the figure lists, one to a line; what the student must do with it, and whether
    # the reader said a description cannot be enough for that (`enough` False: a decision).
    facts: str | None = None
    needs: str = ""
    not_enough: bool = False
    # The description and facts as students get them (maths as maths, lists as lists), built
    # by `figure_details` from stored text, each text escaped.
    description_html: Markup | None = None
    data_table: Markup | None = None
    # An edit refused only because it differs from the PDF where that changes the
    # meaning: the form offers "Use my edit anyway".
    override: bool = False
    # "Reject" named for what it does here (`reject_words`).
    reject: RejectWords = OTHER_WORDS
    by_you: bool = False  # accepted, edited or rejected by the reviewer
    # What the item is, in a few words, for lists that name it (UX review MF15): the
    # heading's text or the start of the alt text. Equations show `mathml` instead.
    preview: str = ""
    # The words of a paragraph or list item fix, as read from a picture of a scanned or
    # handwritten page or as the text layer gave them (`pipeline.notices.text_decisions`): an
    # inline equation shown as "[equation]". Document content, owner only. `read_label` names
    # them, `read_lang` is the passage's language (written as `lang`, with `dir="auto"`, so
    # right-to-left words are drawn as they are read).
    read_text: str = ""
    read_label: str = "Text as read from the picture"
    read_lang: str = ""
    reason_lead: str = "Not converted"  # "Check this" for a text decision: the words are there
    accept_label: str = LOOKS_RIGHT  # "Keep as heading" on a heading
    unread: bool = False  # words of it are still marked [illegible]: writing them comes first
    # An optional note the tool accepted that nobody has checked: "Looks right" records it as
    # checked (the accept path sets `reviewed`), apart from `can_accept`.
    can_check: bool = False
    save_label: str = SAVE_CHANGES  # named by `web.review.UNSAVED` too
    # What the second look at the finished page found wrong here (`Element.findings`). Not once a
    # person has changed the item: the words quoted are no longer the file's.
    findings: list[PageFinding] = field(default_factory=list)
    # The line under the accept button, where the button alone does not say what it does.
    accept_note: str = ""
    # What a screen reader gets from the PDF for an equation: its text layer ("" when
    # the PDF has none). Shown only to the job's owner, on the review screens.
    text_layer: str = ""
    # Makes `hear`, when a page asks for it.
    speak: Callable[[], listen.Hear | None] = lambda: None
    # A page (or handwriting) kept as a picture (`web.review.is_kept_image`): its card says
    # what it is now and offers no figure form (its one decision is the page group's).
    kept_image: bool = False
    # A source job: what LaTeX reported about this item, named (`messages.source_item_notes`):
    # the picture a figure asked for, the undefined commands in a formula. Owner's pages only.
    source_note: str = ""
    # "Reject" keeps something (`web.review.reject_keeps`): not offered where it keeps nothing.
    can_reject: bool = True
    kept_state: str = ""  # what students get, once decided
    # "Describe it in words" (T3-16): offered on an item kept as a picture; what it replaces.
    can_describe: bool = False
    describe_hint: str = ""
    # A figure: what its alt text should say for the kind of figure it is (`ALT_GUIDANCE`).
    alt_guidance: str = ""
    # Writing on a converted page that the reading left out (`compare.is_omitted_writing`):
    # a figure whose field holds what the writing says, not a description of a picture.
    omitted_writing: bool = False
    # An equation that waits (WS8.5, WS4.5): read its picture again, and give its glyphs back
    # to the text. Not offered where there is no picture, no text from the PDF, or it is a
    # table's cell (`_item(tied=...)`).
    can_read_again: bool = False
    can_not_equation: bool = False
    # ... and the tool read no equation from it: the card says what it can do instead.
    no_proposal: bool = False

    @cached_property
    def hear(self) -> listen.Hear | None:
        """What "Hear this" speaks for the decision (`web.listen.hear_for`): the proposal and,
        for an equation, how the PDF's text layer reads. None when there is nothing to play.
        Reading an equation aloud is most of the work of a card, so it is done where the button
        is printed and not for every item built."""
        return self.speak()

    @property
    def offers_accept(self) -> bool:
        """The accept button is offered: on a decision, or on an optional note."""
        return self.can_accept or self.can_check

    @property
    def draft(self) -> bool:
        """A figure whose longer description waits for a person: students get it once saved."""
        return bool(self.description_html) and not self.offers_accept and not self.by_you

    @property
    def open(self) -> bool:
        """A folded fix is unfolded when the reviewer just changed it or it has an error
        to correct."""
        return bool(self.changed or self.errors)

    @property
    def notes(self) -> str:
        """The optional notes as one line of plain English (for a folded summary)."""
        return " ".join(c.text for c in self.checks)


def times_phrase(n: int) -> str:
    """ "once", "twice", "3 times": how often a heading repeats. A group can be left with
    one when the page of its others was left out (T3-16)."""
    return "once" if n == 1 else "twice" if n == 2 else f"{n} times"


@dataclass
class HeadingGroupView:
    """One decision for repeated headings with the same label and style."""

    key: str
    anchor: str
    text: str  # the label, as the first heading has it
    level: int | None  # the level proposed for them (the same for all: heading_step)
    level_max: int  # levels 1 to this keep their place for the first one waiting
    style: str  # how they look in the PDF, in words
    size: int  # how many headings the pipeline found
    members: list[ReviewItem]  # the ones still waiting, reading order
    pages: list[int]
    keep: int  # how many "Apply to all" would keep at their level
    values: dict[str, str] = field(default_factory=dict)
    error: str | None = None
    notices: list[Notice] = field(default_factory=list)
    members_open: bool = False  # one of them was just decided on its own
    # The advice (`web.heading_groups`, T1-18): the answer to suggest ("bold" or "keep"),
    # the fact that decides it, and up to three copies to look at.
    suggest: str = "keep"
    fact: str = ""
    crops: list[heading_groups.Crop] = field(default_factory=list)
    # The size in pixels of the region picture of each copy shown (crops and members), by
    # element, so the page keeps their places while they load.
    region_sizes: dict[str, tuple[int, int] | None] = field(default_factory=dict)

    @property
    def times(self) -> str:
        return times_phrase(self.size)

    @property
    def bold_first(self) -> bool:
        """The suggested answer is the main button: bold text when that is the advice, or
        the only direct choice (keeping them would move their level)."""
        return self.suggest == "bold" or not self.keep

    @property
    def waiting(self) -> int:
        return len(self.members)

    @property
    def open(self) -> bool:
        """The folded cards of its headings are unfolded when the reviewer is working
        through them one by one, or one has an error to correct (its error summary link
        must reach the field)."""
        return self.members_open or any(m.errors for m in self.members)

    @property
    def pages_text(self) -> str:
        pages = sorted(set(self.pages))
        if len(pages) == 1:
            return f"page {pages[0]}"
        return "pages " + ", ".join(str(p) for p in pages[:-1]) + f" and {pages[-1]}"


@dataclass
class PageGroupView:
    """One decision for the pages (or the handwriting) kept as pictures for one reason
    ("pg-" keys, `web.review.group_members`): keep them, marked "Not converted". There is no
    handwriting or scan conversion; the card says what students get and how to do better.
    Content-free: page numbers and counts only."""

    key: str
    anchor: str
    reason: str
    title: str  # "Handwritten pages, not converted"
    lead: str  # "Pages 2, 3 and 5 are handwritten."
    explain: str  # what students get
    hint: str  # what to do to make them accessible
    hidden: str  # the hidden text that was not used, as a count; "" when none
    button: str  # "Keep as picture"
    members: list[ReviewItem]  # the ones still waiting, reading order
    pages: list[int]  # 1-based, of every member
    size: int
    state: str = ""  # once decided: what they are now
    reading: str = ""  # when they were tried from an image (the option): why they stayed pictures
    # The job asked for them to be read, and reading them again may work (ux-instructor row 6):
    # the card offers the try that sends those pages again: its label (`states.READ_AGAIN`).
    read_again: str = ""
    # Whole pages that "Convert the remaining pages" would read (`JobView.read_pages`).
    readable: bool = False
    values: dict[str, str] = field(default_factory=dict)
    error: str | None = None
    notices: list[Notice] = field(default_factory=list)
    members_open: bool = False
    # Every page or piece of handwriting of the group, to describe in words (T3-16).
    describe: list[ReviewItem] = field(default_factory=list)
    # The pages (1-based) of the ones still waiting that can be left out of the HTML with
    # one button each (`web.page_edits.omit_page`): whole pages kept as pictures, not
    # handwriting on a typed page, whose text was converted.
    leave_out: list[int] = field(default_factory=list)
    # Decisions still waiting on each of those pages (this one included): they go with it.
    leave_drops: dict[int, int] = field(default_factory=dict)

    @property
    def waiting(self) -> int:
        return len(self.members)


# What students get for a page (or for pages) nothing was read from.
PICTURE_ONLY = (
    "Students get a picture of it marked “Not converted”, which screen readers cannot read.",
    "Students get pictures of them, marked “Not converted”. Screen readers cannot read those.",
)
# What the page group card says, by the reason the pages were kept (pipeline.page_type).
# "{pages}" is "Page 2" or "Pages 2 and 5". Final wording for the beta (design 3.3).
PAGE_GROUP_WORDS: dict[str, dict[str, tuple[str, str]]] = {
    "handwritten_page": {
        "title": ("Handwritten page, not converted", "Handwritten pages, not converted"),
        "lead": ("{pages} is handwritten.", "{pages} are handwritten."),
        "explain": PICTURE_ONLY,
    },
    "scanned_page": {
        "title": ("Scanned page, not converted", "Scanned pages, not converted"),
        "lead": ("{pages} is a scanned image.", "{pages} are scanned images."),
        "explain": PICTURE_ONLY,
    },
    "unread_page": {
        "title": ("Page kept as a picture", "Pages kept as pictures"),
        "lead": (
            "{pages} has drawings or writing that could not be read.",
            "{pages} have drawings or writing that could not be read.",
        ),
        "explain": (
            "Students get any text read from it, then a picture of the page marked “Not "
            "converted”, which a screen reader cannot read.",
            "Students get any text read from them, then a picture of each page marked “Not "
            "converted”, which a screen reader cannot read.",
        ),
    },
    "page_read_failed": {
        "title": ("Page that could not be read", "Pages that could not be read"),
        "lead": ("{pages} could not be read.", "{pages} could not be read."),
        "explain": PICTURE_ONLY,
    },
    "reader_service_failed": {
        "title": ("Page not converted yet", "Pages not converted yet"),
        "lead": (
            "{pages} could not be read because of a temporary service problem.",
            "{pages} could not be read because of a temporary service problem.",
        ),
        "explain": (
            "Students get any words stored in the PDF, then a picture of the page marked “Not "
            "converted”. Its math, tables and figures are only in the picture.",
            "Students get any words stored in the PDF, then a picture of each page marked “Not "
            "converted”. Their math, tables and figures are only in the pictures.",
        ),
    },
    "reader_limit_reached": {
        "title": ("Page not converted yet", "Pages not converted yet"),
        "lead": (
            "{pages} could not be read before the limit for one conversion was reached.",
            "{pages} could not be read before the limit for one conversion was reached.",
        ),
        "explain": (
            "Students get any words stored in the PDF, then a picture of the page marked “Not "
            "converted”. Its math, tables and figures are only in the picture.",
            "Students get any words stored in the PDF, then a picture of each page marked “Not "
            "converted”. Their math, tables and figures are only in the pictures.",
        ),
    },
    "reader_answer_unusable": {
        "title": ("Page not converted yet", "Pages not converted yet"),
        "lead": (
            "{pages} could not be read this time.",
            "{pages} could not be read this time.",
        ),
        "explain": (
            "Students get any words stored in the PDF, then a picture of the page marked “Not "
            "converted”. Its math, tables and figures are only in the picture.",
            "Students get any words stored in the PDF, then a picture of each page marked “Not "
            "converted”. Their math, tables and figures are only in the pictures.",
        ),
    },
    "page_not_rendered": {
        "title": ("Page that could not be shown", "Pages that could not be shown"),
        "lead": ("{pages} could not be shown.", "{pages} could not be shown."),
        "explain": (
            "Nothing was read from it and no picture of it could be made, so students get only a "
            "note that it is not converted. Open the page in your PDF to see what is missing.",
            "Nothing was read from them and no picture of them could be made, so students get only "
            "a note that they are not converted. Open them in your PDF to see what is missing.",
        ),
    },
    "handwriting_on_page": {
        "title": ("Handwriting on a typed page", "Handwriting on typed pages"),
        "lead": ("{pages} has handwriting on it.", "{pages} have handwriting on them."),
        "explain": (
            "The typed text was converted. The handwriting is a picture after it, marked “Not "
            "converted”, which a screen reader cannot read.",
            "The typed text was converted. Each piece of handwriting is a picture after it, marked "
            "“Not converted”, which a screen reader cannot read.",
        ),
    },
}
# Pages the job asked to be read from a picture and that were tried but stayed pictures
# (`outcome.tried_pages`, ux-instructor row 6): whatever reason they were kept for, they could
# not be read this time. A job that did not ask is offered it (`JobView.read_pages`).
PAGE_GROUP_NOT_READ = {
    "title": ("Page not read this time", "Pages not read this time"),
    "lead": ("{pages} could not be read this time.", "{pages} could not be read this time."),
    "explain": PICTURE_ONLY,
}
READ_AGAIN_HINT = (
    "Reading it again may work. It does not count toward your pages for today.",
    "Reading them again may work. It does not count toward your pages for today.",
)
# A decided page (or piece of handwriting) kept as a picture, in the list of decisions.
KEPT_IMAGE_STATE = (
    "Kept as a picture, marked “Not converted”: a screen reader cannot read it. There is nothing "
    "else to choose for it."
)
PAGE_GROUP_HINTS = {
    "page": (
        "To make it accessible, type it up (for example in LaTeX or Word) and upload the "
        "typed version.",
        "To make them accessible, type them up (for example in LaTeX or Word) and upload the "
        "typed version.",
    ),
    "handwriting": (
        "If it matters, type it into your source file and upload that again.",
        "If it matters, type it into your source file and upload that again.",
    ),
    # A page a spending limit stopped: when it can be read is said on the document's page.
    "later": (
        "The document's page says what to do to have it converted.",
        "The document's page says what to do to have them converted.",
    ),
    # A page of drawings or pictures nothing could be read from: not a page to type up.
    "drawn": (
        "If students need what is on it, describe it in your source file (for example as a "
        "figure with a description) and upload that again.",
        "If students need what is on them, describe it in your source file (for example as "
        "figures with descriptions) and upload that again.",
    ),
}


# Why a page asked to be read from a picture stayed an image (`ImagePageRecord.outcome`), where
# there is more to say than that it could not be read.
READING_FAILED = {
    "timeout": "because of a temporary service problem",
    "api_error": "because of a temporary service problem",
    "budget_exceeded": "before the limit for one conversion was reached",
}
READING_FAILED_OTHER = "this time"


def reading_note(result: DocumentResult, pages: list[int]) -> str:
    """When "Convert scanned or handwritten pages" was on and these pages were tried and
    stayed pictures, say so and why (1-based `pages`); "" when the option was off or a page
    was not tried. Content-free: a code from `READING_FAILED` per page."""
    summary = result.image_pages
    if summary is None:
        return ""
    why: dict[str, list[int]] = {}
    for record in summary.per_page:
        if record.outcome != "converted" and record.page + 1 in pages:
            reason = READING_FAILED.get(record.outcome, READING_FAILED_OTHER)
            why.setdefault(reason, []).append(record.page + 1)
    return " ".join(
        f"{pages_phrase(found)} could not be read {reason}." for reason, found in why.items()
    )


def pages_phrase(pages: list[int]) -> str:
    """ "Page 2" or "Pages 2, 3 and 5" (1-based)."""
    pages = sorted(set(pages))
    if len(pages) == 1:
        return f"Page {pages[0]}"
    return "Pages " + ", ".join(str(p) for p in pages[:-1]) + f" and {pages[-1]}"


def page_group_view(
    result: DocumentResult, unit: list[Fix], items: dict[str, ReviewItem]
) -> PageGroupView:
    """The card of a group of kept images (`unit`: its fixes, the waiting ones first)."""
    first = unit[0]
    key = first.group_key or first.element_id
    reason = first.reason or "unread_page"
    words = PAGE_GROUP_WORDS.get(reason, PAGE_GROUP_WORDS["unread_page"])
    members = group_members(result, key) if first.group_key else list(unit)
    page_of = {e.id: e.page + 1 for e in result.elements}
    pages = sorted({page_of[f.element_id] for f in members if f.element_id in page_of})
    many = 1 if len(pages) > 1 else 0
    region = reason == "handwriting_on_page"
    hint_kind = "handwriting" if region else "drawn" if reason == "unread_page" else "page"
    hint = PAGE_GROUP_HINTS[hint_kind][many]
    tried = (
        outcome.tried_pages((r.page, r.outcome) for r in result.image_pages.per_page)
        if result.image_pages is not None and not region
        else {}
    )
    asked = [p for p in pages if p - 1 in tried]
    read_again = any(tried[p - 1] in outcome.READ_AGAIN_OUTCOMES for p in asked)
    by_reader = reason in page_type.UNREAD_BY_READER  # (its own words say it was tried)
    if asked and not by_reader:
        words = PAGE_GROUP_NOT_READ
    if read_again:
        hint = READ_AGAIN_HINT[many]
    elif by_reader:
        hint = PAGE_GROUP_HINTS["later"][many]
    button = strings.KEEP_AS_IMAGE
    kept = {p - 1 for p in pages}
    hidden_chars = sum(t.left_out_chars for t in result.page_types if t.page in kept)
    hidden = ""
    if hidden_chars >= 3 and not region:  # page_type.HIDDEN_FEW
        these = "These pages have" if many else "This page has"
        hidden = (
            f"{these} hidden text ({hidden_chars:,} characters) that a tablet or a text "
            "recognition (OCR) program guessed from the page. It was not used. It is a count "
            "only: the hidden text is not shown here."
        )
    waiting = [items[f.element_id] for f in members if f.pending and f.element_id in items]
    state = ""
    if not waiting:
        state = (
            "Kept as pictures, marked “Not converted”."
            if many or len(members) > 1
            else "Kept as a picture, marked “Not converted”."
        )
    leave_out = [] if region else sorted({m.page for m in waiting if m.page})
    waiting_on: Counter[int] = Counter()
    for unit_fixes in triage.units(f for f in result.fixes if f.pending):
        waiting_on.update({page_of[f.element_id] for f in unit_fixes if f.element_id in page_of})
    return PageGroupView(
        key=key,
        anchor=group_anchor(key),
        reason=reason,
        title=words["title"][many],
        lead=words["lead"][many].format(pages=pages_phrase(pages) if pages else "This page"),
        explain=words["explain"][1 if len(members) > 1 else 0],
        hint=hint,
        hidden=hidden,
        reading="" if region or by_reader else reading_note(result, pages),
        read_again=READ_AGAIN[many] if read_again else "",
        readable=reason in ("handwritten_page", "scanned_page", "unread_page"),
        button=button,
        members=waiting,
        pages=pages,
        size=len(members),
        state=state,
        describe=[items[f.element_id] for f in members if f.element_id in items],
        leave_out=leave_out,
        leave_drops={p: waiting_on[p] for p in leave_out},
    )


@dataclass
class SameGroupView:
    """One decision for the places of a page with the same doubt and the same answer
    (`core.triage.join_places`). Every place is shown with its stored picture and what is
    proposed for it, so nothing is accepted that the person did not see, and links to its own
    card. A block of text has no stored picture: one picture of the page shows them all (one
    render, however many places: `page_images.MAX_RENDERS_PER_USER`)."""

    key: str
    anchor: str
    kind: str  # "4 paragraphs and list items", "3 figures"
    page: int  # 1-based; 0 when the elements are missing
    why: str
    places: list[ReviewItem]  # all of them, reading order
    page_size: tuple[float, float] | None  # of the page they are on, in points
    doubt: SharedDoubt | None = None  # the symbols they are all unsure of
    values: dict[str, str] = field(default_factory=dict)
    error: str | None = None
    notices: list[Notice] = field(default_factory=list)
    members_open: bool = False  # one of them was just decided on its own

    @property
    def members(self) -> list[ReviewItem]:
        """The ones still waiting."""
        return [p for p in self.places if p.pending]

    @property
    def question(self) -> str:
        if self.doubt is None:
            return "Do these places match the PDF?"
        read, other = self.doubt.read, self.doubt.other
        if self.doubt.many:
            return f"Are {read} right in these places, or {other}?"
        return f"Does the PDF have {read} or {other} in these places?"

    @property
    def needs_page(self) -> bool:
        return any(p.crop_url is None for p in self.places)

    @property
    def accepts(self) -> int:
        """How many the one answer accepts; the others have to be opened."""
        return sum(p.offers_accept for p in self.members)

    @property
    def open(self) -> bool:
        return self.members_open or any(m.errors for m in self.members)


def same_group_view(
    result: DocumentResult,
    key: str,
    items: dict[str, ReviewItem],
    elements: dict[str, Element],
    why: str | None,
) -> SameGroupView:
    members = [f for f in group_members(result, key) if f.element_id in items]
    count = Counter(f.kind for f in members)
    element = elements.get(members[0].element_id)
    return SameGroupView(
        key=key,
        anchor=group_anchor(key),
        kind=join_words([counted(n, kind) for kind, n in count.items()]),
        page=items[members[0].element_id].page,
        why=why or "",
        places=[items[f.element_id] for f in members],
        page_size=result.page_sizes.get(element.page) if element is not None else None,
        doubt=doubt_shared(result, key),
    )


@dataclass
class UnitView:
    """One decision in the "Needs your decision" list: a fix, the places of a page with the
    same doubt and the same answer, a heading group, or the pages kept as pictures for one
    reason."""

    item: ReviewItem | None = None
    same: SameGroupView | None = None
    group: HeadingGroupView | None = None
    pages: PageGroupView | None = None

    @property
    def card(self) -> GroupCard | None:
        """The card of a group; None for one fix."""
        return self.same or self.group or self.pages


GroupCard = SameGroupView | HeadingGroupView | PageGroupView


@dataclass
class GroupView:
    slug: str
    title: str  # "Equations"
    one: str  # "equation"
    many: str  # "equations"
    units: list[UnitView]  # decisions waiting
    pending: list[ReviewItem]  # every fix waiting, also those inside a group
    optional: list[ReviewItem]
    done: list[ReviewItem]
    needs_review: int
    not_converted: int
    notices: list[Notice] = field(default_factory=list)
    error: str | None = None
    clean: int = 0  # tables waiting with nothing wrong found in them (T3-11)
    of: int = 0  # decisions in all when `units` is one view of them (0: all are in it)

    @property
    def total(self) -> int:
        return len(self.pending) + len(self.optional) + len(self.done)


# --------------------------------------------------------------------------- view model

# One scale for every crop on the review screens: CSS pixels per PDF point. A 10 pt line of
# the PDF is then 15 px high, as tall as the page's own text, whatever resolution the crop
# was cut at (an equation's crop is cut sharper than a figure's) and however big its box is.
CROP_PX_PER_PT = 1.5
CROP_MAX_PX = 4000


def crop_shown_size(
    element: Element | None, natural: tuple[int, int] | None
) -> tuple[int, int] | None:
    """The (width, height) in CSS pixels a stored crop is shown at: its element's box in the
    page (`element.bbox`, grown by the padding the crop was cut with) times `CROP_PX_PER_PT`,
    so crops of one page share one scale. The height follows the file's own proportions
    (`natural`, its size in pixels), so the picture is never stretched. A crop of a table set
    sideways was cut turned: its box is turned too. Without a usable box the size is the
    file's own."""
    if element is None:
        return natural
    x0, y0, x1, y1 = element.bbox
    width, height = x1 - x0, y1 - y0
    if width <= 0 or height <= 0:
        return natural
    if element.table is not None and element.table.turned in (90, 270):
        width, height = height, width
    shown_w = round((width + 2 * CROP_PAD) * CROP_PX_PER_PT)
    if natural is not None:
        shown_h = round(shown_w * natural[1] / natural[0])
    else:
        shown_h = round((height + 2 * CROP_PAD) * CROP_PX_PER_PT)
    if not 0 < shown_w <= CROP_MAX_PX or not 0 < shown_h <= CROP_MAX_PX:
        return natural
    return (shown_w, shown_h)


def _item(
    fix: Fix,
    element: Element | None,
    number: int,
    job_id: str,
    crop_ids: CropSizes,
    place: HeadingPlace | None = None,
    label: str | None = None,
    source_note: str = "",
    origin: str = "pdf",
    tied: frozenset[str] | None = None,
    scans_offered: bool = False,
    not_read: frozenset[int] = frozenset(),
) -> ReviewItem:
    """`label`: the item's name (`web.review.item_labels`), else kind and `number`;
    `source_note`: `messages.source_item_notes` for this item; `origin`: the result's;
    `tied`: the equations that are a table's cells (None: not known, so an equation's own
    actions are not offered)."""
    place = place if fix.kind is Kind.HEADING else None
    moved = place is not None and place.moved
    optional = fix.optional_note
    check = optional and can_accept(fix) and not moved
    details = _figure_details(fix, element)
    values: dict[str, str] = {}
    if fix.equation is not None:
        values["latex"] = fix.equation.latex
    if fix.figure is not None:
        values["alt"] = fix.figure.alt
        values["decorative"] = "on" if fix.figure.decorative else ""
        if details.get("long_description") is not None:
            values["long_description"] = details["long_description"]
        if details.get("facts") is not None:
            values["facts"] = details["facts"]
    describable = can_describe(fix)
    if describable:
        values["description"] = fix.described or ""
    if fix.heading is not None:
        # The select offers the level the document shows, not one it would move.
        suggested = place.suggested if place is not None else None
        values["level"] = str(suggested or fix.heading.level)
    table = table_card(fix, element) if fix.kind is Kind.TABLE else None
    # A table the reviewer gave a grid (the one read from the PDF) is converted now: the
    # pipeline's reason stays stored, but no longer says why it is not.
    reason = fix.reason if table is None or not table.in_document else None
    views = [_check_view(c, fix, note=optional) for c in fix.failed_checks]
    return ReviewItem(
        element_id=fix.element_id,
        kind=fix.kind.value,
        label=label or f"{KIND_LABELS.get(fix.kind, fix.kind.value.title())} {number}",
        # a source has no pages (its elements' are 0): 0 says none, and no page is named
        page=(element.page + 1) if element and origin == "pdf" else 0,
        status=fix.status.value,
        status_label=status_words(fix, element, origin),
        pending=needs_attention(fix.status),
        confidence_label=confidence_label(fix.confidence),
        # two checks that say the same thing are one line
        checks=list({v.text: v for v in views}.values()),
        reason=explain_reason(
            reason,
            scans_offered=scans_offered,
            not_read=element is not None and element.page in not_read,
        )
        if reason
        else None,
        crop_url=f"/jobs/{job_id}/crops/{fix.element_id}.png"
        if fix.element_id in crop_ids
        else None,
        crop_size=crop_shown_size(element, crop_ids.get(fix.element_id)),
        mathml=try_sanitize_mathml(fix.equation.mathml) if fix.equation else None,
        speech=fix.equation.speech if fix.equation else None,
        alt=fix.figure.alt if fix.figure else None,
        decorative=bool(fix.figure and fix.figure.decorative),
        caption=element.caption if element and fix.kind is Kind.FIGURE else None,
        heading_level=fix.heading.level if fix.heading else None,
        heading_text=fix.heading.text if fix.heading else (element.text if element else None),
        heading_max_level=place.highest if place is not None else None,
        heading_shown=place.written if place is not None and moved else None,
        heading_in_document=place is not None and place.in_document,
        # Accepting a level the output moves is refused (web.review), so not offered.
        can_accept=can_accept(fix)
        and fix.status not in (Status.ACCEPTED, Status.EDITED)
        and not moved,
        can_check=check,
        values=values,
        optional=optional,
        table=table,
        **details,
        reject=reject_words(fix.kind, element, fix, origin),
        can_reject=reject_keeps(origin, fix, element) != "nothing"
        and (fix.kind not in TEXT_DECISION_KINDS or fix.element_id in crop_ids),
        by_you=fix.decided_by_reviewer,
        findings=element.findings
        if element is not None and fix.status is not Status.EDITED
        else [],
        preview=_preview(fix, element),
        read_text=_read_text(fix, element),
        read_label=TEXT_LAYER_LABEL if fix.reason in TEXT_NOTICE_OF else ReviewItem.read_label,
        read_lang=(element.lang or "") if element is not None else "",
        accept_label=KEEP_AS_HEADING
        if fix.kind is Kind.HEADING
        else KEEP_MARKED
        if _unread(fix)
        else LOOKS_RIGHT,
        unread=_unread(fix),
        accept_note=TEXT_AS_PDF
        if fix.reason in TEXT_NOTICE_OF
        else NOTE_CHECK_NOTE
        if check
        else "",
        reason_lead="Look at this" if fix.reason in TEXT_NOTICE_OF else ReviewItem.reason_lead,
        text_layer=(element.text or "").strip()
        if element is not None and fix.kind is Kind.EQUATION
        else "",
        speak=lambda: listen.hear_for(
            fix.kind.value,
            speech=fix.equation.speech if fix.equation else None,
            alt=fix.figure.alt if fix.figure else None,
            decorative=bool(fix.figure and fix.figure.decorative),
            heading_level=(place.written if place is not None and place.written else None)
            or (fix.heading.level if fix.heading else None),
            heading_text=fix.heading.text if fix.heading else None,
            text_layer=(element.text or "").strip()
            if element is not None and fix.kind is Kind.EQUATION
            else "",
            mathml=fix.equation.mathml if fix.equation else None,
            source=checked_words.source_noun(origin),
            text_unknown=listen.text_layer_unknown(element, fix),
        ),
        kept_image=is_kept_image(fix),
        source_note=source_note,
        kept_state=KEPT_IMAGE_STATE if is_kept_image(fix) and not fix.pending else "",
        can_describe=describable,
        describe_hint=DESCRIBE_HINTS.get(fix.kind.value, "").format(
            source=checked_words.source_noun(origin)
        )
        if describable
        else "",
        alt_guidance=ALT_GUIDANCE["omitted_writing"]
        if is_omitted_writing(element)
        else ALT_GUIDANCE.get(
            "text_image" if fix.figure.role == "text-image" else fix.figure.figure_type,
            ALT_GUIDANCE["other"],
        )
        if fix.figure is not None
        else "",
        omitted_writing=fix.kind is Kind.FIGURE and is_omitted_writing(element),
        can_read_again=_own_equation(fix, element, origin, tied) and fix.element_id in crop_ids,
        can_not_equation=_own_equation(fix, element, origin, tied)
        and bool((element.text or "").strip() if element is not None else ""),
        no_proposal=fix.kind is Kind.EQUATION and not has_proposal(fix),
    )


def _own_equation(
    fix: Fix, element: Element | None, origin: str, tied: frozenset[str] | None
) -> bool:
    """A waiting equation of a PDF that is not a table's cell: the card can read it again
    and give it back to the text."""
    return (
        fix.kind is Kind.EQUATION
        and fix.pending
        and element is not None
        and origin == "pdf"
        and tied is not None
        and fix.element_id not in tied
    )


# What a figure's alt text should say, by the kind of figure the pipeline found (`FigureType`).
# One sentence each, to sit under the field; the length goes after it.
ALT_GUIDANCE = {
    "chart": "Name the chart type, what each axis measures (with units) and the trend.",
    "diagram": "Say what it shows and, if its parts are labeled, how they connect.",
    "photo": "Say what matters to this lesson; leave out the rest.",
    "illustration": "Say what it shows and what it teaches.",
    "table_image": "Say what the table holds and shows.",
    # a picture of writing (role "text-image", whose type is "other"): the words go in the
    # long description, so the alt text says only what kind of writing it is
    "text_image": "Say what kind of writing it is and what it is about; put the words in the "
    "long description.",
    "other": "Say what it shows and why it matters here.",
    # writing the reading left out (`compare.is_omitted_writing`): students hear these words
    "omitted_writing": "Copy the words, numbers and symbols in the outlined part, in the "
    "order they are read.",
}


# What a description in words replaces, by the kind of item kept as a picture (T3-16).
DESCRIBE_HINTS = {
    "equation": "Students using a screen reader hear this instead of the {source}'s own text of "
    "the equation. Say the equation in words, for example “v equals d over t”.",
    "table": "Students using a screen reader hear this instead of “table not converted”. "
    "Say what the table holds and what it shows.",
    "figure": "Students using a screen reader hear this instead of the note that it is not "
    "converted. Say what is on it.",
}


def _figure_details(fix: Fix, element: Element | None) -> dict[str, Any]:
    """A figure's long description and data table for its card (figures work). The long
    description field is offered when the figure has one or a data table, or when it is a chart
    or diagram described with long descriptions on but left without one (the notice
    `long_description_missing`), or a picture of writing without a transcription (the notice
    `picture_writing_not_transcribed`), so the reviewer can write it; "" when empty. The data
    table is as students get it, with its caption."""
    from readablestem.pipeline import assemble_tables, figure_details, figure_step

    figure = fix.figure
    if figure is None or figure.decorative:
        return {}
    long_description = figure.long_description
    if long_description is None and (
        figure.data_table is not None
        or figure_step.long_description_missing(fix)
        or figure_step.picture_writing_untranscribed(fix)
    ):
        long_description = ""
    shown: dict[str, Any] = {
        "long_description": long_description,
        "description_html": Markup(figure_details.description_html(figure)),
        "needs": figure.needs or "",
        "not_enough": not figure.enough,
    }
    if figure.facts or long_description is not None:
        shown["facts"] = facts_text(figure)
    if figure.data_table is not None:
        table_id = "review-" + assemble_tables.id_prefix(fix.element_id) + "-data"
        caption = element.caption if element is not None else None
        # Escaped and rebuilt by the serialiser (cell text escaped, MathML allowlisted).
        shown["data_table"] = Markup(
            figure_details.tables_html(
                figure, caption, table_id=table_id, classes="table-scroll table-view"
            )
        )
    return shown


PREVIEW_CHARS = 60  # of an alt text, in a list line


def _read_text(fix: Fix, element: Element | None) -> str:
    """The words of a text fix (ADR 0007) as the card shows them: an inline equation as
    "[equation]", blanks collapsed."""
    if fix.kind not in TEXT_FIX_KINDS or element is None:
        return ""
    return " ".join(INLINE_MARKER_RE.sub("[equation]", element.text or "").split())


def _preview(fix: Fix, element: Element | None) -> str:
    """A few words that say which item this is: a heading's text, the start of the alt
    text. Shown only on the owner's review screens (document content)."""
    if fix.kind is Kind.HEADING:
        text = fix.heading.text if fix.heading is not None else (element.text if element else "")
        return " ".join((text or "").split())
    if fix.kind in TEXT_FIX_KINDS:
        words = _read_text(fix, element)
        if len(words) <= PREVIEW_CHARS:
            return words
        return words[:PREVIEW_CHARS].rsplit(" ", 1)[0] + "…"
    if fix.kind is Kind.FIGURE and fix.figure is not None:
        if fix.figure.decorative:
            return ""
        alt = " ".join(fix.figure.alt.split())
        if len(alt) <= PREVIEW_CHARS:
            return alt
        return alt[:PREVIEW_CHARS].rsplit(" ", 1)[0] + "…"
    return ""


def _check_view(check: Check, fix: Fix, *, note: bool = False) -> CheckView:
    explained = explain_check(check, fix=fix)
    return CheckView(explained.text, explained.code, NOTE_LABEL if note else severity_label(check))


def _unread(fix: Fix) -> bool:
    """Words of the page nobody has read yet (a figure's own words are not the page's)."""
    return fix.kind is not Kind.FIGURE and any(c.code == "illegible" for c in fix.failed_checks)


def why_asked(fix: Fix, scans_offered: bool = False, not_read: bool = False) -> str | None:
    """The one sentence that says what to look at. `not_read`: as in `explain_reason`."""
    if fix.reason:
        return explain_reason(fix.reason, scans_offered=scans_offered, not_read=not_read).text
    for check in sorted(fix.failed_checks, key=lambda c: c.code != "illegible"):
        return explain_check(check, fix=fix).text
    if fix.pending and fix.confidence is not None and fix.kind is not Kind.FIGURE:
        return "This item was hard to read. Compare it with your PDF."
    return None


def _style_words(element: Element | None) -> str:
    """How a group's headings look in the PDF, without any of their text."""
    if element is None:
        return "with the same style"
    if REASON_LARGER_FONT in element.reasons:
        return "in a larger font"
    if element.bold:
        return "as a bold line in the body text size"
    return "as a line on its own"


def _heading_group(
    result: DocumentResult,
    unit: list[Fix],
    items: dict[str, ReviewItem],
    elements: dict[str, Element],
    places: dict[str, HeadingPlace],
) -> HeadingGroupView:
    first = unit[0]
    key = first.group_key or ""
    level = first.heading.level if first.heading is not None else None
    place = places.get(first.element_id)
    keep = sum(
        1
        for f in unit
        if can_accept(f)
        and f.heading is not None
        and heading_level_written(result, f.element_id, f.heading.level) == f.heading.level
    )
    members = [items[f.element_id] for f in unit]
    return HeadingGroupView(
        key=key,
        anchor=group_anchor(key),
        text=(first.heading.text if first.heading is not None else "") or "(no text)",
        level=level,
        level_max=place.highest if place is not None else 6,
        style=_style_words(elements.get(first.element_id)),
        size=len(group_members(result, key)) or first.group_size or len(unit),
        members=members,
        pages=[m.page for m in members if m.page],
        keep=keep,
        values={"level": str(level or 1)},
        suggest=(advised := heading_groups.advice(result, unit)).suggest,
        fact=advised.fact,
        crops=(shown := heading_groups.crops(unit, elements)),
        region_sizes={
            element_id: region_pixels(
                elements[element_id],
                Kind.HEADING,
                result.page_sizes.get(elements[element_id].page),
                max_side_px=page_images.REGION_MAX_SIDE_PX,
            )
            for element_id in [c.element_id for c in shown] + [f.element_id for f in unit]
            if element_id in elements
        },
    )


def _group(
    result: DocumentResult,
    group: FixGroup,
    items: dict[str, ReviewItem],
    elements: dict[str, Element],
    places: dict[str, HeadingPlace],
) -> GroupView:
    one, many = DECISION_NOUNS[group.kind]
    if group.name:  # pages and handwriting kept as pictures
        words = {word_kind(f) for f in (*group.pending, *group.done, *group.optional)}
        one, many = KEPT_IMAGE_NOUNS[words.pop() if len(words) == 1 else "both"]
    units = [
        UnitView(same=same_group_view(result, key, items, elements, why_asked(unit[0])))
        if is_same_group_key(key := unit[0].group_key or "")
        else UnitView(group=_heading_group(result, unit, items, elements, places))
        if unit[0].group_key and unit[0].kind is Kind.HEADING
        else UnitView(pages=page_group_view(result, unit, items))
        if unit[0].group_key and is_kept_image(unit[0])
        else UnitView(item=items[unit[0].element_id])
        for unit in group.units
    ]
    return GroupView(
        slug=group.slug,
        title=many.capitalize(),
        one=one,
        many=many,
        units=units,
        pending=[items[f.element_id] for f in group.pending],
        optional=[items[f.element_id] for f in group.optional],
        done=[items[f.element_id] for f in group.done],
        needs_review=sum(f.status is Status.NEEDS_REVIEW for f in group.pending),
        not_converted=sum(f.status in NOT_CONVERTED for f in group.pending),
        clean=len(clean_tables(result)) if group.kind is Kind.TABLE else 0,
    )


def _load_result(request: Request, job_id: str, user: CurrentUser) -> DocumentResult:
    """The job's result, for a route that needs the document and nothing else (a picture of
    one item, the live check of a typed equation). Not `_load_versioned`: the job's summary
    and the crop sizes are the screen's, and cost far more than what these routes use."""
    with session_scope(get_ctx(request).factory) as session:
        job = job_access(session, job_id, user, REVIEW)
        require_done(job)
        result = DocumentResult.model_validate(job.result_json or {})
        refresh_readings(result)  # "Read aloud roughly as" says what the rules in force say
    return result


def _load_versioned(request: Request, job_id: str, user: CurrentUser) -> Loaded:
    """`_load`, and the job's review version: what the page's forms carry (stale guard).
    The crops are the elements that have a stored crop, each with its size in pixels."""
    with session_scope(get_ctx(request).factory) as session:
        job = job_access(session, job_id, user, REVIEW)
        require_done(job)
        role = shares.role_of(session, job, user) or REVIEW
        job.seen()
        # No summary: the review screens count from the result they just read, and only the
        # job page shows the counts `job_view(with_page=True)` makes (a second pass over it).
        view = job_view(session, job, role=role)
        if view.is_owner:
            view.read_pages = read_pages_step(Facts.of(job), get_ctx(request).settings)
        result = DocumentResult.model_validate(job.result_json or {})
        refresh_readings(result)  # "Read aloud roughly as" says what the rules in force say
        crops = crop_sizes(session, job.id)
        version = job.result_version or 0
    return view, result, crops, version


# What `_load_versioned` reads: the job's view, its result, its crops and its review version.
Loaded = tuple[JobView, DocumentResult, CropSizes, int]


def _place_flashes(
    flashes: list[dict[str, Any]],
    result: DocumentResult,
    items: dict[str, ReviewItem],
    groups: dict[str, GroupView],
    cards: dict[str, GroupCard],
) -> list[Notice]:
    """Put each one-time notice where the reviewer lands: a single decision's notice at
    the next decision still waiting (where the redirect points), linked back to the fix
    that changed; a bulk action's notice in its group, a group decision's on its card (or
    at the top when the whole group is decided). Every notice is also returned for the
    progress summary at the top, which says what just happened and what is left."""
    top: list[Notice] = []
    for entry in flashes:
        message = str(entry.get("message", ""))
        kind = str(entry.get("kind", "info"))
        target = entry.get("element_id")
        target = target if isinstance(target, str) else ""
        if target.startswith(GROUP_FLASH):
            group = groups.get(target.removeprefix(GROUP_FLASH))
            if group is not None:
                group.notices.append(Notice(message, kind=kind))
            top.append(Notice(message, kind=kind))
            continue
        if target.startswith(HEADING_GROUP_FLASH):
            card = cards.get(target.removeprefix(HEADING_GROUP_FLASH))
            if card is not None:
                card.notices.append(Notice(message, kind=kind))
            top.append(Notice(message, kind=kind))
            continue
        changed = items.get(target)
        if changed is None:
            top.append(Notice(message, kind=kind))
            continue
        changed.changed.append(message)
        where = f" on page {changed.page}" if changed.page else ""  # 0: element missing
        notice = Notice(message, changed.label + where, f"#item-{target}", target, kind)
        landing = next_to_review(result, changed.element_id)
        landing_fix = result.fix_for(landing) if landing else None
        if landing_fix is not None and landing_fix.group_key in cards:
            card = cards[landing_fix.group_key]
            text = f"{notice.label}: {message}" if notice.label else message
            card.notices.append(Notice(text, kind=kind))
            changed_fix = result.fix_for(target)
            if changed_fix is not None and changed_fix.group_key == card.key:
                card.members_open = True  # deciding them one by one: keep them in view
        elif landing in items:
            items[landing].notices.append(notice)
        top.append(notice)
    return top


def _apply_invalid(
    invalid: tuple[str, ReviewInvalid],
    items: dict[str, ReviewItem],
    groups: dict[str, GroupView],
    cards: dict[str, GroupCard],
) -> None:
    target, exc = invalid
    if target in groups:
        groups[target].error = " ".join(e.message for e in exc.errors)
        return
    if target in cards:
        cards[target].error = " ".join(e.message for e in exc.errors)
        cards[target].values.update(exc.values)
        return
    item = items.get(target)
    if item is not None:
        item.values.update(exc.values)
        item.override = exc.override
        for error in exc.errors:
            item.errors[error.field_id.split("-", 1)[0]] = error.message


@dataclass
class DecisionFilter:
    """The "Needs your decision" list narrowed by kind and by page (query `kind` and
    `page` of the list view). `groups` are what is shown; nothing is changed by filtering."""

    groups: list[GroupView]
    kind: str = ""  # a group slug, "" for all
    kind_title: str = ""
    page: int = 0  # 1-based, 0 for all
    shown: int = 0
    total: int = 0

    @property
    def active(self) -> bool:
        return bool(self.kind or self.page)

    @property
    def query(self) -> str:
        """The filter as a query string (the hidden `flt` field of every decision form)."""
        found = {"kind": self.kind, "page": str(self.page) if self.page else ""}
        return urlencode({k: v for k, v in found.items() if v})

    @property
    def summary(self) -> str:
        """ "Showing 3 of 41 decisions: equations on page 5."""
        n = "decision" if self.total == 1 else "decisions"
        what = []
        if self.kind:
            what.append(self.kind_title.lower())
        if self.page:
            what.append(f"on page {self.page}")
        tail = f": {' '.join(what)}" if what else ""
        if not self.shown:
            return f"No question matches{tail}. {self.total} {n} in all."
        return f"Showing {self.shown} of {self.total} {n}{tail}."


def _unit_pages(unit: UnitView) -> set[int]:
    if unit.item is not None:
        return {unit.item.page}
    if unit.same is not None:
        return {unit.same.page}
    if unit.group is not None:
        return set(unit.group.pages)
    return set(unit.pages.pages) if unit.pages is not None else set()


def filter_decisions(deciding: list[GroupView], kind: str, page: str, pages: int) -> DecisionFilter:
    """Keep the decisions of one kind and/or on one page. A kind that is not a group of
    this list, or a page outside the document, is ignored (the list is shown whole)."""
    total = sum(len(g.units) for g in deciding)
    chosen = next((g for g in deciding if g.slug == kind and g.units), None)
    number = int(page) if page.isascii() and page.isdigit() and 1 <= int(page) <= pages else 0
    if chosen is None and not number:
        return DecisionFilter(deciding, total=total, shown=total)
    groups = []
    for g in deciding:
        if chosen is not None and g is not chosen:
            continue
        units = [u for u in g.units if not number or number in _unit_pages(u)]
        if units or g.error or g.notices:
            groups.append(replace(g, units=units))
    return DecisionFilter(
        groups,
        kind=chosen.slug if chosen else "",
        kind_title=chosen.title if chosen else "",
        page=number,
        shown=sum(len(g.units) for g in groups),
        total=total,
    )


# --------------------------------------------------------------------------- parts of the list

# A view of the list holds about this many cards (a heading group counts as its copies: they
# are cards inside it), so the largest document in the tests stays under 300 KB and 5,000
# DOM nodes a view (PF2). A line of the notes or of the page links is small: it counts a fifth.
PART_CARDS = 25
ROW_WEIGHT = 0.2


@dataclass
class ListEntry:
    """One thing the list shows, in the order it shows them: decisions (by kind), optional
    checks, notes, the reviewer's decisions, what was accepted for them, the page links."""

    section: str  # "decisions", "optional", "notes", "decided", "accepted", "pages"
    payload: Any  # a UnitView, a ReviewItem, a notice row, or (page number, left out)
    weight: float = 1.0
    anchors: tuple[str, ...] = ()  # the ids of what it holds that a link can point to
    slug: str = ""  # decisions: the kind it is listed under
    card: bool = True  # counted as an item of the list (a row of notes or links is not)


def _unit_entry(slug: str, unit: UnitView) -> ListEntry:
    if unit.item is not None:
        return ListEntry("decisions", unit, 1.0, (f"item-{unit.item.element_id}",), slug)
    card = unit.card
    assert card is not None
    members = tuple(f"item-{m.element_id}" for m in card.members)
    weight = float(max(1, len(card.members)))
    return ListEntry("decisions", unit, weight, (card.anchor, *members), slug)


def list_entries(
    deciding: list[GroupView],
    optional: list[ReviewItem],
    note_rows: list[Any],
    mine: list[ReviewItem],
    auto: list[ReviewItem],
    tool_pages: list[tuple[int, bool]],
) -> tuple[list[ListEntry], dict[str, int]]:
    """Everything the list shows as one sequence, and where each section starts in it (the
    index of its first entry, which an empty section takes from the one after it)."""
    entries: list[ListEntry] = []
    starts: dict[str, int] = {"needs-decision": 0}
    for g in deciding:
        starts[f"group-{g.slug}"] = len(entries)
        entries += [_unit_entry(g.slug, u) for u in g.units]
    starts["optional-checks"] = len(entries)
    entries += [ListEntry("optional", i, 1.0, (f"item-{i.element_id}",)) for i in optional]
    entries += [ListEntry("notes", r, ROW_WEIGHT, card=False) for r in note_rows]
    starts["decided"] = len(entries)
    entries += [ListEntry("decided", i, 1.0, (f"item-{i.element_id}",)) for i in mine]
    starts["accepted"] = len(entries)
    entries += [ListEntry("accepted", i, 1.0, (f"item-{i.element_id}",)) for i in auto]
    starts["page-changes"] = len(entries)
    entries += [ListEntry("pages", t, ROW_WEIGHT, card=False) for t in tool_pages]
    return entries, starts


@dataclass
class ListPart:
    """One view of the list: a run of entries that fits a page, and how to reach the others.
    Every link is a plain GET (works without script) that keeps the decision filter."""

    job_id: str
    number: int  # 1-based
    count: int
    entries: list[ListEntry]
    first: int  # items on the views before this one
    items: int  # items on this view
    total: int  # items in the list (under the filter)
    filter_query: str
    part_of: dict[str, int]  # anchor -> the view that holds it (1-based)
    starts: dict[str, int]  # section anchor -> the view that holds its start
    sections: dict[str, int]  # entries of each section in the whole list

    def url(self, number: int, anchor: str = "list-part") -> str:
        found = parse_qsl(self.filter_query)
        query = urlencode([*found, *([("part", str(number))] if number > 1 else [])])
        return f"/jobs/{self.job_id}/review/list{'?' + query if query else ''}#{anchor}"

    def link(self, anchor: str) -> str:
        """A link to an item or a section: in this view, or to the view that holds it."""
        number = self.part_of.get(anchor) or self.starts.get(anchor)
        if number is None or number == self.number:
            return f"#{anchor}"
        query = urlencode([*parse_qsl(self.filter_query), ("at", anchor)])
        return f"/jobs/{self.job_id}/review/list?{query}#{anchor}"

    @property
    def previous(self) -> str:
        return self.url(self.number - 1) if self.number > 1 else ""

    @property
    def next(self) -> str:
        return self.url(self.number + 1) if self.number < self.count else ""

    @property
    def form_query(self) -> str:
        """The filter and the view a decision form carries back (the hidden `flt`)."""
        found = parse_qsl(self.filter_query)
        return urlencode([*found, *([("part", str(self.number))] if self.number > 1 else [])])

    @property
    def status(self) -> str:
        """Which items of how many this view shows: the count a reader is told."""
        n = "item" if self.total == 1 else "items"
        if not self.items:
            return f"{self.total} {n} in all."
        if self.items == self.total:
            return f"Showing all {self.total} {n}."
        last = self.first + self.items
        return (
            f"Showing items {self.first + 1} to {last} of {self.total}. "
            f"Part {self.number} of {self.count}."
        )

    def shown(self, section: str, slug: str = "") -> list[Any]:
        return [
            e.payload for e in self.entries if e.section == section and (not slug or e.slug == slug)
        ]

    def shows(self, anchor: str, *sections: str) -> bool:
        """Whether this view draws a section (of one or two kinds of entry): it holds some
        of it, or it is empty and this is the view where it would start."""
        if any(e.section in sections for e in self.entries):
            return True
        return not any(self.sections.get(name) for name in sections) and (
            self.starts.get(anchor) == self.number
        )


def split_list(
    job_id: str,
    entries: list[ListEntry],
    starts: dict[str, int],
    filter_query: str,
    *,
    part: str = "",
    at: str = "",
) -> ListPart:
    """Cut the sequence into views of `PART_CARDS` cards and pick the one asked for: the
    one holding `at` (an item or a section), else the `part`, else the first. An item or a
    section that is not in the list (a filter hides it) is not an error: the first view."""
    runs: list[list[ListEntry]] = [[]]
    weight = 0.0
    for entry in entries:
        if runs[-1] and weight + entry.weight > PART_CARDS:
            runs.append([])
            weight = 0.0
        runs[-1].append(entry)
        weight += entry.weight
    part_of: dict[str, int] = {}
    for number, run in enumerate(runs, 1):
        for entry in run:
            for anchor in entry.anchors:
                part_of.setdefault(anchor, number)

    def holding(index: int) -> int:
        seen = 0
        for number, run in enumerate(runs, 1):
            seen += len(run)
            if index < seen:
                return number
        return len(runs)

    section_part = {anchor: holding(index) for anchor, index in starts.items()}
    wanted = part_of.get(at) or section_part.get(at)
    if wanted is None:
        number = int(part) if part.isascii() and part.isdigit() else 0
        wanted = number if 1 <= number <= len(runs) else 1
    run = runs[wanted - 1]
    return ListPart(
        job_id,
        wanted,
        len(runs),
        run,
        sum(e.card for earlier in runs[: wanted - 1] for e in earlier),
        sum(e.card for e in run),
        sum(e.card for e in entries),
        filter_query,
        part_of,
        section_part,
        {name: sum(e.section == name for e in entries) for name in {e.section for e in entries}},
    )


def decider_names(
    request: Request, job_id: str, user: CurrentUser, decided: set[str]
) -> dict[str, str]:
    """For each of the `decided` elements that someone else decided last, the words that
    name them (`shares.names_of`): the review list and the side-by-side screen both say it
    through this, so neither says "by you" for another person's decision."""
    if not decided:
        return {}
    with session_scope(get_ctx(request).factory) as session:
        job = job_access(session, job_id, user, REVIEW)
        last: dict[str, str] = {}
        for edit in session.scalars(
            select(ReviewEdit)
            .where(ReviewEdit.job_id == job.id, ReviewEdit.action != UNDO_ACTION)
            .order_by(ReviewEdit.created_at, ReviewEdit.id)
        ):
            last[edit.element_id] = edit.user_id
        others = {u for e, u in last.items() if e in decided and u != user.id}
        names = shares.names_of(session, job, user, others) if others else {}
    return {e: names[u] for e, u in last.items() if e in decided and u in names}


def by_decider(words: str, name: str | None) -> str:
    """An item's state (`status_words`), saying who decided it when it was not the reader."""
    return words if name is None else words.replace(" by you", f" by {name}")


def _name_deciders(
    request: Request, job_id: str, user: CurrentUser, items: dict[str, ReviewItem]
) -> None:
    """An item someone else decided says so ("Accepted by Sam"), not "by you"."""
    names = decider_names(request, job_id, user, {i.element_id for i in items.values() if i.by_you})
    for element_id, name in names.items():
        items[element_id].status_label = by_decider(items[element_id].status_label, name)


def _page(
    request: Request,
    job_id: str,
    user: CurrentUser,
    *,
    invalid: tuple[str, ReviewInvalid] | None = None,
    stale: str | None = None,
    stale_changed: Sequence[str] = (),
    status_code: int = 200,
    kind: str = "",
    page: str = "",
    part: str = "",
    at: str = "",
) -> Response:
    view, result, crop_ids, version = _load_versioned(request, job_id, user)
    elements = {e.id: e for e in result.elements}
    numbers = item_numbers(result)
    labels = item_labels(result)
    fix_groups = kept_images_apart(group_fixes(result))
    places = heading_places(result)
    notes = source_item_notes(result)
    tied = table_math.tied_ids(result.elements)
    scans_offered = get_ctx(request).settings.feature_image_pages
    not_read = outcome.not_read_pages(result)
    items = {
        f.element_id: _item(
            f,
            elements.get(f.element_id),
            numbers[f.element_id],
            view.id,
            crop_ids,
            places.get(f.element_id),
            labels.get(f.element_id),
            source_note=notes.get(f.element_id, ""),
            origin=result.origin,
            tied=tied,
            scans_offered=scans_offered,
            not_read=not_read,
        )
        for g in fix_groups
        for f in (*g.pending, *g.optional, *g.done)
    }
    _name_deciders(request, job_id, user, items)
    groups = {g.slug: _group(result, g, items, elements, places) for g in fix_groups}
    cards: dict[str, GroupCard] = {
        card.key: card
        for g in groups.values()
        for unit in g.units
        if (card := unit.card) is not None
    }
    top = _place_flashes(pop_flash(request), result, items, groups, cards)
    errors: list[FieldError] = []
    if invalid is not None:
        errors = invalid[1].errors
        _apply_invalid(invalid, items, groups, cards)
    optional = [item for g in groups.values() for item in g.optional]
    done = [item for g in groups.values() for item in g.done]
    first_fix: dict[str, Fix] = {}
    for fix in result.fixes:
        first_fix.setdefault(fix.element_id, fix)
    # T3-7: the notices about links, text and figures, each with where it is on the review
    # screen, listed with the optional items.
    note_rows = notice_places.rows(
        view.id,
        [
            p
            for p in notice_places.places(result, labels)
            if notice_places.shown_in_review(p, first_fix)
        ],
        f"/jobs/{view.id}/review",
    )
    count = page_edits.page_count(result, view.page_count)
    deciding = [g for g in groups.values() if g.units or g.error or g.notices]
    filtered = filter_decisions(deciding, kind, page, count)
    mine = [item for item in done if item.by_you]
    auto = [item for item in done if not item.by_you]
    tool_pages = (
        [(n, n - 1 in result.omitted_pages) for n in range(1, count + 1)]
        if result.origin == "pdf"
        else []
    )
    entries, starts = list_entries(filtered.groups, optional, note_rows, mine, auto, tool_pages)
    # A refused or out-of-date form comes back on the view that holds its item.
    where = at
    if not where and invalid:
        card = cards.get(invalid[0])
        where = card.anchor if card is not None else f"item-{invalid[0]}"
        if invalid[0] in groups:
            where = f"group-{invalid[0]}"
    parts = split_list(view.id, entries, starts, filtered.query, part=part, at=where)
    shown_groups = []
    for g in filtered.groups:
        units = [u for u in parts.shown("decisions", g.slug) if u in g.units]
        if units or (not g.units and parts.number == 1):
            shown_groups.append(replace(g, units=units, of=len(g.units)))
    words = evidence.EvidenceFinder(result)

    def in_words(item: ReviewItem) -> evidence.Evidence | None:
        """ "Compare in words" on a card, worked out only for the cards this view draws."""
        fix = words.first_fix.get(item.element_id)
        if fix is None:
            return None
        return words.find(fix, item.speech or "", other_reading_for(fix))

    context: dict[str, Any] = {
        "note_rows": note_rows,
        # Accept many at once (web.bulk_accept), and the filter of the decision list.
        "bulk_offers": bulk_accept.offers(result),
        "symbols_offer": inventory.handwritten_count(result),
        "decision_filter": filtered,
        "parts": parts,
        "filter_kinds": [(g.slug, g.title, len(g.units)) for g in deciding if g.units],
        "page_count": count,
        # T3-5, T3-16: the page tools are on the review screen; one link to each page's.
        "tool_pages": parts.shown("pages"),
        "tool_pages_all": len(tool_pages),
        # A LaTeX source has no page pictures, so no review screen and no page tools (the
        # screen redirects here, `routes.split`): no link that leads back to this page.
        "has_pages": result.origin == "pdf",
        # What the document was made from, for the words about it (`checked_words.source_noun`).
        "source": checked_words.source_noun(result.origin),
        "from_source": result.origin != "pdf",
        "job": view,
        "groups": list(groups.values()),
        "deciding": shown_groups,
        "deciding_all": filtered.groups,
        "optional": optional,
        "optional_shown": parts.shown("optional"),
        # Open for the reader the job page sent here ("Look at the optional items").
        "optional_open": where == "optional-checks"
        or any(item.open for item in parts.shown("optional")),
        "in_words": in_words,
        "evidence_image_only": evidence.IMAGE_ONLY,
        "mine": mine,
        "mine_shown": parts.shown("decided"),
        "mine_open": any(item.open for item in parts.shown("decided")),
        "auto": auto,
        "auto_shown": parts.shown("accepted"),
        "auto_open": any(item.open for item in parts.shown("accepted")),
        "notes_shown": parts.shown("notes"),
        "errors": [{"field_id": e.field_id, "message": e.message} for e in errors],
        "flash": [],  # placed by _place_flashes instead of at the top of <main>
        "notices": top,
        "remaining": sum(len(g.units) for g in fix_groups),
        "stopping_line": queue.stopping_words(result.fixes),
        "remaining_by_kind": [decisions_label(g.units, g.kind) for g in fix_groups if g.pending],
        "alt_guideline": ALT_MAX_CHARS,
        "result_version": version,
        "undo": bool(top) and undo_offer(request, view.id, user, version),
        "stale": None
        if stale is None
        else stale_notice(
            result,
            numbers,
            stale,
            list_url(view.id, _stale_anchor(result, stale)),
            changed=stale_changed,
        ),
    }
    return render(request, "review.html", context, status_code=status_code)


# --------------------------------------------------------------------------- routes

LIST_VIEW = "list"


# Anchors that every view of the list has: a link to one needs no view named.
_EVERY_VIEW = {"review-progress"}


def list_url(job_id: str, anchor: str) -> str:
    """The list at this anchor: `at` names it, and the list shows the view that holds it."""
    if anchor in _EVERY_VIEW:
        return f"/jobs/{job_id}/review/list#{anchor}"
    return f"/jobs/{job_id}/review/list?{urlencode({'at': anchor})}#{anchor}"


# The Symbols screen's address for each view it can come back to; nothing typed goes in.
_SYMBOLS_QUERY = {LIST_VIEW: "?view=list", "split": "?view=split"}


def symbols_url(job_id: str, view: str) -> str:
    """Where to send the browser after a write on (or an Undo from) the Symbols screen. Built
    only from a well-formed job id and a fixed query, so a crafted `job_id` or `view` cannot
    make it point anywhere else (the redirect is always this site's own `/jobs/.../symbols`)."""
    match = JOB_ID.fullmatch(job_id)
    if match is None:
        raise PageError(404, "Not found", "There is no such document.")
    return f"/jobs/{match.group(0)}/symbols{_SYMBOLS_QUERY.get(view, '?view=split')}"


@router.get("/jobs/{job_id}/review/list")
def review_list(
    request: Request,
    job_id: str,
    user: UserDep,
    kind: str = "",
    page: str = "",
    part: str = "",
    at: str = "",
) -> Response:
    response = _page(request, job_id, user, kind=kind, page=page, part=part, at=at)
    ctx = get_ctx(request)  # usage event (web/events.py)
    events.record_review_opened(ctx.factory, ctx.settings, user.id, job_id, "list")
    return response


def _group_still_open(result: DocumentResult, element_id: str, stay: str) -> str | None:
    """The key of the group `element_id` belongs to while a member of it still waits, to come
    back to: always for the places of one page, and for a repeated heading when the form came
    from that group's card (`stay` names it); else None."""
    fix = result.fix_for(element_id)
    key = (fix.group_key if fix is not None else None) or ""
    if not is_same_group_key(key) and not (is_group_key(key) and stay == key):
        return None
    return key if any(f.pending for f in group_members(result, key)) else None


def _split_redirect(owned_id: str, result: DocumentResult, after: str | None) -> Response:
    """To the review screen's next decision still open after `after` (an element id or a
    group key; None: the first one still open), or to its done state. `owned_id` is the id
    of the owned job row, never the request's."""
    from readablestem.web import queue
    from readablestem.web.routes.split import review_url

    decisions = queue.decisions(result)
    current = queue.find(decisions, after) if after else None
    if after and current is None and result.fix_for(after) is not None:
        # Not a decision (an optional note, an accepted item): the reviewer stays on its
        # page, on the next note there nobody has checked, else on the item itself.
        item = next_note(result, after, same_page=True) or after
        return RedirectResponse(review_url(owned_id, item=item), status_code=303)
    landing = queue.next_open(decisions, current)
    item = landing.key if landing is not None else None
    return RedirectResponse(review_url(owned_id, item=item), status_code=303)


def _invalid_page(
    request: Request,
    job_id: str,
    user: CurrentUser,
    view: str,
    target: str,
    exc: ReviewInvalid,
) -> Response:
    """The view the form was on again, with the error and the reviewer's input (422)."""
    if view == LIST_VIEW:
        return _page(request, job_id, user, invalid=(target, exc), status_code=422)
    from readablestem.web.routes.split import split_page

    return split_page(request, job_id, user, item=target, invalid=(target, exc), status_code=422)


def _stale_page(
    request: Request,
    job_id: str,
    user: CurrentUser,
    view: str,
    target: str,
    values: dict[str, str] | None = None,
    changed: Sequence[str] = (),
) -> Response:
    """A write from an out-of-date page: nothing applied; the view the form was on, as it
    is now, says so (409). What the reviewer typed stays in the field, so choosing again
    is one click. `changed`: the items that changed since the page was drawn, when that is
    why it was refused (`refuse_stale`); the notice names them."""
    log_event(logger, "review_stale", job_id=job_id)
    kept = ReviewInvalid([], values)
    if view == LIST_VIEW:
        return _page(
            request,
            job_id,
            user,
            invalid=(target, kept),
            stale=target,
            stale_changed=changed,
            status_code=409,
        )
    from readablestem.web.routes.split import split_page

    return split_page(
        request,
        job_id,
        user,
        item=target,
        invalid=(target, kept),
        stale=True,
        stale_changed=changed,
        status_code=409,
    )


ALREADY_SAVED = "Already saved: this item has that answer. Nothing was saved twice."


def _already_saved(
    request: Request,
    job_id: str,
    user: CurrentUser,
    element_id: str,
    action: str,
    form: dict[str, str],
    anyway: bool,
    keep_open: bool,
) -> tuple[str, str, DocumentResult] | None:
    """A decision refused as made from an out-of-date page, which the item has already: the
    decision would change nothing, and the item's last decision is this reviewer's, with
    the same action. Then (the owned job's id, the element's id, the review as it is);
    otherwise None, and the refusal stands. Nothing is written."""
    ctx = get_ctx(request)
    try:
        with (
            session_scope(ctx.factory) as session,
            notation.in_force(ctx.factory, ctx.settings, job_id),
        ):
            job = job_access(session, job_id, user, REVIEW)
            require_done(job)
            result = DocumentResult.model_validate(job.result_json or {})
            decided = element_ref(result, element_id)
            trial = result.model_copy(deep=True)
            change = apply_review(
                trial,
                decided,
                action,
                form,
                anyway=anyway,
                keep_open=keep_open,
            )
            if any(c.before != c.after for c in change.every):
                return None
            last = session.scalar(
                select(ReviewEdit)
                .where(ReviewEdit.job_id == job.id, ReviewEdit.element_id == decided)
                .order_by(ReviewEdit.created_at.desc(), ReviewEdit.id.desc())
                .limit(1)
            )
            if last is None or last.user_id != user.id or last.action != change.action:
                return None
            return job.id, decided, result
    except (LookupError, ReviewInvalid, PageError):
        return None


# What a write of one of these actions changed is the element it names (and what it was written
# through to, which has its own row): a decision, an edit of an item, and the three writes of
# one item's words, level or reading. Every other action (a page left out or put back, a
# region added, "Not an equation", an Undo) moves or renumbers other elements.
ITEM_ACTIONS = frozenset(
    {
        *STATUS_FOR_ACTION,
        DESCRIBE,
        "read_again",
        "edit_text",
        "make_heading",
        "set_role",
        "leave_out_block",
        "restore_block",
        *READ_ACTIONS,  # about the whole file, and changes no item
    }
)


def written_with(result: DocumentResult, element_id: str) -> list[str]:
    """The element and what an edit of it is written through to: a table's cells' equations,
    or the table an equation is a cell of (`web.review._written_through`)."""
    from readablestem.pipeline import table_math

    ids = [element_id]
    element = next((e for e in result.elements if e.id == element_id), None)
    if element is not None and element.kind is Kind.TABLE and element.table is not None:
        ids += [c.equation_id for c in element.table.cells if c.equation_id]
    elif (tie := table_math.tie_of(result.elements, element_id)) is not None:
        ids.append(tie[0].id)
    return ids


def refuse_stale(
    session: Session, job: Job, sent: str, acts_on: Collection[str] | None = None
) -> None:
    """Raise ReviewStale when the form was drawn before a write that matters to it. Called with
    the job row locked, so what it reads is the newest stored result.

    `acts_on` None: the write depends on the whole document (Undo, a page edit that moves other
    elements): any write since the page was drawn refuses it (`is_stale`). Otherwise `acts_on`
    holds the elements the write changes (an item and what it is written through to, a
    group's members, the items of a many-item action): the writes since the page was drawn are
    read from the `ReviewEdit` rows that record each write's number (`WRITE_KEY`), and the
    form is refused only when one of them changed an element in `acts_on`, which `ReviewStale`
    then names. It is refused too when a write since left no such row (the tool's own, a setting
    change) or was one of the other actions (`ITEM_ACTIONS`): those cannot be told apart."""
    if not is_stale(job.result_version, sent):
        return
    current = job.result_version or 0
    seen = int(sent) if sent.strip().isdecimal() else -1
    if acts_on is None or not 0 <= seen < current:
        raise ReviewStale(job.id)
    rows = session.execute(
        select(ReviewEdit.element_id, ReviewEdit.action, ReviewEdit.after).where(
            ReviewEdit.job_id == job.id
        )
    ).all()
    since = [
        (element_id, action, after[WRITE_KEY])
        for element_id, action, after in rows
        if isinstance(after, dict)
        and isinstance(after.get(WRITE_KEY), int)
        and after[WRITE_KEY] > seen
    ]
    if not set(range(seen + 1, current + 1)) <= {written for _, _, written in since}:
        raise ReviewStale(job.id)
    if any(action not in ITEM_ACTIONS for _, action, _ in since):
        raise ReviewStale(job.id)
    changed = [e for e in dict.fromkeys(element_id for element_id, _, _ in since) if e in acts_on]
    if changed:
        raise ReviewStale(job.id, changed)


@router.post("/jobs/{job_id}/review/{element_id}", dependencies=[Depends(require_csrf)])
@submit_once("review.decide")
def review_action(
    request: Request,
    job_id: str,
    element_id: str,
    user: UserDep,
    fields: SentFields,
    action: Annotated[str, Form()] = "",
    latex: Annotated[str | None, Form()] = None,
    alt: Annotated[str | None, Form()] = None,
    decorative: Annotated[str | None, Form()] = None,
    level: Annotated[str | None, Form()] = None,
    view: Annotated[str, Form()] = "",
    scope: Annotated[str, Form()] = "",
    change: Annotated[str | None, Form()] = None,
    row: Annotated[str | None, Form()] = None,
    col: Annotated[str | None, Form()] = None,
    cell: Annotated[str | None, Form()] = None,
    header_row: Annotated[str | None, Form()] = None,
    header_col: Annotated[str | None, Form()] = None,
    # Figures with long descriptions on (web.review `_edited_details`).
    long_description: Annotated[str | None, Form()] = None,
    facts: Annotated[str | None, Form()] = None,
    remove_data_table: Annotated[str | None, Form()] = None,
    description: Annotated[str | None, Form()] = None,
    origin: Annotated[str | None, Form()] = None,
    acknowledge: Annotated[str | None, Form()] = None,  # "Keep without a description"
    stay: Annotated[str, Form()] = "",  # a heading of a group decided on its own: stay on the group
    version: Annotated[str, Form()] = "",
    flt: Annotated[str, Form()] = "",
) -> Response:
    """One decision on one fix; when it is a group's key, one decision for every member of
    that group still waiting: the places of a page with the same doubt and the same answer
    ("sg-p1-e4"), the pages kept as pictures ("pg-p2-e0"), or a stored result's repeated
    headings ("hg-p1-e7"; with `scope=all`, for every heading of the group: a decided group
    decided again). The previewed bulk
    actions are `POST /jobs/{id}/accept/{kind}` (`routes/bulk.py`).

    Element ids look like "p3-e12", so a group key cannot be one.
    Sharing the route keeps a single CSRF-checked, ownership-checked way to change a
    review. `view` says which view the form was on (module docstring). The fields are
    passed on only when the form sent them: Accept refuses a changed one
    (`web.review.apply_review`), and a field that was not sent was not changed. A table
    edit says what it changes (`change`: "cell" with `row`, `col` and `cell`, "headers"
    with the `header_row` and `header_col` boxes, or "use_local"). `version` is the
    job's `result_version` the form was made from: a form made before another tab
    changed the review is refused with a 409 (`web.review.is_stale`).
    """
    if not ELEMENT_ID.match(element_id):
        raise PageError(404, *NOT_FOUND)
    view = LIST_VIEW if view == LIST_VIEW else "split"
    if kind_for_slug(element_id) is not None:
        # No bulk accept: every decision asked for is meaning-level, decided one by one.
        raise PageError(404, *NOT_FOUND)
    if is_group_key(element_id):
        every = scope == "all"
        return keep_filter(
            _group_action(
                request, job_id, element_id, user, action, level or "", view, every, version
            ),
            flt,
        )
    if is_page_group_key(element_id) or is_same_group_key(element_id):
        return keep_filter(
            _one_answer_action(request, job_id, element_id, user, action, view, version), flt
        )
    if action in {REREAD, NOT_EQUATION}:
        # "Ask the model to read it again" and "Not an equation" on an equation card: writes of the
        # item, not decisions on its fix (`routes.edits`).
        from readablestem.web.routes import edits as item_edits

        if action == REREAD:
            return item_edits.read_again(request, job_id, element_id, user, version, view, flt)
        return item_edits.not_an_equation(request, job_id, element_id, user, version, view, flt)
    sent = {
        "latex": latex,
        "alt": alt,
        "decorative": decorative,
        "level": level,
        "change": change,
        "row": row,
        "col": col,
        "cell": cell,
        "header_row": header_row,
        "header_col": header_col,
        "long_description": long_description and typed_list(long_description),
        "facts": facts,
        "remove_data_table": remove_data_table,
        "description": description,
        "origin": origin,  # a choice pressed on the card (`review.CHOICE_ORIGINS`)
        "acknowledge": acknowledge,
    }
    # An emptied box is sent empty ("remove it"), not left out (`deps.form_fields`).
    form = {
        name: "" if value is None else value
        for name, value in sent.items()
        if value is not None or name in fields
    }
    # "Use my edit anyway": an edit the reviewer chose to use although it differs from
    # the PDF's text where that changes the meaning (web.edit_check).
    anyway = action == EDIT_ANYWAY
    # "Save for later" on a figure: the edit is saved and the item keeps waiting.
    keep_open = action == SAVE_ONLY
    action = "edit" if anyway or keep_open else action
    ctx = get_ctx(request)
    try:
        with (
            session_scope(ctx.factory) as session,
            notation.in_force(ctx.factory, ctx.settings, job_id),
        ):
            job = job_access(session, job_id, user, REVIEW, lock=True)
            owned_id = job.id  # redirects are built from the owned row, not the request
            require_done(job)
            result = DocumentResult.model_validate(job.result_json or {})
            element_id = element_ref(result, element_id)
            refuse_stale(session, job, version, written_with(result, element_id))
            style = _style_chosen(result, element_id, action, form) if view != LIST_VIEW else ""
            change_made = apply_review(
                result,
                element_id,
                action,
                form,
                anyway=anyway,
                keep_open=keep_open,
            )
            output.output_changed(job, output.DECISION)  # the file is made again when asked for
            written = store_change(request, job, result, change_made.every)
            restart_owner_clock(job, user, get_ctx(request).settings, request)
            _decision_events(request, session, user, job, result, "single", change_made.every)
            session.add_all(_review_edit(job.id, user, c, written) for c in change_made.every)
    except LookupError:
        raise PageError(404, *NOT_FOUND) from None
    except ReviewStale as stale:
        same = _already_saved(request, job_id, user, element_id, action, form, anyway, keep_open)
        if same is None:
            return _stale_page(request, job_id, user, view, element_id, _typed(form), stale.changed)
        # The item already has this decision, by this reviewer (often a second click
        # whose page was drawn before the first one saved): nothing to save twice, and
        # the answer the first click got (SW43, "identical repeat").
        owned_id, decided, now = same
        flash(request, ALREADY_SAVED, element_id=decided, undo=False)
        if view != LIST_VIEW:
            return _split_redirect(owned_id, now, decided)
        return keep_filter(RedirectResponse(_landing(owned_id, now, decided), status_code=303), flt)
    except ReviewInvalid as exc:
        # `action` is free text from the form: only known values reach the log.
        known = action in STATUS_FOR_ACTION or action == DESCRIBE
        log_event(logger, "review_invalid", job_id=job_id, action=action if known else "unknown")
        return _invalid_page(request, job_id, user, view, element_id, exc)
    log_event(
        logger,
        "review",
        job_id=job_id,
        element_id=element_id,
        action=action,
        status=change_made.fix.status.value,
        # A table edit's kind (a fixed code: anything else was refused).
        change=change if change in TABLE_CHANGES and action == "edit" else None,
        anyway=change_made.anyway,
    )
    table = change_made.fix.kind is Kind.TABLE
    element = next((e for e in result.elements if e.id == element_id), None)
    message = style or done_message(change_made, element, result.origin)
    message += _moved_message(change_made.moved, item_numbers(result))
    flash(request, message, element_id=element_id, kind="success")
    if view != LIST_VIEW:
        if (table and action == "edit") or change_made.kept_open or action == DESCRIBE:
            # A table is often changed more than once (a header, then a cell), and a figure
            # saved without deciding is still waiting: the reviewer stays on the item and sees
            # it as it is now.
            from readablestem.web.routes.split import review_url

            item = change_made.fix.element_id  # the stored fix's id, not the path's
            return RedirectResponse(review_url(owned_id, item=item), status_code=303)
        group = _group_still_open(result, element_id, stay)
        if group is not None:
            # One member of a group, decided on its own from the review screen: stay on
            # the group while some of it still waits.
            from readablestem.web.routes.split import review_url

            anchor = "group-members" if is_group_key(group) else None
            return RedirectResponse(
                review_url(owned_id, item=group, anchor=anchor), status_code=303
            )
        return _split_redirect(owned_id, result, stay or element_id)
    response = RedirectResponse(_landing(owned_id, result, element_id), status_code=303)
    return keep_filter(response, flt)


def _style_chosen(
    result: DocumentResult, element_id: str, action: str, form: dict[str, str]
) -> str:
    """ "Saved: bold d.": what the answer to "Should the d be bold here?" was, read from the
    equation before it is changed; "" for any other answer."""
    fix = result.fix_for(element_id)
    element = next((e for e in result.elements if e.id == element_id), None)
    if fix is None or fix.kind is not Kind.EQUATION or not fix.pending or element is None:
        return ""
    asked = suggest_fix(element, fix, compare_equation(element, fix))
    if asked is None:
        return ""
    if action == "accept":
        return f"{STYLE_SAVED}{asked.now} {asked.letter}."
    if action == "edit" and form.get("latex") == asked.latex:
        return f"{STYLE_SAVED}{asked.style} {asked.letter}."
    return ""


def list_query(raw: str) -> str:
    """The `kind` and `page` of a filter, as a query string, from the hidden `flt` field of
    a list-view form: only a kind of this list and a page number are kept."""
    found = dict(parse_qsl(raw))
    slugs = {*GROUP_SLUGS.values(), KEPT_IMAGES_SLUG}
    query = {}
    if found.get("kind") in slugs:
        query["kind"] = found["kind"]
    for name in ("page", "part"):
        if found.get(name, "").isascii() and found.get(name, "").isdigit():
            query[name] = found[name]
    return urlencode(query)


def keep_filter(response: Response, flt: str) -> Response:
    """A redirect back to the list view keeps the decision filter the form was drawn with."""
    query = list_query(flt) if flt else ""
    location = response.headers.get("location", "")
    if not query or response.status_code != 303:
        return response
    if "/review/list?" in location:  # it names the view that holds its item (`at`)
        response.headers["location"] = location.replace(
            "/review/list?", f"/review/list?{query}&", 1
        )
    elif "/review/list#" in location:
        response.headers["location"] = location.replace(
            "/review/list#", f"/review/list?{query}#", 1
        )
    return response


def _landing(owned_id: str, result: DocumentResult, element_id: str) -> str:
    fix = result.fix_for(element_id)
    if fix is not None and triage.tier_for(fix) != "required":
        # Not a decision: the next note nobody has checked, else the item itself.
        note = next_note(result, element_id, same_page=False) or element_id
        return list_url(owned_id, review_anchor(result, note))
    landing = next_to_review(result, element_id)
    anchor = review_anchor(result, landing) if landing else "review-progress"
    return list_url(owned_id, anchor)


GROUP_DONE = {
    "accept": "Kept {n} as they are.",
    "edit": "Set {n} to level {level}.",
    "reject": "Made {n} bold text instead of headings.",
}


def _group_action(
    request: Request,
    job_id: str,
    group_key: str,
    user: CurrentUser,
    action: str,
    level: str,
    view: str,
    every: bool = False,
    version: str = "",
) -> Response:
    try:
        with session_scope(get_ctx(request).factory) as session:
            job = job_access(session, job_id, user, REVIEW, lock=True)
            owned_id = job.id  # redirects are built from the owned row, not the request
            require_done(job)
            result = DocumentResult.model_validate(job.result_json or {})
            members = [m.element_id for m in group_members(result, group_key)]
            refuse_stale(session, job, version, members)
            outcome = apply_group(result, group_key, action, {"level": level}, every=every)
            if outcome.changes:  # nothing left to decide: no write, no re-render
                output.output_changed(job, output.DECISION)  # the file is made again when asked for
                written = store_change(request, job, result, outcome.changes)
                restart_owner_clock(job, user, get_ctx(request).settings, request)
                _decision_events(request, session, user, job, result, "group", outcome.changes)
                session.add_all(_review_edit(job.id, user, c, written) for c in outcome.changes)
    except LookupError:
        raise PageError(404, *NOT_FOUND) from None
    except ReviewStale as exc:
        return _stale_page(request, job_id, user, view, group_key, changed=exc.changed)
    except ReviewInvalid as exc:
        logged_action = action if action in STATUS_FOR_ACTION else "unknown"
        log_event(logger, "review_invalid", job_id=job_id, action=f"group_{logged_action}")
        return _invalid_page(request, job_id, user, view, group_key, exc)
    log_event(
        logger,
        "review_group",
        job_id=job_id,
        group=group_key,
        action=action,
        changed=len(outcome.changes),
        left=len(outcome.left),
    )
    message = _group_message(action, level, outcome, every=every)
    flash(request, message, element_id=HEADING_GROUP_FLASH + group_key, kind="success")
    if view != LIST_VIEW:
        if outcome.left:
            # Headings left waiting (the output would move their level) keep the group
            # open: the reviewer stays on it to choose a level for them.
            from readablestem.web.routes.split import review_url

            # The group's key as the stored fixes carry it, not the path's.
            kept_key = outcome.left[0].group_key
            return RedirectResponse(review_url(owned_id, item=kept_key), status_code=303)
        return _split_redirect(owned_id, result, group_key)
    landing = None
    if not outcome.left and outcome.changes:
        landing = next_to_review(result, outcome.changes[-1].fix.element_id)
    if outcome.left or not outcome.changes:
        anchor = (
            group_anchor(outcome.left[0].group_key or "") if outcome.left else "review-progress"
        )
    else:
        anchor = review_anchor(result, landing) if landing else "review-progress"
    return RedirectResponse(list_url(owned_id, anchor), status_code=303)


def _one_answer_action(
    request: Request,
    job_id: str,
    group_key: str,
    user: CurrentUser,
    action: str,
    view: str,
    version: str = "",
) -> Response:
    """The one answer of a group, for every place of it still waiting
    (`web.review.apply_to_waiting`): pages (or handwriting) kept as pictures are kept, marked
    "Not converted" ("reject", as "Keep as picture" is for one figure), and the places of a page
    with the same doubt and the same answer are accepted. The places are the ones the form
    showed: a place that changed since refuses it (`refuse_stale`)."""
    same = is_same_group_key(group_key)
    other = same and action == OTHER_READING
    doubt = None
    try:
        if not other and action != ("accept" if same else "reject"):
            message = (
                "Keep all of them, or open one to answer it on its own."
                if same
                else "Choose “Keep”: these pictures have nothing else to accept."
            )
            raise ReviewInvalid([FieldError(f"group-actions-{group_key}", message)])
        with session_scope(get_ctx(request).factory) as session:
            job = job_access(session, job_id, user, REVIEW, lock=True)
            owned_id = job.id  # redirects are built from the owned row, not the request
            require_done(job)
            result = DocumentResult.model_validate(job.result_json or {})
            members = [m.element_id for m in group_members(result, group_key)]
            refuse_stale(session, job, version, members)
            doubt = doubt_shared(result, group_key) if other else None
            if other and doubt is None:
                message = "Open each place to answer it on its own."
                raise ReviewInvalid([FieldError(f"group-actions-{group_key}", message)])
            waited = [f for f in group_members(result, group_key) if f.pending]
            outcome = apply_to_waiting(result, group_key, other=other)
            if outcome.changes:  # nothing left to decide: no write, no re-render
                output.output_changed(job, output.DECISION)  # the file is made again when asked for
                written = store_change(request, job, result, outcome.changes)
                restart_owner_clock(job, user, get_ctx(request).settings, request)
                _decision_events(request, session, user, job, result, "group", outcome.changes)
                session.add_all(_review_edit(job.id, user, c, written) for c in outcome.changes)
            elif other:  # refused for every place: each is a question of its own now
                store_change(request, job, result, [])
    except LookupError:
        raise PageError(404, *NOT_FOUND) from None
    except ReviewStale as exc:
        return _stale_page(request, job_id, user, view, group_key, changed=exc.changed)
    except ReviewInvalid as exc:
        log_event(logger, "review_invalid", job_id=job_id, action="group_unknown")
        return _invalid_page(request, job_id, user, view, group_key, exc)
    log_event(
        logger, "review_one_answer", job_id=job_id, group=group_key, changed=len(outcome.changes)
    )
    n = len(waited) - len(outcome.left)
    if n and same:
        message = f"Changed {n} to {doubt.other}." if doubt else f"Kept {n} as they are."
        if outcome.left:
            message += f" {len(outcome.left)} left to answer one by one."
    elif n:
        kept = "Kept as a picture" if n == 1 else f"Kept {n} as pictures"
        message = f"{kept}, marked “Not converted”."
    elif outcome.left:
        message = "Nothing changed: answer each place on its own."
    else:
        message = "Nothing changed: none of these were waiting for an answer."
    flash(
        request,
        message,
        element_id=HEADING_GROUP_FLASH + group_key,
        kind="success" if n else "info",
    )
    if view != LIST_VIEW:
        if other and outcome.left:  # they come next
            from readablestem.web.routes.split import review_url

            item = outcome.left[0].element_id
            return RedirectResponse(review_url(owned_id, item=item), status_code=303)
        return _split_redirect(owned_id, result, group_key)
    landing = next_to_review(result, outcome.changes[-1].fix.element_id) if n else None
    anchor = review_anchor(result, landing) if landing else "review-progress"
    return RedirectResponse(list_url(owned_id, anchor), status_code=303)


# A decided group decided again ("Change all 11" on the review screen).
GROUP_REDONE = {
    "accept": "Changed {n} back to headings.",
    "edit": "Set {n} to level {level}.",
    "reject": "Made {n} bold text instead of headings.",
}


def _group_message(action: str, level: str, outcome: GroupOutcome, *, every: bool = False) -> str:
    n = len(outcome.changes)
    if not n:
        if every:
            return "Nothing changed: these headings were already like that."
        return "Nothing changed: none of these headings were waiting for an answer."
    if every:  # after "Repeated heading “Teacher Support”: " (the notice's label)
        message = GROUP_REDONE.get(action, "Done.").format(n=n, level=level)
    else:
        message = GROUP_DONE.get(action, "Done.").format(n=counted(n, Kind.HEADING), level=level)
    if outcome.left and every:
        left = counted(len(outcome.left), Kind.HEADING)
        message += (
            f" {left} {'was' if len(outcome.left) == 1 else 'were'} left as before: the "
            "document would show them at another level."
        )
    elif outcome.left:
        left = counted(len(outcome.left), Kind.HEADING)
        message += (
            f" {left} {'was' if len(outcome.left) == 1 else 'were'} left: the document "
            "would show them at another level, so choose a level for them."
        )
    return message


def _decision_events(
    request: Request,
    session: Session,
    user: CurrentUser,
    job: Job,
    result: DocumentResult,
    kind: str,
    changes: list[ReviewChange],
) -> None:
    """Usage events of a review write (web/events.py), in its transaction and before its
    ReviewEdits are made: `decision_outcome` for what it did (`web.outcomes`),
    `decision_made`, and `review_completed` when no decision is left open."""
    settings = get_ctx(request).settings
    outcomes.record_write(
        session, settings, user_id=user.id, job=job, result=result, changes=changes, write_mode=kind
    )
    events.add_decision(
        session,
        settings,
        user_id=user.id,
        job=job,
        kind=kind,
        changed=1 if kind == "single" else len(changes),
        open_after=triage.open_decisions(result.fixes),
    )


MOVED_NAMED = 5  # name up to this many moved headings; count any more


def _moved_message(moved: list[str], numbers: dict[str, int]) -> str:
    """' Heading 3 is now shown at a different level.': the other headings a heading
    decision moved in the output, so the change to them is not silent."""
    if not moved:
        return ""
    if len(moved) > MOVED_NAMED:
        return f" {len(moved)} later headings are now shown at a different level."
    names = [str(numbers[eid]) for eid in moved]
    if len(names) == 1:
        return f" Heading {names[0]} is now shown at a different level."
    listed = ", ".join(names[:-1]) + " and " + names[-1]
    return f" Headings {listed} are now shown at a different level."


def drop_crops(session: Session, job_id: str, element_ids: list[str]) -> None:
    """Delete the stored crops of these elements (an undone creation)."""
    if element_ids:
        session.execute(
            delete(Blob).where(
                Blob.job_id == job_id, Blob.kind == "crop", Blob.element_id.in_(element_ids)
            )
        )


def _review_edit(
    job_id: str, user: CurrentUser, change: ReviewChange | StructureChange, version: int
) -> ReviewEdit:
    """One fix's change. Its `after` snapshot also records the review version the write
    made (`web.review.WRITE_KEY`): the edits of the last write are the ones Undo puts
    back."""
    return ReviewEdit(
        job_id=job_id,
        user_id=user.id,
        element_id=change.element_id,
        action=change.action,
        before=change.before,
        after=change.after | {WRITE_KEY: version},
    )


# Fields typed into a form, kept when it is refused as stale (a table's cell reopens with
# them: `split._apply_invalid`).
TYPED_FIELDS = frozenset(
    {
        "latex",
        "alt",
        "decorative",
        "level",
        "row",
        "col",
        "cell",
        "long_description",
        "facts",
        "description",
    }
)


def _typed(form: dict[str, str]) -> dict[str, str]:
    """The fields of a refused form, to show again as they were typed."""
    return {k: v for k, v in form.items() if k in TYPED_FIELDS}


# --------------------------------------------------------------------------- undo


def last_write(session: Session, job_id: str, version: int) -> list[ReviewEdit]:
    """The ReviewEdits of the job's last review write (the one that made `version`), in
    the order they were made. Empty when that write left none that says so (it was made
    before writes were numbered)."""
    edits = session.scalars(
        select(ReviewEdit)
        .where(ReviewEdit.job_id == job_id)
        .order_by(ReviewEdit.created_at, ReviewEdit.id)
    ).all()
    return [e for e in edits if isinstance(e.after, dict) and e.after.get(WRITE_KEY) == version]


def can_undo(edits: list[ReviewEdit], user_id: str) -> bool:
    """Undo is offered for the last write when it was a decision (not an Undo itself), every
    fix it changed can be put back, and the person asking made it: Undo means "what I just
    did", so nobody undoes another person's write with it (the owner does not undo a
    reviewer's, and a reviewer does not undo the owner's; they review the item again)."""
    return bool(edits) and all(
        e.action != UNDO_ACTION and e.user_id == user_id and restorable(e.before) for e in edits
    )


def undo_offer(request: Request, job_id: str, user: CurrentUser, version: int) -> bool:
    """Whether the notice after a decision offers Undo (one small query)."""
    with session_scope(get_ctx(request).factory) as session:
        job_access(session, job_id, user, REVIEW)
        return can_undo(last_write(session, job_id, version), user.id)


UNDO_PENDING = "Undone. {it} waiting for your answer again."
UNDO_BACK = "Undone. {it} back as {was}."
UNDO_ITEM = "Undone. It is back as it was."


@router.post("/jobs/{job_id}/undo", dependencies=[Depends(require_csrf)])
@submit_once("review.undo")
def undo(
    request: Request,
    job_id: str,
    user: UserDep,
    version: Annotated[str, Form()] = "",
    view: Annotated[str, Form()] = "",
    flt: Annotated[str, Form()] = "",
) -> Response:
    """Undo the job's last review write: every fix it changed goes back to what its
    ReviewEdit's `before` recorded, the HTML is rendered again, and the undo is a write
    of its own (counted, and recorded as "undo" ReviewEdits). Only from a page drawn
    after that write (`version` must be the job's): Undo means "what I just did", never
    something another tab did since."""
    view = view if view == SYMBOLS_VIEW else (LIST_VIEW if view == LIST_VIEW else "split")
    try:
        with session_scope(get_ctx(request).factory) as session:
            job = job_access(session, job_id, user, REVIEW, lock=True)
            owned_id = job.id  # redirects are built from the owned row, not the request
            require_done(job)
            if not version.strip():
                raise ReviewStale(owned_id)
            refuse_stale(session, job, version)
            edits = last_write(session, job.id, job.result_version or 0)
            if not can_undo(edits, user.id):
                raise _NothingToUndo(owned_id)
            result = DocumentResult.model_validate(job.result_json or {})
            try:
                changes = undo_last(result, [(e.element_id, e.before or {}) for e in edits])
            except LookupError:  # a fix is gone, or a snapshot cannot be put back
                raise _NothingToUndo(owned_id) from None
            for change in changes:
                if isinstance(change, StructureChange) and change.removed:
                    drop_crops(session, job.id, change.removed)
            output.output_changed(job, output.DECISION)  # the file is made again when asked for
            written = store_change(request, job, result, changes)
            restart_owner_clock(job, user, get_ctx(request).settings, request)
            # What the undone write recorded, taken back (`web.outcomes`).
            outcomes.record_undo(
                session,
                get_ctx(request).settings,
                user_id=user.id,
                job=job,
                result=result,
                reversed_edits=edits,
            )
            session.add_all(_review_edit(job.id, user, c, written) for c in changes)
    except ReviewStale as exc:
        log_event(logger, "review_stale", job_id=job_id)
        flash(
            request,
            "Nothing was undone: this document changed after this page was opened. "
            "Look at the page as it is now and undo again if you still want to.",
            kind="warning",
        )
        return _back(exc.job_id, view)
    except _NothingToUndo as exc:
        flash(request, "There is nothing to undo here.")
        return _back(exc.job_id, view)
    log_event(logger, "review_undo", job_id=job_id, changed=len(changes))
    from readablestem.web.routes.split import review_url

    structural = [c for c in changes if isinstance(c, StructureChange)]
    if len(edits) == 1 and edits[0].action in ITEM_WRITES:
        # Ask the model to read it again, or "Not an equation": back on the item (the choice).
        target = edits[0].element_id
        flash(request, UNDO_ITEM, element_id=target, undo=False, kind="success")
        if view == LIST_VIEW:
            where = list_url(owned_id, review_anchor(result, target))
            return keep_filter(RedirectResponse(where, status_code=303), flt)
        where = review_url(owned_id, item=target, anchor="decision-title")
        return RedirectResponse(where, status_code=303)
    if structural:
        # An edit to the text, a page or something added: back on the page it was on.
        flash(request, "Undone. The document is as it was before.", element_id=None, kind="success")
        page = structural[0].page
        where = review_url(
            owned_id,
            page=page + 1 if page is not None else None,
            anchor="page-tools-summary",
            tools=True,
        )
        if view == LIST_VIEW:
            where = list_url(owned_id, "review-progress")
        return RedirectResponse(where, status_code=303)
    fixes = [c.fix for c in changes if isinstance(c, ReviewChange)]
    many = len(fixes) > 1
    words = {"it": "They are" if many else "It is", "was": "they were" if many else "it was"}
    message = (UNDO_PENDING if any(f.pending for f in fixes) else UNDO_BACK).format(**words)
    if view == SYMBOLS_VIEW:  # the Symbols screen: back on it, no Undo under an Undo
        flash(request, message, element_id=SYMBOLS_FLASH, undo=False, kind="success")
        return RedirectResponse(symbols_url(owned_id, "split"), status_code=303)
    keys = {f.group_key for f in fixes}
    if len(fixes) == 1:
        target, flashed = fixes[0].element_id, fixes[0].element_id
    elif len(keys) == 1 and None not in keys:
        target = str(next(iter(keys)))
        flashed = HEADING_GROUP_FLASH + target
    else:  # a bulk accept
        slug = GROUP_SLUGS.get(fixes[0].kind, "")
        target, flashed = slug, GROUP_FLASH + slug
    flash(request, message, element_id=flashed, kind="success")
    if view == LIST_VIEW:
        where = RedirectResponse(list_url(owned_id, _stale_anchor(result, target)), status_code=303)
        return keep_filter(where, flt)
    item = target if target and kind_for_slug(target) is None else None
    return RedirectResponse(review_url(owned_id, item=item), status_code=303)


class _NothingToUndo(Exception):
    """The last write cannot be undone; carries the owned job row's id for the redirect."""

    def __init__(self, job_id: str) -> None:
        super().__init__("nothing to undo")
        self.job_id = job_id


def _back(owned_id: str, view: str) -> Response:
    """Back to the view the Undo form was on, for the owned job."""
    if view == SYMBOLS_VIEW:
        return RedirectResponse(symbols_url(owned_id, "split"), status_code=303)
    if view == LIST_VIEW:
        return RedirectResponse(list_url(owned_id, "review-progress"), status_code=303)
    from readablestem.web.routes.split import review_url

    return RedirectResponse(review_url(owned_id), status_code=303)

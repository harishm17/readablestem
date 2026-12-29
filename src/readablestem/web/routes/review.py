"""Review decisions: the POST routes of the review screen, what an item says on it
(`ReviewItem`, the two group cards), and Undo. The screen itself, one question at a time beside the
page it is on, is `routes/split.py`.

A decision is one transaction: lock the job row, apply the decision to the stored result
(`web.review`), store a `ReviewEdit` per changed fix, count the write (`jobs.result_version`),
save. The HTML file is made again when somebody asks for it. If any step fails nothing changes.
Every form carries the version its page was drawn at (`version`): one drawn before a later write
to the same item (a tab left open while the document was changed in another) is refused with a 409
and the decision as it is now. Without JavaScript each button is a normal form POST that redirects
to the next question still open (`?item=<key>`), whose status line says what was just saved. A
refused edit shows the screen again with the error.
"""

from __future__ import annotations

import logging
from collections import Counter
from collections.abc import Callable, Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from functools import cached_property
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import RedirectResponse, Response
from markupsafe import Markup
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from readablestem.core import triage
from readablestem.core.types import (
    INLINE_MARKER_RE,
    DocumentResult,
    Element,
    Fix,
    Kind,
    PageFinding,
    Status,
)
from readablestem.pipeline import checked_words, page_type, table_math
from readablestem.pipeline.layout import CROP_PAD
from readablestem.pipeline.notices import TEXT_DECISION_KINDS, TEXT_NOTICE_OF
from readablestem.pipeline.speech import refresh_readings
from readablestem.web import (
    events,
    listen,
    notation,
    outcome,
    outcomes,
    output,
    queue,
    shares,
    strings,
)
from readablestem.web.compare import (
    compare_equation,
    is_omitted_writing,
    suggest_fix,
)
from readablestem.web.db import Blob, Job, ReviewEdit, session_scope
from readablestem.web.deps import (
    ELEMENT_ID,
    CurrentUser,
    PageError,
    UserDep,
    flash,
    get_ctx,
    require_csrf,
)
from readablestem.web.forms import submit_once
from readablestem.web.job_page import join_words
from readablestem.web.logsafe import log_event
from readablestem.web.mathml import try_sanitize_mathml
from readablestem.web.messages import (
    KIND_LABELS,
    explain_check,
    explain_reason,
)
from readablestem.web.page_edits import StructureChange
from readablestem.web.reading_chips import SharedDoubt
from readablestem.web.review import (
    DESCRIBE,
    ITEM_WRITES,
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
    GroupOutcome,
    HeadingPlace,
    ReviewChange,
    ReviewInvalid,
    ReviewStale,
    apply_review,
    apply_to_waiting,
    can_accept,
    can_describe,
    doubt_shared,
    facts_text,
    group_members,
    has_proposal,
    is_kept_image,
    is_page_group_key,
    is_same_group_key,
    is_stale,
    item_labels,
    item_numbers,
    names_group,
    needs_attention,
    next_note,
    reject_keeps,
    restorable,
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
    fix_status_label,
    job_view,
)

logger = logging.getLogger(__name__)
router = APIRouter()

Change = ReviewChange | StructureChange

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


# A flash whose target starts with this belongs to the card of a group of fixes (`Fix.group_key`).
CARD_FLASH = "card:"


def counted(n: int, kind: Kind) -> str:
    """'1 figure', '6 equations'."""
    one, many = DECISION_NOUNS[kind]
    return f"{n} {one if n == 1 else many}"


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


@dataclass
class ReviewItem:
    element_id: str
    kind: str
    label: str  # "Equation 3": number within its kind, in reading order
    page: int  # 1-based; 0 when the element is missing
    status: str
    status_label: str
    pending: bool
    checks: list[str]  # what the checks noted, a sentence each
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
    errors: dict[str, str] = field(default_factory=dict)  # field prefix -> message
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
    # The words of a paragraph or list item fix, as read from a picture of a scanned or
    # handwritten page or as the text layer gave them (`pipeline.notices.text_decisions`): an
    # inline equation shown as "[equation]". Document content, owner only. `read_label` names
    # them, `read_lang` is the passage's language (written as `lang`, with `dir="auto"`, so
    # right-to-left words are drawn as they are read).
    read_text: str = ""
    read_lang: str = ""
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
    # A source job: what LaTeX reported about this item, named (`messages.source_item_notes`):
    # the picture a figure asked for, the undefined commands in a formula. Owner's pages only.
    source_note: str = ""
    # "Reject" keeps something (`web.review.reject_keeps`): not offered where it keeps nothing.
    can_reject: bool = True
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


@dataclass
class PageGroupView:
    """One decision for the pages (or the handwriting) kept as pictures for one reason
    ("pg-" keys, `web.review.group_members`): keep them, marked "Not converted". There is no
    handwriting or scan conversion; the card says what students get and how to do better.
    Content-free: page numbers and counts only."""

    key: str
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
    card. A block of text has no stored picture: it is compared with the page beside the card."""

    key: str
    kind: str  # "4 paragraphs and list items", "3 figures"
    page: int  # 1-based; 0 when the elements are missing
    places: list[ReviewItem]  # all of them, reading order
    source: str = "PDF"  # what the document was made from
    doubt: SharedDoubt | None = None  # the symbols they are all unsure of
    values: dict[str, str] = field(default_factory=dict)
    error: str | None = None

    @property
    def members(self) -> list[ReviewItem]:
        """The ones still waiting."""
        return [p for p in self.places if p.pending]

    @property
    def question(self) -> str:
        if self.doubt is None:
            return f"Do these places match the {self.source}?"
        read, other = self.doubt.read, self.doubt.other
        if self.doubt.many:
            return f"Are {read} right in these places, or {other}?"
        return f"Does the PDF have {read} or {other} in these places?"

    @property
    def accepts(self) -> int:
        """How many the one answer accepts; the others have to be opened."""
        return sum(p.offers_accept for p in self.members)


def kinds_phrase(fixes: Iterable[Fix]) -> str:
    """What these items are, counted: "4 paragraphs and 2 figures"."""
    count = Counter(f.kind for f in fixes)
    return join_words([counted(n, kind) for kind, n in count.items()])


def same_group_view(
    result: DocumentResult, key: str, items: dict[str, ReviewItem]
) -> SameGroupView:
    members = [f for f in group_members(result, key) if f.element_id in items]
    return SameGroupView(
        key=key,
        kind=kinds_phrase(members),
        page=items[members[0].element_id].page,
        places=[items[f.element_id] for f in members],
        source=checked_words.source_noun(result.origin),
        doubt=doubt_shared(result, key),
    )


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
    return ReviewItem(
        element_id=fix.element_id,
        kind=fix.kind.value,
        label=label or f"{KIND_LABELS.get(fix.kind, fix.kind.value.title())} {number}",
        # a source has no pages (its elements' are 0): 0 says none, and no page is named
        page=(element.page + 1) if element and origin == "pdf" else 0,
        status=fix.status.value,
        status_label=status_words(fix, element, origin),
        pending=needs_attention(fix.status),
        # two checks that say the same thing are one line
        checks=list(dict.fromkeys(explain_check(c, fix=fix).text for c in fix.failed_checks)),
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
        table=table,
        **details,
        reject=reject_words(fix.kind, element, fix, origin),
        can_reject=reject_keeps(origin, fix, element) != "nothing"
        and (fix.kind not in TEXT_DECISION_KINDS or fix.element_id in crop_ids),
        by_you=fix.decided_by_reviewer,
        findings=element.findings
        if element is not None and fix.status is not Status.EDITED
        else [],
        read_text=_read_text(fix, element),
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
        source_note=source_note,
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


def decider_names(
    request: Request, job_id: str, user: CurrentUser, decided: set[str]
) -> dict[str, str]:
    """For each of the `decided` elements that someone else decided last, the words that
    name them (`shares.names_of`), so the review screen never says "by you" for another
    person's decision."""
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


# --------------------------------------------------------------------------- routes


def _group_still_open(result: DocumentResult, element_id: str) -> str | None:
    """The key of the page's group of places `element_id` is one of while another still waits, to
    come back to; else None."""
    fix = result.fix_for(element_id)
    key = (fix.group_key if fix is not None else None) or ""
    if not is_same_group_key(key):
        return None
    return key if any(f.pending for f in group_members(result, key)) else None


def _split_redirect(owned_id: str, result: DocumentResult, after: str | None) -> Response:
    """To the review screen's next decision still open after `after` (an element id or a
    group key; None: the first one still open), or to its done state. `owned_id` is the id
    of the owned job row, never the request's."""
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
    target: str,
    exc: ReviewInvalid,
) -> Response:
    """The screen again, with the error and the reviewer's input (422)."""
    from readablestem.web.routes.split import split_page

    return split_page(request, job_id, user, item=target, invalid=(target, exc), status_code=422)


def _stale_page(
    request: Request,
    job_id: str,
    user: CurrentUser,
    target: str,
    values: dict[str, str] | None = None,
    changed: Sequence[str] = (),
) -> Response:
    """A write from an out-of-date page: nothing applied; the screen, as it is now, says
    so (409). What the reviewer typed stays in the field, so choosing again
    is one click. `changed`: the items that changed since the page was drawn, when that is
    why it was refused (`refuse_stale`); the notice names them."""
    log_event(logger, "review_stale", job_id=job_id)
    kept = ReviewInvalid([], values)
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


def write_review(
    request: Request,
    job_id: str,
    user: CurrentUser,
    version: str,
    make: Callable[[DocumentResult], Sequence[Change] | None],
    *,
    kind: str,
    acts_on: Callable[[DocumentResult], Collection[str]] | None = None,
    decision: bool = True,
) -> tuple[DocumentResult, str]:
    """One write of the review, as one transaction: lock the job row, refuse a form from an
    out-of-date page, let `make` change the stored result, store a `ReviewEdit` for each change
    and count the write. Every decision (`kind` "single" or "group") and every edit of the page
    ("structure") goes through here. Returns the result as written and the id of the owned job
    row, which a redirect is built from, never from the request's.

    `make` returns what it changed: None writes nothing, and an empty list stores the result
    with nothing to record (a group taken apart). `acts_on`: the elements the write may change
    (`refuse_stale`); without it any write since the page was drawn refuses this one.
    `decision` False: not a decision in the usage counts (an item read again). Raises
    ReviewStale, ReviewInvalid (nothing saved; both carry the owned id as `job_id`), a
    LookupError from `make` or a PageError."""
    ctx = get_ctx(request)
    with (
        session_scope(ctx.factory) as session,
        notation.in_force(ctx.factory, ctx.settings, job_id),
    ):
        job = job_access(session, job_id, user, REVIEW, lock=True)
        require_done(job)
        result = DocumentResult.model_validate(job.result_json or {})
        refuse_stale(session, job, version, acts_on(result) if acts_on else None)
        open_before = triage.open_decisions(result.fixes)
        try:
            changes = make(result)
        except ReviewInvalid as exc:
            exc.job_id = job.id
            raise
        if changes:
            for change in changes:
                if isinstance(change, StructureChange):
                    session.add_all(
                        Blob(
                            job_id=job.id,
                            kind="crop",
                            element_id=element_id,
                            media_type="image/png",
                            content=png,
                        )
                        for element_id, png in change.crops.items()
                    )
            structure = kind == "structure"
            # The file is made again when asked for.
            output.output_changed(job, output.PAGE_EDIT if structure else output.DECISION)
            written = store_change(request, job, result, changes)
            restart_owner_clock(job, user, ctx.settings, request)
            outcomes.record_write(
                session,
                ctx.settings,
                user_id=user.id,
                job=job,
                result=result,
                changes=changes,
                write_mode=kind,
            )
            if decision:
                still_open = triage.open_decisions(result.fixes)
                events.add_decision(
                    session,
                    ctx.settings,
                    user_id=user.id,
                    job=job,
                    kind=kind,
                    changed=1 if kind == "single" else len(changes),
                    # "Review completed" only when this edit closed the last decision: an edit
                    # to a document that asked for none is not a finished review.
                    open_after=1 if structure and not open_before else still_open,
                )
            session.add_all(_review_edit(job.id, user, c, written) for c in changes)
        elif changes is not None:
            store_change(request, job, result, changes)
        return result, job.id


# The fields of an item's form (`web.review.apply_review` says what each kind takes).
DECISION_FIELDS = frozenset(
    {
        "latex",
        "alt",
        "decorative",
        "level",
        "change",  # a table's: `TABLE_CHANGES`
        "row",
        "col",
        "cell",
        "header_row",
        "header_col",
        "long_description",
        "facts",
        "remove_data_table",
        "description",
        "origin",  # a choice pressed on the card (`review.CHOICE_ORIGINS`)
        "acknowledge",  # "Keep without a description"
    }
)


async def decision_fields(request: Request) -> dict[str, str]:
    """The fields of an item's form that were sent. An emptied box is sent empty ("remove it"),
    and one that was not sent was not changed; a `Form()` parameter cannot tell the two apart."""
    sent = await request.form()
    form = {k: v for k in DECISION_FIELDS if isinstance(v := sent.get(k), str)}
    if "long_description" in form:
        form["long_description"] = typed_list(form["long_description"])
    return form


@router.post("/jobs/{job_id}/review/{element_id}", dependencies=[Depends(require_csrf)])
@submit_once("review.decide")
def review_action(
    request: Request,
    job_id: str,
    element_id: str,
    user: UserDep,
    form: Annotated[dict[str, str], Depends(decision_fields)],
    action: Annotated[str, Form()] = "",
    version: Annotated[str, Form()] = "",
) -> Response:
    """One answer: on an item, on a group of places or pages (by its key), or one of the two
    writes on an equation's card that are not decisions. Element ids look like "p3-e12", so a
    group's key cannot be one.

    Sharing the route keeps a single CSRF-checked, ownership-checked way to change a review.
    `version` is the job's `result_version` the form was made from: a form made before another
    tab changed what it is about is refused with a 409 (`refuse_stale`)."""
    if not ELEMENT_ID.match(element_id):
        raise PageError(404, *NOT_FOUND)
    if is_page_group_key(element_id) or is_same_group_key(element_id):
        return _answer_group(request, job_id, element_id, user, action, version)
    if action in {REREAD, NOT_EQUATION}:
        from readablestem.web.routes import edits

        write = edits.read_again if action == REREAD else edits.not_an_equation
        return write(request, job_id, element_id, user, version)
    return _answer_item(request, job_id, element_id, user, action, form, version)


def _answer_item(
    request: Request,
    job_id: str,
    element_id: str,
    user: CurrentUser,
    action: str,
    form: dict[str, str],
    version: str,
) -> Response:
    """One decision on one fix. `form` holds only the fields that were sent
    (`decision_fields`): Accept refuses a changed one (`web.review.apply_review`)."""
    # "Use my edit anyway": an edit the reviewer chose to use although it differs from
    # the PDF's text where that changes the meaning (web.edit_check).
    anyway = action == EDIT_ANYWAY
    # "Save for later" on a figure: the edit is saved and the item keeps waiting.
    keep_open = action == SAVE_ONLY
    action = "edit" if anyway or keep_open else action
    style = ""
    made: list[ReviewChange] = []

    def acts_on(result: DocumentResult) -> list[str]:
        nonlocal element_id
        element_id = element_ref(result, element_id)
        return written_with(result, element_id)

    def make(result: DocumentResult) -> list[ReviewChange]:
        nonlocal style, made
        style = _style_chosen(result, element_id, action, form)
        made = apply_review(
            result, element_id, action, form, anyway=anyway, keep_open=keep_open
        ).every
        return made

    try:
        result, owned_id = write_review(
            request, job_id, user, version, make, kind="single", acts_on=acts_on
        )
    except LookupError:
        raise PageError(404, *NOT_FOUND) from None
    except ReviewStale as stale:
        same = _already_saved(request, job_id, user, element_id, action, form, anyway, keep_open)
        if same is None:
            return _stale_page(request, job_id, user, element_id, _typed(form), stale.changed)
        # The item already has this decision, by this reviewer (often a second click
        # whose page was drawn before the first one saved): nothing to save twice, and
        # the answer the first click got (SW43, "identical repeat").
        owned_id, decided, now = same
        flash(request, ALREADY_SAVED, element_id=decided, undo=False)
        return _split_redirect(owned_id, now, decided)
    except ReviewInvalid as exc:
        # `action` is free text from the form: only known values reach the log.
        known = action in STATUS_FOR_ACTION or action == DESCRIBE
        log_event(logger, "review_invalid", job_id=job_id, action=action if known else "unknown")
        return _invalid_page(request, job_id, user, element_id, exc)
    change = made[0]
    log_event(
        logger,
        "review",
        job_id=job_id,
        element_id=element_id,
        action=action,
        status=change.fix.status.value,
        # A table edit's kind (a fixed code: anything else was refused).
        change=form.get("change")
        if form.get("change") in TABLE_CHANGES and action == "edit"
        else None,
        anyway=change.anyway,
    )
    element = next((e for e in result.elements if e.id == element_id), None)
    message = style or done_message(change, element, result.origin)
    message += _moved_message(change.moved, item_numbers(result))
    flash(request, message, element_id=element_id, kind="success")
    table = change.fix.kind is Kind.TABLE
    if (table and action == "edit") or change.kept_open or action == DESCRIBE:
        # A table is often changed more than once (a header, then a cell), and a figure saved
        # without deciding is still waiting: the reviewer stays on the item and sees it as it is
        # now.
        stay = change.fix.element_id  # the stored fix's id, not the path's
    else:
        # One member of a group, decided on its own: back to the group while some of it waits.
        stay = _group_still_open(result, element_id)
    if stay is not None:
        from readablestem.web.routes.split import review_url

        return RedirectResponse(review_url(owned_id, item=stay), status_code=303)
    return _split_redirect(owned_id, result, element_id)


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


def _answer_group(
    request: Request, job_id: str, group_key: str, user: CurrentUser, action: str, version: str
) -> Response:
    """The one answer of a group, for every place of it still waiting
    (`web.review.apply_to_waiting`): pages (or handwriting) kept as pictures are kept, marked
    "Not converted" ("reject", as "Keep as picture" is for one figure), and the places of a page
    with the same doubt and the same answer are accepted. The places are the ones the form
    showed: a place that changed since refuses it (`refuse_stale`)."""
    same = is_same_group_key(group_key)
    other = same and action == OTHER_READING
    doubt: SharedDoubt | None = None
    waited = 0
    done = GroupOutcome([], [])

    def refused(message: str) -> ReviewInvalid:
        return ReviewInvalid([FieldError(f"group-actions-{group_key}", message)])

    def make(result: DocumentResult) -> list[ReviewChange] | None:
        nonlocal doubt, waited, done
        doubt = doubt_shared(result, group_key) if other else None
        if other and doubt is None:
            raise refused("Open each place to answer it on its own.")
        waited = sum(f.pending for f in group_members(result, group_key))
        done = apply_to_waiting(result, group_key, other=other)
        # Nothing left to decide is no write. The other reading refused for every place is one:
        # each is a question of its own now.
        return done.changes if done.changes or other else None

    try:
        if not other and action != ("accept" if same else "reject"):
            raise refused(
                "Keep all of them, or open one to answer it on its own."
                if same
                else "Choose “Keep”: these pictures have nothing else to accept."
            )
        result, owned_id = write_review(
            request,
            job_id,
            user,
            version,
            make,
            kind="group",
            acts_on=lambda stored: [m.element_id for m in group_members(stored, group_key)],
        )
    except LookupError:
        raise PageError(404, *NOT_FOUND) from None
    except ReviewStale as exc:
        return _stale_page(request, job_id, user, group_key, changed=exc.changed)
    except ReviewInvalid as exc:
        log_event(logger, "review_invalid", job_id=job_id, action="group_unknown")
        return _invalid_page(request, job_id, user, group_key, exc)
    log_event(
        logger, "review_one_answer", job_id=job_id, group=group_key, changed=len(done.changes)
    )
    n = waited - len(done.left)
    if n and same:
        message = f"Changed {n} to {doubt.other}." if doubt else f"Kept {n} as they are."
        if done.left:
            message += f" {len(done.left)} left to answer one by one."
    elif n:
        kept = "Kept as a picture" if n == 1 else f"Kept {n} as pictures"
        message = f"{kept}, marked “Not converted”."
    elif done.left:
        message = "Nothing changed: answer each place on its own."
    else:
        message = "Nothing changed: none of these were waiting for an answer."
    flash(
        request,
        message,
        element_id=CARD_FLASH + group_key,
        kind="success" if n else "info",
    )
    if other and done.left:  # they come next
        from readablestem.web.routes.split import review_url

        item = done.left[0].element_id
        return RedirectResponse(review_url(owned_id, item=item), status_code=303)
    return _split_redirect(owned_id, result, group_key)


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


def _review_edit(job_id: str, user: CurrentUser, change: Change, version: int) -> ReviewEdit:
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
) -> Response:
    """Undo the job's last review write: every fix it changed goes back to what its
    ReviewEdit's `before` recorded, the HTML is rendered again, and the undo is a write
    of its own (counted, and recorded as "undo" ReviewEdits). Only from a page drawn
    after that write (`version` must be the job's): Undo means "what I just did", never
    something another tab did since."""
    from readablestem.web.routes.split import review_url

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
        return RedirectResponse(review_url(exc.job_id), status_code=303)
    except _NothingToUndo as exc:
        flash(request, "There is nothing to undo here.")
        return RedirectResponse(review_url(exc.job_id), status_code=303)
    log_event(logger, "review_undo", job_id=job_id, changed=len(changes))
    structural = [c for c in changes if isinstance(c, StructureChange)]
    if len(edits) == 1 and edits[0].action in ITEM_WRITES:
        # Ask the model to read it again, or "Not an equation": back on the item (the choice).
        target = edits[0].element_id
        flash(request, UNDO_ITEM, element_id=target, undo=False, kind="success")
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
        return RedirectResponse(where, status_code=303)
    fixes = [c.fix for c in changes if isinstance(c, ReviewChange)]
    many = len(fixes) > 1
    words = {"it": "They are" if many else "It is", "was": "they were" if many else "it was"}
    message = (UNDO_PENDING if any(f.pending for f in fixes) else UNDO_BACK).format(**words)
    keys = {f.group_key for f in fixes}
    target = flashed = None  # several items: a stored bulk accept (an action since removed)
    if len(fixes) == 1:
        target = flashed = fixes[0].element_id
    elif len(keys) == 1 and None not in keys:
        target = str(next(iter(keys)))
        flashed = CARD_FLASH + target
    flash(request, message, element_id=flashed, kind="success")
    return RedirectResponse(review_url(owned_id, item=target), status_code=303)


class _NothingToUndo(Exception):
    """The last write cannot be undone; carries the owned job row's id for the redirect."""

    def __init__(self, job_id: str) -> None:
        super().__init__("nothing to undo")
        self.job_id = job_id

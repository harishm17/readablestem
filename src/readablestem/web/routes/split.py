"""The review screen: the page with the fixes marked on it, and one decision at a time.

`GET /jobs/{id}/review` shows, side by side on a wide screen (stacked on a phone, the
decision first):

- the decision at hand ("Decision 1 of 3"), with what to look at: for an equation the
  PDF and the proposal at the same scale, the differing symbol outlined in both and the
  difference as a short table (`web.compare`); for a figure its image and the alt text
  field; for a table its image and the table as the student would get it, with what can
  be changed (`web.table_card`, `templates/_table_card.html`; after a change to a table
  the reviewer stays on it); for repeated headings, and for places of the page with the
  same doubt and the same answer, one card for the whole group. Accept,
  Save changes and Reject post to the same route as the list view (`routes/review.py`),
  which redirects to the next decision still open (`?item=<key>`), where the decision's
  heading takes focus and says what just changed;
- the optional items (accepted automatically with a note), folded;
- the page the decision is on, as a picture rendered on demand from the upload
  (`web.page_images`), with every fix on it marked: a numbered box per decision still
  open, a quieter "Note" box per optional item, and the accepted ones only on request
  ("Show accepted"). Each mark is a link to its item.

Everything is a link or a form, so it works without JavaScript (`static/app.js` only
adds keyboard shortcuts, scrolls the page picture to the item, makes "Save changes" the main
button once a field is changed and keeps a draft of what is typed in this browser tab;
htmx checks LaTeX while it is typed, `live_check`). Every form carries the review
version its page was drawn at, so a form from an out-of-date tab is refused, not applied
(`routes/review.py`). The full list of every item is still at `/jobs/{id}/review/list`.

Mark positions come from a stylesheet made per page (`/jobs/{id}/review/marks.css?page=N`:
element ids and percentages only), because the CSP allows no inline styles. The screen links
the stylesheet of the page it shows; an `ETag` made from what the page's marks are made of
lets the browser keep it (`PageMarks`).
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, field
from typing import Annotated, Any
from urllib.parse import quote, urlencode

from fastapi import APIRouter, Form, Request
from fastapi.responses import RedirectResponse, Response
from markupsafe import Markup
from pydantic import TypeAdapter
from sqlalchemy import select

from readablestem.core import triage, uid
from readablestem.core.triage import asks_check, tier_reasons, unchecked_under_line
from readablestem.core.types import (
    INLINE_MARKER_RE,
    DocumentResult,
    Element,
    Fix,
    Kind,
    Status,
)
from readablestem.pipeline import checked_words, table_math
from readablestem.pipeline.notices import OPTION_LABELS_REASON
from readablestem.pipeline.validate import ALT_MAX_CHARS
from readablestem.web import (
    bulk_accept,
    documents,
    events,
    inventory,
    marks,
    notation,
    notice_places,
    outcome,
    page_edits,
    page_images,
    queue,
    strings,
)
from readablestem.web.assets import asked_for
from readablestem.web.compare import (
    COMPARE_PX_PER_PT,
    FIGURE_REGION_ZOOM,
    HEADING_REGION_ZOOM,
    TABLE_REGION_ZOOM,
    WORDS,
    CompareGeometry,
    EquationCompare,
    Suggestion,
    compare_equation,
    compare_geometry,
    context_clip,
    is_omitted_writing,
    region_clip,
    region_pixels,
    suggest_fix,
)
from readablestem.web.db import Blob, session_scope, upload_of, utcnow
from readablestem.web.deps import (
    ELEMENT_ID,
    CsrfFailed,
    CurrentUser,
    PageError,
    UserDep,
    conversions_closed,
    csrf_valid,
    current_user,
    get_ctx,
    pop_flash,
    render,
)
from readablestem.web.edit_check import EditCheck, check_equation_edit
from readablestem.web.listen import speakable
from readablestem.web.logsafe import log_event
from readablestem.web.mathml import try_sanitize_mathml
from readablestem.web.messages import KIND_LABELS, explain_check, explain_notice
from readablestem.web.page_cut import page_marker
from readablestem.web.page_edits import (
    HEADING_CODE,
    HEADING_TOO_LONG,
    MAX_HEADING_CHARS,
    friendly_text,
)
from readablestem.web.reading_chips import (
    Chip,
    Chips,
    DoubtNote,
    OtherReading,
    chips_for,
    doubts_of,
    layer_notes,
    one_doubt,
    other_reading_for,
    slip_notes,
)
from readablestem.web.review import (
    GROUP_KINDS,
    MAX_LATEX_CHARS,
    NOT_CONVERTED,
    TEXT_FIX_KINDS,
    FieldError,
    ReviewInvalid,
    clean_tables,
    field_id,
    heading_levels_that_fit,
    heading_places,
    is_kept_image,
    is_same_group_key,
    item_labels,
    item_numbers,
)
from readablestem.web.routes.edits import region_crop_pixels
from readablestem.web.routes.jobs import NOT_FOUND, element_ref, job_access, require_done
from readablestem.web.routes.review import (
    GROUP_FLASH,
    HEADING_GROUP_FLASH,
    CheckView,
    HeadingGroupView,
    Loaded,
    PageGroupView,
    ReviewItem,
    SameGroupView,
    _heading_group,
    _item,
    _load_result,
    _load_versioned,
    _preview,
    by_decider,
    decider_names,
    page_group_view,
    same_group_view,
    stale_notice,
    status_words,
    times_phrase,
    undo_offer,
    why_asked,
)
from readablestem.web.shares import REVIEW
from readablestem.web.speech_diff import SpokenDiff, spoken_diff
from readablestem.web.views import last_decision

logger = logging.getLogger(__name__)
router = APIRouter()

IMAGE_HEADERS = {"Cache-Control": "private, no-store"}
# A notice about text, as the `note` of an address: "link_text_unclear:p3-e4".
NOTE_KEY = re.compile(r"^[a-z_]{1,40}:[A-Za-z0-9_-]{1,64}$")
EXCERPT_CHARS = 400  # of a paragraph a notice is about, shown in its panel
# Elements with words of their own that the page tools can change (T3-5).
TEXT_KINDS = frozenset({Kind.PARAGRAPH, Kind.LIST_ITEM, Kind.HEADING})
IMAGE_ONLY = "This can only be compared with the page picture."
NO_TEXT_ROUTES = frozenset({"vision_page", "nothing"})  # where a page's content comes from
MAX_EVIDENCE_CHARS = 300  # of a sentence shown as evidence
SENTENCE_END = re.compile(r"(?<=[.!?])\s+")
FIGURE_NUMBER = re.compile(r"\s*(?:figure|fig\.?)\s*(\d+(?:\.\d+)?)", re.IGNORECASE)
SAID_HERE = "\ue000"  # stands for the equation in hand while a paragraph is cut into sentences
LINES_BOTH = "Choose both lines, or leave both empty and give the four edges."
LINE_CHARS = 80  # of a line, in that list
MARK_WORDS_CHARS = 60  # of a block's first words, in the page's notes
MAX_STEPS = 12  # decisions shown as numbered steps; more become a progress bar
# The kinds the review screen shows (marks, optional items, items): its groups.
REVIEW_KINDS = frozenset(GROUP_KINDS)

# Short notes for the folded list of optional items (the card itself has the full
# sentence from web.messages). Codes without one use the full sentence.
SHORT_NOTES = {
    "style_cosmetic": "A letter's style differs slightly; the meaning is the same.",
    "speech_failed": "No spoken version could be made.",
    "speech_empty": "No spoken version could be made.",
    "heading.weak_evidence": "Only weak signs that this is a heading.",
    "heading.level_repaired": "Its level was adjusted to fit the outline.",
    "heading.all_caps": "All capitals: possibly a label, not a heading.",
    "heading.very_short": "Very short: possibly a label, not a heading.",
    "heading.list_like": "Starts like a list item.",
    "too_long": "The alt text is long.",
    "redundant_prefix": "The alt text starts with words like “image of”.",
}

# --------------------------------------------------------------------------- view model


@dataclass
class Box:
    """One mark on the page picture: a link to its item."""

    element_id: str
    href: str
    tag: str  # what the mark shows: the decision number, "Note" or "✓"
    name: str  # the rest of the link's accessible name (after the tag)
    # "required", "repeat" (a group's heading on another page than the one its decision
    # counts on), "optional" or "accepted"
    tier: str
    current: bool = False
    shared: bool = False  # another mark's frame is on the same spot (`marks.same_spot`)


@dataclass
class PageLink:
    number: int  # 1-based
    href: str
    to_decide: int
    current: bool
    omitted: bool = False


@dataclass
class PageSlip:
    """One slip note of the reader on a block of the page, with the block it is on."""

    text: str
    label: str  # "Paragraph", "Heading", "Table"
    preview: str = ""  # the block's first words, where it has any
    href: str | None = None  # the block's panel, when it has one


@dataclass
class PageView:
    number: int  # 1-based
    count: int
    marker: int  # the page's number in the student page (`page_cut.page_marker`)
    image_url: str
    width: float | None  # points; None when unknown (no marks then)
    height: float | None
    boxes: list[Box]
    prev_href: str | None
    next_href: str | None
    accepted_href: str  # toggles "Show accepted"
    omitted: bool = False  # left out of the student file and of the review (T3-16)
    # What the page reader told the reviewer about this page (`DocumentResult.reader_notes`),
    # and every slip note on its blocks (`web.reading_chips.slip_notes`), with or without a
    # panel: neither is in the student's page.
    reader_notes: list[str] = field(default_factory=list)
    slips: list[PageSlip] = field(default_factory=list)
    # The tool's own notes of kind "layer" on its blocks (`web.reading_chips.layer_notes`).
    layers: list[PageSlip] = field(default_factory=list)

    @property
    def placed(self) -> bool:
        return self.width is not None and self.height is not None

    @property
    def tiers(self) -> set[str]:
        """The kinds of mark on the page (the legend lists only these)."""
        return {b.tier for b in self.boxes}


@dataclass
class TextLine:
    """One line of the page's text in the page tools: a paragraph, a list item or a
    heading, by its first words (document content, for the owner's page only)."""

    element_id: str
    label: str  # "Paragraph", "List item", "Heading, level 2"
    preview: str
    href: str
    current: bool = False
    left_out: bool = False  # left out of the student file: listed to put back, not to change


@dataclass
class TextEditor:
    """The open text of the page tools: change its words, or make it a heading."""

    element_id: str
    label: str
    text: str  # in the box: an inline equation as "[equation 3]"
    code: bool = False  # program code: line breaks and indentation are kept
    heading_level: int | None = None  # it is a heading now, at this level
    can_make_heading: bool = False
    why_not: str = ""  # why it cannot be made a heading
    levels: int = 6  # levels 1 to this fit after the heading before it
    level: str = "2"
    item_href: str | None = None  # a heading's own panel (its level, bold text)
    role: str | None = None  # "aside" or "quote" when it is one now
    can_set_role: bool = False  # a plain paragraph: it can be a sidebar or a quotation
    can_leave_out: bool = False  # a paragraph or list item nothing else points at
    leave_out_why_not: str = ""  # why a paragraph or list item cannot be left out
    can_split: bool = False  # a paragraph or list item that can be cut into several
    split_why_not: str = ""  # why it cannot
    lines: str = ""  # its words with a break before each later option label found, or as typed
    # "text", "level", "role", "leave_out", "split" -> message
    errors: dict[str, str] = field(default_factory=dict)


@dataclass
class AddTool:
    """ "Add something the tool missed" (T3-5): step 1 describes the region of the page, step
    2 shows it cut out, with what the kind needs (alt text; or the note that a model reads
    an equation) and the button that adds it."""

    kind: str = ""  # "picture" or "equation" once chosen
    values: dict[str, str] = field(default_factory=dict)  # left, top, right, bottom, alt
    preview_url: str | None = None  # step 2: the region as it would be cut
    preview_size: tuple[int, int] | None = None  # its size in pixels (width, height)
    errors: dict[str, str] = field(default_factory=dict)  # "region", "addalt", "add"
    change_href: str | None = None  # back to step 1 with the same numbers
    open: bool = False
    # The region by lines: the page's lines in reading order (the options of "Starts after
    # line" and "Ends before line") and the two chosen ("top"/"bottom" or an element id).
    lines: list[TextLine] = field(default_factory=list)
    after: str = ""
    before: str = ""

    @property
    def confirming(self) -> bool:
        return self.preview_url is not None


@dataclass
class PageTools:
    """What can be changed on the page shown (T3-5, T3-16): the page tools under the
    optional items. Content-free except for what the owner's own page holds."""

    number: int  # 1-based
    omitted: bool  # the page is left out of the student file and of the review
    blank: bool  # the page looks blank (a page type says so, or nothing was found on it)
    only_page: bool  # the last page left: it cannot be left out
    opens: bool = False  # the tools are shown open (something was just done or refused)
    error: str = ""
    lines: list[TextLine] = field(default_factory=list)
    editor: TextEditor | None = None
    add: AddTool = field(default_factory=AddTool)


@dataclass
class StepLink:
    """One decision in the progress row: its number, state and a link to it."""

    number: int
    href: str
    done: bool
    current: bool


@dataclass
class OptionalLine:
    """One item in a folded list ("Optional items", "Your decisions"), named by what it
    is as well as its number (UX review MF15)."""

    label: str  # "Equation 7, page 3"
    note: str  # the note, or what the reviewer decided
    href: str
    what: str = ""  # a heading's text, the start of the alt text
    mathml: Markup | None = None  # an equation, small


@dataclass(frozen=True)
class ReadyView:
    """The review screen's finish line (no decision open): what the job page says."""

    sentence: str  # what remains, or what was not converted ("" when nothing does)
    students: str  # what the student page says about it (`checked_words.review_sentence`)
    changes: str  # what would change that, when nobody has reviewed anything yet
    differs: list[OptionalLine]  # kept although a check found that they differ
    shareable: bool  # the file can go to students (not a job that stopped early)


@dataclass
class NoticeCard:
    """A notice about text, shown in the decision's place (T3-7): which link or line it is
    about and the words around it (document content, for the owner's page only)."""

    sentence: str
    lead: str  # "The link text"
    names: tuple[str, ...]
    excerpt: str  # the paragraph's own words ("" when there is none)
    page: int  # 1-based
    element_id: str
    change_href: str | None  # the page tools, with this paragraph open to change
    others: int = 0  # more notices on the same paragraph


@dataclass
class Reading:
    """One reading of an equation, as speech and as LaTeX."""

    who: str  # "The student page", "The other reading"
    speech: str
    latex: str


@dataclass
class Evidence:
    """What a card rests on, in words, for a reviewer who cannot see the page picture (WS19.7).
    Document content, shown where the card's own text layer is."""

    sentence: str = ""  # an equation: the sentence around it, the proposal read aloud in its place
    readings: list[Reading] = field(default_factory=list)  # two readings that disagree
    reference: str = ""  # a figure: the sentence that refers to it
    image_only: bool = False  # the only evidence is the picture of the page


@dataclass
class Panel:
    """The decision (or item) shown on the right."""

    mode: str  # "decision", "item" (an optional item or accepted item) or "done"
    title: str
    question: str = ""  # what the person is asked, in the card's heading after `title`
    # An equation whose reading cannot stand and has no repair to offer: the LaTeX is open and the
    # other choices are in view, as there is no answer to agree with.
    broken: bool = False
    subtitle: str = ""
    status: str = ""  # in words; the pill's colour only repeats it
    status_class: str = ""
    item: ReviewItem | None = None
    same: SameGroupView | None = None  # places of a page with one doubt and one answer
    group: HeadingGroupView | None = None
    pages: PageGroupView | None = None  # pages (or handwriting) kept as pictures
    why: str | None = None
    checks: list[CheckView] = field(default_factory=list)
    reason_code: str | None = None
    compare: EquationCompare | None = None
    compare_size: tuple[float, float] | None = None  # crop size in CSS px (aspect ratio)
    evidence: Evidence | None = None  # an equation or a figure, in words
    # The proposal's reading and the PDF text's, the symbols that differ marked; only
    # when the checks found a difference (`web.speech_diff`).
    spoken: SpokenDiff | None = None
    # A decision whose proposal changes the meaning: the fix comes first (the suggested
    # one-click fix, else the edit box, open), and Accept is the secondary "Keep it as it is".
    changes_meaning: bool = False
    suggestion: Suggestion | None = None
    # The other readings of a symbol the reader was unsure of, as one-click choices
    # (`web.reading_chips`); None when there are none, so nothing changes without them.
    chips: Chips | None = None
    # The other reading of an equation (the crop's or the page reader's, whichever is not the
    # proposal) beside the proposal (`web.reading_chips.other_reading_for`); None without it.
    other: OtherReading | None = None
    # What the reader said it was unsure how to write about this block, which the student's
    # page does not carry (`web.reading_chips.slip_notes`).
    slips: list[str] = field(default_factory=list)
    # What the check against the page's own text noted on the block, which the student's page
    # does not carry (`web.reading_chips.layer_notes`).
    layers: list[str] = field(default_factory=list)
    # What it was unsure of in the block, with the other reading (`web.reading_chips.doubts_of`).
    doubts: list[str] = field(default_factory=list)
    # A line put back from the PDF's own text can go again with one click (the page tools'
    # "Leave it out"): a page number or a slide's footer is often such a line.
    leave_out: bool = False
    # An item asked about for one doubt (`SplitBuilder._ask_the_doubt`): the other readings, each a
    # button beside the one that keeps what the student page has.
    instead: list[Chip] = field(default_factory=list)
    also_shown: str = ""  # the picture holds other items too (`SplitBuilder.also_shown`)
    region_url: str | None = None  # the item with the page around it
    region_alt: str = ""
    region_size: tuple[int, int] | None = None  # its size in pixels (width, height), about
    # Text read from a picture of a page: the page tools with this paragraph open to change.
    change_href: str | None = None
    # Answer options run together (`text.option_labels`) in a block that can be split: its
    # words with a break before each later option label (`page_edits.proposed_lines`), which
    # the card's own "Split into one part per option" posts to the page tools' split.
    split_lines: str = ""
    split_shown: list[str] = field(default_factory=list)  # the parts, as students get them
    show_on_page: str | None = None
    prev_href: str | None = None
    prev_label: str = ""
    next_href: str | None = None
    next_label: str = ""
    decision_key: str | None = None
    confidence: str = ""
    ready: ReadyView | None = None  # mode "done": the finish line
    group_pages: list[PageLink] = field(default_factory=list)
    # A decided heading group: what was decided, and which of the two choices would
    # change something if made again for all of them ("Change all 11").
    group_state: str = ""
    redo_keep: bool = False
    redo_bold: bool = False
    back_href: str | None = None  # an item outside the queue: back to the decision at hand
    back_label: str = ""
    # A decided table (the reviewer stays on it after each change): the next decision
    # still open, to go on when done with it.
    continue_href: str | None = None
    continue_label: str = ""
    notice: NoticeCard | None = None  # mode "notice": a notice about text
    # Tables that wait with nothing wrong found in them, when there are several (T3-11):
    # "Accept all N clean tables".
    clean_tables: int = 0


def review_url(
    job_id: str,
    *,
    item: str | None = None,
    page: int | None = None,
    accepted: bool = False,
    anchor: str | None = None,
    tools: bool = False,
    change: str | None = None,
    note: str | None = None,
    page_mode: bool = False,
) -> str:
    query = {}
    if item:
        query["item"] = item
    if note:
        query["note"] = note
    if change:  # the page tools, with this paragraph open to change (T3-5)
        query["change"] = change
    if page:
        query["page"] = str(page)
    if accepted:
        query["accepted"] = "1"
    if tools:  # the page tools open (T3-5, T3-16)
        query["tools"] = "1"
    if page_mode:  # the page's tools first, no decision (WS19.6)
        query["mode"] = "page"
    url = f"/jobs/{job_id}/review"
    if query:
        url += "?" + urlencode(query)
    return url + (f"#{anchor}" if anchor else "")


def _label(fix: Fix, labels: dict[str, str]) -> str:
    """The item's name (`web.review.item_labels`)."""
    return labels.get(fix.element_id) or KIND_LABELS.get(fix.kind, fix.kind.value.title())


def _page_count(stored: int, result: DocumentResult) -> int:
    """The pages of the document: what the job row says, or the result (an older one) shows."""
    pages = [stored, result.stats.pages, *(e.page + 1 for e in result.elements)]
    return max(1, *pages)


def _owned_page_count(request: Request, job_id: str, user: CurrentUser) -> int:
    """The job's page count, without loading its upload; 404 for someone else's job, a
    deleted one or one past its retention time (`job_access`)."""
    with session_scope(get_ctx(request).factory) as session:
        job = job_access(session, job_id, user, REVIEW)
        require_done(job)
        return job.page_count


def _upload(request: Request, job_id: str, user: CurrentUser) -> bytes:
    """The job's own upload (404 as `_owned_page_count`). Loaded only while a render slot is
    held (`page_images.render_slot`), so waiting requests hold no copy of it."""
    with session_scope(get_ctx(request).factory) as session:
        job = job_access(session, job_id, user, REVIEW)
        require_done(job)
        pdf = upload_of(session, job.id)
    if pdf is None:
        raise PageError(404, *NOT_FOUND)
    return pdf


def _upload_ref(request: Request, job_id: str, user: CurrentUser) -> tuple[str, str]:
    """(job id, id of the job's upload row) after the same access check as `_upload`, without
    loading the PDF: what a picture is kept under (`page_images.render_region`, `cache_as`)."""
    with session_scope(get_ctx(request).factory) as session:
        job = job_access(session, job_id, user, REVIEW)
        require_done(job)
        upload_id = session.scalar(
            select(Blob.id).where(Blob.job_id == job.id, Blob.kind == "upload")
        )
    if upload_id is None:
        raise PageError(404, *NOT_FOUND)
    return job_id, upload_id


SIZES = TypeAdapter(dict[int, tuple[float, float]])


def resolve_page_sizes(
    request: Request,
    job_id: str,
    user: CurrentUser,
    result: DocumentResult,
    *,
    slot_held: bool = False,
) -> dict[int, tuple[float, float]]:
    """The result's page sizes. A result stored before it recorded them gets the PDF's
    own (one child process) and keeps them: they are stored in the job's result the
    first time, so the next view, its marks.css and its images start no child for them.
    Empty when neither is available (no slot free, the child failed): the page is then
    shown without marks. `slot_held`: the caller already holds a render slot."""
    if result.page_sizes:
        return result.page_sizes
    try:
        if slot_held:
            sizes = page_images.page_sizes(_upload(request, job_id, user))
        else:
            with page_images.render_slot(user.id):
                sizes = page_images.page_sizes(_upload(request, job_id, user))
    except page_images.RenderFailed as exc:
        log_event(logger, "page_sizes_failed", job_id=job_id, code=exc.code)
        return {}
    _store_page_sizes(request, job_id, user, sizes)
    result.page_sizes = sizes
    return sizes


def _store_page_sizes(
    request: Request, job_id: str, user: CurrentUser, sizes: dict[int, tuple[float, float]]
) -> None:
    """Add the page sizes to a stored result that has none (only that key changes, so
    a result stored before still loads as it did, with its sizes now)."""
    with session_scope(get_ctx(request).factory) as session:
        job = job_access(session, job_id, user, REVIEW, lock=True)
        data = dict(job.result_json or {})
        if data.get("page_sizes"):
            return  # stored meanwhile by another request
        data["page_sizes"] = SIZES.dump_python(sizes, mode="json")
        job.result_json = data
    log_event(logger, "page_sizes_stored", job_id=job_id, pages=len(sizes))


def _tier(fix: Fix) -> str:
    if fix.pending:
        return "required"
    if fix.optional_note:
        return "optional"
    return "accepted"


def _first_note(fix: Fix, compare: EquationCompare | None = None) -> str:
    for check in fix.failed_checks:
        code = check.code or check.name
        if (
            code == "style_cosmetic"
            and compare is not None
            and compare.unseen
            and not any(row.what == "Style" for row in compare.rows)
        ):
            # Not a difference: a style the PDF's text cannot carry (web.compare).
            shown = ", ".join(compare.unseen)
            return f"The student page has a {shown}, a style the PDF's text cannot show."
        if code in SHORT_NOTES:
            return SHORT_NOTES[code]
        return explain_check(check, fix=fix).text
    return "Accepted with a note."


def _first_lower(words: str) -> str:
    """`words` to run on in a sentence: its first letter lower case, a person's name kept."""
    return words[:1].lower() + words[1:]


def _why(
    fix: Fix, compare: EquationCompare | None, scans_offered: bool = False, not_read: bool = False
) -> str | None:
    """The one sentence that says what to look at: the difference found, else `why_asked`."""
    if compare is not None and compare.summary:
        return compare.summary
    return why_asked(fix, scans_offered, not_read)


class SplitBuilder:
    """Everything the split view shows, from one load of the result."""

    def __init__(
        self,
        request: Request,
        job_id: str,
        user: CurrentUser,
        *,
        show_accepted: bool,
        loaded: Loaded | None = None,
    ) -> None:
        self.request = request
        self.user = user
        # `loaded`: a caller that already read the job (`review_screen`) hands it over, so
        # the result is parsed and summed up once for the screen, not twice.
        self.view, self.result, self.crop_ids, self.version = loaded or _load_versioned(
            request, job_id, user
        )
        self.job_id = self.view.id
        self.show_accepted = show_accepted
        self.page_mode = False  # set by `split_page`: "Fix something on a page"
        self.elements = {e.id: e for e in self.result.elements}
        self.numbers = item_numbers(self.result)
        self.labels = item_labels(self.result)
        self.places = heading_places(self.result)
        self.queue = queue.decisions(self.result)
        self.sizes = resolve_page_sizes(request, job_id, user, self.result)
        settings = get_ctx(request).settings
        self.scans_offered = settings.feature_image_pages
        self.abstain_confidence = settings.abstain_confidence
        self.not_read = outcome.not_read_pages(self.result)
        self.page_count = _page_count(self.view.page_count, self.result)
        self.omitted = set(self.result.omitted_pages)
        self.items: dict[str, ReviewItem] = {}  # the ones whose card is on the page (`item`)
        # A source's items are not read again from a picture (`review._own_equation`).
        self.tied = (
            table_math.tied_ids(self.result.elements) if self.result.origin == "pdf" else None
        )
        self.first_fix: dict[str, Fix] = {}
        for fix in self.result.fixes:
            self.first_fix.setdefault(fix.element_id, fix)
        # Who decided what, read once and only when a reviewer decided something.
        self._deciders: dict[str, str] | None = None
        # Notices with their names and places (T3-7), those the optional items list.
        self.notes = [
            p
            for p in notice_places.places(self.result, self.labels)
            if notice_places.shown_in_review(p, self.first_fix)
        ]

    # ------------------------------------------------------------------ helpers

    def region_size(self, element: Element, kind: Kind) -> tuple[int, int] | None:
        """About how big the region picture of this item is, in pixels, so its place is kept
        while it loads (`compare.region_pixels`)."""
        return region_pixels(
            element,
            kind,
            self.sizes.get(element.page),
            max_side_px=page_images.REGION_MAX_SIDE_PX,
        )

    def _not_read(self, element: Element | None) -> bool:
        return element is not None and element.page in self.not_read

    def item(self, fix: Fix) -> ReviewItem:
        if fix.element_id not in self.items:
            self.items[fix.element_id] = _item(
                fix,
                self.elements.get(fix.element_id),
                self.numbers.get(fix.element_id, 0),
                self.job_id,
                self.crop_ids,
                self.places.get(fix.element_id),
                self.labels.get(fix.element_id),
                tied=self.tied,
                not_read=self.not_read,
            )
            self.items[fix.element_id].status_label = self.state_words(fix)
        return self.items[fix.element_id]

    def state_words(self, fix: Fix) -> str:
        """The item's state in words, whoever decided it named: what a mark, a line or a title
        says of an item, without the card (`item`) it does not show."""
        words = status_words(fix, self.elements.get(fix.element_id))
        if not fix.decided_by_reviewer:
            return words
        if self._deciders is None:
            self._deciders = decider_names(
                self.request,
                self.job_id,
                self.user,
                {f.element_id for f in self.result.fixes if f.decided_by_reviewer},
            )
        return by_decider(words, self._deciders.get(fix.element_id))

    def url(
        self, *, item: str | None = None, page: int | None = None, anchor: str | None = None
    ) -> str:
        return review_url(
            self.job_id,
            item=item,
            page=page,
            accepted=self.show_accepted,
            anchor=anchor,
            page_mode=self.page_mode and item is None,
        )

    @property
    def page_anchor(self) -> str:
        """Where a link to another page lands: the page picture, or in page mode the page's
        tools, which are the first panel."""
        return "decision-title" if self.page_mode else "page-view"

    def page_of(self, fix: Fix) -> int | None:
        page = queue.page_of(fix, self.elements)
        return None if page is None else page + 1

    def decision_url(self, decision: queue.Decision) -> str:
        return self.url(item=decision.key, anchor="decision-title")

    # ------------------------------------------------------------------ selection

    def select(self, key: str) -> tuple[queue.Decision | None, Fix | None]:
        """The decision named by `key`, or an item outside the queue (an optional item or
        an accepted item), or the first decision still open. Both for one of the places a
        decision lists, named by its own id: it is opened alone. `key` may be an element's
        stable id (`core.uid`); one that names nothing is not looked for by place."""
        if key and uid.is_uid(key):
            key = uid.assign(self.result).resolve(key) or ""
        if key and ELEMENT_ID.match(key):
            decision = queue.find(self.queue, key)
            fix = self.result.fix_for(key)
            if decision is not None:
                return decision, fix if decision.is_same_group else None
            if fix is not None and fix.kind in REVIEW_KINDS:
                return None, fix
        return queue.first_open(self.queue), None

    # ------------------------------------------------------------------ notices (T3-7)

    def place_href(self, place: notice_places.Place) -> str:
        return f"/jobs/{self.job_id}/review?{place.query}#{place.anchor}"

    def note(self, key: str) -> notice_places.Place | None:
        """The notice about text that `key` ("link_text_unclear:p3-e4") names, if it is
        still one."""
        if not key or not NOTE_KEY.match(key):
            return None
        return next((p for p in self.notes if p.key == key), None)

    def notice_panel(self, place: notice_places.Place) -> Panel:
        element = self.elements.get(place.notice.element_id or "")
        text = notice_places.readable(element.text or "") if element is not None else ""
        if len(text) > EXCERPT_CHARS:
            text = text[:EXCERPT_CHARS].rsplit(" ", 1)[0] + "…"
        page = (place.notice.page or 0) + 1
        change = None
        if element is not None and element.kind in TEXT_KINDS:
            change = review_url(
                self.job_id, page=page, anchor="page-tools-summary", tools=True, change=element.id
            )
        card = NoticeCard(
            sentence=explain_notice(place.notice).text,
            lead=place.lead,
            names=place.names,
            excerpt=text,
            page=page,
            element_id=element.id if element is not None else "",
            change_href=change,
            others=sum(
                1
                for p in self.notes
                if p is not place and p.notice.element_id == place.notice.element_id
            ),
        )
        panel = Panel(
            mode="notice",
            title="A note about this page",
            subtitle=f"Page {page}",
            status=strings.OPTIONAL_ITEM,
            status_class="pill-optional",
            notice=card,
            why=card.sentence,
        )
        current = queue.first_open(self.queue)
        if current is not None:
            panel.back_href = self.decision_url(current)
            panel.back_label = f"Back to decision {current.number}"
        panel.show_on_page = self.url(page=page, anchor=f"box-{card.element_id}")
        return panel

    def notice_lines(self, page: int | None = None) -> list[OptionalLine]:
        """The notices listed with the optional items: which link or line, and where."""
        found = [p for p in self.notes if page is None or p.notice.page == page - 1]
        rows = notice_places.rows(self.job_id, found, self.url())
        return [OptionalLine(r.label, r.sentence, r.href, r.what) for r in rows]

    # ------------------------------------------------------------------ panel

    def ready(self) -> ReadyView:
        """The finish line once no decision is open, in the job's state (`web.states`), as
        the job page says it: "Converted", or "Partly converted" with what was not."""
        from readablestem.pipeline import checked
        from readablestem.web import states

        with session_scope(get_ctx(self.request).factory) as session:
            job = job_access(session, self.job_id, self.user, REVIEW)
            when = last_decision(session, job)
            facts = states.Facts.of(job)
        summary = checked.of_result(self.result, reviewed_on=when)
        state = states.state_of(facts, states.counts_of(summary))
        differs = [
            f
            for unit in triage.units(self.result.fixes)
            if triage.action_of(unit) == triage.ACCEPTED_FAILING
            for f in unit
        ]
        look = not summary.reviewed and bool(triage.review_load(self.result.fixes).notes)
        # "Converted" says it all; the others say what remains.
        return ReadyView(
            sentence="" if state.key == "ready" else state.message,
            students=checked_words.review_sentence(summary),
            changes="Answer an optional item below to change that." if look else "",
            differs=[
                self._line(f, "", self.url(item=f.element_id, anchor="decision-title"))
                for f in differs
            ],
            shareable=state.shareable,
        )

    def panel(self, decision: queue.Decision | None, fix: Fix | None) -> Panel:
        total = len(self.queue)
        if decision is None and fix is None:
            ready = self.ready()
            title = "All decisions made" if total else "Nothing needs your decision"
            return Panel(mode="done", title=title, ready=ready)
        if decision is not None:
            lead = decision.lead
            panel = Panel(
                mode="decision",
                title=f"Decision {decision.number} of {total}",
                decision_key=decision.key,
            )
            if decision.open:
                panel.status, panel.status_class = "Needs your decision", "pill-required"
            else:
                states = {self.state_words(f) for f in decision.fixes}
                said = ", ".join(_first_lower(s) for s in sorted(states))
                panel.status = f"Decided: {said[:1].upper()}{said[1:]}"
                if any(f.element_id in self.view.carried_ids for f in decision.fixes):
                    panel.status += ", carried over from the earlier version"
                panel.status_class = "pill-done"
            before = queue.previous(self.queue, decision)
            after = queue.following(self.queue, decision)
            if before is not None:
                panel.prev_href, panel.prev_label = (
                    self.decision_url(before),
                    f"Decision {before.number}",
                )
            if after is not None:
                panel.next_href, panel.next_label = (
                    self.decision_url(after),
                    f"Decision {after.number}",
                )
            if decision.is_group:
                self._group_panel(panel, decision)
                return panel
            if decision.is_page_group:
                self._page_group_panel(panel, decision)
                return panel
            if decision.is_same_group and fix is None:
                self._same_group_panel(panel, decision)
                return panel
            if fix is not None:  # one of the places the decision lists, on its own
                panel.back_href = self.decision_url(decision)
                panel.back_label = f"Back to all {len(decision.fixes)} places"
            fix = fix or lead
        else:
            assert fix is not None
            tier = _tier(fix)
            panel = Panel(
                mode="item",
                title=strings.OPTIONAL_ITEM if tier == "optional" else self.state_words(fix),
            )
            panel.status = "Accepted, with a note" if tier == "optional" else self.state_words(fix)
            panel.status_class = "pill-optional" if tier == "optional" else "pill-done"
            current = queue.first_open(self.queue)
            if current is not None:
                panel.back_href = self.decision_url(current)
                panel.back_label = f"Back to decision {current.number}"
        self._fix_panel(panel, fix)
        if fix.kind is Kind.TABLE and decision is not None and decision.open:
            clean = len(clean_tables(self.result))
            panel.clean_tables = clean if clean >= 2 else 0
        if fix.kind is Kind.TABLE and decision is not None and not decision.open:
            onward = queue.next_open(self.queue, decision)
            panel.continue_href = self.decision_url(onward) if onward is not None else self.url()
            panel.continue_label = (
                f"Go on to decision {onward.number}" if onward is not None else "Finish the review"
            )
            panel.question = "Your answer is saved. Is anything still wrong in this table?"
        return panel

    def _fix_panel(self, panel: Panel, fix: Fix) -> None:
        item = self.item(fix)
        element = self.elements.get(fix.element_id)
        page = self.page_of(fix)
        panel.item = item
        where = {
            Kind.EQUATION: "in a sentence"
            if element and element.display == "inline"
            else "on its own line",
        }.get(fix.kind, "")
        panel.question = _question(item)
        # The question names an equation, a figure or a table; a line of text it does not.
        named = fix.kind in (Kind.EQUATION, Kind.FIGURE, Kind.TABLE)
        label = "" if named else item.label
        place = ", ".join(p for p in (label, f"page {page}" if page else "", where) if p)
        panel.subtitle = place[:1].upper() + place[1:]
        panel.confidence = item.confidence_label
        panel.checks = item.checks
        panel.reason_code = fix.reason
        panel.slips = slip_notes(element, fix)
        panel.layers = layer_notes(element)
        doubts = doubts_of(element, fix, chips_for(element, fix))
        panel.doubts = [d.said() for d in doubts]
        panel.leave_out = bool(
            element is not None
            and item.offers_accept
            and {fix.reason, *(c.code for c in fix.failed_checks)} & PUT_BACK_CODES
            and not page_edits.left_out_blocked(self.result, element)
        )
        if panel.leave_out and {c.code for c in fix.failed_checks} == {LINES_ADDED_CODE}:
            item.accept_label = KEEP_IT
            panel.question = "Do students need this text?"
        if page:
            panel.show_on_page = self.url(
                item=fix.element_id, page=page, anchor=f"box-{fix.element_id}"
            )
        size = self.sizes.get(element.page) if element else None
        aside = False
        if fix.kind is Kind.EQUATION and element is not None:
            compare = compare_equation(element, fix)
            panel.compare = compare
            panel.chips = chips_for(element, fix)
            panel.other = other_reading_for(fix)
            if panel.other is not None:
                panel.question = "Which version matches your PDF?"
            # Bold or not is never the question of an item asked about for something else: the
            # table of differences still lists it.
            aside = compare.weight_only and any(asks_check(fix.kind, c) for c in fix.failed_checks)
            if fix.pending and compare.meaning and not aside:
                panel.changes_meaning = True
                panel.suggestion = suggest_fix(element, fix, compare)
            item.mathml = try_sanitize_mathml(
                fix.equation.mathml if fix.equation else None, flag=compare.proposal_marks
            )
            panel.broken = bool(
                fix.pending
                and item.mathml
                and not (item.offers_accept or panel.other or panel.suggestion)
            )
            if panel.broken:
                panel.question = _question(item, broken=True)
            if compare.rows:
                panel.spoken = spoken_diff(item.speech, item.text_layer)
            panel.evidence = self.evidence(fix, element, item, panel)
            clip = context_clip(element, size)
            panel.compare_size = (
                round((clip[2] - clip[0]) * COMPARE_PX_PER_PT, 1),
                round((clip[3] - clip[1]) * COMPARE_PX_PER_PT, 1),
            )
            panel.also_shown = self.also_shown(element)
            panel.region_url = f"/jobs/{self.job_id}/regions/{fix.element_id}.png"
            panel.region_size = self.region_size(element, fix.kind)
            outlined = ", the symbol to look at outlined" if compare.pdf_marks else ""
            panel.region_alt = f"{item.label} in the PDF, with the words around it{outlined}."
        elif fix.kind is Kind.FIGURE and element is not None:
            panel.evidence = self.evidence(fix, element, item, panel)
            panel.also_shown = self.also_shown(element)
            if item.not_enough and item.offers_accept:
                panel.question = "Are the words enough for what students do with this figure?"
                item.accept_label = "Yes, the words are enough"
            if item.omitted_writing:
                # writing the reading left out: shown with the lines round it, to copy
                panel.region_url = f"/jobs/{self.job_id}/regions/{fix.element_id}.png"
                panel.region_size = self.region_size(element, fix.kind)
                panel.region_alt = f"{item.label} in the PDF, outlined, with the lines around it."
        elif fix.kind is Kind.HEADING and element is not None:
            panel.region_url = f"/jobs/{self.job_id}/regions/{fix.element_id}.png"
            panel.region_size = self.region_size(element, fix.kind)
            panel.region_alt = f"{item.label} in the PDF, with the lines around it."
        elif fix.kind in TEXT_FIX_KINDS and element is not None:
            panel.region_url = f"/jobs/{self.job_id}/regions/{fix.element_id}.png"
            panel.region_size = self.region_size(element, fix.kind)
            panel.region_alt = f"{item.label} in the PDF, outlined, with the lines around it."
            if page:
                panel.change_href = review_url(
                    self.job_id,
                    page=page,
                    anchor="page-tools-summary",
                    tools=True,
                    change=element.id,
                )
                if fix.reason == OPTION_LABELS_REASON and not page_edits.split_blocked(
                    self.result, element
                ):
                    panel.split_lines = page_edits.proposed_lines(element)
                    # as students get them: a list item's first part keeps its marker ("b)"),
                    # the later ones start with theirs (`page_edits.split_block`)
                    marker = element.list_marker if element.kind is Kind.LIST_ITEM else None
                    panel.split_shown = [
                        f"{marker} {line}" if marker and not n else line
                        for n, line in enumerate(panel.split_lines.split("\n"))
                    ]
                    if len(panel.split_shown) > 1:
                        own = "list item" if element.kind is Kind.LIST_ITEM else "paragraph"
                        panel.question = f"Should each answer be a {own} of its own?"
        elif fix.kind is Kind.TABLE:
            if element is not None:
                panel.also_shown = self.also_shown(element)
                panel.region_url = f"/jobs/{self.job_id}/regions/{fix.element_id}.png"
                panel.region_size = self.region_size(element, fix.kind)
                panel.region_alt = f"{item.label} in the PDF, outlined, with the lines around it."
            # The card lists every finding itself; the line above it says only why there
            # is no rebuilt table (not once the reviewer gave it one: the grid read from
            # the PDF), or that the model was not sure enough.
            rebuilt = item.table is not None and item.table.in_document
            listed = fix.failed_checks or (item.table and item.table.problems)
            proposed = item.table is not None and item.table.local and not item.table.proposal
            if fix.pending and proposed:
                panel.why = PROPOSED_TABLE
            elif (fix.reason and not rebuilt) or not (fix.reason or listed):
                panel.why = _why(fix, None, self.scans_offered, self._not_read(element))
        if fix.kind is not Kind.TABLE:
            panel.why = _why(
                fix, None if aside else panel.compare, self.scans_offered, self._not_read(element)
            )
        self._ask_the_doubt(panel, fix, doubts)

    def _ask_the_doubt(self, panel: Panel, fix: Fix, doubts: list[DoubtNote]) -> None:
        """An item asked about for one doubt alone: the card's question names the two readings
        and its main button keeps the one on the student page (`reading_chips.one_doubt`).
        With any other reason to look (`triage.tier_reasons`: words missing from the page, a
        confidence under the line) the card asks about the whole item."""
        item = panel.item
        reasons = set(tier_reasons(fix))
        if (
            item is None
            or not item.offers_accept
            or item.edited
            or not reasons
            or not reasons <= DOUBT_CODES
            or unchecked_under_line(fix.kind, fix.checks, fix.confidence, self.abstain_confidence)
            or panel.other
            or panel.suggestion
            or panel.changes_meaning
            or item.findings
        ):
            return
        asked = one_doubt(panel.chips, doubts)
        if asked is None:
            return
        panel.question, item.accept_label = asked
        panel.doubts = []
        if panel.chips is not None:
            panel.instead = panel.chips.groups[0].chips
            panel.chips = None
        # Said by the question; what else is noted on the item stays.
        said = {explain_check(c, fix=fix).text for c in fix.failed_checks if c.code in DOUBT_CODES}
        noted = [c.text for c in panel.checks if c.text not in said]
        panel.why = noted[0] if noted and item.table is None else None
        if item.table is not None:
            item.table.findings = [f for f in item.table.findings if f.text not in said]

    def also_shown(self, element: Element) -> str:
        """A line for a card whose picture holds other items of the page too (their middle is
        inside this one's box), so that nobody takes them for words the student page lost. Not a
        formula in this item's own words or cells."""
        equation = element.kind is Kind.EQUATION
        x0, y0, x1, y1 = element.bbox if equation else region_clip(element, element.kind, None)
        others = [
            other
            for other in self.result.elements
            if other.page == element.page
            and other.id not in (element.id, element.parent_id, *(self.tied or ()))
            and other.parent_id != element.id
            and x0 < (other.bbox[0] + other.bbox[2]) / 2 < x1
            and y0 < (other.bbox[1] + other.bbox[3]) / 2 < y1
        ]
        if not others:
            return ""
        name = self.labels.get(others[0].id) if others[0].kind not in TEXT_FIX_KINDS else None
        if len(others) == 1 and name:
            return f"The picture also shows {name[:1].lower() + name[1:]}, a separate item."
        return "The picture also shows other items of this page. They are not part of this one."

    # ------------------------------------------------------------------ evidence in words

    def _no_text_layer(self, index: int) -> bool:
        """The page's content did not come from a text layer (a scan, handwriting, a page
        kept as a picture): what the page says is only in its picture."""
        return any(t.page == index and t.route in NO_TEXT_ROUTES for t in self.result.page_types)

    def _said(self, element_id: str) -> str:
        """An equation as it is read aloud, for the words around it ("[equation]" when the
        proposal has no reading that is words)."""
        fix = self.first_fix.get(element_id)
        said = speakable(fix.equation.speech if fix is not None and fix.equation else "")
        return said or "[equation]"

    def _plain(self, text: str) -> list[str]:
        """The sentences of a paragraph's text, each inline equation read aloud."""
        spoken = INLINE_MARKER_RE.sub(lambda m: self._said(m.group(1)), text)
        return [x for x in SENTENCE_END.split(" ".join(spoken.split())) if x]

    def evidence(
        self, fix: Fix, element: Element, item: ReviewItem, panel: Panel
    ) -> Evidence | None:
        """What an equation or a figure card rests on, as text: the sentence around an
        equation with its proposal read aloud in place, both readings where two disagree, the
        sentence that refers to a figure; and, where an equation's only evidence is the
        picture of the page, one line that says so (`IMAGE_ONLY`). None when there is no
        reading: a figure card without one shows no "In words" part at all (its picture is
        right there), and the card says the rest already (a figure's caption has its own line,
        an equation's text from the PDF its own)."""
        no_text = self._no_text_layer(element.page)
        ev = Evidence()
        if fix.kind is Kind.EQUATION:
            said = speakable(item.speech)
            if not no_text:
                ev.sentence = self._sentence_around(element, said or "[equation]")
            if fix.equation is not None and panel.other is not None:
                ev.readings = [
                    Reading("The student page", said, fix.equation.latex),
                    Reading("The other reading", speakable(panel.other.speech), panel.other.latex),
                ]
            ev.image_only = no_text or not (ev.sentence or item.text_layer)
        else:
            if not no_text:
                ev.reference = self._reference_to(element)
        return ev if (ev.sentence or ev.readings or ev.reference or ev.image_only) else None

    def _sentence_around(self, element: Element, said: str) -> str:
        """The sentence an inline equation is in, or for one on its own line the sentence
        before it and the one after, with `said` where the equation is."""
        parent = self.elements.get(element.parent_id or "")
        if element.display == "inline" and parent is not None and parent.text:
            text = INLINE_MARKER_RE.sub(
                lambda m: SAID_HERE if m.group(1) == element.id else m.group(0), parent.text
            )
            for sentence in self._plain(text):
                if SAID_HERE in sentence:
                    return sentence.replace(SAID_HERE, said)[:MAX_EVIDENCE_CHARS]
            return ""
        texts = sorted(
            (
                e
                for e in self.result.elements
                if e.page == element.page and e.kind in (Kind.PARAGRAPH, Kind.LIST_ITEM) and e.text
            ),
            key=lambda e: e.order,
        )
        before = [e for e in texts if e.order < element.order]
        after = [e for e in texts if e.order > element.order]
        parts = [
            self._plain(before[-1].text or "")[-1:] if before else [],
            [said],
            self._plain(after[0].text or "")[:1] if after else [],
        ]
        found = " ".join(x for part in parts for x in part)
        return found[:MAX_EVIDENCE_CHARS] if len(parts[0]) + len(parts[2]) else ""

    def _reference_to(self, figure: Element) -> str:
        """The sentence of the text that refers to the figure by its number ("Figure 2"),
        the nearest to it, not the caption's own line. "" when it has no number or no one
        refers to it."""
        numbered = FIGURE_NUMBER.match(figure.caption or "")
        if numbered is None:
            return ""
        number = re.escape(numbered.group(1))
        mention = re.compile(rf"\b(?:figure|fig\.?)\s*{number}(?!\d|\.\d)", re.IGNORECASE)
        near = sorted(
            (
                e
                for e in self.result.elements
                if e.kind in (Kind.PARAGRAPH, Kind.LIST_ITEM)
                and e.text
                and mention.search(e.text)
                and not mention.match(e.text.lstrip())
            ),
            key=lambda e: (e.page != figure.page, abs(e.order - figure.order)),
        )
        for e in near[:1]:
            for sentence in self._plain(e.text or ""):
                if mention.search(sentence):
                    return sentence[:MAX_EVIDENCE_CHARS]
        return ""

    def _group_panel(self, panel: Panel, decision: queue.Decision) -> None:
        # The card asks about the headings still waiting; once none is, it only says so
        # (the group's label and style come from all of them).
        members = list(decision.waiting) or list(decision.fixes)
        for fix in members:
            self.item(fix)
        group = _heading_group(self.result, members, self.items, self.elements, self.places)
        if not decision.open:
            group.members, group.keep = [], 0
            kept = sum(f.status in KEPT for f in decision.fixes)
            bold = sum(f.status is Status.REJECTED for f in decision.fixes)
            panel.group_state = _group_state(kept, bold, len(decision.fixes))
            panel.redo_keep = kept < len(decision.fixes)
            panel.redo_bold = bold < len(decision.fixes)
        panel.group = group
        panel.question = f"Is “{group.text}” a heading?"
        lead = decision.lead
        page = self.page_of(lead)
        panel.subtitle = f"Repeated heading, {times_phrase(len(decision.fixes))}"
        panel.show_on_page = (
            self.url(item=decision.key, page=page, anchor=f"box-{lead.element_id}")
            if page
            else None
        )
        if (lead_element := self.elements.get(lead.element_id)) is not None:
            panel.region_url = f"/jobs/{self.job_id}/regions/{lead.element_id}.png"
            panel.region_size = self.region_size(lead_element, lead.kind)
            where = f" on page {page}" if page else ""
            panel.region_alt = f"The first one{where}, with the lines around it."
        pages = sorted({p for f in decision.fixes if (p := self.page_of(f))})
        panel.group_pages = [
            PageLink(p, self.url(item=decision.key, page=p, anchor="page-view"), 0, False)
            for p in pages
        ]

    def _same_group_panel(self, panel: Panel, decision: queue.Decision) -> None:
        """Places of one page with the same doubt and the same answer: one card that shows
        each of them."""
        for fix in decision.fixes:
            self.item(fix)
        lead = decision.lead
        why = why_asked(lead) if decision.open else None
        same = same_group_view(self.result, decision.key, self.items, self.elements, why)
        panel.same = same
        panel.why = why
        panel.question = "Do these places match the PDF?"
        panel.subtitle = f"{same.kind}, page {same.page}"
        panel.show_on_page = self.url(
            item=decision.key, page=same.page, anchor=f"box-{lead.element_id}"
        )

    def _page_group_panel(self, panel: Panel, decision: queue.Decision) -> None:
        """Pages (or handwriting) kept as pictures: one card for all of them, with the
        first one's image."""
        for fix in decision.fixes:
            self.item(fix)
        group = page_group_view(self.result, list(decision.fixes), self.items)
        panel.pages = group
        panel.question = _page_question(group)
        lead = decision.lead
        page = self.page_of(lead)
        panel.show_on_page = (
            self.url(item=decision.key, page=page, anchor=f"box-{lead.element_id}")
            if page
            else None
        )
        crop = self.item(lead).crop_url
        if crop is not None:
            panel.region_url = crop
            panel.region_size = self.crop_ids.get(lead.element_id)
            name = self.labels.get(lead.element_id, "The first one")
            panel.region_alt = f"{name} as it is in the PDF."
        panel.group_pages = [
            PageLink(p, self.url(item=decision.key, page=p, anchor="page-view"), 0, False)
            for p in group.pages
        ]

    # ------------------------------------------------------------------ page

    def _item_href(self, number: int, fix: Fix, decision_of: dict[str, Any]) -> str:
        """The link to an item's panel on page `number`: its decision while that is open, and
        the place itself when the decision lists several of the page."""
        decision = decision_of.get(fix.element_id)
        own = decision is None or not decision.open or decision.is_same_group
        key = fix.element_id if own else decision.key
        return self.url(item=key, page=number, anchor="decision-title")

    def _page_slips(
        self, number: int, decision_of: dict[str, Any], *, layer: bool = False
    ) -> list[PageSlip]:
        """The slip notes (with `layer`, the layer notes) on the blocks of page `number`, in
        reading order, each with its block: a link to the panel for a block that has one, its
        name for one that has none."""
        found: list[PageSlip] = []
        on_page = sorted(
            (e for e in self.result.elements if e.page == number - 1 and e.display != "inline"),
            key=lambda e: e.order,
        )
        for element in on_page:
            fix = self.first_fix.get(element.id)
            texts = layer_notes(element) if layer else slip_notes(element, fix)
            if not texts:
                continue
            has_panel = fix is not None and fix.kind in REVIEW_KINDS
            label = (
                _label(fix, self.labels)
                if fix is not None and has_panel
                else KIND_LABELS.get(element.kind, element.kind.value.title())
            )
            href = (
                self._item_href(number, fix, decision_of) if fix is not None and has_panel else None
            )
            preview = self.first_words(element, fix)
            found += [PageSlip(text, label, preview, href) for text in texts]
        return found

    def page_view(
        self,
        number: int,
        selected: set[str],
        current_key: str | None,
        current_note: str | None = None,
    ) -> PageView:
        index = number - 1
        size = self.sizes.get(index)
        boxes: list[Box] = []
        decision_of = {f.element_id: d for d in self.queue for f in d.fixes}
        for fix in self.result.fixes:
            element = self.elements.get(fix.element_id)
            if element is None or element.page != index:
                continue
            if fix.kind not in REVIEW_KINDS:
                continue
            tier = _tier(fix)
            is_current = fix.element_id in selected
            if tier == "accepted" and not (self.show_accepted or is_current):
                continue
            label = _label(fix, self.labels)
            decision = decision_of.get(fix.element_id)
            href = self._item_href(number, fix, decision_of)
            if tier == "required" and decision is not None:
                what = label
                if decision.is_group:
                    text = fix.heading.text if fix.heading else ""
                    what = (
                        f"{label}, “{text}”, repeated heading"
                        if text
                        else f"{label}, repeated heading"
                    )
                of = f"{decision.number} of {len(self.queue)}"
                home = queue.page_of(decision.lead, self.elements)
                grouped = decision.is_group or decision.is_page_group
                if grouped and home is not None and home != index:
                    # A group's heading on another page than the one the decision counts
                    # on (`queue.open_by_page`): a lighter mark, so a page without "N to
                    # decide" never shows a solid decision mark.
                    name = f"{what}, part of decision {of} (first on page {home + 1})"
                    tier = "repeat"
                else:
                    name = f"{what}, needs your decision ({of})"
                tag = str(decision.number)
            elif tier == "optional":
                tag, name = "Note", f"{label}, optional item"
            else:
                tag, name, tier = (
                    "✓",
                    f"{label}, {_first_lower(self.state_words(fix))}",
                    "accepted",
                )
            boxes.append(
                Box(
                    fix.element_id,
                    href,
                    tag,
                    name,
                    tier,
                    is_current,
                )
            )
        placed = {b.element_id for b in boxes}
        notes: list[Box] = []
        for place in self.notes:
            notice = place.notice
            if not place.key or notice.page != index or notice.element_id in placed:
                continue  # only a notice about text, once for its paragraph
            placed.add(notice.element_id or "")
            name = f"Page {number}, optional item: " + explain_notice(notice).text
            if place.names:
                name += " " + ", ".join(f"“{n}”" for n in place.names)
            is_current = place.key == current_note
            href = self.place_href(place)
            notes.append(Box(notice.element_id or "", href, "Note", name, "optional", is_current))
        boxes = notes + boxes  # under the fixes' marks, so a paragraph takes no click from them
        if size is None:
            boxes = []
        # The selected item's frame is the one drawn, then what needs a decision.
        rank = {"required": 1, "repeat": 2, "optional": 3, "accepted": 4}
        order = sorted(boxes, key=lambda b: 0 if b.current else rank[b.tier])
        shared = marks.same_spot(
            [(b.element_id, e.bbox) for b in order if (e := self.elements.get(b.element_id))]
        )
        for box in boxes:
            box.shared = box.element_id in shared
        return PageView(
            number=number,
            count=self.page_count,
            marker=page_marker(self.result.source_pages, number - 1),
            image_url=f"/jobs/{self.job_id}/pages/{number}.png",
            width=size[0] if size else None,
            height=size[1] if size else None,
            boxes=boxes,
            prev_href=self._page_href(number - 1, current_key),
            next_href=self._page_href(number + 1, current_key),
            accepted_href=review_url(
                self.job_id,
                item=current_key,
                page=number,
                accepted=not self.show_accepted,
                anchor="page-view",
            ),
            omitted=index in self.omitted,
            reader_notes=list(self.result.reader_notes.get(index, [])),
            slips=self._page_slips(number, decision_of),
            layers=self._page_slips(number, decision_of, layer=True),
        )

    def page_tools(
        self,
        number: int,
        *,
        opens: bool = False,
        error: str = "",
        change: str = "",
        add: dict[str, str] | None = None,
        invalid: tuple[str, ReviewInvalid] | None = None,
    ) -> PageTools:
        """The tools for page `number` (1-based): change its text, make a line a heading,
        add what the tool missed, leave the page out, or put it back."""
        index = number - 1
        # (a page may hold only the rest of a paragraph that starts on the page before)
        on_page = any(e.page <= index <= (e.last_page or e.page) for e in self.result.elements)
        looks_blank = any(t.page == index and t.kind == "blank" for t in self.result.page_types)
        left = self.page_count - len(self.omitted)
        tools = PageTools(
            number=number,
            omitted=index in self.omitted,
            blank=looks_blank or (not on_page and index not in self.omitted),
            only_page=left <= 1 and index not in self.omitted,
            opens=opens or index in self.omitted,
            error=error,
        )
        if tools.omitted:
            return tools
        texts = self.page_texts(index)
        held = [b.element for b in self.result.left_out_blocks if b.element.page == index]
        listed = sorted([*texts, *held], key=lambda e: e.order)
        left_out = {e.id for e in held}
        for element in listed:
            line = self.text_line(element, current=element.id == change)
            line.left_out = element.id in left_out
            tools.lines.append(line)
        editing = next((e for e in self.result.elements if e.id == change), None)
        if editing is not None and editing.kind in TEXT_KINDS and editing.page == index:
            tools.editor = self.text_editor(editing)
            tools.opens = True
            if invalid is not None and invalid[0] == editing.id:
                self._editor_error(tools.editor, invalid[1])
            if editing.id not in {line.element_id for line in tools.lines}:
                tools.lines.append(self.text_line(editing, current=True))
        tools.add = self.add_tool(number, add or {}, invalid)
        tools.opens = tools.opens or tools.add.open
        return tools

    def first_words(self, element: Element, fix: Fix | None) -> str:
        """The first words of an item that has text (a line, a caption, an equation's own
        characters in the PDF), for the notes on a page."""
        text = friendly_text(self.result, element, fix) or element.caption or ""
        shown = " ".join(text.split())
        if len(shown) > MARK_WORDS_CHARS:
            shown = shown[:MARK_WORDS_CHARS].rsplit(" ", 1)[0] + "…"
        return shown

    def page_texts(self, index: int) -> list[Element]:
        """The paragraphs, list items and headings of page `index` (0-based), in reading order."""
        return sorted(
            (e for e in self.result.elements if e.page == index and e.kind in TEXT_KINDS),
            key=lambda e: e.order,
        )

    def text_line(self, element: Element, *, current: bool = False) -> TextLine:
        fix = self.first_fix.get(element.id)
        text = friendly_text(self.result, element, fix)
        shown = " ".join(text.split())
        if len(shown) > LINE_CHARS:
            shown = shown[:LINE_CHARS].rsplit(" ", 1)[0] + "…"
        if element.kind is Kind.HEADING:
            label = "Heading"
            if fix is not None and fix.heading is not None and fix.status not in NOT_CONVERTED:
                label = f"Heading, level {fix.heading.level}"
        else:
            label = "List item" if element.kind is Kind.LIST_ITEM else "Paragraph"
        href = review_url(
            self.job_id,
            page=element.page + 1,
            tools=True,
            change=element.id,
            anchor="page-tools-edit",
        )
        return TextLine(element.id, label, shown or "(no words)", href, current)

    def text_editor(self, element: Element) -> TextEditor:
        fix = self.first_fix.get(element.id)
        line = self.text_line(element)
        editor = TextEditor(
            element_id=element.id,
            label=line.label,
            text=friendly_text(self.result, element, fix),
            code=element.preformatted,
            role=element.role,
            can_set_role=not page_edits.role_blocked(self.result, element),
        )
        if element.kind is not Kind.HEADING:
            editor.leave_out_why_not = page_edits.left_out_blocked(self.result, element)
            editor.can_leave_out = not editor.leave_out_why_not
            editor.split_why_not = page_edits.split_blocked(self.result, element)
            editor.can_split = not editor.split_why_not
            editor.lines = page_edits.proposed_lines(element) if editor.can_split else ""
        if element.kind is Kind.HEADING:
            if fix is not None and fix.heading is not None:
                editor.heading_level = fix.heading.level
            editor.item_href = (
                review_url(self.job_id, item=element.id, anchor="decision-title")
                if fix is not None
                else None
            )
            return editor
        if element.kind is not Kind.PARAGRAPH:
            return editor
        if element.preformatted or element.term_end is not None:
            editor.why_not = HEADING_CODE
            return editor
        if len(element.text or "") > MAX_HEADING_CHARS or "\n" in (element.text or ""):
            editor.why_not = HEADING_TOO_LONG
            return editor
        if page_edits.open_question(self.result, element):
            editor.why_not = page_edits.HELD_DECISION
            return editor
        fits = heading_levels_that_fit(self.result, element.id)
        editor.can_make_heading = True
        editor.levels = max(fits) if fits else 1
        editor.level = str(min(2, editor.levels))
        return editor

    def _editor_error(self, editor: TextEditor, exc: ReviewInvalid) -> None:
        editor.text = exc.values.get("text", editor.text)
        editor.level = exc.values.get("level", editor.level)
        editor.lines = exc.values.get("lines", editor.lines)
        for error in exc.errors:
            editor.errors[error.field_id.split("-", 1)[0]] = error.message

    def add_tool(
        self, number: int, add: dict[str, str], invalid: tuple[str, ReviewInvalid] | None
    ) -> AddTool:
        """The "Add something the tool missed" tool. Step 2 (the region cut out, to confirm)
        when the four edges make a region that fits the page; step 1 otherwise."""
        kind = add.get("add", "")
        tool = AddTool(kind=kind if kind in {"picture", "equation"} else "")
        tool.values = {k: add.get(k, "") for k in ("left", "top", "right", "bottom", "alt")}
        tool.open = bool(tool.kind)
        if invalid is not None and invalid[0] == f"page-{number}":
            tool.open = True
            tool.values.update(invalid[1].values)
            for error in invalid[1].errors:
                tool.errors[error.field_id.split("-", 1)[0]] = error.message
        size = self.sizes.get(number - 1)
        texts = self.page_texts(number - 1)
        tool.lines = [self.text_line(e) for e in texts]
        tool.after, tool.before = add.get("after", ""), add.get("before", "")
        if tool.kind and (tool.after or tool.before) and size is not None:
            # The lines win over the four numbers (the form says so): the box they make is
            # written into the four, and everything after is the same as for typed numbers.
            by_id = {e.id: e for e in texts}
            above, below = by_id.get(tool.after), by_id.get(tool.before)
            both = bool(tool.after and tool.before)
            if (
                not both
                or (tool.after != "top" and above is None)
                or (tool.before != "bottom" and below is None)
            ):
                tool.errors["region"] = LINES_BOTH
            else:
                tool.values |= page_edits.region_between(
                    size,
                    content_edges(self.result.elements, number - 1),
                    above.bbox if above else None,
                    below.bbox if below else None,
                )
        edges = [tool.values[k] for k in ("left", "top", "right", "bottom")]
        if tool.kind and any(edges) and size is not None and "region" not in tool.errors:
            try:
                box = page_edits.region_box(
                    size, edges[0], edges[1], edges[2], edges[3], field_id("region", str(number))
                )
            except ReviewInvalid as exc:
                tool.errors["region"] = exc.errors[0].message
            else:
                tool.preview_size = region_crop_pixels(box)
                query = urlencode({k: tool.values[k] for k in ("left", "top", "right", "bottom")})
                tool.preview_url = f"/jobs/{self.job_id}/pages/{number}/region.png?{query}"
        if tool.preview_url is not None:
            query = urlencode(
                {"page": number, "tools": 1, "add": tool.kind}
                | {k: tool.values[k] for k in ("left", "top", "right", "bottom")}
            )
            tool.change_href = f"/jobs/{self.job_id}/review?{query}#page-tools-add"
        return tool

    def _page_href(self, number: int, current_key: str | None) -> str | None:
        if not 1 <= number <= self.page_count:
            return None
        return self.url(item=current_key, page=number, anchor=self.page_anchor)

    def page_links(self, shown: int, current_key: str | None) -> list[PageLink]:
        counts = queue.open_by_page(self.queue, self.elements)
        return [
            PageLink(
                n,
                self.url(item=current_key, page=n, anchor=self.page_anchor),
                counts.get(n - 1, 0),
                n == shown,
                n - 1 in self.omitted,
            )
            for n in range(1, self.page_count + 1)
        ]

    def steps(self, current: queue.Decision | None) -> list[StepLink]:
        return [
            StepLink(
                d.number,
                self.decision_url(d),
                not d.open,
                current is not None and d.key == current.key,
            )
            for d in self.queue
        ]

    def optional_lines(self, page: int | None = None) -> list[OptionalLine]:
        """Accepted automatically with a note nobody has acted on yet, in page and reading
        order; `page` (1-based): those on that page only. The notices follow them in the
        list (`notice_lines`)."""
        far = (1 << 30, 1 << 30)
        rank = {e.id: (e.page, e.order) for e in self.result.elements}
        notes = sorted(
            (
                f
                for f in self.result.fixes
                if f.optional_note
                and f.kind in REVIEW_KINDS
                and (page is None or self.page_of(f) == page)
            ),
            key=lambda f: rank.get(f.element_id, far),
        )
        out = []
        for fix in notes:
            href = self.url(item=fix.element_id, anchor="decision-title")
            compare = (
                compare_equation(self.elements.get(fix.element_id), fix)
                if fix.kind is Kind.EQUATION
                else None
            )
            out.append(self._line(fix, _first_note(fix, compare), href))
        return out

    def _line(self, fix: Fix, note: str, href: str) -> OptionalLine:
        page = self.page_of(fix)
        return OptionalLine(
            label=_label(fix, self.labels) + (f", page {page}" if page else ""),
            note=note,
            href=href,
            what=_preview(fix, self.elements.get(fix.element_id)),
            mathml=try_sanitize_mathml(fix.equation.mathml if fix.equation else None),
        )

    def decided_lines(self) -> list[OptionalLine]:
        """What the reviewer decided, apart from what was accepted for them (UX review
        MF14): each decision of the queue the reviewer made, then any other item they
        changed (an optional item edited, say), in page and reading order."""
        out: list[OptionalLine] = []
        seen: set[str] = set()
        for decision in self.queue:
            mine = [f for f in decision.fixes if f.decided_by_reviewer]
            if decision.open or not mine:
                continue
            seen.update(f.element_id for f in decision.fixes)
            href = self.decision_url(decision)
            if decision.is_group:
                lead = decision.fixes[0]
                text = lead.heading.text if lead.heading else ""
                kept = sum(f.status in KEPT for f in decision.fixes)
                bold = sum(f.status is Status.REJECTED for f in decision.fixes)
                out.append(
                    OptionalLine(
                        label=f"Repeated heading, {times_phrase(len(decision.fixes))}",
                        note=_group_state(kept, bold, len(decision.fixes)),
                        href=href,
                        what=text,
                    )
                )
                continue
            if decision.is_page_group:
                group = page_group_view(self.result, list(decision.fixes), self.items)
                label = f"{group.title}, {len(decision.fixes)}"
                out.append(OptionalLine(label=label, note=group.state, href=href))
                continue
            for fix in mine:  # each place of a decision that lists several
                here = href if len(decision.fixes) == 1 else self.url(item=fix.element_id)
                out.append(self._line(fix, self.state_words(fix) + ".", here))
        far = (1 << 30, 1 << 30)
        rank = {e.id: (e.page, e.order) for e in self.result.elements}
        others = sorted(
            (
                f
                for f in self.result.fixes
                if f.decided_by_reviewer and f.element_id not in seen and f.kind in REVIEW_KINDS
            ),
            key=lambda f: rank.get(f.element_id, far),
        )
        for fix in others:
            href = self.url(item=fix.element_id, anchor="decision-title")
            out.append(self._line(fix, self.state_words(fix) + ".", href))
        return out


KEPT = frozenset({Status.ACCEPTED, Status.EDITED})  # a heading written as a heading


def _group_state(kept: int, bold: int, size: int) -> str:
    """What a decided heading group's headings are now, in one sentence."""
    if kept == size:
        return f"{'Both' if size == 2 else f'All {size}'} are kept as headings."
    if bold == size:
        return f"{'Both' if size == 2 else f'All {size}'} were made bold text."
    return f"{kept} kept as headings, {bold} made bold text."


def _next_document(
    request: Request, user: CurrentUser, job_id: str
) -> documents.DocumentRow | None:
    """What "Review next" on My documents opens (`DocumentList.review_next`), this one aside."""
    ctx = get_ctx(request)
    closed = conversions_closed(ctx, user) is not None
    with session_scope(ctx.factory) as session:
        listing = documents.documents(session, user.id, now=utcnow(), budget_closed=closed)
        return listing.next_to_review(besides=job_id)


# The checks an item has when the only thing to settle in it is a doubt of the reader.
DOUBT_CODES = frozenset({"reader_doubt", "doubt_noted"})
# ... and when it is a line put back from the PDF's own text.
LINES_ADDED_CODE = "text.lines_added"
PUT_BACK_CODES = frozenset({LINES_ADDED_CODE, "text.lines_missing"})
KEEP_IT = "Keep it"


# A table the tool did not rebuild, with rows and columns to offer from the PDF itself.
PROPOSED_TABLE = (
    "Students get a picture of this table for now. Compare the proposed table with your PDF, "
    "row by row."
)


def _question(item: ReviewItem, broken: bool = False) -> str:
    """What the card asks, by the kind of item and whether anything is proposed for it (`broken`:
    `Panel.broken`). It says
    "this figure", never "figure 5": that number is the tool's own count, and a document that
    numbers its figures itself, or not at all, would seem to have others to look for."""
    if item.kind == "equation":
        if broken:
            return "What should this equation be?"
        if item.no_proposal:
            return "What should students get for this equation?"
        return "Does this equation match the PDF?"
    if item.kind == "figure":
        if item.omitted_writing:
            return "What does this writing say?"
        shown = item.alt or item.decorative
        if shown and item.pending and item.draft:
            return "Are the words and values in this figure right?"
        return "Does this describe the figure?" if shown else "What does this figure show?"
    if item.kind == "table":
        table = item.table
        if table is not None and table.needs_headers:
            return "Where are the headers of this table?"
        if table is None or table.proposal:
            return "Does this table match the PDF?"
        if table.local:
            return "Are these the right rows and columns?"
        return "What should students get for this table?"
    if item.kind == "heading":
        return "Is this line a heading?"
    return "What does the page say here?" if item.unread else "Is this what the page says?"


def _page_question(group: PageGroupView) -> str:
    """What the card of pages (or handwriting) kept as pictures asks."""
    if group.reason == "handwriting_on_page":
        return "What should students get for this handwriting?"
    if len(group.pages) == 1:
        return f"What should students get for page {group.pages[0]}?"
    return f"What should students get for these {len(group.pages)} pages?"


def headline(open_count: int, total: int) -> str:
    """The one short line at the top. Counts decisions, never fixes."""
    if total == 0:
        return "Nothing needs your decision."
    if open_count == 0:
        return "All decisions made."
    if open_count == total:
        return f"{total} {'decision' if total == 1 else 'decisions'} to make."
    return f"{open_count} of {total} {'decision' if total == 1 else 'decisions'} left."


def _notice(
    flashes: list[dict[str, Any]], result: DocumentResult, labels: dict[str, str], open_count: int
) -> str | None:
    """What the last decision did, for the status line above the next one."""
    if not flashes:
        return None
    entry = flashes[-1]
    message = str(entry.get("message", ""))
    target = entry.get("element_id")
    target = target if isinstance(target, str) else ""
    label = ""
    if target.startswith(HEADING_GROUP_FLASH):
        key = target.removeprefix(HEADING_GROUP_FLASH)
        first = next((f for f in result.fixes if f.group_key == key), None)
        if is_same_group_key(key):
            label = ""  # "Accepted 5." says it
        elif first is not None and is_kept_image(first):
            label = page_group_view(result, [first], {}).title
        else:
            text = first.heading.text if first is not None and first.heading else ""
            label = f"Repeated heading “{text}”" if text else "Repeated heading"
    elif target and not target.startswith(GROUP_FLASH):
        fix = result.fix_for(target)
        if fix is not None:
            label = _label(fix, labels)
    left = (
        "All decisions made."
        if open_count == 0
        else f"{open_count} {'decision' if open_count == 1 else 'decisions'} left."
    )
    if entry.get("edit") and open_count == 0:
        left = ""  # a change to a page closed no decision
    return f"{label + ': ' if label else ''}{message} {left}".strip()


def split_page(
    request: Request,
    job_id: str,
    user: CurrentUser,
    *,
    item: str = "",
    page: str = "",
    show_accepted: bool = False,
    invalid: tuple[str, ReviewInvalid] | None = None,
    stale: bool = False,
    stale_changed: Sequence[str] = (),
    status_code: int = 200,
    cell: str = "",
    tools: bool = False,
    note: str = "",
    change: str = "",
    add: str = "",
    left: str = "",
    top: str = "",
    right: str = "",
    bottom: str = "",
    after: str = "",
    before: str = "",
    page_mode: bool = False,
    loaded: Loaded | None = None,
) -> Response:
    """`page_mode`: "Fix something on a page" (WS19.6): the page's tools are the first panel,
    under the heading "Page N", with no decision (so none of another page) before them; the
    optional items of that page follow."""
    builder = SplitBuilder(request, job_id, user, show_accepted=show_accepted, loaded=loaded)
    builder.page_mode = page_mode
    place = None if page_mode else builder.note(note)
    decision, fix = (None, None) if place is not None or page_mode else builder.select(item)
    if page_mode:
        panel = Panel(mode="page", title="")
    else:
        panel = builder.notice_panel(place) if place is not None else builder.panel(decision, fix)
    if cell and panel.item is not None and panel.item.table is not None:
        panel.item.table.pick(cell)  # "Change a cell": that cell's form is open
    errors: list[FieldError] = []
    if invalid is not None:
        errors = invalid[1].errors
        _apply_invalid(panel, invalid)
    # The page shown: the one asked for, else the one the item is on.
    shown_fix = fix or (decision.lead if decision is not None else None)
    number = int(page) if page.isdecimal() and 1 <= int(page) <= builder.page_count else 0
    if not number:
        number = (builder.page_of(shown_fix) if shown_fix is not None else None) or 1
        if place is not None and place.notice.page is not None:
            number = place.notice.page + 1
    if fix is not None:  # an item, or one place of a decision
        selected = {fix.element_id}
    else:
        selected = {f.element_id for f in decision.fixes} if decision is not None else set()
    if place is not None and place.notice.element_id:
        selected = {place.notice.element_id}
    current_key = decision.key if decision is not None else (fix.element_id if fix else None)
    if page_mode:
        panel.title = f"Page {number}"
    page_view = builder.page_view(number, selected, current_key, place.key if place else None)
    # Stylesheets of mark positions: the page shown, and the page of the decision's equation
    # (its proposal is sized under its crop by a rule in that page's stylesheet).
    shown = [number]
    if panel.item is not None and panel.item.kind == "equation":
        home = builder.elements.get(panel.item.element_id)
        if home is not None and home.page + 1 != number:
            shown.append(home.page + 1)
    # Each link carries the stylesheet's own tag (`marks_css`), so the browser keeps the file
    # for as long as the page's marks are the same: a decision on the same page asks for nothing.
    mark_pages = [(n, page_marks(builder.result, builder.sizes, n - 1).tag()) for n in shown]
    open_count = sum(d.open for d in builder.queue)
    notices = builder.notice_lines(number if page_mode else None)
    # Done here: the next document of this person's with decisions waiting ("Review next").
    next_document = _next_document(request, user, builder.job_id) if panel.mode == "done" else None
    optional = builder.optional_lines(number if page_mode else None) + notices
    # "N of M notes checked": the count the job page's "notes not opened" comes from.
    load = triage.review_load(builder.result.fixes)
    read_on = builder.result.read_through_on
    flashes = pop_flash(request)
    notice = _notice(flashes, builder.result, builder.labels, open_count)
    target = _flash_target(flashes)
    context: dict[str, Any] = {
        "job": builder.view,
        "panel": panel,
        "page": page_view,
        "mark_pages": mark_pages,
        "pages": builder.page_links(number, current_key),
        "steps": [] if page_mode else builder.steps(decision),
        "total": len(builder.queue),
        "open_count": open_count,
        "decided": len(builder.queue) - open_count,
        "headline": headline(open_count, len(builder.queue)),
        "stopping_line": queue.stopping_words(builder.result.fixes),
        "optional": optional,
        "notes_total": load.notes,
        "next_document": next_document,
        "optional_open": panel.mode == "item" and panel.status_class == "pill-optional",
        "notice": notice,
        "focus_decision": bool(flashes) and not errors,
        "errors": [{"field_id": e.field_id, "message": e.message} for e in errors],
        "flash": [],  # shown as the decision's status line instead
        "alt_guideline": ALT_MAX_CHARS,
        "evidence_image_only": IMAGE_ONLY,
        "show_accepted": show_accepted,
        "list_url": f"/jobs/{builder.job_id}/review/list",
        # Accept many at once (web.bulk_accept): links to the page that lists them.
        "bulk_offers": bulk_accept.offers(builder.result),
        "symbols_offer": inventory.handwritten_count(builder.result),
        "max_steps": MAX_STEPS,
        "result_version": builder.version,
        "stale": stale_notice(
            builder.result,
            builder.numbers,
            item,
            review_url(builder.job_id, item=item),
            invalid[1].values if invalid is not None else None,
            stale_changed,
        )
        if stale
        else None,
        "decided_lines": [] if page_mode else builder.decided_lines(),
        # "I have read it against the PDF" (`job_settings.set_read_through`), and its day.
        "read_on": checked_words.long_date(read_on) if read_on else "",
        "source_name": checked_words.source_noun(builder.result.origin),
        "from_source": builder.result.origin != "pdf",
        "tools": builder.page_tools(
            number,
            opens=tools or bool(change) or bool(add),
            change=change,
            add={
                "add": add,
                "left": left,
                "top": top,
                "right": right,
                "bottom": bottom,
                "after": after,
                "before": before,
            },
            invalid=invalid,
        ),
        # Undo, in the notice after a decision: only for the write this page shows.
        "undo": bool(notice)
        and flashes[-1].get("undo", True) is not False
        and undo_offer(request, builder.job_id, user, builder.version),
        "undo_of_edit": bool(notice) and flashes[-1].get("edit") is True,
        # The item the last decision saved (app.js forgets a kept draft of it).
        "saved_target": target if ELEMENT_ID.match(target) else "",
        # ... unless it was an Undo: then what was typed for it comes back as a draft.
        "undone": bool(notice) and str(flashes[-1].get("message", "")).startswith("Undone."),
    }
    # Course notation (notation memory): the card's lines, and "remember for this course"
    # after a decision that settled a styled letter.
    from readablestem.web.routes.courses import review_context

    shown = panel.item.element_id if panel.item is not None else None
    context |= review_context(request, builder.job_id, user, builder.result, shown, flashes)
    context["remember_item"] = panel.decision_key or shown
    return render(request, "review_split.html", context, status_code=status_code)


def _flash_target(flashes: list[dict[str, Any]]) -> str:
    """The element id the last notice is about ("" for a group or none)."""
    if not flashes:
        return ""
    target = flashes[-1].get("element_id")
    if not isinstance(target, str) or target.startswith((GROUP_FLASH, HEADING_GROUP_FLASH)):
        return ""
    return target


def _apply_invalid(panel: Panel, invalid: tuple[str, ReviewInvalid]) -> None:
    target, exc = invalid
    if panel.same is not None and panel.same.key == target:
        panel.same.error = " ".join(e.message for e in exc.errors)
        return
    if panel.group is not None and panel.group.key == target:
        panel.group.error = " ".join(e.message for e in exc.errors)
        panel.group.values.update(exc.values)
        return
    if panel.pages is not None and panel.pages.key == target:
        panel.pages.error = " ".join(e.message for e in exc.errors)
        return
    item = panel.item
    if item is None and panel.pages is not None:
        # A description in words for one page of a group of kept images (T3-16).
        item = next((m for m in panel.pages.describe if m.element_id == target), None)
    if item is not None and item.element_id == target:
        item.edited = any(item.values.get(k, "") != v for k, v in exc.values.items())
        item.values.update(exc.values)
        item.override = exc.override
        for error in exc.errors:
            item.errors[error.field_id.split("-", 1)[0]] = error.message
        if item.table is not None and "row" in exc.values:
            # A refused cell: its form open again, with what the reviewer typed.
            item.table.pick_at(exc.values["row"], exc.values.get("col", ""))


# --------------------------------------------------------------------------- routes


@router.get("/jobs/{job_id}/review")
def review_screen(
    request: Request,
    job_id: str,
    user: UserDep,
    item: str = "",
    page: str = "",
    accepted: str = "",
    cell: str = "",
    tools: str = "",
    note: str = "",
    change: str = "",
    add: str = "",
    left: str = "",
    top: str = "",
    right: str = "",
    bottom: str = "",
    after: str = "",
    before: str = "",
    mode: str = "",
) -> Response:
    """`cell` ("r1c2"): a table's "Change a cell" choice, whose form is then open.
    `mode` "page": the page's tools first, for the page `page` (WS19.6).
    `tools` ("1"): the page tools are open; `change`: the text open in them; `add`, `left`,
    `top`, `right`, `bottom` (or `after` and `before`, two lines of the page): the region being
    described for something to add."""
    shown = accepted == "1"
    read = _load_versioned(request, job_id, user)
    view, loaded = read[0], read[1]
    if loaded.origin != "pdf":
        # A LaTeX source has no page to show beside its decisions: its list, at the item a
        # link asked for ("Decide it" on the job page), so the link does not lose its place.
        fix = loaded.fix_for(item) if item else None
        anchor = f"item-{quote(fix.element_id, safe='')}" if fix is not None else ""
        # Built from the row and the stored item the check returned, not from the address.
        # `at` names the item: the list shows the part that holds it.
        where = f"?at={anchor}#{anchor}" if anchor else ""
        return RedirectResponse(f"/jobs/{view.id}/review/list{where}", status_code=303)
    response = split_page(
        request,
        job_id,
        user,
        item=item,
        page=page,
        show_accepted=shown,
        cell=cell,
        tools=tools == "1",
        note=note,
        change=change,
        add=add,
        left=left,
        top=top,
        right=right,
        bottom=bottom,
        after=after,
        before=before,
        page_mode=mode == "page" and not item and not note,
        loaded=read,
    )
    ctx = get_ctx(request)  # usage event (web/events.py)
    events.record_review_opened(ctx.factory, ctx.settings, user.id, job_id, "split")
    return response


def live_status(check: EditCheck) -> str:
    """The one sentence the live check puts in the field's polite live region."""
    if check.unchanged:
        return ""
    if check.empty:
        return "Type the LaTeX for this equation."
    if check.blocking:
        return "Your LaTeX cannot be saved yet. " + _problems(len(check.blocking))
    if check.meaning:
        return "Your LaTeX differs from the PDF where it changes the meaning. " + _problems(
            len(check.meaning)
        )
    if check.notes:
        notes = "1 small note" if len(check.notes) == 1 else f"{len(check.notes)} small notes"
        return f"Your LaTeX can be saved, with {notes} below."
    if check.has_text_layer:
        return "Your LaTeX can be saved: it matches the PDF's own text."
    return "Your LaTeX can be saved. The PDF has no text here to compare it with."


def _problems(n: int) -> str:
    return "The problem is listed below." if n == 1 else f"The {n} problems are listed below."


@router.post("/jobs/{job_id}/review/{element_id}/check")
def live_check(
    request: Request,
    job_id: str,
    element_id: str,
    latex: Annotated[str, Form()] = "",
    csrf_token: Annotated[str, Form()] = "",
) -> Response:
    """The checks Save changes would run, on the LaTeX being typed (htmx, debounced): an HTML
    fragment, nothing stored and nothing logged but the request line. Signed out (the
    session ended in another tab), it answers 204 and changes nothing on the page, so
    the background request never takes the reviewer away from what they are typing.
    The session is looked at first: a signed-out session has a new CSRF token or none,
    so checking the token first answered 403 and put an error into the page (F-088).
    Signed in, a wrong token is refused as on every other POST."""
    user = current_user(request)
    if user is None:
        return Response(status_code=204)
    if not csrf_valid(request, csrf_token):
        raise CsrfFailed()
    if not ELEMENT_ID.match(element_id):
        raise PageError(404, *NOT_FOUND)
    result = _load_result(request, job_id, user)
    element_id = element_ref(result, element_id)
    fix = result.fix_for(element_id)
    if fix is None or fix.kind is not Kind.EQUATION:
        raise PageError(404, *NOT_FOUND)
    element = next((e for e in result.elements if e.id == element_id), None)
    typed = latex.strip()
    if len(typed) > MAX_LATEX_CHARS:
        check = EditCheck(latex=typed, mathml=None, speech="", checks=[], display="block")
        check.blocking = [f"Keep the LaTeX under {MAX_LATEX_CHARS} characters."]
    else:
        ctx = get_ctx(request)
        with notation.in_force(ctx.factory, ctx.settings, job_id):
            check = check_equation_edit(element, fix, typed)
    context = {
        "check": check,
        "eid": element_id,
        "label": item_labels(result).get(element_id, "Equation"),
        "mathml": try_sanitize_mathml(check.mathml),
        "status": live_status(check),
    }
    # Not `render`: that would take the session's one-time notices with it.
    return get_ctx(request).templates.TemplateResponse(request, "_edit_check.html", context)


def _pct(value: float, whole: float) -> str:
    return f"{100 * value / whole:.3f}%"


def _box_rules(mark: marks.Mark, size: tuple[float, float]) -> str:
    """A mark's link on the page (percent of the page), and as custom properties for
    app.css: its frame inside the link (--fl, --ft, --fw, --fh, percent of the link) and,
    for one in a line of text, where its number goes in the margin (--tag-left)."""
    width, height = size
    lx0, ly0, lx1, ly1 = mark.link
    fx0, fy0, fx1, fy1 = mark.frame
    lw, lh = max(lx1 - lx0, 0.01), max(ly1 - ly0, 0.01)
    rule = (
        f"#box-{mark.element_id}{{left:{_pct(lx0, width)};top:{_pct(ly0, height)};"
        f"width:{_pct(lw, width)};height:{_pct(lh, height)};"
        f"--fl:{_pct(fx0 - lx0, lw)};--ft:{_pct(fy0 - ly0, lh)};"
        f"--fw:{_pct(fx1 - fx0, lw)};--fh:{_pct(fy1 - fy0, lh)}"
    )
    if mark.tag_x is not None:
        # In the margin, on the item's line: the number, and a note's or tick's label.
        middle = _pct((fy0 + fy1) / 2 - ly0, lh)
        rule += (
            f";--tag-left:calc({_pct(mark.tag_x - lx0, lw)} - 11px);--tag-right:auto"
            f";--label-top:calc({middle} - 9px)"
        )
    return rule + "}"


@dataclass
class PageMarks:
    """What one page's stylesheet is made from, and nothing else: the boxes of the fixes and
    of the notices that get a mark, which of them sit in a line of text, how far the page's
    content reaches, the page's size, and the equations whose proposal is sized under its
    crop. A decision is not here: a mark looks the same whether its item is open or done
    (the state is a class on the mark, `app.css`)."""

    size: tuple[float, float] | None
    fixes: dict[str, marks.BBox]
    inline: frozenset[str]
    text: tuple[float, float] | None
    asked: frozenset[str]  # the fixes a person has to decide, or had to
    notes: dict[str, marks.BBox]
    equations: list[Element]  # one for each fix of an equation on the page

    def tag(self) -> str:
        """Same inputs, same stylesheet, same tag (`marks.PLACEMENT_VERSION` changes it when
        the code that makes the stylesheet does)."""
        parts = [
            marks.PLACEMENT_VERSION,
            self.size,
            list(self.fixes.items()),
            sorted(self.inline),
            self.text,
            sorted(self.asked),
            list(self.notes.items()),
            [(e.id, e.bbox, e.font_size, e.display) for e in self.equations],
        ]
        return hashlib.sha256(json.dumps(parts).encode("utf-8")).hexdigest()[:32]

    def etag(self) -> str:
        return f'"{self.tag()}"'

    def css(self) -> str:
        rules: list[str] = []
        if self.size is not None:
            # The fixes' marks, then the notices about text (T3-7), laid out apart from them
            # and under them (they come first in the page), so a paragraph's mark never takes
            # a click from an equation inside it.
            for boxes, inline in ((self.fixes, self.inline), (self.notes, frozenset[str]())):
                if boxes:
                    placed = marks.place(
                        boxes, self.size, inline=inline, text=self.text, asked=self.asked
                    )
                    rules.extend(_box_rules(m, self.size) for m in placed.values())
        for element in self.equations:
            clip = context_clip(element, self.size)
            geometry = compare_geometry(element, clip, max_side_px=page_images.REGION_MAX_SIDE_PX)
            rules.append(
                f"#cmp-{element.id}{{max-width:{geometry.max_width_px}px}}"
                f"#cmp-{element.id} .cmp-math{{font-size:{geometry.font_cqw}cqw;"
                f"margin-left:{geometry.left_cqw}cqw}}"
                f"@media (max-width:40rem){{#cmp-{element.id}"
                f"{{min-width:{geometry.min_width_px}px}}}}"
            )
        return "\n".join(rules) + "\n"


def content_edges(elements: Iterable[Element], index: int) -> tuple[float, float]:
    """How far the content of page `index` (0-based) reaches left and right: the page's text
    margins, for the marks' numbers and for a region given by lines."""
    on_page = [e for e in elements if e.page == index]
    return (
        min((e.bbox[0] for e in on_page), default=0.0),
        max((e.bbox[2] for e in on_page), default=0.0),
    )


def page_marks(
    result: DocumentResult, sizes: dict[int, tuple[float, float]], index: int
) -> PageMarks:
    """The inputs of the stylesheet of page `index` (0-based), from that page's elements, the
    fixes on them and the notices about them."""
    on_page = {e.id: e for e in result.elements if e.page == index}
    left, right = content_edges(result.elements, index)
    fixes: dict[str, marks.BBox] = {}
    equations: list[Element] = []
    first_fix: dict[str, Fix] = {}
    for fix in result.fixes:
        first_fix.setdefault(fix.element_id, fix)
        element = on_page.get(fix.element_id)
        if element is None:
            continue
        if fix.kind in REVIEW_KINDS:
            fixes[element.id] = element.bbox
        if fix.kind is Kind.EQUATION:
            equations.append(element)
    notes: dict[str, marks.BBox] = {}
    for place in notice_places.places(result, item_labels(result)):
        element = on_page.get(place.notice.element_id or "")
        if place.key and element is not None and notice_places.shown_in_review(place, first_fix):
            notes[element.id] = element.bbox
    inline = frozenset(
        e.id for e in on_page.values() if e.kind is Kind.EQUATION and e.display == "inline"
    )
    asked = frozenset(f.element_id for f in result.fixes if f.review == "required")
    return PageMarks(
        size=sizes.get(index),
        fixes=fixes,
        inline=inline,
        text=(left, right) if on_page else None,
        asked=asked,
        notes=notes,
        equations=equations,
    )


@router.get("/jobs/{job_id}/review/marks.css")
def marks_css(
    request: Request, job_id: str, user: UserDep, page: str = "", v: str = ""
) -> Response:
    """Where each mark goes on one page image (`web.marks`: a frame round the element and a
    clickable area of at least 24 CSS px that overlaps no other), and the size the proposal of
    each equation on that page is drawn at under its crop. Element ids and numbers only.

    The screen links the stylesheet of the page it shows. Its `ETag` is a hash of
    what it is made from (`PageMarks.etag`), so the browser asks again each time
    (`no-cache`) and gets a 304 when that has not changed, without a mark being placed. It is
    asked only after the same checks as the screen itself. `v`, the tag the screen's link
    carries, is the same as this page's tag only while the page's marks are unchanged: then the
    file is kept without asking again, since a new page's marks are a new address. Without it,
    or from a screen drawn before the marks moved, it is asked again each time."""
    # Not `_load_versioned`: the job's summary and crops are the screen's and cost far more.
    with session_scope(get_ctx(request).factory) as session:
        job = job_access(session, job_id, user, REVIEW)
        require_done(job)
        result = DocumentResult.model_validate(job.result_json or {})
        stored = int(job.page_count or 0)
    if not (page.isdecimal() and 1 <= int(page) <= _page_count(stored, result)):
        raise PageError(404, *NOT_FOUND)
    sizes = resolve_page_sizes(request, job_id, user, result)
    plan = page_marks(result, sizes, int(page) - 1)
    etag = plan.etag()
    keep = "private, max-age=31536000, immutable" if v == plan.tag() else "private, no-cache"
    headers = {"Cache-Control": keep, "ETag": etag}
    if asked_for(request, etag):
        return Response(status_code=304, headers=headers)
    return Response(plan.css(), media_type="text/css; charset=utf-8", headers=headers)


def _png(png: bytes) -> Response:
    return Response(png, media_type="image/png", headers=IMAGE_HEADERS)


def _render_failed(job_id: str, exc: page_images.RenderFailed, what: str) -> Response:
    log_event(logger, "page_image_failed", job_id=job_id, what=what, code=exc.code)
    if isinstance(exc, page_images.RenderLimited):  # this user's own burst: slow down
        headers = IMAGE_HEADERS | {"Retry-After": "2"}
        return Response("Too many pictures at once.", status_code=429, headers=headers)
    headers = IMAGE_HEADERS | {"Retry-After": "5"}
    return Response("The picture could not be made.", status_code=503, headers=headers)


@router.get("/jobs/{job_id}/pages/{number}.png")
def page_image(request: Request, job_id: str, number: str, user: UserDep) -> Response:
    """One page of the job's own upload, rendered now, never stored. The render slot is
    taken before the upload is loaded (`page_images.render_slot`)."""
    page_count = _owned_page_count(request, job_id, user)
    if not number.isdecimal() or not 1 <= int(number) <= max(page_count, 1):
        raise PageError(404, *NOT_FOUND)
    try:
        with page_images.render_slot(user.id):
            pdf, kept = _lazy_upload(request, job_id, user)
            return _png(page_images.render_page(pdf, int(number) - 1, cache_as=kept))
    except page_images.RenderFailed as exc:
        return _render_failed(job_id, exc, "page")


@router.get("/jobs/{job_id}/regions/{element_id}.png")
def region_image(request: Request, job_id: str, element_id: str, user: UserDep) -> Response:
    """An item with the page around it: an equation a little wider than itself (its
    differing symbol outlined), a heading with the lines around it, a figure."""
    if not ELEMENT_ID.match(element_id):
        raise PageError(404, *NOT_FOUND)
    result = _load_result(request, job_id, user)
    element_id = element_ref(result, element_id)
    element = next((e for e in result.elements if e.id == element_id), None)
    fix = result.fix_for(element_id)
    if element is None or fix is None:
        raise PageError(404, *NOT_FOUND)
    try:
        with page_images.render_slot(user.id):
            # The same sizes as marks.css, so the crop and the proposal under it line up.
            sizes = resolve_page_sizes(request, job_id, user, result, slot_held=True)
            pdf, kept = _lazy_upload(request, job_id, user)
            png = render_item_region(pdf, element, fix, sizes.get(element.page), kept)
    except page_images.RenderFailed as exc:
        return _render_failed(job_id, exc, fix.kind.value)
    return _png(png)


def _lazy_upload(
    request: Request, job_id: str, user: CurrentUser
) -> tuple[Callable[[], bytes], tuple[str, str]]:
    """The upload as a loader called only when a picture has to be made, and what the
    picture is kept under: a repeat request loads no PDF (`page_images.CACHE`)."""
    return (lambda: _upload(request, job_id, user)), _upload_ref(request, job_id, user)


def render_item_region(
    pdf: bytes | Callable[[], bytes],
    element: Element,
    fix: Fix,
    size: tuple[float, float] | None,
    kept: tuple[str, str] | None = None,
) -> bytes:
    clip = region_clip(element, fix.kind, size)
    if fix.kind is Kind.EQUATION:
        geometry: CompareGeometry = compare_geometry(
            element, clip, max_side_px=page_images.REGION_MAX_SIDE_PX
        )
        return page_images.render_region(
            pdf,
            element.page,
            zoom=geometry.zoom,
            max_side=page_images.REGION_MAX_SIDE_PX,
            clip=clip,
            mark=element.bbox,
            chars=compare_equation(element, fix).pdf_marks,
            trim=True,
            cache_as=kept,
        )
    if fix.kind in WORDS:
        return page_images.render_region(
            pdf,
            element.page,
            zoom=HEADING_REGION_ZOOM if fix.kind is Kind.HEADING else FIGURE_REGION_ZOOM,
            max_side=page_images.REGION_MAX_SIDE_PX,
            clip=clip,
            box=element.bbox,
            snap=True,
            cache_as=kept,
        )
    if fix.kind is Kind.TABLE:
        # The table outlined, with a little page round it snapped to whole lines: its
        # caption above comes in whole, and no line of text is cut at an edge.
        return page_images.render_region(
            pdf,
            element.page,
            zoom=TABLE_REGION_ZOOM,
            max_side=page_images.REGION_MAX_SIDE_PX,
            clip=clip,
            box=element.bbox,
            snap=True,
            cache_as=kept,
        )
    return page_images.render_region(
        pdf,
        element.page,
        zoom=FIGURE_REGION_ZOOM,
        max_side=page_images.REGION_MAX_SIDE_PX,
        clip=clip,
        # left-out writing is cut with the page round it: the part to copy is outlined
        box=element.bbox if is_omitted_writing(element) else None,
        cache_as=kept,
    )

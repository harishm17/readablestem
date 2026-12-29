"""Review load: which fixes need a person's decision, and how many decisions that makes.

The pipeline gives every fix a review tier (`Fix.review`, "meaning-level only" policy of
2026-10-08): `required` items block "done" and are counted; `optional` items are
accepted automatically and listed as notes; `none` items need nothing. Fixes that share a
`group_key` (places of one page with one doubt and one answer, `join_places`; pages kept as
images for one reason; a stored result's repeated headings) make one decision together, so
counting is in *decisions* (units), not fixes.

`review_load` also says what people have done since, per decision (`ReviewLoad.actions`):
the one count of open, decided and never-opened items that the job page, the student
note, the record and the draft gate all read (SW7, accuracy decision A16.3). Nothing else
counts them.

Two things decide what a person is asked, and each has one place here. `tier_for` says
whether a fix is a required decision, an optional note or nothing; every counter and the
review queue call it. `SOURCES` is the one table of what can raise a required decision:
a fix names the sources that raised it (`Fix.sources`, the first one opened it), one cause is
one card (`add_source` puts a second source's name on the card that is already open), and a
name that is not in the table is refused. `risk_rank` puts a required decision in one of five
bands, and the review walks them in order (`web.queue`), stopping at the line `stopping_line`
says. The bands, highest risk first:

1. nothing usable was made for content a student cannot get another way (a formula, figure or
   table kept as it was, or a page kept as a picture);
2. what a student reads is or may be wrong (a failed check, a text doubt, an unproven
   decoration);
3. order or structure of a page (no source raises it yet);
4. a picture the model was not sure of, with no failed check (the one place the model's
   confidence still asks; for a formula, a table or a page's reading it is not a reason);
5. weak structure (a stored result's repeated headings; nothing new is asked here).

Everything here is content-free: the reason codes are check codes, `Fix.reason` codes or
the fixed words below, so the web app, the ops aggregates and the eval can all use them.
"""

from __future__ import annotations

import logging
import re
import threading
from collections import Counter
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, field
from typing import Literal

import structlog

from readablestem.core import notation
from readablestem.core.types import (
    IMAGE_PAGE_REASON,
    INLINE_MARKER_RE,
    KEPT_ORIGINAL_STATUSES,
    Check,
    DocumentResult,
    Element,
    Fix,
    Kind,
    PageFinding,
    Review,
    Status,
)

_log = logging.getLogger(__name__)

# Reason for a required fix with no failed check and no Fix.reason: the model's own confidence
# was under the line (a figure has not asked for this since 2026-12-22).
BELOW_ACCEPT = "below_accept"
# Reason for a member of a group of repeated headings (`Fix.group_key`).
REPEATED_LABEL = "heading.repeated_label"
# `Fix.group_key` of the places of one page that `join_places` made one decision: "sg-" + the
# first one's element id.
SAME_GROUP_PREFIX = "sg-"
# Doubts about a page's own text (its order, the maths its reading left out): what a person looks
# at is the page, not the words of one block, so one look answers every block that has them.
PAGE_TEXT_DOUBTS = frozenset({"text.rtl_order", "text.lines_missing"})


# --------------------------------------------------------------------------- sources

# A "doubt" flag is raised because a check or a reader disagreed, and counts in false flags per
# true flag. A "rule" flag is raised because a rule says a person must look whatever the readers
# say, and is counted on its own line (`web.events.SOURCE_CLASSES` is made from this table).
DOUBT = "doubt"
RULE = "rule"
PIPELINE = "pipeline"
# The risk bands of `risk_rank` are 1 to 5; this is the last one the review stops above.
STOP_AFTER_BAND = 3


@dataclass(frozen=True)
class Source:
    """One source of required decisions: what raises it, and how its decisions count. Each row
    of `SOURCE_ROWS` has a comment saying what raises it."""

    name: str
    flag: str  # DOUBT or RULE
    band: int | None  # the band of all its decisions, or None: `risk_rank` reads the fix
    reasons: frozenset[str]  # the codes it raises; empty: whatever the pipeline's checks say


# A row is never removed or renamed while a stored result names it: `Fix.sources` is checked
# against this table when a result is read, so a missing name would make an old result unreadable.
SOURCE_ROWS = (
    # the conversion's steps on equations, figures, tables and headings, and the reading of a
    # scanned or handwritten page: a failed or abstained reading, a failed check, confidence
    # under the bar, a repeated heading
    Source(PIPELINE, DOUBT, None, frozenset()),
    # layout doubts a paragraph or list item: right-to-left words, or option labels
    # (`pipeline.notices.text_decisions`); or the finished page lacks an element's words
    # (`pipeline.notices.not_on_page_decisions`), or the reading of a page lacks lines of the
    # PDF's own text that hold maths (`pipeline.page_reader_layer_check`)
    Source(
        "text",
        DOUBT,
        2,
        frozenset(
            {"text.rtl_order", "text.option_labels", "text.not_on_page", "text.lines_missing"}
        ),
    ),
    # a LaTeX or Word source: a picture with no file, a formula the reader could not read
    # (`source.ltx_reader`, `source.docx_reader`)
    Source(
        "source_read",
        RULE,
        None,
        frozenset(
            {
                "source_figure_missing",
                "invalid_latex",
                "unknown_command",
                "source_formula_unread",
                "source_table_picture",
            }
        ),
    ),
    # the finished page compared once more with its picture (`pipeline.second_look`)
    Source("second_look", DOUBT, 2, frozenset({"second_look"})),
    # a figure called decorative that nothing proves is: raised until 0.5.36, by nothing since
    # (`pipeline.decoration`); stored results name it
    Source("decoration", RULE, 2, frozenset()),
)
SOURCES: dict[str, Source] = {row.name: row for row in SOURCE_ROWS}


# --------------------------------------------------------------------------- pictures


def is_read_prose(element: Element) -> bool:
    """A paragraph or list item whose words were read from the picture of its page."""
    return element.kind in (Kind.PARAGRAPH, Kind.LIST_ITEM) and IMAGE_PAGE_REASON in element.reasons


def has_picture(element: Element, fix: Fix | None) -> bool:
    """Is a picture of this element's own region stored with a PDF's result? One is cut of every
    equation, figure and table, and of words only where they needed a decision, whichever step
    asked for it (`pipeline.run`, `crop_asked_words`). A rejection keeps the picture; words
    without one stay as they are, and nothing may say otherwise. (The stored tier and not
    `tier_for`: an older result can wait for a person on words no picture was cut of.)"""
    if element.kind not in (Kind.PARAGRAPH, Kind.LIST_ITEM):
        return True
    return is_read_prose(element) and fix is not None and fix.review == "required"


# --------------------------------------------------------------------------- reasons

# The closed list of the reasons a fix can ask a person to decide, and the one function every
# step asks (`asks`). A mark is for a reason that was checked: something the file says, a second
# reader who disagrees, a fact about the page that makes the crop unreliable, or nothing usable
# made. For a picture, whose description cannot be held against the file, it is also a part the
# main model says it could not read. Everything else is a note: it is
# written on the fix and listed as optional, and asks nobody.
FILE = "file"  # the reading was held against what the file itself says (text layer, source)
READERS = "readers"  # two independent readers of the same thing disagree, or one is owed
GEOMETRY = "geometry"  # a fact about the page that makes the crop or its ink unreliable
NOTHING_MADE = "nothing_made"  # no usable reading: the original stays, the content is not read
UNDER_LINE = "under_line"  # the main model's own doubt: a part it marked, or a low confidence
SOURCE = "source"  # a LaTeX or Word source the reader could not read
LAYOUT = "layout"  # layout doubts the words of a paragraph or list item
NOTE = "note"  # never asks


@dataclass(frozen=True)
class Reason:
    """One row of the list: a code, the kinds of fix it can be on, and its class."""

    code: str
    kinds: frozenset[Kind]
    cls: str

    @property
    def asks(self) -> bool:
        return self.cls != NOTE


_E = frozenset({Kind.EQUATION})
_F = frozenset({Kind.FIGURE})
_T = frozenset({Kind.TABLE})
_H = frozenset({Kind.HEADING})
_P = frozenset({Kind.PARAGRAPH, Kind.LIST_ITEM, Kind.HEADING})
_ALL = frozenset(Kind)


def _rows(cls: str, kinds: frozenset[Kind], *codes: str) -> tuple[Reason, ...]:
    return tuple(Reason(code, kinds, cls) for code in codes)


REASONS: tuple[Reason, ...] = (
    # --- equations: held against the text layer or the drawn marks of the file
    *_rows(
        FILE,
        _E,
        "symbol_mismatch",
        "text_layer_mismatch",
        "sign_mismatch",
        "number_mismatch",
        "case_mismatch",
        "species_mismatch",
        "accent_mismatch",
    ),
    # --- equations: readers that disagree, or a second reading that was owed and not made
    *_rows(
        READERS,
        _E,
        "page_reading_mismatch",
        "reader_crop_mismatch",  # the page reader's reading and the crop's, both shown
        "fallback_not_reread",
        "not_equation_unconfirmed",  # the main model could not confirm a cheap "not an equation"
    ),
    *_rows(GEOMETRY, _E, "half_fraction"),
    # an equation whose reading says nothing (no speech could be made, or it is empty): the
    # student would hear nothing where the formula is
    *_rows(NOTHING_MADE, _E, "speech_failed", "speech_empty"),
    # a main-model reading no check could hold (`unchecked_under_line`): its confidence is all
    # there is, as for a picture
    *_rows(UNDER_LINE, _E, "below_accept"),
    # a table cell's equation read twice (the cell's own and the table's) with different results
    *_rows(READERS, _E, "differs_from_table_reading"),
    # --- equations: notes. A style difference is a heuristic about a font, and a picture of an
    # equation has no text layer to be held against (both were required, 2026-12-05 withdrawn).
    # Bold or not is never a question, on a letter the course has settled either: the symbol is
    # the same one and the note offers the course's style.
    *_rows(
        NOTE,
        _E,
        "style_mismatch",
        "course_notation_mismatch",
        "style_cosmetic",
        "glyph_style_mismatch",
        "no_text_layer",
        "single_reading_no_box",
        "single_reading_reader",
        "reader_reading",
        "single_reading_crop_failed",
        "fallback_answer",
        "glyph_reconciled",
        "number_dropped",
        "slash_kept",
        "unit_dropped",
        # passed checks that say a reading was held against nothing
        "bold_letter",
        "no_characters",
        "no_usable_characters",
        "unmapped_characters",
    ),
    # a Word equation typed flat ("a2 + b2"): the author's own content, kept as typed, with an
    # optional note on its form. The reader writes the fix ACCEPTED with review "optional"
    # (`source/docx_reader.py`, `FLAT_CHECK`) and nothing re-tiers a source fix, so it never
    # asked: the row says what the reader does (review 98 S1; it asked on an unlisted code only)
    *_rows(NOTE, _E, "flat"),
    # --- tables
    # a Word table whose first row is a header only by the style's flag: a proposal about the
    # grid, written ACCEPTED with review "optional" (`source/docx_reader.py`, `HEADER_CHECK`),
    # so a note and never a decision (review 98 S1)
    *_rows(NOTE, _T, "default"),
    *_rows(
        FILE,
        _T,
        "symbol_mismatch",
        "sign_mismatch",
        "cell_mismatch",
        "row_mismatch",
        "text_mismatch",
        "text_at_edge",
        "no_pdf_text",
        "flattened_maths",
        "local_grid",
        # a header where its name is said of the wrong cells (`table_step.WRONG_HEADERS`)
        "header_problem",
        "no_headers",
        "numbers_not_a_table",
    ),
    *_rows(
        READERS,
        _T,
        "grid_size_differs",
        "spans_differ",
        "differs_from_table_reading",
        # the main model did not read the table (it failed, or the answer would not fit its
        # output room) and the cheap model's reading stands unread by it
        "fallback_not_reread",
    ),
    *_rows(NOTHING_MADE, _T, "grid_invalid"),
    *_rows(
        NOTE,
        _T,
        # the same rule as an equation's: a style difference is a heuristic about a font
        "style_mismatch",
        "whitespace_differs",
        "style_cosmetic",
        "row_headers_dropped",
        # the table has headers, and one of its header rows or columns is irregular
        "header_irregular",
        # the reader saw the page, and no cell of the table is a header there
        "none_printed",
        "written_as_text",
        "no_text_layer",
        "read_low",
        "read_medium",
    ),
    # --- figures (pictures): a part the model says it could not read. (Under 0.4 it says it
    # cannot tell what the picture shows, `figure_step`; `below_accept` is the confidence bar
    # that results stored before had, and nothing raises it for a figure now)
    *_rows(UNDER_LINE, _F, "long_description_unsure", "below_accept"),
    *_rows(GEOMETRY, _F, "omitted_region"),
    # (`values_not_in_text`: values the model calls printed, and the PDF's own text there has
    # numbers and not these)
    *_rows(FILE, _F, "decorative_conflict", "source_alt_unchecked", "values_not_in_text"),
    # (what a figure holds can be a table or text of the page: its close-up gave nothing, and the
    # first reading stands)
    *_rows(NOTE, _T | _P, "fallback_answer"),
    # the main model could not answer and the cheap model's description stands unread by it
    *_rows(READERS, _F, "fallback_not_reread"),
    *_rows(
        NOTE,
        _F,
        "too_long",
        "redundant_prefix",
        "values_from_image",
        "values_printed_unchecked",
        "fallback_answer",
        "decoration_by_rule",
        "decoration_unproven",
        "image_page",
    ),
    # an image page's figure is a picture too: its reader's confidence stays a reason
    *_rows(UNDER_LINE, _F, "read_low", "read_medium"),
    # a picture of writing or of a table that was asked for and did not come back (cut off, too
    # long, unusable): its content is nowhere else (`figure_step.describe`)
    *_rows(NOTHING_MADE, _F, "illegible", "picture_writing_lost"),
    # --- headings: a heading is written as a heading either way; doubts are notes
    *_rows(NOTHING_MADE, _H, "heading.empty_text"),
    *_rows(UNDER_LINE, _H, "below_accept"),
    *_rows(
        NOTE,
        _H,
        "heading.weak_evidence",
    ),
    # writing inside a picture that the reader could not read: the description stands for it
    *_rows(NOTE, _F, "unread_in_picture"),
    # --- the words of a page read from its picture, and of layout's own doubts
    *_rows(NOTHING_MADE, _P, "illegible"),
    # a formula of the words, or of a figure's or table's caption, that did not validate: it
    # stays in the text as its LaTeX in brackets, unread as maths
    *_rows(NOTHING_MADE, _P | _F | _T, "inline_math_invalid"),
    *_rows(
        NOTE,
        _P,
        "image_page",
        "read_low",
        "read_medium",
        # the page check found words of the page's text left out of the reading (S3): a note on
        # the page's first paragraph, optional tier (`page_reader_build.add_omitted_words_notes`)
        "words_omitted",
    ),
    # (the same note where the page has no paragraph to hold it: a table, a figure or an equation)
    *_rows(NOTE, _T | _F | _E, "words_omitted"),
    # an image page the main model could not read: the fallback model's reading stands unread
    *_rows(READERS, _P, "fallback_not_reread"),
    # the page reader said it was unsure of words or a symbol and the doubt could not be put on
    # the thing it is about (no place to offer the other reading, or more doubts than a card holds)
    *_rows(READERS, _P | _E | _T | _F, "reader_doubt"),
    # ... and a doubt that is no question: a full stop or a comma, a letter's style, or a label
    # inside a picture whose description stands (`reading_alternatives.matters`)
    *_rows(NOTE, _ALL, "doubt_noted"),
    # a second model call that saw the finished page beside its picture says a part is wrong
    *_rows(READERS, _ALL, "second_look"),
    # ... or is unsure how a part is said, which no picture settles (`finding_asks`)
    *_rows(NOTE, _ALL, "second_look_noted"),
    # the page reader said a figure's description cannot give what the task needs
    *_rows(NOTHING_MADE, _F, "description_not_enough"),
    *_rows(LAYOUT, _P, "text.rtl_order", "text.option_labels"),
    # lines of the PDF's own text that the reading of the page lacks, put back in their place.
    # A sentence's words are the file's own, so they are said and not asked about; a line with
    # maths is asked about, because a PDF stores a fraction or a power as letters in a row
    *_rows(NOTE, _P, "text.lines_added"),
    *_rows(LAYOUT, _P, "text.lines_missing"),
    # the finished page lacks the words of an element: every kind whose words the check holds
    # (`pipeline.output_audit.held_words`; an equation's are counted by another check)
    *_rows(LAYOUT, _P | _T | _F, "text.not_on_page"),
    # --- nothing usable was made, whatever the kind (`Fix.reason` of a failed or abstained fix)
    *_rows(
        NOTHING_MADE,
        _ALL,
        "invalid_latex",
        "invalid_alt",
        "invalid_table",
        "table_not_rebuilt",
        "not_data_table",
        # The main model's "not an equation" goes back to the PDF's words or a figure and asks
        # nobody (`pipeline.not_equation`); a fix with this reason that is left asks: a table's
        # cell, a mark inside a line with no characters, a verdict only the cheap model gave.
        "not_equation",
        "low_confidence",  # an abstained answer with nothing in it
        "crop_error",
        "internal_error",
    ),
    *_rows(
        SOURCE,
        _ALL,
        "source_figure_missing",
        "unknown_command",
        "source_formula_unread",  # a formula in a table's cells or caption, kept as TeX
    ),
    *_rows(SOURCE, _T, "source_table_picture"),  # a picture beside a table cell the reader dropped
    # --- stored results only: no step raises these now. A row here keeps an older result's fixes
    # read as they were asked (`tier_reasons`); its words are in `web.messages`.
    *_rows(FILE, _E, "mark_mismatch", "box_ends", "script_lost", "script_added", "script_moved"),
    *_rows(NOTE, _E, "single_reading", "flag_policy"),
    *_rows(NOTE, _P, "maths_checked"),
    *_rows(
        NOTE,
        _H,
        "heading.all_caps",
        "heading.very_short",
        "heading.list_like",
        "heading.sentence_like",
        "heading.numbered_unconfirmed",
        "heading.level_repaired",
        "heading.repeated_label",
    ),
)
_BY_KIND: dict[tuple[Kind, str], Reason] = {
    (kind, row.code): row for row in REASONS for kind in row.kinds
}
# A `Fix.reason` that starts with one of these asks too: the model gave no usable answer, or the
# job's money was gone before it was asked.
NOTHING_MADE_PREFIXES = ("model_", "budget_")


def reason_of(kind: Kind, code: str | None) -> Reason | None:
    """The row of the list for a code on a kind of fix; None for a code nobody has classified."""
    return _BY_KIND.get((kind, code)) if code else None


# Pairs already logged, by (job, kind, code): a mistake in a step is the same mistake on every
# element of the job, and a pair `asks` meets is asked again at every page view. The job's id is
# on every log line (the worker binds it for a conversion, the review and re-read routes for a
# page view, `observability.logging.job_log_context`), so a line says which upload; code that
# runs with no job (a command line run, a thread that did not copy the context) is one job,
# None. Bounded: the oldest are forgotten first.
_REPORTED_MAX = 512
_reported: dict[tuple[str | None, str, str], None] = {}
_reported_lock = threading.Lock()
# Where a pair goes instead of the log: the conversion child has no log of its own, so it sends
# each pair to its parent (`web.conversion_child`), which logs it under the job's context
# (`report_pair`). None in every other process.
_sink: Callable[[Kind, str, str | None], None] | None = None


def send_reports_to(sink: Callable[[Kind, str, str | None], None] | None) -> None:
    """Send the pairs `asks` and `required` report (kind, code, element id) to `sink`, once per
    pair in this process, instead of logging them; None logs them again."""
    global _sink
    _sink = sink


def _report(kind: Kind, code: str, row: Reason | None, element_id: str | None) -> None:
    """Log, once per job, a pair the closed list does not make a decision of: a code it does not
    hold for this kind, or holds as a note. Category codes and ids only (never the document's
    text); `element_id` is the first element that met it."""
    job = structlog.contextvars.get_contextvars().get("job_id")
    key = (job, kind.value, code)
    with _reported_lock:
        if key in _reported:
            return
        _reported[key] = None
        while len(_reported) > _REPORTED_MAX:
            del _reported[next(iter(_reported))]
    if _sink is not None:
        _sink(kind, code, element_id)
        return
    _log.error(
        "a decision for %s was asked for %r, which the closed list of reasons %s (element %s)",
        kind.value,
        code,
        "does not hold" if row is None else "holds as a note",
        element_id or "unknown",
    )


def report_pair(kind: Kind, code: str, element_id: str | None) -> None:
    """Log a pair another process met (the conversion child): the same line, once per job, under
    the context of the caller. A pair that is a row that asks is no mistake and is not logged."""
    row = reason_of(kind, code)
    if row is None or not row.asks:
        _report(kind, code, row, element_id)


def asks(
    kind: Kind,
    code: str | None,
    *,
    element_id: str | None = None,
) -> bool:
    """Does this reason ask a person to decide, on this kind of fix? The one function every step
    asks. A code the list does not hold asks (fail closed) and is logged, like `required` does,
    once per job with the element id the caller has: nobody checked what it means, and the test
    that scrapes the pipeline's codes (`tests/test_web_review_messages.py`) fails until it is a
    row."""
    if code and code.startswith(NOTHING_MADE_PREFIXES):
        return True
    row = reason_of(kind, code)
    if row is None:
        if code:
            _report(kind, code, None, element_id)
        return True
    return row.asks


def asks_check(
    kind: Kind,
    check: Check,
    *,
    element_id: str | None = None,
) -> bool:
    """Does this check, as it stands on a fix, ask a person to decide? A check that passed does
    not; an error-level check (the output would be unusable) does; a warning goes by its code."""
    if check.passed:
        return False
    if check.severity == "error":
        return True
    return asks(kind, check.code or check.name, element_id=element_id)


# The codes that say a reading was held against nothing: a picture of an equation (no text layer)
# or a region with no characters the comparison could use (`equation_step.not_compared`).
UNCHECKED_CODES = frozenset(
    {"no_text_layer", "no_characters", "no_usable_characters", "unmapped_characters"}
)
# The check written when the page reader's reading of the same formula agrees (a second reader).
_PAGE_READING_AGREES = "equation.page_reading"


def unchecked_under_line(
    kind: Kind, checks: Sequence[Check], confidence: float | None, line: float
) -> bool:
    """Does a reading no check could hold ask on its confidence? Where nothing in the file or a
    second reader can be held against it (`UNCHECKED_CODES`, and no agreeing page reading), the
    model's own confidence is all there is, as for a picture: under `line` a person decides
    (reason `below_accept`). Anywhere else the confidence is not a reason."""
    if confidence is None or confidence >= line or reason_of(kind, BELOW_ACCEPT) is None:
        return False
    if any(c.passed and c.name == _PAGE_READING_AGREES for c in checks):
        return False
    return any(c.code in UNCHECKED_CODES for c in checks)


def required(
    code: str,
    kind: Kind,
    *,
    element_id: str | None = None,
) -> Literal["required"]:
    """The tier of a fix a step makes a decision of for this reason: the one place a step says
    "required" about a reason. Always "required": a step that asks has a reason to. A pair the
    list does not hold for this kind (nobody classified it) or holds as a note is a mistake in
    the code, and it is logged once per job with the element id the caller has; it still asks, and
    never raises out of a step or a source reader (a job must not fail for a reason a person can
    decide). `tests/test_web_review_messages.py` reads every call of this function and fails
    until each pair it can make is a row that asks (a person's own edit, `web.page_edits`, is no
    step and sets its tier as a person chose it)."""
    if code.startswith(NOTHING_MADE_PREFIXES):
        return "required"
    row = reason_of(kind, code)
    if row is None or not row.asks:
        _report(kind, code, row, element_id)
    return "required"


def ask_if_checked(fix: Fix) -> bool:
    """A check was added to a fix after its step ran: when it asks and the fix is not a required
    decision yet, make it one (waiting, tier required). Returns whether it did."""
    if tier_for(fix) == "required":
        return False
    if not any(asks_check(fix.kind, c, element_id=fix.element_id) for c in fix.checks):
        return False
    fix.status = Status.NEEDS_REVIEW
    fix.review = "required"
    return True


def sources_of(fix: Fix) -> list[str]:
    """The sources that raised this decision, the one that opened it first. A fix with none
    named is the pipeline's own flag (every result stored before sources existed)."""
    return list(fix.sources) or [PIPELINE]


def add_source(fix: Fix, name: str, code: str) -> None:
    """One cause, one card: a source that flags a fix already asked for adds its name to it
    and raises nothing new; on a fix that is not asked for yet it opens the decision, for `code`
    (`required`: a code that is on the list for this kind). A name outside `SOURCES` is
    refused."""
    if name not in SOURCES:
        raise ValueError(f"not a source of decisions: {name}")
    if tier_for(fix) == "required":
        if name not in sources_of(fix):
            fix.sources = [*sources_of(fix), name]
    else:
        fix.sources = [name]
        fix.review = required(code, fix.kind, element_id=fix.element_id)


def source_class(name: str) -> str:
    """ "doubt" or "rule" for a source name; the pipeline's for a name not in the table."""
    return SOURCES[name if name in SOURCES else PIPELINE].flag


# --------------------------------------------------------------------------- tier and risk


def tier_for(fix: Fix) -> Review:
    """The tier of a fix, decided here and nowhere else: a fix is a required decision when the
    pipeline asked for one (`Fix.review`, which a review never changes) or when it is waiting
    for a person whatever its stored tier says (a result stored before tiers existed).
    Optional and none are what the pipeline stored."""
    if fix.review == "required" or fix.pending:
        return "required"
    return fix.review


def risk_rank(fix: Fix) -> int:
    """The risk band of a required decision, 1 (highest) to 5. The band fixed when the
    decision was asked (`Fix.band`, see `stamp`), else read from the fix as it is now."""
    if fix.band is not None:
        return fix.band
    row = SOURCES[sources_of(fix)[0]]
    if row.band is not None:
        return row.band
    if fix.kind is Kind.HEADING:
        return 5
    if (
        fix.kind in (Kind.EQUATION, Kind.FIGURE, Kind.TABLE)
        and fix.status in KEPT_ORIGINAL_STATUSES
    ):
        return 1
    return 4 if tier_reasons(fix) == [BELOW_ACCEPT] else 2


def stamp(fixes: Iterable[Fix]) -> None:
    """Fix the band of every required decision that has none, as the pipeline leaves it: a
    review changes the checks and the status the band is read from, and the review order must
    not move while a person works."""
    for fix in fixes:
        if fix.band is None and tier_for(fix) == "required":
            fix.band = risk_rank(fix)


def _answer(fix: Fix, element: Element) -> tuple[object, ...] | None:
    """What a person says yes to when they accept this fix: two fixes with equal answers and the
    same doubt are one question. None where the second look found something (each finding is its
    own question), when there is nothing to say yes to, for a table or a
    heading, whose answer depends on its own place, and for a proposal that is more than the card
    of several places draws (`Fix.group_key`: the picture and the alt text or the maths): another
    reading, a long description, facts, a table."""
    if element.findings:
        return None
    if fix.kind is Kind.EQUATION and fix.equation is not None:
        if fix.equation.other_latex:
            return None
        # The text the PDF has for it is half of the doubt (`equation.text_layer`).
        return (fix.kind, fix.equation.latex, fix.equation.display, element.text)
    if fix.kind is Kind.FIGURE and fix.figure is not None:
        if fix.figure.decorative:
            return (fix.kind, None)
        more = (fix.figure.long_description, fix.figure.facts, fix.figure.data_table)
        if fix.figure.alt.strip() and not any(more):
            return (fix.kind, fix.figure.alt)
    if fix.kind in (Kind.PARAGRAPH, Kind.LIST_ITEM) and fix.reason in PAGE_TEXT_DOUBTS:
        return (Kind.PARAGRAPH,)
    return None


def finding_asks(finding: PageFinding, element: Element) -> bool:
    """Is what the second look says of `element` a question for a person, or a note? The picture
    settles what the page has, so a doubt about that asks. It does not settle how a sentence is
    best said, so a doubt about the spoken words of plain text is a note. What is said of a
    formula or a table is more than wording: a sign, or the header a value belongs to."""
    if finding.sure or finding.view != "listen":
        return True
    return element.kind not in _PLAIN_TEXT or bool(INLINE_MARKER_RE.search(element.text or ""))


_PLAIN_TEXT = (Kind.PARAGRAPH, Kind.LIST_ITEM, Kind.HEADING)
_LATEX_TOKEN = re.compile(r"\\[A-Za-z]+|\\.|\S")


def _holds(latex: str, symbol: str) -> bool:
    """Does `symbol` stand anywhere in `latex`, token for token ("w" does not in "\\omega")?"""
    have, want = (f" {' '.join(_LATEX_TOKEN.findall(s))} " for s in (latex, symbol))
    return want in have


def doubted_symbols(fix: Fix, element: Element | None) -> frozenset[tuple[str, str]] | None:
    """The (reading, other reading) pairs an equation is asked about, when one answer about those
    letters answers all it is asked; else None. A hand writes a letter alike everywhere, so one
    look settles it for a page; it says nothing about a digit or a sign in another formula. And
    the answer is about the letter wherever it stands in the formula, so none of them may be one
    the reader was sure of."""
    choices = element.alternatives if element is not None else None
    if element is None or choices is None or element.findings or fix.equation is None:
        return None
    if fix.equation.other_latex or fix.equation.latex != choices.latex:
        return None
    if tier_reasons(fix) != ["reader_doubt"] or len(choices.symbols) != len(element.doubts):
        return None
    if any(len(s.options) != 1 for s in choices.symbols):
        return None
    if any(d.aside or not d.alt for d in element.doubts):
        return None
    pairs = frozenset((d.reading, d.alt) for d in element.doubts)
    if not all(notation.is_letter(symbol) for pair in pairs for symbol in pair):
        return None
    if len({reading for reading, _ in pairs}) != len(pairs):
        return None
    sure = choices.latex
    for doubted in sorted(choices.symbols, key=lambda s: s.start, reverse=True):
        sure = f"{sure[: doubted.start]} {sure[doubted.end :]}"
    return None if any(_holds(sure, reading) for reading, _ in pairs) else pairs


def join_places(fixes: Iterable[Fix], elements: Iterable[Element]) -> None:
    """One cause, one card: the waiting decisions of one page with the same doubt share a
    `Fix.group_key`: places with the same answer, and formulas unsure of the same letters
    (`doubted_symbols`: "ω or w" in nine of them). A page, because the card shows every place and
    one look has to take them in. Each place keeps its own fix, so it can still be answered
    alone."""
    by_id = {element.id: element for element in elements}
    places: dict[tuple[object, ...], list[Fix]] = {}
    for fix in fixes:
        element = by_id.get(fix.element_id)
        if element is None or fix.group_key or not fix.pending or tier_for(fix) != "required":
            continue
        symbols = doubted_symbols(fix, element)
        answer = _answer(fix, element) if symbols is None else (symbols,)
        if answer is not None:
            question = (element.page, tuple(tier_reasons(fix)), *answer)
            places.setdefault(question, []).append(fix)
    for members in places.values():
        if len(members) > 1:
            for fix in members:
                fix.group_key = SAME_GROUP_PREFIX + members[0].element_id
                fix.group_size = len(members)


@dataclass(frozen=True)
class StoppingLine:
    """Where the review can stop: the decisions of the bands above the line (1 to 3) that are
    made and those still open, and the ones below it (4 and 5) still open."""

    above_made: int
    above_open: int
    below_open: int

    @property
    def reached(self) -> bool:
        """There were decisions above the line, all are made, and some below it are left."""
        return self.above_made > 0 and self.above_open == 0 and self.below_open > 0


def stopping_line(fixes: Iterable[Fix]) -> StoppingLine:
    """The decisions above and below the stopping line, each counted as one (a group of
    repeated headings is one). A decision's band is its first member's."""
    made = above = below = 0
    for unit in units(f for f in fixes if tier_for(f) == "required"):
        low = risk_rank(unit[0]) > STOP_AFTER_BAND
        if any(f.pending for f in unit):
            below += low
            above += not low
        else:
            made += not low
    return StoppingLine(made, above, below)


def units(fixes: Iterable[Fix]) -> list[list[Fix]]:
    """Fixes as decisions: the members of one group (`Fix.group_key`) together (in the order
    they come), every other fix on its own. Units keep the order of their first member."""
    out: list[list[Fix]] = []
    groups: dict[str, list[Fix]] = {}
    for fix in fixes:
        if fix.group_key:
            if fix.group_key not in groups:
                groups[fix.group_key] = []
                out.append(groups[fix.group_key])
            groups[fix.group_key].append(fix)
        else:
            out.append([fix])
    return out


def required_decisions(fixes: Iterable[Fix]) -> int:
    """Decisions the pipeline asked for (its tiers, whatever a reviewer did since)."""
    return len(units(f for f in fixes if tier_for(f) == "required"))


@dataclass(frozen=True)
class Decision:
    """One decision the pipeline asked for: where it is, what it is about and why."""

    page: int | None  # 0-based, the page of its first member; None when no element holds it
    kind: str
    reasons: tuple[str, ...]  # `tier_reasons` of its members, sorted, no repeats
    members: int = 1  # the fixes decided together (more than 1: a group)
    band: int = 5  # `risk_rank` of its first member
    sources: tuple[str, ...] = (PIPELINE,)  # who raised it, the opener first (`Fix.sources`)
    element: str | None = None  # the element id of its first member (the same upload, later)


def decisions(result: DocumentResult) -> list[Decision]:
    """The decisions `required_decisions` counts for a document, one row each, in order."""
    page_of = {element.id: element.page for element in result.elements}
    return [
        Decision(
            page=page_of.get(unit[0].element_id),
            kind=unit[0].kind.value,
            reasons=tuple(sorted({code for fix in unit for code in tier_reasons(fix)})),
            members=len(unit),
            band=risk_rank(unit[0]),
            sources=tuple(dict.fromkeys(name for fix in unit for name in sources_of(fix))),
            element=unit[0].element_id,
        )
        for unit in units(fix for fix in result.fixes if tier_for(fix) == "required")
    ]


def open_decisions(fixes: Iterable[Fix]) -> int:
    """Decisions still waiting now: a group counts while any member is waiting. The count
    `review_load` gives (`ReviewLoad.open_decisions`), so no two callers can differ."""
    return review_load(list(fixes)).open_decisions


# Codes that asked in results still stored, and are notes now.
ASKED_ONCE = frozenset({"course_notation_mismatch"})


def tier_reasons(fix: Fix) -> list[str]:
    """Why a fix has its tier, as content-free codes (sorted, no repeats).

    Required: what asked. Its `Fix.reason` (failed, abstained), the group marker for a
    repeated heading, the failed checks that ask (`REASONS`; a code nobody classified asks),
    or `below_accept` when none does and only the confidence held it back. A note beside them
    (a description that is too long) asked nobody and is no reason. Optional: its failed
    checks (the notes). None: nothing. Only a heading group is a repeated label: the pages
    kept as images with one reason ("pg-" groups) say so by their own reason.
    """
    tier = tier_for(fix)
    if tier == "none":
        return []
    failed = [c for c in fix.checks if not c.passed]
    codes = named = {c.code or c.name for c in failed}
    if tier == "required":
        codes = set(named)
        for check in failed:
            row = reason_of(fix.kind, check.code or check.name)
            if check.severity != "error" and row is not None and not row.asks:
                codes.discard(check.code or check.name)
        if fix.reason:
            codes.add(fix.reason)
        if fix.group_key and fix.kind is Kind.HEADING:
            codes.add(REPEATED_LABEL)
        if not codes:
            # (a result stored when one of its notes was a question still waits for that one)
            codes = named & ASKED_ONCE if fix.review == "required" else set()
            codes = codes or {BELOW_ACCEPT}
    return sorted(codes)


# What people did, per decision (`action_of`). A heading group is one decision.
OPEN = "open"  # still waiting for a person
ACCEPTED = "accepted"  # a person accepted the proposal, every check of it passing
ACCEPTED_FAILING = "accepted_failing_check"  # kept although it differs from the original
EDITED = "edited"  # a person changed the proposal
KEPT_IMAGE = "kept_as_image"  # a person kept the original picture
DECORATIVE = "marked_decorative"  # a person marked a figure as decoration
UNOPENED = "optional_unopened"  # accepted by the tool with a note nobody has opened
# Failed checks that say the reading differs from the original where that changes the meaning. An
# edit that fails one is used only with "Use my edit anyway" (`web.edit_check`): that is the
# person's own typing, so the letter styles a proposal no longer asks about (`REASONS`) count too.
# Any other failed check only says why the item was worth a look, and the person has looked.
MEANING_CODES = frozenset(
    {
        "symbol_mismatch",
        "text_layer_mismatch",
        "style_mismatch",
        "course_notation_mismatch",
        "glyph_style_mismatch",
        "sign_mismatch",
        "number_mismatch",
        "case_mismatch",
        "species_mismatch",
        "accent_mismatch",
    }
)
DECIDED_ACTIONS = (ACCEPTED, ACCEPTED_FAILING, EDITED, KEPT_IMAGE, DECORATIVE)
ACTIONS = (OPEN, *DECIDED_ACTIONS, UNOPENED)


def action_of(unit: Sequence[Fix]) -> str | None:
    """What happened to one decision: still `OPEN`, one of `DECIDED_ACTIONS` when a person
    decided it, `UNOPENED` for an optional note nobody acted on, or None for an item the
    tool accepted with nothing to note (nobody was asked, nobody looked)."""
    if any(f.pending for f in unit):
        return OPEN
    decided = [f for f in unit if f.decided_by_reviewer]
    if decided:
        fix = decided[0]
        if fix.kind is not Kind.HEADING and fix.status in KEPT_ORIGINAL_STATUSES:
            return KEPT_IMAGE
        if fix.figure is not None and fix.figure.decorative and fix.kind is Kind.FIGURE:
            return DECORATIVE
        # a heading made bold text; a table changed by hand and then accepted
        if fix.status in (Status.EDITED, Status.REJECTED) or fix.by_hand:
            return EDITED
        differs = any(c.code in MEANING_CODES for f in decided for c in f.failed_checks)
        return ACCEPTED_FAILING if differs else ACCEPTED
    if any(f.optional_note for f in unit):
        return UNOPENED
    return None


@dataclass
class ReviewLoad:
    """Counts for one document (or many): what the pipeline asked a person to look at."""

    required_decisions: int = 0  # units: a heading group counts once
    required_fixes: int = 0
    optional: int = 0
    none: int = 0
    # Per kind (a fix's `Kind`: "equation", "figure", "heading", "table", and "paragraph" or
    # "list_item" for a page read from its picture or a text decision) and per reason code.
    required_by_kind: Counter[str] = field(default_factory=Counter)  # decisions
    optional_by_kind: Counter[str] = field(default_factory=Counter)
    required_by_reason: Counter[str] = field(default_factory=Counter)  # fixes
    # Required decisions by risk band ("1" to "5"), by the source that opened them and by the
    # class of that source ("doubt" or "rule", counted apart: decision A16.3).
    required_by_band: Counter[str] = field(default_factory=Counter)
    required_by_source: Counter[str] = field(default_factory=Counter)
    required_by_class: Counter[str] = field(default_factory=Counter)
    optional_by_reason: Counter[str] = field(default_factory=Counter)
    # What people did since, per decision (`ACTIONS`), over every fix that can wait for a
    # person, of any kind (as the tier counts above are). Not in `as_dict`: the eval reports
    # what the pipeline asked for.
    actions: Counter[str] = field(default_factory=Counter)
    # Optional notes a person acted on (pressed "Looks right", edited, kept the picture): with
    # `unopened`, every optional note. The screens' "N of M notes checked" (`notes`).
    checked_notes: int = 0

    @property
    def notes(self) -> int:
        """Optional notes, checked or not: a heading group counts once."""
        return self.checked_notes + self.unopened

    @property
    def open_decisions(self) -> int:
        """Decisions still waiting for a person: what makes a file a draft."""
        return self.actions[OPEN]

    @property
    def decided(self) -> int:
        """Decisions a person made."""
        return sum(self.actions[a] for a in DECIDED_ACTIONS)

    @property
    def unopened(self) -> int:
        """Optional notes nobody opened: never counted as reviewed."""
        return self.actions[UNOPENED]

    @property
    def flagged(self) -> int:
        """Decisions the tool flagged (asked for, or noted) or a person made."""
        return sum(self.actions.values())

    def add(self, other: ReviewLoad) -> None:
        self.required_decisions += other.required_decisions
        self.required_fixes += other.required_fixes
        self.optional += other.optional
        self.none += other.none
        self.required_by_kind.update(other.required_by_kind)
        self.optional_by_kind.update(other.optional_by_kind)
        self.required_by_reason.update(other.required_by_reason)
        self.required_by_band.update(other.required_by_band)
        self.required_by_source.update(other.required_by_source)
        self.required_by_class.update(other.required_by_class)
        self.optional_by_reason.update(other.optional_by_reason)
        self.actions.update(other.actions)
        self.checked_notes += other.checked_notes

    def as_dict(self) -> dict:
        return {
            "required_decisions": self.required_decisions,
            "required_fixes": self.required_fixes,
            "optional": self.optional,
            "none": self.none,
            "required_by_kind": dict(sorted(self.required_by_kind.items())),
            "optional_by_kind": dict(sorted(self.optional_by_kind.items())),
            "required_by_reason": dict(sorted(self.required_by_reason.items())),
            "required_by_band": dict(sorted(self.required_by_band.items())),
            "required_by_source": dict(sorted(self.required_by_source.items())),
            "required_by_class": dict(sorted(self.required_by_class.items())),
            "optional_by_reason": dict(sorted(self.optional_by_reason.items())),
        }


def review_load(fixes: Sequence[Fix]) -> ReviewLoad:
    """The pipeline's tiers for these fixes, whatever their kind: its `required_decisions`
    is `required_decisions(fixes)`, the number the review screen counts. And what people did
    since (`ReviewLoad.actions`)."""
    load = ReviewLoad()
    for unit in units(f for f in fixes if tier_for(f) == "required"):
        opener = sources_of(unit[0])[0]
        load.required_decisions += 1
        load.required_by_kind[unit[0].kind.value] += 1
        load.required_by_band[str(risk_rank(unit[0]))] += 1
        load.required_by_source[opener] += 1
        load.required_by_class[source_class(opener)] += 1
    for fix in fixes:
        tier = tier_for(fix)
        if tier == "required":
            load.required_fixes += 1
            load.required_by_reason.update(tier_reasons(fix))
        elif tier == "optional":
            load.optional += 1
            load.optional_by_kind[fix.kind.value] += 1
            load.optional_by_reason.update(tier_reasons(fix))
        else:
            load.none += 1
    for unit in units(fixes):
        if (action := action_of(unit)) is not None:
            load.actions[action] += 1
            if action in DECIDED_ACTIONS and unit[0].review == "optional":
                load.checked_notes += 1
    return load

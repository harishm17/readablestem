"""Notices that follow from the fixes, and one list of notices for the job page.

A notice (`core.types.Notice`) is something the job page lists beyond the review
decisions: "Not handled in this file" (review "required" or "none") and "Worth a look"
(review "optional"). It never adds a decision: when one is needed, the decision is the
fix with the same `element_id`, and only fixes count.

Some notices are facts about a fix, so they are derived here from the fixes rather than
written by the steps (the figure and table work only set their fix fields):

- `table_not_rebuilt` (required): a table shown as an image of the original, because
  the step did not rebuild it, a spend cap stopped it, or the reviewer kept the image;
- `scanned_page`, `handwritten_page`, `unread_page`, `page_read_failed` (required): the
  figure that stands for a page kept as its image (scanned, handwritten, painted with
  nothing read from it, or one that layout raised on), `reader_service_failed`,
  `reader_limit_reached`, `reader_answer_unusable` (required): the same for a page the page
  reader took and did not build (`page_type.UNREAD_BY_READER`), `page_not_rendered` (required):
  the figure that stands for a page that could not be drawn at all (nothing was read from
  it and there is no picture of it), and `handwriting_on_page`
  (required): the image of handwriting on a typed page.
  Their decision is the figure's fix, one per reason for the whole document
  (`pipeline.page_type`, `run.PAGE_GROUP_PREFIX`);
- `table_header_missing` (optional): a table that goes on from the page before and has no
  header row, which could not be taken from the part before (`assemble_tables.carry_headers`),
  and `table_header_carried` (optional): one that is written with the header row of the part
  before, which the review card of the part does not show (the grid stored for it has none);
- `handwritten_page` and `handwriting_on_page` (optional) for a page the page reader converted
  (`from_medium`): derived from `Element.medium` and the `handwritten` runs, one line each for
  the document, so a converted handwritten page has its notice too;
- `layer_words_noted` (optional): the pages that have a note of kind "layer" (`from_layer_notes`),
  one line for the document with the first page and how many: words the reading had left out
  were put back from the page's own text, or a number, sign or unit differs from it; noted for
  the reviewer, never for the student;
- `reader_noted`, `reader_noted_estimate` and `reader_noted_exam` (`from_reader_notes`): the
  pages the page reader left a note to the reviewer on. Only the last two ask for a look: values
  it estimated from a chart, and, in a file with a described figure, the "Exam or quiz" choice;
- `colour_only` (optional): a figure with `FigureFix.colour_only`;
- `long_description_missing` (optional): a chart or diagram without a long
  description, when long descriptions are on;
- `picture_writing_not_transcribed` (optional): a figure of role `text-image` or `table-image`
  (the figure step's or the page reader's) with no transcription, so the picture holds writing
  that is described and not transcribed (`figure_step.picture_writing_untranscribed`). A notice
  only; when the transcription was asked for and lost (`picture_writing_lost`, a required
  decision of the figure's own fix), the notice waits until the decision is answered.

and two follow from layout's reasons on the text: `option_labels` and `rtl_text`
(required), a paragraph or list item that holds several answer options, or right-to-left
words in the order the PDF gives them. Each has a decision, the paragraph or list item's own
fix (`text_decisions`, reason `text.option_labels` or `text.rtl_order`), and its notice is
derived from that fix while the decision waits (`from_fixes`); a stored result from before
the decision existed has only the element's reason, and `from_reasons` still lists it, with
no decision behind it. And one follows from the text itself
(`from_runs`): `struck_text` (optional), a paragraph,
list item or heading with words the page strikes through, kept and marked as deleted
(`Element.runs`). A reviewer's text edit that changes the struck words takes the mark off,
and the notice goes with it.

Other notices (the text pass's links, colour and language codes, layout facts) come
with the result and are merged in unchanged. `current(result)` derives the fix-based
ones again from the fixes as they are now, so the job page stays true after review
decisions (a table rebuilt by hand is no longer "not rebuilt").

Content-free: codes, pages, element ids and counts only (rule 1).
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping

from readablestem.core import triage
from readablestem.core.page_checks import TABLE, Section, make
from readablestem.core.types import (
    KEPT_ORIGINAL_STATUSES,
    DocumentResult,
    Element,
    Fix,
    Kind,
    Notice,
    Status,
)

TABLE_NOT_REBUILT = "table_not_rebuilt"
SCANNED_PAGE = "scanned_page"
HANDWRITTEN_PAGE = "handwritten_page"
UNREAD_PAGE = "unread_page"
PAGE_READ_FAILED = "page_read_failed"
PAGE_NOT_RENDERED = "page_not_rendered"
READER_SERVICE_FAILED = "reader_service_failed"
READER_LIMIT_REACHED = "reader_limit_reached"
READER_ANSWER_UNUSABLE = "reader_answer_unusable"
HANDWRITING_ON_PAGE = "handwriting_on_page"
COLOUR_ONLY = "colour_only"
LONG_DESCRIPTION_MISSING = "long_description_missing"
PICTURE_WRITING_NOT_TRANSCRIBED = "picture_writing_not_transcribed"
STRUCK_TEXT = "struck_text"
LAYER_WORDS_NOTED = "layer_words_noted"
# The page reader's own notes to the reviewer (`DocumentResult.reader_notes`). Those that say the
# "Exam or quiz" choice looks wrong (the prompt calls it "the exam option"), and those that say a
# value is an estimate, have their own line.
READER_NOTED, READER_NOTED_EXAM = "reader_noted", "reader_noted_exam"
READER_NOTED_ESTIMATE = "reader_noted_estimate"
_ESTIMATE = re.compile(r"\bestimated?\b", re.IGNORECASE)
_EXAM_OPTION = re.compile(r"\bexam option\b[^.]*\boff\b", re.IGNORECASE)
TABLE_HEADER_MISSING = "table_header_missing"
TABLE_HEADER_CARRIED = "table_header_carried"
# Text decisions layout raises on a paragraph or list item (`Element.reasons`), WS2.4a and
# SW54a: options run together in one block, and right-to-left words whose order the PDF's
# text layer does not give reliably. Both are "required": not handled in this file.
OPTION_LABELS = "option_labels"
RTL_TEXT = "rtl_text"
# Raised by the check of the finished page (`output_audit.text_off_page`), not by layout: an
# element of any kind the check holds to its words (`output_audit.held_words`: a paragraph, a
# list item, a heading, a table's cells and caption, a figure's caption) whose words are not in
# the page the student is given and that the page does not mark.
TEXT_NOT_ON_PAGE = "text_not_on_page"
# Raised by the check of a page's reading against its own text layer
# (`page_reader_layer_check`): a paragraph of the words the reading had left out, with maths in
# it. (One with none is an optional note.)
LINES_MISSING = "lines_missing"
TEXT_CODES = (OPTION_LABELS, RTL_TEXT, TEXT_NOT_ON_PAGE, LINES_MISSING)
# The reason of the decision each of those raises (`Fix.reason`), in the order one is chosen
# when a block has both: words in the wrong order change what is read more than run-together
# options do. The decision is the fix of the element itself, the shape a scanned page's
# paragraph has, so the review card, the counts and carry-over need no second one.
RTL_ORDER_REASON = "text.rtl_order"
OPTION_LABELS_REASON = "text.option_labels"
NOT_ON_PAGE_REASON = "text.not_on_page"
LINES_MISSING_REASON = "text.lines_missing"
TEXT_REASONS = {
    RTL_TEXT: RTL_ORDER_REASON,
    OPTION_LABELS: OPTION_LABELS_REASON,
    TEXT_NOT_ON_PAGE: NOT_ON_PAGE_REASON,
    LINES_MISSING: LINES_MISSING_REASON,
}
TEXT_NOTICE_OF = {reason: code for code, reason in TEXT_REASONS.items()}
TEXT_DECISION_KINDS = (Kind.PARAGRAPH, Kind.LIST_ITEM)


def about_words(fix: Fix) -> bool:
    """Is this a decision about the words of a paragraph, list item or heading: one that layout,
    the check of the finished page or the second look asked for? A person who changes, splits or
    leaves out the block, or makes it a heading, has answered it, also where the page reader was
    unsure of the same words; and an answer to it is carried to the next conversion."""
    asked = set(triage.sources_of(fix))
    if fix.kind is Kind.HEADING:
        return asked <= {"text", "second_look"}
    return fix.kind in TEXT_DECISION_KINDS and (
        fix.reason in TEXT_NOTICE_OF or "second_look" in asked or asked <= {"text"}
    )


def notes_words(fix: Fix) -> bool:
    """Is this an open note about the words of a paragraph, list item or heading: a small doubt of
    the page reader's or of the second look? A person who changes the words has answered it."""
    return (
        fix.status is Status.ACCEPTED
        and not fix.reviewed
        and fix.kind in (*TEXT_DECISION_KINDS, Kind.HEADING)
        and any(c.code in ("doubt_noted", "second_look_noted") for c in fix.checks)
    )


# The reasons of figures kept as images before any model work; each is its own notice
# code (`pipeline.page_type`).
KEPT_IMAGE_CODES = frozenset(
    {
        SCANNED_PAGE,
        HANDWRITTEN_PAGE,
        UNREAD_PAGE,
        PAGE_READ_FAILED,
        PAGE_NOT_RENDERED,
        HANDWRITING_ON_PAGE,
        READER_SERVICE_FAILED,
        READER_LIMIT_REACHED,
        READER_ANSWER_UNUSABLE,
    }
)
# Codes this module derives from the fixes; any stored notice with one of them is
# replaced by `current`.
DERIVED_CODES = frozenset(
    {
        TABLE_NOT_REBUILT,
        COLOUR_ONLY,
        LONG_DESCRIPTION_MISSING,
        PICTURE_WRITING_NOT_TRANSCRIBED,
        STRUCK_TEXT,
        LAYER_WORDS_NOTED,
        READER_NOTED,
        READER_NOTED_ESTIMATE,
        READER_NOTED_EXAM,
        TABLE_HEADER_MISSING,
        TABLE_HEADER_CARRIED,
        *TEXT_CODES,
    }
) | (KEPT_IMAGE_CODES)
# Figures that need more than short alt text (W3C "complex images").
# Where a notice is listed on the job page: `core.page_checks.Section`, from the table.
# Notices that record something found and converted, with no decision and nothing to check
# (a footnote kept where it falls, a block of program code kept as code) are counted under
# "Handled in this file", never listed as left out (F-043): the
# table's rows of section "handled".
# The language is a check on the document (SW20a): the owner confirms or changes it before the
# file is plainly "Converted", and the answer (`text_pass.set_document_language`) takes these off.
LANGUAGE_CODES = frozenset({"lang_assumed", "lang_mixed"})

# A PDF repaired when it was opened (`source_facts.repair_notices`). `file_cut_off`: its last
# pages are empty. It is required until the owner continues with the pages before them
# (`continue_cut_off`), which sets its `review` to "none" and nothing else: the notice stays,
# because the pages are still not in the file, and the summary says so from it
# (`checked.cut_off_of`). `file_repaired`: damaged and repaired, content on every page.
CUT_OFF = "file_cut_off"
REPAIRED = "file_repaired"
# A tagged PDF read as an untagged one: its tree was dropped when it was uploaded, before the
# tree was moved off the catalog instead (`core.structure_move`); only files stored then carry it.
STRUCTURE_IGNORED = "structure_ignored"


def cut_off_pages(notices: Iterable[Notice], *, open_only: bool = False) -> list[int]:
    """The 0-based empty last pages of a PDF that looks cut off; with `open_only`, only while
    the owner has not answered."""
    return [
        page
        for n in notices
        if n.code == CUT_OFF and n.page is not None and (n.review == "required" or not open_only)
        for page in range(n.page, n.page + n.count)
    ]


def continue_cut_off(result: DocumentResult) -> DocumentResult:
    """The result with the owner's answer "continue with the pages before the empty ones":
    the notice no longer holds the document back. It is kept, so every surface still says the
    pages are not in the file."""
    notices = [
        n.model_copy(update={"review": "none"}) if n.code == CUT_OFF else n for n in result.notices
    ]
    return result.model_copy(update={"notices": notices})


def section(notice: Notice) -> Section:
    """Where the row says, else "Not handled in this file" for a line that holds the document
    and for the other required and none, "Worth a look" for optional."""
    row = TABLE.get(notice.code)
    if row is not None and (row.section is not None or row.holds):
        return row.section or "not_handled"
    return "worth_checking" if notice.review == "optional" else "not_handled"


def _not_rebuilt(fix: Fix) -> bool:
    """A table shown as an image of the original: the step did not rebuild it ("table
    not rebuilt", or a spend cap stopped it), or the reviewer kept the image. A table
    whose rebuilt grid is used (accepted, waiting, or rebuilt by the reviewer) is not."""
    return fix.kind is Kind.TABLE and fix.status in KEPT_ORIGINAL_STATUSES


def _missing_long_description(fix: Fix) -> bool:
    """A chart or diagram asked for a long description but left without
    one: the figures work's own rule (`figure_step.long_description_missing`)."""
    from readablestem.pipeline import figure_step

    return fix.kind is Kind.FIGURE and figure_step.long_description_missing(fix)


def _writing_not_transcribed(fix: Fix) -> bool:
    """A picture of writing with no transcription (`figure_step.picture_writing_untranscribed`)."""
    from readablestem.pipeline import figure_step

    return figure_step.picture_writing_untranscribed(fix)


def from_fixes(elements: Iterable[Element], fixes: Iterable[Fix]) -> list[Notice]:
    """The notices that follow from these fixes, one per (code, element), in reading order."""
    from readablestem.pipeline import assemble_tables  # (it imports the layout, which imports this)

    elements = sorted(elements, key=lambda e: e.order)
    fixes = list(fixes)
    page_of = {e.id: e.page for e in elements}
    found: list[Notice] = []
    seen: set[tuple[str, str]] = set()

    def add(code: str, fix: Fix) -> None:
        if (code, fix.element_id) in seen:
            return
        seen.add((code, fix.element_id))
        found.append(make(code, page=page_of.get(fix.element_id), element_id=fix.element_id))

    for fix in fixes:
        if _not_rebuilt(fix):
            add(TABLE_NOT_REBUILT, fix)
        if fix.kind is Kind.FIGURE and fix.reason in KEPT_IMAGE_CODES:
            add(fix.reason, fix)
        if fix.figure is not None and fix.figure.colour_only:
            add(COLOUR_ONLY, fix)
        if _missing_long_description(fix):
            add(LONG_DESCRIPTION_MISSING, fix)
        if _writing_not_transcribed(fix) and not fix.pending:  # (a pending one is its own card)
            add(PICTURE_WRITING_NOT_TRANSCRIBED, fix)
        if fix.pending and fix.reason in TEXT_NOTICE_OF:
            add(TEXT_NOTICE_OF[fix.reason], fix)
    first: dict[str, Fix] = {}
    for fix in fixes:
        first.setdefault(fix.element_id, fix)
    carried, refused = assemble_tables.carry_headers(elements, first)
    for part in refused:
        found.append(make(TABLE_HEADER_MISSING, page=part.page, element_id=part.id))
    for part in elements:
        if part.id in carried:
            found.append(make(TABLE_HEADER_CARRIED, page=part.page, element_id=part.id))
    return found


def _key(notice: Notice) -> tuple[str, str | int | None]:
    """One notice per (code, element), or per (code, page) for those without one."""
    if notice.element_id is not None:
        return notice.code, notice.element_id
    return notice.code, notice.page


def merge(*groups: Iterable[Notice]) -> list[Notice]:
    """Every notice once: the first one for a (code, element); page-level notices for
    the same (code, page) add up their counts. Order: first seen."""
    merged: dict[tuple[str, str | int | None], Notice] = {}
    for group in groups:
        for notice in group:
            key = _key(notice)
            known = merged.get(key)
            if known is None:
                merged[key] = notice.model_copy()
            elif notice.element_id is None:
                known.count += notice.count
    return list(merged.values())


def ordered(notices: Iterable[Notice], elements: Iterable[Element] = ()) -> list[Notice]:
    """Whole-document notices first, then by page and reading order (stable)."""
    order = {e.id: e.order for e in elements}
    far = 1 << 30
    return sorted(
        notices,
        key=lambda n: (
            -1 if n.page is None else n.page,
            order.get(n.element_id or "", far if n.element_id else -1),
        ),
    )


def current(result: DocumentResult) -> list[Notice]:
    """The result's notices as the job page lists them now: the fix-based ones derived
    again from the fixes as they are (after review decisions), merged with the stored
    notices of every other code, in page and reading order.

    Whether a figure was asked for a long description is in its own model calls
    (the prompt's version), so the notice follows the fix as it is now.
    """
    derived = [
        *from_fixes(result.elements, result.fixes),
        *from_runs(result.elements),
        *from_layer_notes(result.elements),
        *from_reader_notes(result),
        *from_medium(result.elements),
        *from_reasons(result.elements, result.fixes),
    ]
    kept = [n for n in result.notices if n.code not in DERIVED_CODES]
    return ordered(one_line_per_code(merge(derived, kept)), result.elements)


# The notices of a medium that two sources write: a page kept as a picture (a figure's fix, one
# line each, by element) and the converted pages read from it (`from_medium`, by page).
MEDIUM_CODES = (HANDWRITTEN_PAGE, HANDWRITING_ON_PAGE)


def one_line_per_code(notices: list[Notice]) -> list[Notice]:
    """A page-level notice of a medium code (`from_medium`) when a notice with the same code
    stands on an element (a kept page's own): the element's line stays and counts both, so a
    document never lists "handwritten page" twice."""
    out = list(notices)
    for code in MEDIUM_CODES:
        pages = [n for n in out if n.code == code and n.element_id is None]
        owners = [n for n in out if n.code == code and n.element_id is not None]
        if not pages or not owners:
            continue
        first = min(owners, key=lambda n: -1 if n.page is None else n.page)
        first.count += sum(n.count for n in pages)
        out = [n for n in out if n not in pages]
    return out


def from_runs(elements: Iterable[Element]) -> list[Notice]:
    """`struck_text` for each element with struck runs, counting them ("Worth a look",
    never a decision: the words are kept and marked, and whether students need them at all
    is the instructor's call)."""
    return [
        make(STRUCK_TEXT, page=e.page, element_id=e.id, count=n)
        for e in elements
        if (n := sum(1 for r in e.runs if r.kind == "deleted"))
    ]


def from_layer_notes(elements: Iterable[Element]) -> list[Notice]:
    """`layer_words_noted` for the pages with a note of kind "layer" (words the reading had
    left out, put back from the page's own text, or a number that differs from it): "Worth a look",
    never a decision, one line for the document with the first page and how many pages. The
    notes are the reviewer's, so this line is how an instructor finds them."""
    pages = sorted({e.page for e in elements if any(n.kind == "layer" for n in e.notes)})
    if not pages:
        return []
    return [make(LAYER_WORDS_NOTED, page=pages[0], count=len(pages))]


def has_described_figure(fixes: Iterable[Fix]) -> bool:
    """Does a figure of the file have words in place of its picture, which could give an exam's
    answer away?"""
    return any(
        f.kind is Kind.FIGURE
        and f.status not in KEPT_ORIGINAL_STATUSES
        and f.figure is not None
        and not f.figure.decorative
        and bool(f.figure.alt.strip())
        for f in fixes
    )


def reader_notes(result: DocumentResult) -> dict[int, list[str]]:
    """The page reader's notes by 0-based page. Those on the "Exam or quiz" choice are there only
    where the choice changes something: in a file with a described figure."""
    described = has_described_figure(result.fixes)
    kept = {
        page: [text for text in texts if described or not _EXAM_OPTION.search(text)]
        for page, texts in sorted(result.reader_notes.items())
    }
    return {page: texts for page, texts in kept.items() if texts}


def reader_notes_by_kind(result: DocumentResult) -> dict[str, list[tuple[int, str]]]:
    """`reader_notes` under the code of the line that lists them, the exam choice first:
    (0-based page, text), in page order."""
    kinds: dict[str, list[tuple[int, str]]] = {
        READER_NOTED_EXAM: [],
        READER_NOTED_ESTIMATE: [],
        READER_NOTED: [],
    }
    for page, texts in reader_notes(result).items():
        for text in texts:
            code = (
                READER_NOTED_EXAM
                if _EXAM_OPTION.search(text)
                else READER_NOTED_ESTIMATE
                if _ESTIMATE.search(text)
                else READER_NOTED
            )
            kinds[code].append((page, text))
    return {code: found for code, found in kinds.items() if found}


def from_reader_notes(result: DocumentResult) -> list[Notice]:
    """One line for the document per kind of note the page reader left (`reader_notes_by_kind`),
    with the first page and how many notes: never a decision."""
    return [
        make(code, page=found[0][0], count=len(found))
        for code, found in reader_notes_by_kind(result).items()
    ]


def from_medium(elements: Iterable[Element]) -> list[Notice]:
    """`handwritten_page` for the pages whose content the page reader read from handwriting,
    and `handwriting_on_page` for the pages where some of it is (`Element.medium`, or a
    `handwritten` run), "Worth a look", one line each for the document with the first page and
    how many. The page was converted, so it has no decision and no picture standing for it: the
    student's page says where the handwriting is (`assemble.MEDIUM_WORDS`), and these lines tell
    the instructor which pages to compare with the original. A page kept as a picture has the
    line of its figure's fix (`from_fixes`)."""
    from readablestem.pipeline import image_page  # it imports the page checks

    by_page: dict[int, list[Element]] = {}
    for e in elements:
        if (
            e.display == "inline"
            or image_page.is_original(e)
            or image_page.IMAGE_PAGE_OMISSION_REASON in e.reasons
        ):
            continue
        by_page.setdefault(e.page, []).append(e)
    whole: list[int] = []
    part: list[int] = []
    for page, blocks in sorted(by_page.items()):
        if all(b.medium == "handwritten" for b in blocks):
            whole.append(page)
        elif any(
            b.medium == "handwritten" or any(r.kind == "handwritten" for r in b.runs)
            for b in blocks
        ):
            part.append(page)
    return [
        make(code, page=pages[0], count=len(pages)).model_copy(update={"review": "optional"})
        for code, pages in ((HANDWRITTEN_PAGE, whole), (HANDWRITING_ON_PAGE, part))
        if pages
    ]


def from_reasons(elements: Iterable[Element], fixes: Iterable[Fix] = ()) -> list[Notice]:
    """`option_labels` and `rtl_text` (required) for each element layout flagged with that
    reason and that has no decision of its own: a result stored before the decision existed.
    Nothing stands behind that notice, so the job page lists it under "Not handled in this
    file" and holds the job at "Ready" (`web.states`). An element with the decision gets its
    notice from the fix (`from_fixes`), and loses it when the decision is made."""
    decided = {
        (f.element_id, TEXT_NOTICE_OF[f.reason]) for f in fixes if f.reason in TEXT_NOTICE_OF
    }
    return [
        make(code, page=e.page, element_id=e.id)
        for e in elements
        for code in TEXT_CODES
        if code in e.reasons and (e.id, code) not in decided
    ]


def text_decisions(elements: Iterable[Element], fixes: Mapping[str, Fix]) -> list[Fix]:
    """The decision on each paragraph or list item layout flagged (`option_labels`,
    `rtl_text`) that has no fix yet: `Fix(status=NEEDS_REVIEW, review="required")` with the
    reason `text.rtl_order` or `text.option_labels`. Its proposal is the element's own text
    (it has no field of its own), so the person says the words are right, or changes them
    with the page tools. One decision a block: when it has both flags the first of
    `TEXT_REASONS` is its reason, and the other still has its notice."""
    out: list[Fix] = []
    for element in elements:
        if element.kind not in TEXT_DECISION_KINDS or element.id in fixes:
            continue
        code = next((c for c in TEXT_REASONS if c in element.reasons), None)
        if code is not None:
            out.append(
                Fix(
                    element_id=element.id,
                    kind=element.kind,
                    status=Status.NEEDS_REVIEW,
                    review=triage.required(TEXT_REASONS[code], element.kind, element_id=element.id),
                    sources=["text"],
                    reason=TEXT_REASONS[code],
                )
            )
    return out


def not_on_page_decisions(
    element_ids: Iterable[str], elements: Iterable[Element], fixes: Mapping[str, Fix]
) -> list[Fix]:
    """The decision on each element whose words the finished page lacks
    (`output_audit.text_off_page`), whatever its kind: every element `output_audit.held_words`
    holds is asked the same way, with the reason `text.not_on_page`. A paragraph's or list
    item's proposal is its own text (the shape of `text_decisions`); a heading, a table or a
    figure keeps its own proposal and card. The person reads the words the page lost and puts
    them back, or says they are not needed.

    An element with a decision waiting or a fix kept as it was (failed, abstained, rejected) is
    not asked: it has a decision or a note of its own (`output_audit.held_words`). One whose fix
    was accepted has none, and its words are as lost as any other's, so its fix becomes the
    decision, keeping what it holds (its checks, its calls and their cost, its confidence): an
    element has one fix, and there is no second place to look for the decision."""
    wanted = set(element_ids)
    asked: list[Fix] = []
    for element in elements:
        if element.id not in wanted:
            continue
        own = fixes.get(element.id)
        if own is None:
            asked.append(
                Fix(
                    element_id=element.id,
                    kind=element.kind,
                    status=Status.NEEDS_REVIEW,
                    review=triage.required(NOT_ON_PAGE_REASON, element.kind, element_id=element.id),
                    sources=["text"],
                    reason=NOT_ON_PAGE_REASON,
                )
            )
        elif own.status is Status.ACCEPTED:
            decision = own.model_copy(update={"reason": NOT_ON_PAGE_REASON})
            # (before the status: it opens the decision)
            triage.add_source(decision, "text", NOT_ON_PAGE_REASON)
            decision.status = Status.NEEDS_REVIEW
            asked.append(decision)
    return asked

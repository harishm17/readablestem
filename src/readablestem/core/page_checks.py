"""The lines a job page can show about what was checked and what was not, and the one place
that makes them.

A line is a `core.types.Notice`: a code, where it is (a page, or the whole document), how many
times, and a tier. The job page's summary ("Everything was converted", "Nothing in this file
needed your decision") is honest only if everything that was measured can produce a line, and
the code of each line is listed here, once, with its tier and where it is listed. A check that
is not in the table cannot be written: `make` refuses it.

The tier is the notice's `review`, in the vocabulary of `core.triage`:

- "required": not handled in this file, the instructor decides or confirms before sharing;
- "optional": a check, listed under "Worth a look";
- "none": information with no decision (what was left out or kept, counted).

`holds` marks a line that keeps a finished document from plain "Converted" until a person has
looked, and names what to look at: `web.states` lists the names of every line that holds. It is
for a line no decision stands behind. One whose fix is the decision (a table kept as an image, a
formula LaTeX could not read) is counted by the summary already.

`not_checked` marks a line that says something is not in the file or was not checked (words
left out, a page whose drawings were not analyzed, a source never compared with a compiled
copy): the review record and its CSV list it under what was not checked, so that "Every part
the tool found was converted" is never the record's only word on it.

`section` says where the line is listed when that does not follow from the tier: "handled"
for what was found and converted (a footnote kept where it falls: information, never listed
as left out), "made" for how the file was made. None: a line that
holds is "Not handled in this file" whatever its tier, "optional" is "Worth a look", the others
"Not handled in this file" (`pipeline.notices.section`).

The words are in `web.messages.NOTICE_MESSAGES` (and `HANDLED_MESSAGES` for the handled
section). The caller still decides when a line applies and what its count is; this module only
makes the line and keeps the table. `TABLE` is the set of codes this release
knows, and a test keeps it equal to the message table. Content-free: codes, pages, element ids and
counts (the one exception is `names`, the files attached to a PDF).
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Literal

from readablestem.core.types import Notice, Review

Scope = Literal["page", "document"]
Section = Literal["handled", "made", "not_handled", "worth_checking"]


@dataclass(frozen=True)
class CheckLine:
    """One row: a code, its scope and its tier. A comment above each row says what measures it."""

    code: str
    scope: Scope
    tier: Review
    section: Section | None = None  # None: the tier decides
    not_checked: bool = False  # the record lists it under what was not checked
    holds: str = ""  # what a person looks at before the file is posted; "": it holds nothing


def _page(
    code: str,
    tier: Review,
    section: Section | None = None,
    *,
    not_checked: bool = False,
    holds: str = "",
) -> CheckLine:
    return CheckLine(code, "page", tier, section, not_checked, holds)


def _document(
    code: str,
    tier: Review,
    section: Section | None = None,
    *,
    not_checked: bool = False,
    holds: str = "",
) -> CheckLine:
    return CheckLine(code, "document", tier, section, not_checked, holds)


ROWS: tuple[CheckLine, ...] = (
    # --- what layout and the page types found on a page
    # page type: only a picture of a page
    _page("scanned_page", "required"),
    # page type: handwriting
    _page("handwritten_page", "required"),
    # ink analysis: handwriting on a typed page
    _page("handwriting_on_page", "required"),
    # page type: drawings with nothing read from them
    _page("unread_page", "required"),
    # reading the page raised an error
    _page("page_read_failed", "required"),
    # the page could not be drawn by the probe
    _page("page_not_rendered", "required"),
    # the page reader took the page and did not build it: its picture, with its stored text
    _page("reader_service_failed", "required"),
    _page("reader_limit_reached", "required"),
    _page("reader_answer_unusable", "required"),
    # ink analysis stopped by its work or time limit
    _page(
        "drawings_not_analysed",
        "optional",
        not_checked=True,
        holds="pages whose drawings were not analyzed",
    ),
    # a page saved sideways, turned to read it
    _page("page_turned", "none", "handled"),
    # a page read from its printed characters, where the file says other text for them
    _page("actualtext_ignored", "optional", not_checked=True),
    # hidden text on a page kept as an image
    _page("ocr_text_layer_ignored", "none"),
    # the table search stopped by its time limit
    _page(
        "tables_not_searched",
        "optional",
        not_checked=True,
        holds="pages where the search for tables did not finish",
    ),
    # hidden or covered words on a typed page
    _page("hidden_text_ignored", "optional", not_checked=True),
    # a paragraph or more of hidden or covered words on a typed page
    _page(
        "hidden_text_check",
        "required",
        not_checked=True,
        holds="a page with a lot of hidden text, which was left out",
    ),
    # a block with raised or lowered text written flat
    _page("scripts_flattened", "optional"),
    # layout: a footnote kept where it falls
    _page("footnote", "none", "handled"),
    # layout: program code kept as plain text
    _page("code_block", "none", "handled"),
    # --- derived from the fixes and the text as they stand now (`pipeline.notices.current`)
    # a table fix kept as the image of the original
    _page("table_not_rebuilt", "required"),
    # a table that goes on from the page before, with no header row to carry over
    _page("table_header_missing", "optional"),
    # a table that goes on from the page before, written with that part's header row
    _page("table_header_carried", "optional"),
    # a figure that tells things apart by color alone
    _page("colour_only", "optional"),
    # a chart or diagram without a long description
    _page("long_description_missing", "optional"),
    # a picture of writing (text or table image) with no transcription
    _page("picture_writing_not_transcribed", "optional"),
    # pages where words the reading had left out were put back from the PDF's own text
    _page("layer_words_noted", "optional"),
    # the page reader's notes to the reviewer, each beside its page on the review screen; the
    # ones that say values were estimated, and those on the exam choice, are listed too
    _page("reader_noted", "none", "handled"),
    _page("reader_noted_estimate", "optional"),
    _page("reader_noted_exam", "optional"),
    # words the page strikes through, kept and marked
    _page("struck_text", "optional"),
    # struck words in a table or an equation, which the converted file shows plain
    _page("struck_not_kept", "optional"),
    # answer options run together in one block
    _page("option_labels", "required", holds="answer options that may be run together"),
    # right-to-left words in the order the PDF gives them
    _page("rtl_text", "required", holds="right-to-left text, whose words may be out of order"),
    # a paragraph or list item whose words the page lacks
    _page("text_not_on_page", "required"),
    # lines of the PDF's own text, with maths in them, that the reading of the page had left out
    _page("lines_missing", "required"),
    # --- the text pass
    # passages printed in color, which the converted file does not keep
    _document("colour_used", "optional", not_checked=True),
    # a link that is not http, https or mailto
    _page("link_scheme_dropped", "optional"),
    # link text that says nothing on its own
    _page("link_text_unclear", "optional"),
    # comments in the PDF's annotations, included: one may have been written for the instructor
    _document(
        "annotations_read",
        "required",
        holds="the PDF's comments, which are in this file as paragraphs",
    ),
    # files attached to the PDF
    _document("attachments_not_converted", "optional", not_checked=True),
    # a fillable form read as text
    _document("form_fields", "none"),
    # the language was detected from the text
    _document("lang_detected", "none", "made"),
    # no language chosen or found
    _document("lang_assumed", "required", holds="its language, which is assumed to be English"),
    # no one language holds most of the text
    _document(
        "lang_mixed", "required", holds="its language, since no one language makes up most of it"
    ),
    # --- scanned and handwritten pages read from an image
    # a page read from its image, blocks counted
    _page("image_page_converted", "optional"),
    # a page the model's page order did not reach: the budget ran out, the rules' order stands
    _page("page_order_stopped", "optional", not_checked=True),
    # a page whose page-order answer failed its check or never came: the rules' order stands
    _page("page_order_unchecked", "optional", not_checked=True),
    # (stored results before the three reader codes above) a typed page the budget stopped the
    # page reader before: this tool's rules read it
    _page("page_reader_stopped", "optional", not_checked=True),
    # (the same) a typed page the page reader gave no usable answer for
    _page("page_reader_unread", "optional", not_checked=True),
    # a page the second look did not reach or gave no usable answer for, or that could not be
    # compared with its own text
    _page("second_look_missing", "optional", not_checked=True),
    # a page whose second look found more than its cards show
    _page("second_look_more", "optional", not_checked=True),
    # --- the file as opened, and the reviewer's edits
    # the last pages of a repaired PDF are empty
    _page("file_cut_off", "required", holds="the PDF itself, which looks cut off"),
    # formulas set in a font that stores some characters under the wrong name (older results only)
    _document("signs_misnamed", "optional", not_checked=True),
    # a PDF that had to be repaired when opened
    _document("file_repaired", "optional"),
    # a tagged PDF whose structure tree was set aside when it was uploaded
    _document("structure_ignored", "optional", not_checked=True),
    # a page the reviewer left out of the student file
    _page("page_omitted", "none"),
    # paragraphs the reviewer left out of the student file
    _page("block_omitted", "none"),
    # --- a Word or PowerPoint upload (the census) and a Word file read from the file itself
    # the file's tracked changes, still open: the PDF it was read from may show deleted words
    _document(
        "office_tracked_changes", "required", holds="tracked changes still open in the Word file"
    ),
    # speaker notes of slides
    _document("office_speaker_notes", "optional"),
    # slides hidden in the file
    _document("office_hidden_slides", "optional"),
    # comments in the file
    _document("office_comments", "optional"),
    # Word reader: hidden runs left out
    _document("word_hidden_text", "optional", not_checked=True),
    # Word reader: text in boxes
    _document("word_text_boxes", "optional", not_checked=True),
    # Word reader: running headers and footers
    _document("word_headers_footers", "optional", not_checked=True),
    # Word reader: SmartArt, charts, embedded objects
    _document(
        "word_objects",
        "required",
        not_checked=True,
        holds="diagrams or charts of the Word file, which are not in this file",
    ),
    # Word reader: tracked changes taken as accepted
    _document(
        "word_tracked_changes", "required", holds="tracked changes still open in the Word file"
    ),
    # a source's table too large for a grid, as a list
    _document("word_table_flattened", "required", holds="a table that is written as a list"),
    # Word reader: right-to-left paragraphs
    _document("word_rtl_text", "optional"),
    # --- a source job (LaTeX or Word read from the file, `source.report`)
    # LaTeX reported a formula it could not read
    _document("source_error", "required"),
    # words or pictures no rule of the reader took
    _document("source_unread", "required"),
    # LaTeX errors the reader could not tie to a place
    _document(
        "source_unplaced",
        "required",
        not_checked=True,
        holds="problems LaTeX reported without a place in the file",
    ),
    # pictures named in the source, not found or read
    _document("source_figure_missing", "required"),
    # how the file was made: no compile witness runs for a source job, so every one has this
    # line, and it says nothing of this file in particular
    _document("source_not_compared", "none", "made", not_checked=True),
)

TABLE: dict[str, CheckLine] = {row.code: row for row in ROWS}

# Derived from the table, so a code's place is stated once: the ones the record lists as not
# checked.
NOT_CHECKED_CODES = frozenset(r.code for r in ROWS if r.not_checked)


def make(
    code: str,
    *,
    page: int | None = None,
    element_id: str | None = None,
    count: int = 1,
    names: Sequence[str] = (),
) -> Notice:
    """The line for `code`, with the tier the table gives it. A code that is not in the table is
    refused (`ValueError`): a line nobody has words and a tier for would be a blank on the
    job page. A line for the whole document takes no page or element."""
    row = TABLE.get(code)
    if row is None:
        raise ValueError(f"not a check line: {code}")
    if row.scope == "document" and (page is not None or element_id is not None):
        raise ValueError(f"{code} is a line for the whole document")
    return Notice(
        code=code,
        page=page,
        element_id=element_id,
        count=count,
        review=row.tier,
        names=list(names),
    )

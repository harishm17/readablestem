"""Shared data model for the conversion pipeline.

A PDF becomes a list of `Element`s (what is on the page, in reading order). Each element
that needs work gets a `Fix` (what the pipeline proposes, how sure it is, which checks it
passed, and what the model calls cost). The assembler turns elements + fixes into
accessible HTML. `DocumentResult` is the whole thing, serialisable to JSON.

Privacy rule for this module: `Check.code`, `Fix.reason`, `ModelCall.outcome`,
`Fix.group_key`, `Verification`, `Notice`, `SourceFacts` and `ProgressEvent` are category
codes, ids or numbers (e.g. "unknown_command", "hg-p3-e7"), never document text, so they
can be logged and aggregated after the document itself is deleted.

Every field added after the first release has a default, so results stored before it
existed still load. The content features of pipeline 0.4.0 (tables, long descriptions,
links, language, colour, notation memory) are described in docs/web.md and docs/tables.md.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Iterator, Sequence
from datetime import date
from enum import StrEnum
from typing import TYPE_CHECKING, Annotated, Any, Literal
from urllib.parse import urlsplit

from pydantic import (
    BaseModel,
    Field,
    SerializerFunctionWrapHandler,
    field_validator,
    model_serializer,
    model_validator,
)

if TYPE_CHECKING:
    from readablestem.config import Settings

BBox = tuple[float, float, float, float]  # x0, y0, x1, y1 in PDF points

# Inline equations sit inside a paragraph. The paragraph's `text` holds this marker where
# the equation goes, and the equation element's `parent_id` is the paragraph id.
INLINE_MARKER = "\u27e6{id}\u27e7"  # rendered e.g. "⟦p1-e7⟧"
_MARKER_OPEN, _MARKER_CLOSE = INLINE_MARKER.split("{id}")
# One inline-equation marker; group 1 is the element id. Ids never contain spaces, so
# maths written with these brackets ("⟦a, b⟧") is not one. `assemble` replaces markers with
# maths, and `run` with "[equation]" in the context text it sends to models.
INLINE_MARKER_RE = re.compile(
    re.escape(_MARKER_OPEN)
    + r"([^\s"
    + re.escape(_MARKER_OPEN + _MARKER_CLOSE)
    + r"]{1,64})"
    + re.escape(_MARKER_CLOSE)
)


def inline_marker(element_id: str) -> str:
    return INLINE_MARKER.format(id=element_id)


class Kind(StrEnum):
    HEADING = "heading"
    PARAGRAPH = "paragraph"
    EQUATION = "equation"
    FIGURE = "figure"
    # One item of a bulleted or numbered list (deterministic, no Fix). Consecutive items
    # with the same `list_level` and `list_ordered` form one <ul>/<ol> in the output.
    LIST_ITEM = "list_item"
    # A data table, claimed from the text flow by layout. `Element.table` holds the grid
    # built from the PDF's own words (source "local"); its fix proposes the rebuilt table
    # (`Fix.table`) or keeps the image of the table, flagged ("table_not_rebuilt").
    TABLE = "table"


class Status(StrEnum):
    """Lifecycle of a fix. The first four are set by the pipeline, the last two by review.

    A reviewer's "Accept" also sets ACCEPTED (the proposal is used as it is, exactly as
    when the pipeline accepts it); `Fix.reviewed` tells the two apart.
    """

    # Used as proposed: nothing needs a person's decision. It may still carry optional
    # notes (failed warning checks that do not change the meaning; `Fix.review`).
    ACCEPTED = "accepted"
    NEEDS_REVIEW = "needs_review"  # usable proposal that needs a decision (`review`)
    ABSTAINED = "abstained"  # no trustworthy proposal; the original stays, flagged
    FAILED = "failed"  # model/budget/validation error; the original stays, flagged
    EDITED = "edited"  # a reviewer changed the proposal
    REJECTED = "rejected"  # a reviewer rejected it; the original stays


# Statuses that wait for a person's decision. The pipeline gives them `review="required"`.
PENDING_STATUSES = frozenset({Status.NEEDS_REVIEW, Status.FAILED, Status.ABSTAINED})
# Statuses whose proposal is not used in the output: the original stays, flagged.
KEPT_ORIGINAL_STATUSES = frozenset({Status.ABSTAINED, Status.FAILED, Status.REJECTED})

# Review tier of a fix, set by the pipeline ("meaning-level only" policy, 2026-10-08):
#   required  a person must decide (NEEDS_REVIEW, FAILED or ABSTAINED): a wrong answer
#             would change what a student reads, or nothing usable was produced;
#   optional  accepted automatically, with a note a reviewer may look at (a cosmetic
#             style difference, a heading with weak evidence, a warning-only check);
#   none      accepted automatically, nothing to note.
# A reviewer's decision changes `status`, never `review`: the tier records what the
# pipeline asked for (ops aggregates count it).
Review = Literal["required", "optional", "none"]


def default_review(status: Status | str | None) -> Review:
    """The tier of a fix stored before tiers existed: waiting -> required, else none."""
    try:
        return "required" if Status(status) in PENDING_STATUSES else "none"
    except ValueError:
        return "none"


# `Element.reasons` of what was read from an image of a scanned or handwritten page (ADR 0007,
# `pipeline.image_page`): every element of such a page, the figure that stands for the whole
# page's picture (the output's "show the original" toggle: a figure element with no fix, which
# the steps leave alone, since there is nothing to decide), an equation whose box could not be
# used, and an inline equation (it has no region of its own, so no crop is made for it).
IMAGE_PAGE_REASON = "image page"
IMAGE_PAGE_ORIGINAL_REASON = "image page original"
IMAGE_PAGE_NO_BOX_REASON = "image page box unusable"
IMAGE_PAGE_NO_CROP_REASON = "image page inline"
# A display equation of a page the page reader built whose page has no text layer and whose box
# is usable (`image_page._add_equation`, mode "untyped"): the reader's LaTeX (`page_latex`) is the
# proposal and the equation step's crop reading checks it (`equation_step._serve_reader_reading`).
# Without this reason the crop is the proposal. A "Read again" replaces it with the next reason.
IMAGE_PAGE_READER_PROPOSAL_REASON = "image page reader proposal"
# The same element read again at the reviewer's request (`web.reread`): the fresh crop reading is
# the proposal, and where it differs from the reader's reading, that is the other one to choose
# (`EquationFix.other_source` "page_reader", `equation_step.transcribe`).
IMAGE_PAGE_READER_REREAD_REASON = "image page reader reread"
# Whose reading `EquationFix.other_latex` is: the page witness's, the crop's (the reader's reading
# or the witness's is the proposal), or the page reader's (the crop's reading is the proposal, after
# "Read again").
OtherSource = Literal["crop", "page_witness", "page_reader"]
# Every element read from an image page whose last reader was not the configured page model
# (the router's fallback answered): nothing else read the page, so what was made of it asks
# (`fallback_not_reread`).
IMAGE_PAGE_FALLBACK_REASON = "image page read by the fallback model"
# A figure element standing for a stretch of the page's ink that no block of the reading
# accounts for (`pipeline.image_page_omission`): its region is cropped, and it is a required
# decision that says the reading left something out.
IMAGE_PAGE_OMISSION_REASON = "image page omission"

# `Fix.reason` of a heading fix that is not a heading: its text is the same as the heading
# directly above it (a box title repeated under the section's own heading), so it is
# written as bold text (`heading_step`).
HEADING_REPEATS_ABOVE = "repeats_heading_above"


class Check(BaseModel):
    """Result of one deterministic validator. Content-free by design."""

    name: str  # e.g. "latex.allowed_commands", "mathml.well_formed", "alt.length"
    passed: bool
    severity: Literal["error", "warning"] = "error"
    code: str | None = None  # category when it fails, e.g. "unknown_command"
    # The day the failed rule was added to the checks, for a rule that has one: a release's
    # new rule can reopen a document that was ready, and the job page can say since when
    # the rule exists. None for a check stored before rules carried a date, and for rules
    # without one. A date, never content.
    added_on: date | None = None
    # The check compared the reading with characters the PDF draws as outlines (decoded by
    # the layout), not with text the PDF stores: only the sentence that explains it differs.
    drawn: bool = Field(default=False, exclude_if=lambda v: not v)


Step = Literal[
    "equation",
    "figure",
    "judge",
    "table",
    "check",
    "page_math",
    "page_witness",
    "page_order",
    "image_page",
    "page_audit",
    "page_reader",
    "page_reader_figure",
]

# "cut_off": a free-text answer that ran into its output limit (the text so far is kept).
# "oversized_image": the provider refused a picture it would have shrunk (`ModelCall.picture_limit`
# is the size it named); nothing was billed.
Outcome = Literal[
    "ok",
    "refused",
    "invalid_output",
    "timeout",
    "api_error",
    "budget_exceeded",
    "skipped",
    "cut_off",
    "oversized_image",
]


class ModelCall(BaseModel):
    """One request to a model provider (one attempt). Content-free."""

    step: Step
    model: str
    prompt_version: str
    input_tokens: int = 0  # the whole prompt, cached and cache-written tokens included
    cached_input_tokens: int = 0  # read from the provider's prompt cache
    # Written to the prompt cache (Anthropic bills these above the input rate). Left out of
    # the JSON when 0, so a record that never has any (OpenAI) is unchanged.
    cache_creation_input_tokens: int = Field(default=0, exclude_if=lambda v: v == 0)
    output_tokens: int = 0  # includes reasoning tokens, which are billed as output
    reasoning_tokens: int = 0
    cost_usd: float = 0.0
    latency_ms: int = 0
    attempt: int = 1
    is_fallback: bool = False
    outcome: Outcome = "ok"
    # The part of `cost_usd` charged at the reservation, not at what it cost, because a send
    # may have reached the provider and no usage came back (a connection that failed or
    # timed out after it was sent). 0: every dollar is a measured one. Left out of the JSON
    # when 0, so a record of a call with none is unchanged.
    billed_unseen_usd: float = Field(default=0.0, exclude_if=lambda v: v == 0)
    # True when the job asked this exact request earlier and this is that answer given again:
    # nothing was sent, so its cost, tokens and latency are 0 and it is not in the job's call
    # count. Left out of the JSON when false, so a record of a request that was sent is unchanged.
    shared: bool = Field(default=False, exclude_if=lambda v: not v)
    # The model that answered, when it is not the one `model` names: Anthropic re-runs a
    # request its safeguards refused on another model and says so in the reply. `model` stays
    # the model that was asked (prices, caps and the record of the request follow it); who
    # read the document is `served_model`. None: the model asked answered (and every record
    # made before this field), left out of the JSON then.
    served_by: str | None = Field(default=None, exclude_if=lambda v: v is None)
    # Width and height the provider said the largest picture it keeps is, when it refused one
    # that was too large (`outcome` "oversized_image"). Left out of the JSON when None.
    picture_limit: list[int] | None = Field(default=None, exclude_if=lambda v: v is None)
    # 1 when this call is the resend of a request whose picture was re-rendered after such a
    # refusal. Left out of the JSON when 0.
    picture_retries: int = Field(default=0, exclude_if=lambda v: v == 0)

    @property
    def served_model(self) -> str:
        """The model whose reading this call returned: what a test of "did the main model read
        it" compares, never `model` (which a server-side fallback leaves as asked)."""
        return self.served_by or self.model


def answered_by(calls: Sequence[ModelCall]) -> str | None:
    """The model that gave the answer of a request made with fallback: the last call that
    answered, else the last call; None without calls."""
    answered = [c for c in calls if c.outcome == "ok"]
    last = answered[-1] if answered else (calls[-1] if calls else None)
    return None if last is None else last.served_model


class Verification(BaseModel):
    """One answer of the second automated check (`models.verifier`). Content-free.

    Kept apart from `Fix.calls`: those are the attempts that produced the proposal, and
    routing and the eval's route counts read them. This records a probability
    question asked about the proposal afterwards (OpenAI Decisions API).

    - `check`: what was asked, "figure_alt" (does the alt text match the image) or
      "equation_match" (does the LaTeX match the equation image);
    - `stage`: "final" (the proposal on the fix) or "cheap" (an equation's cheap-model
      answer before it was escalated; results stored before 2026-12-05 only);
    - `mode`: "note" (may add an optional note to an accepted fix) or "shadow" (recorded
      only; changes nothing);
    - `outcome`: "ok" when every question was answered, else why not (`Outcome` codes:
      refused, timeout, api_error, invalid_output, budget_exceeded). Anything but "ok"
      leaves the fix exactly as it would be without the check (fail-open);
    - `probabilities`: answer code -> probability ("ok", "factual_error"; "match",
      "cosmetic", "meaning_changing"). Not calibrated: a ranking signal, compared with
      thresholds from settings, never shown to a reader as a confidence;
    - `flagged`: the threshold said "possible mismatch" (None when not judged).

    Codes are plain strings, not literals, so a result written by a newer release with a
    check this one does not know still loads.
    """

    check: str
    stage: str = "final"
    mode: str = "note"
    outcome: str = "ok"
    probabilities: dict[str, float] = Field(default_factory=dict)
    flagged: bool | None = None
    model: str = ""
    version: str = ""  # "<check>-<sha8>" of the question wording, like prompt versions
    input_tokens: int = 0
    cost_usd: float = 0.0
    latency_ms: int = 0


class EquationFix(BaseModel):
    latex: str
    mathml: str  # presentation MathML, <math> root, display attribute set
    speech: str  # plain-English reading, for the review screen and the report
    # The version of the speech rules that wrote `speech` (`pipeline.speech.SPEECH_VERSION`);
    # 0 is a reading made before rules had one, left out of the JSON. A reading older than the
    # rules in force is made again from `mathml` where it is shown (`speech.reading_for`),
    # unless a person wrote it (a negative version), which is never replaced.
    speech_version: int = Field(default=0, exclude_if=lambda v: v == 0)
    display: Literal["block", "inline"] = "block"
    # The other reading of this formula when two readings differ; `latex` is the proposal and this
    # is the one that was not chosen (`other_source` says whose it is). Two roles:
    #  - the page witness's and the crop's readings (`pipeline.witness_reconcile`): `latex` is the
    #    one the glyphs favour (or the crop's, on a tie);
    #  - the page reader's reading and the crop's, on a display of a page without a text layer
    #    (`IMAGE_PAGE_READER_PROPOSAL_REASON`): `latex` is the reader's and this is the crop's
    #    ("crop"); after "Read again" the roles turn: `latex` is the new crop reading and this
    #    is the reader's ("page_reader").
    # None: no disagreement.
    other_latex: str | None = Field(default=None, exclude_if=lambda v: v is None)
    other_source: OtherSource | None = Field(default=None, exclude_if=lambda v: v is None)
    # `EQUATION_GLYPH_RECONCILE`: the model's reading before the equation step corrected it from
    # the PDF's own glyphs (`pipeline.glyph_reconcile`; the fix's `equation.pdf_correction` note
    # says which rule). `latex` is the corrected reading. None: nothing was corrected.
    model_latex: str | None = Field(default=None, exclude_if=lambda v: v is None)
    # `EQUATION_FILE_FACTS`: what the reader said differs between the picture and the file's
    # characters it was given (`pipeline.file_account`), a short statement kept as it came. None:
    # it said nothing differs, or the request carried no characters.
    file_difference: str | None = Field(default=None, exclude_if=lambda v: v is None)
    # `EQUATION_FILE_FACTS`: the corrections after the answer that changed the reading and leave
    # no note: "bold_italic" (`restyle_bold_italic`) and "script" (`restyle_script`).
    # With the `equation.pdf_correction` notes and `model_latex`, which name the others
    # (`_reconcile`), a job's stored fixes say how often each correction still acted when the
    # request carried the file's characters. Empty when the setting is off.
    restyled: list[str] = Field(default_factory=list, exclude_if=lambda v: not v)


# --------------------------------------------------------------------------- tables

# Size limits for one grid. A page holds far fewer; the limits keep a hostile or broken
# model answer from making the checks and the serialiser do unbounded work.
MAX_TABLE_ROWS = 300
MAX_TABLE_COLS = 60
MAX_TABLE_CELLS = 5000


class TableCell(BaseModel):
    """One cell of a `TableGrid`, anchored at (row, col), 0-based, and covering
    `row_span` x `col_span` slots.

    `text` is the cell's text (untrusted: from the PDF or a model). When the cell holds
    maths, `latex` is the whole cell as LaTeX (words inside `\\text{}`) and `mathml` the
    validated presentation MathML made from it; the serialiser still re-sanitises it and
    falls back to `text` when it cannot be shown. `header` says which way a header cell
    points: "col" (it labels the cells below it) or "row" (the cells to its right); None
    is a data cell. `bbox` is in PDF points in the page frame (`Element.bbox`'s frame).
    """

    row: int = Field(ge=0)
    col: int = Field(ge=0)
    row_span: int = Field(default=1, ge=1)
    col_span: int = Field(default=1, ge=1)
    text: str = ""
    latex: str | None = None
    mathml: str | None = None
    header: Literal["col", "row"] | None = None
    bbox: BBox | None = None
    # Layout found maths in this cell from its glyphs (`pipeline.layout._cell_maths`) and made it
    # an inline equation element of the table: its id. The equation step reads the cell's crop
    # like any inline equation, and the page writes what it read into the cell
    # (`pipeline.table_math`).
    equation_id: str | None = Field(default=None, exclude_if=lambda v: v is None)
    # Words of `text` the source sets in bold, italic or a fixed-pitch face (a Word or LaTeX
    # table; `strong`, `emphasis`, `code`, `highlight` runs, offsets into `text`). A PDF's
    # cells have none, and a cell with maths has none.
    runs: list[Run] = Field(default_factory=list, exclude_if=lambda v: not v)
    # Words of `text` that link to a web address or to a place in the document (a Word or LaTeX
    # table: a web address, a reference, a citation; "uri" and "internal" links, offsets into
    # `text`). A PDF's cells have none, and a cell with maths has none.
    links: list[Link] = Field(default_factory=list, exclude_if=lambda v: not v)
    # Transcriber's notes standing in this cell (`Note`, offsets into `text`): written after the
    # words they stand at, never as part of them.
    notes: list[Note] = Field(default_factory=list, exclude_if=lambda v: not v)

    @property
    def is_empty(self) -> bool:
        return not (self.text.strip() or (self.latex or "").strip())


# Where a table's header meaning came from (`TableGrid.header_source`).
HeaderSource = Literal["model", "layout", "source", "reviewer", "none"]


class TableGrid(BaseModel):
    """A table as a grid of `rows` x `cols` slots and the cells that cover them.

    Every slot is covered by exactly one cell. An empty cell in the printed table is a
    `TableCell` with `text=""`; a slot that no cell covers is a hole, which a valid grid
    does not have (`grid_problems` reports it, and the serialiser fills it with an empty
    data cell). The first `header_rows` rows are column headers (written in `<thead>`)
    and the first `header_cols` columns are row headers; each header cell also says so
    itself (`TableCell.header`). `caption` is the "Table N ..." text found beside the
    table, None when there was none (never invented). `is_data` is False for a layout
    table (text arranged in boxes), which is not written as a data table. `source`:
    "local" when built from the PDF's own words and drawn lines, "model" when the table
    step's model answer was used.

    `header_source` says where the header rows and columns came from: "model" (the table
    step's model marked the header cells), "layout" (the header rows the reader of the PDF
    found itself: a ruled line under the row, a gap, a header the table reader marked),
    "source" (the Word or LaTeX file marks them), "reviewer" (a person chose them on the
    table card) or "none" (no header cell and no evidence for one: a person decides). None in
    a result stored before the field existed, which is read as it always was.
    """

    rows: int = Field(ge=1, le=MAX_TABLE_ROWS)
    cols: int = Field(ge=1, le=MAX_TABLE_COLS)
    cells: list[TableCell] = Field(default_factory=list, max_length=MAX_TABLE_CELLS)
    header_rows: int = Field(default=0, ge=0)
    header_cols: int = Field(default=0, ge=0)
    caption: str | None = None
    # The caption as one line of LaTeX when it holds maths (the page reader's table captions):
    # its words in `\text{}` and each formula as LaTeX, as `TableCell.latex` is for a cell.
    # `caption` stays the caption's words with each formula said in words (the review card, the
    # checks and the accessible name read it); the page writes the formulas as MathML
    # (`table_html._caption_html`). None: the caption has no maths, or this is a grid that
    # is not the reader's.
    caption_latex: str | None = Field(default=None, exclude_if=lambda v: v is None)
    # Words of `caption` that link to a web address or to a place in the document (a Word or
    # LaTeX table's caption; offsets into `caption`). A PDF's captions have none.
    caption_links: list[Link] = Field(default_factory=list, exclude_if=lambda v: not v)
    is_data: bool = True
    source: Literal["model", "local"] = "local"
    # Degrees clockwise to turn the picture of the table to read it: 90 or 270 for a table set
    # sideways on an upright page (`pipeline.tables._page_turn`), 0 otherwise. Boxes stay in
    # the page frame.
    turned: Literal[0, 90, 270] = 0
    header_source: HeaderSource | None = Field(default=None, exclude_if=lambda v: v is None)


# Codes `grid_problems` can return, in the order it returns them.
GRID_PROBLEMS = (
    "no_cells",  # the grid has no cells at all
    "cell_out_of_bounds",  # a cell (with its spans) reaches past `rows` or `cols`
    "cells_overlap",  # two cells cover the same slot
    "grid_hole",  # a slot no cell covers (an empty cell must be a cell with text "")
    "headers_cover_table",  # `header_rows` or `header_cols` leave no body row or column
    "header_span_into_body",  # a cell in the header rows spans down into the body
    "header_below_body",  # a column header ("col") below the header rows
    "data_in_header_rows",  # a non-empty data cell inside the header rows
    "data_in_header_cols",  # a non-empty data cell inside the leading header columns
)


def _cell_slots(cell: TableCell, rows: int, cols: int) -> Iterator[tuple[int, int]]:
    """The in-bounds slots a cell covers (row-major)."""
    for r in range(cell.row, min(cell.row + cell.row_span, rows)):
        for c in range(cell.col, min(cell.col + cell.col_span, cols)):
            yield r, c


def grid_problems(grid: TableGrid) -> list[str]:
    """What is structurally wrong with a grid, as content-free codes (`GRID_PROBLEMS`
    order, each at most once). Empty for a well-formed grid. Pure and deterministic.

    Used by the table step to judge a model's grid ("header sanity" included) and by
    the serialiser, which renders a grid with problems best-effort instead of failing.
    Irregular but valid tables (a row header in the middle of the body, a section row,
    multi-level column headers) are not problems: `pipeline.table_html` writes their
    header relationships with `headers`/`id`.
    """
    found: set[str] = set()
    if not grid.cells:
        found.add("no_cells")
    covered: set[tuple[int, int]] = set()
    # Visits past one per slot can only be overlaps; past twice that, stop counting (a
    # grid that broken is reported, not measured, and its holes are not looked for).
    budget = 2 * grid.rows * grid.cols
    measured = True
    for cell in grid.cells:
        if cell.row + cell.row_span > grid.rows or cell.col + cell.col_span > grid.cols:
            found.add("cell_out_of_bounds")
        for slot in _cell_slots(cell, grid.rows, grid.cols):
            if budget == 0:
                found.add("cells_overlap")
                measured = False
                break
            budget -= 1
            if slot in covered:
                found.add("cells_overlap")
            covered.add(slot)
    if measured and len(covered) < grid.rows * grid.cols:
        found.add("grid_hole")
    if grid.header_rows >= grid.rows or grid.header_cols >= grid.cols:
        found.add("headers_cover_table")
    for cell in grid.cells:
        in_header_rows = cell.row < grid.header_rows
        if in_header_rows and cell.row + cell.row_span > grid.header_rows:
            found.add("header_span_into_body")
        if cell.header == "col" and not in_header_rows:
            found.add("header_below_body")
        if cell.header is None and not cell.is_empty:
            if in_header_rows:
                found.add("data_in_header_rows")
            elif cell.col < grid.header_cols:
                found.add("data_in_header_cols")
    return [code for code in GRID_PROBLEMS if code in found]


class TableFix(BaseModel):
    """The table step's proposal: the rebuilt grid (`source` "model" or "local")."""

    grid: TableGrid


# --------------------------------------------------------------------------- figures

FigureType = Literal["chart", "diagram", "photo", "illustration", "table_image", "other"]
# The figure contract: what the page reader's `data-role` and today's figure step's
# `figure_type` both say, in one vocabulary (`FigureRole`). The step's types map onto roles
# here and the reader's roles onto types, in these two tables and nowhere else; a figure made
# with only one of the two gets the other from them (`FigureFix`, before validation). "other":
# the producer did not say (today's step's "other", a kept picture of ink the reader left out);
# the reader's own vocabulary never writes it.
FigureRole = Literal[
    "data-graph", "plot", "diagram", "table-image", "text-image", "photo", "decoration", "other"
]
ROLE_OF_TYPE: dict[str, FigureRole] = {
    "chart": "data-graph",
    "diagram": "diagram",
    "photo": "photo",
    "illustration": "photo",
    "table_image": "table-image",
    "other": "other",
}
TYPE_OF_ROLE: dict[str, FigureType] = {
    "data-graph": "chart",
    "plot": "chart",
    "diagram": "diagram",
    "photo": "photo",
    "table-image": "table_image",
    "text-image": "other",
    "decoration": "other",
    "other": "other",
}
# Roles that carry information by definition ("decorative" contradicts them), and roles whose
# picture needs a long description of its own (the notice `long_description_missing`).
INFORMATIVE_ROLES = frozenset({"data-graph", "plot", "diagram", "table-image", "text-image"})
COMPLEX_ROLES = frozenset({"data-graph", "plot", "diagram"})
# Where a value in a figure comes from. "printed": written on the page, typed or by hand; it
# is content. "estimated": read off gridlines or positions; it waits for a reviewer.
# "reviewed": an estimated value a reviewer chose to add; it is written, as an approximation.
ValueBasis = Literal["printed", "estimated", "reviewed"]
FactKind = Literal["label", "entity", "relation", "value"]
# Why a figure is decoration, beyond the model's word (`pipeline.decoration`, WS6.4): its
# picture repeats on the pages, it is a rule by its shape, or a person said so.
Decoration = Literal["repeated", "shape", "person"]


class Fact(BaseModel):
    """One thing a figure shows: a label, an entity, a relation (both ends and the
    direction) or a value, in words. `basis` says where a value comes from (`ValueBasis`);
    the words may hold maths as `\\( \\)` LaTeX, like the long description."""

    text: str
    kind: FactKind | None = Field(default=None, exclude_if=lambda v: v is None)
    basis: ValueBasis | None = Field(default=None, exclude_if=lambda v: v is None)

    @property
    def waits(self) -> bool:
        """An estimated value (a number read off gridlines or positions) waits for a reviewer;
        a fact whose kind is not given counts as one. Labels, entities and relations whose
        basis is "estimated" are where the drawing puts things, said roughly in their words
        ("about a sixth of the way along"): they are the description and are written."""
        return self.basis == "estimated" and self.kind in (None, "value")


# What became of the page reader's close-up call for one figure (`CropRead.outcome`): "replaced"
# (its figure is the one shipped), or why the reader's own figure stands: "cut_off" (the answer
# ran into its limit), "refused", "unparsed" (the answer was no figure the vocabulary reads),
# "failed" (a model error), "no_box" (the figure names no box), "decoration", "budget" (the
# job's spend limit refused the call), "unaligned" (the answer's figures could not be matched
# to the call's drafts).
CropOutcome = Literal[
    "replaced",
    "cut_off",
    "refused",
    "unparsed",
    "failed",
    "no_box",
    "decoration",
    "budget",
    "unaligned",
]


class CropRead(BaseModel):
    """The close-up call of one figure: its outcome and, when a picture was sent, the dpi it
    was drawn at and its size in pixels (0: none was sent)."""

    outcome: CropOutcome
    dpi: int = Field(default=0, exclude_if=lambda v: v == 0)
    width: int = Field(default=0, exclude_if=lambda v: v == 0)
    height: int = Field(default=0, exclude_if=lambda v: v == 0)


class FigureFix(BaseModel):
    role: FigureRole = "other"
    # Where something outside the figure contract still needs a type (the picture's
    # encoding, the alt-text guidance); `role` is what notices and checks key on.
    figure_type: FigureType = "other"
    alt: str  # the summary: short alt text; "" only when decorative
    decorative: bool = False
    # The evidence that a decorative figure is decoration; only then is it written with
    # empty alt text. Left out of the stored result when there is none.
    decoration: Decoration | None = Field(default=None, exclude_if=lambda v: v is None)
    # What the student must do with the figure (the reader's `data-needs`), and whether
    # a description can give it (`enough` False: a decision for a reviewer).
    needs: str | None = Field(default=None, exclude_if=lambda v: v is None)
    enough: bool = Field(default=True, exclude_if=lambda v: v)
    # A longer description written after the figure: one paragraph per line; a line that
    # starts with "• " is a list item and lines numbered "1. ", "2. " ... are an ordered
    # list; maths is `\\( \\)` LaTeX, written as MathML. None when the figure needs none.
    long_description: str | None = None
    # The long description is the text the picture shows (a picture of writing: `text_image`
    # or `table_image`), copied or written by a reviewer, not a description of it. The details
    # say "Text of Figure N" and the "writing not written out" notice stays away. Left out of
    # the stored result when false, so a 0.5.30 reader still reads the file.
    transcribed: bool = Field(default=False, exclude_if=lambda v: not v)
    # Every label, entity, relation and value the figure shows, as a list after the
    # long description.
    facts: list[Fact] = Field(default_factory=list, exclude_if=lambda v: not v)
    # Charts: the plotted values as a data table (`table_html.render_table` writes it), its
    # one home: never repeated in the long description.
    data_table: TableGrid | None = None
    # Where the data table's values come from. "printed" (every one is in the PDF's text
    # inside the figure region, or the reader says so): the table is in the student file;
    # "estimated" (read from the image): an optional extra kept here and not written until a
    # reviewer adds it ("reviewed"); None when there is no data table.
    data_basis: ValueBasis | None = Field(default=None, exclude_if=lambda v: v is None)
    # The figure tells things apart by colour alone (series, regions): a notice.
    colour_only: bool = False
    # A figure the page reader wrote and the close-up call then re-read (`pipeline.
    # page_reader_figures`): what happened to the call, and, when its figure is the one
    # above, the reader's own figure from the page picture, kept for whoever grades or reviews
    # the two. Never shown to the student. Left out of the JSON when there is none.
    crop: CropRead | None = Field(default=None, exclude_if=lambda v: v is None)
    first_reading: FigureFix | None = Field(default=None, exclude_if=lambda v: v is None)

    @model_validator(mode="before")
    @classmethod
    def _contract(cls, data: Any) -> Any:
        """A figure stored with a type only gets its role and the other way round (the two
        tables above); one stored with `data_values_from_text` and `data_table_added` (before
        the basis) gets the basis that waits or shows exactly as those two did."""
        if not isinstance(data, dict):
            return data
        data = dict(data)
        if "role" not in data and data.get("figure_type") in ROLE_OF_TYPE:
            data["role"] = ROLE_OF_TYPE[data["figure_type"]]
        if "figure_type" not in data and data.get("role") in TYPE_OF_ROLE:
            data["figure_type"] = TYPE_OF_ROLE[data["role"]]
        old = data.pop("data_values_from_text", None)
        added = data.pop("data_table_added", False)
        if "data_basis" not in data and data.get("data_table") is not None:
            data["data_basis"] = "printed" if old is True else "reviewed" if added else "estimated"
        return data

    # TEMPORARY (2026-12-09; remove with the release after this one, about 2026-12-23): a
    # stored figure with a data table also carries the two fields it had before `data_basis`,
    # so a job saved now can still be read by the release before this one if this one is
    # rolled back. Nothing reads them back here (`_contract` takes `data_basis` first).
    @model_serializer(mode="wrap")
    def _with_old_fields(self, handler: SerializerFunctionWrapHandler) -> dict[str, Any]:
        data = handler(self)
        if self.data_table is not None:
            data["data_values_from_text"] = self.data_basis == "printed"
            data["data_table_added"] = self.data_basis == "reviewed"
        return data


# --------------------------------------------------------------------------- inline spans

# Schemes a link in the output may use. Anything else (javascript:, file:, data:, PDF
# launch actions) is never written as a link (`Link`, notice "link_scheme_dropped").
SAFE_LINK_SCHEMES = frozenset({"http", "https", "mailto"})
MAX_HREF_CHARS = 2048
_HREF_FORBIDDEN = re.compile(r"[\x00-\x20\x7f-\x9f]")  # controls and whitespace


def is_safe_href(href: str) -> bool:
    """An absolute http, https or mailto URL with no whitespace or control characters
    (http and https with a host, mailto with an address)."""
    if not href or len(href) > MAX_HREF_CHARS or _HREF_FORBIDDEN.search(href):
        return False
    try:
        parts = urlsplit(href)
    except ValueError:  # e.g. an unbalanced IPv6 bracket
        return False
    scheme = parts.scheme.lower()
    if scheme not in SAFE_LINK_SCHEMES:
        return False
    if scheme == "mailto":
        return bool(parts.path)
    return bool(parts.hostname)


class _Span(BaseModel):
    """A range of an element's `text` as stored, inline markers included: `start` is
    the first character, `end` one past the last. A span never starts or ends inside an
    inline marker (the assembler drops one that does, and any span outside the text)."""

    start: int = Field(ge=0)
    end: int = Field(ge=1)

    @model_validator(mode="after")
    def _ordered(self) -> _Span:
        if self.end <= self.start:
            raise ValueError("a span must end after it starts")
        return self


class Link(_Span):
    """A link on part of an element's text.

    - "uri": a PDF link to the web or an email address; `href` is http, https or mailto
      (enforced: anything else is a validation error, so it can never reach the output);
    - "internal": a PDF link to a place in this document; `target_id` is the element there;
    - "crossref": text such as "Figure 2.3", "Equation (3)", "Table 1", "Section 3.2" or
      "Theorem 2.1"; `target_id` is the element it names;
    - "typed": a web or email address typed in the text with no link in the file; `href` is
      as for "uri" (it is not one of the file's links, so the card's link count leaves it out).
    """

    kind: Literal["uri", "internal", "crossref", "typed"]
    href: str | None = None
    target_id: str | None = None

    @model_validator(mode="after")
    def _target(self) -> Link:
        if self.kind in ("uri", "typed"):
            if self.href is None or not is_safe_href(self.href):
                raise ValueError(f"a {self.kind} link needs an http, https or mailto href")
            if self.target_id is not None:
                raise ValueError(f"a {self.kind} link has no target_id")
        else:
            if not self.target_id:
                raise ValueError(f"an {self.kind} link needs a target_id")
            if self.href is not None:
                raise ValueError(f"an {self.kind} link has no href")
        return self


Channel = Annotated[int, Field(ge=0, le=255)]
# BCP 47-ish: "en", "en-US", "zh-Hant-TW" (the assembler's own check, `_clean_lang`).
LANG_TAG = re.compile(r"[A-Za-z]{2,8}(?:-[A-Za-z0-9]{1,8})*")


class ColourRun(_Span):
    """Coloured text in an element's `text`: the colour as printed in the PDF (sRGB).
    The assembler adjusts it to reach 4.5:1 contrast on the output background."""

    rgb: tuple[Channel, Channel, Channel]


class ScriptRun(_Span):
    """Raised or lowered text in an element's `text` (Na+, H2O, cm3, a nuclide's mass number
    in 226Ra): the characters are in `text` as they were read, and the assembler writes
    them as `<sup>` or `<sub>`. Only upright text (not a variable set in a maths font,
    which stays an inline equation)."""

    kind: Literal["sup", "sub"]


# What a run of an element's text is marked as (`Run`). "deleted": text the page shows struck
# through (a cancelled date), written as `<del>` with the words "deleted:" and "end deleted"
# around it (`pipeline.inline_text`). "blank": a gap to fill in, written in text as underscores
# (typed, or drawn under a gap: `layout._mark_blanks`), and "checkbox": a printed box
# (U+2610 and its checked forms); both are written with words that say what they are.
# "strong", "emphasis" and "code": words the page sets in bold, in italic or in a fixed-pitch
# face inside a paragraph or list item (`<strong>`, `<em>`, `<code>`; `text_pass.style_runs`).
# "highlight": words the page marks with a highlight annotation or a filled rectangle behind
# them in a colour of their own (`<mark>`; `text_pass.highlight_runs`).
# "break": a line end the page keeps (a poem, an address), one run over the space that stands
# there in `text`, written as `<br>` in its place (`pipeline.inline_text`). It moves with its
# space when a reviewer edits the words and is dropped when the space goes, like every span.
# "page": the page number an entry of a table of contents ends in, as the file printed it
# (`<span class="page-number">`; `layout.elements`). The entry's `text` keeps it after a space.
# Later kinds are new values here, not new fields.
# "unsure": words the page reader marked doubtful (`Run.alt` is what else they may be, "" for
# "unclear on the page"). No writer shows it: the doubt is the reviewer's (`Element.runs`).
# "handwritten": words written by hand inside a block that is otherwise set in print (a filled-in
# blank, a correction): the inline form of `Element.medium`, said where it starts and ends
# (`pipeline.inline_text`).
RunKind = Literal[
    "deleted",
    "blank",
    "checkbox",
    "strong",
    "emphasis",
    "code",
    "highlight",
    "break",
    "unsure",
    "handwritten",
    "page",
]


# What a block of text is apart from its kind (`Element.role`). "aside": text set apart from
# the body, a sidebar, a callout box, a margin note or a pull quote (`<aside>`, which a screen
# reader announces as a landmark). "quote": a block quotation (`<blockquote>`). A footnote is
# not a role: it is a notice of its own (`Notice` "footnote"), and program code is
# `Element.preformatted`, each read where it already was.
Role = Literal["aside", "quote"]


class Run(_Span):
    """A run of an element's `text` with a meaning of its own (`RunKind`). The characters
    stay in `text` as they were read: a struck date is kept and marked, never removed."""

    kind: RunKind
    # An "unsure" run: the other reading of these words ("" when the reader says only that they
    # are unclear on the page). Left out of the JSON for every other run.
    alt: str = Field(default="", exclude_if=lambda v: not v)


# What a transcriber's note says (`Note.kind`): "look": how the page looks (colour that groups
# parts, a box or rule, writing over a sketch, a question that goes on from another page);
# "slip": a slip the page itself shows, kept as printed ("as printed", "as written").
# "layer": made by the tool, not the reader (`page_reader_layer_check`): the tool put words back
# from the page's own text, and the note says which. It is the reviewer's, never
# the student's. The reader's prompt never offers it, so an answer's `data-kind` never gives it.
# (0.5.30 does not know the kind: a result stored with one does not load there.)
NoteKind = Literal["slip", "look", "layer"]


class Note(BaseModel):
    """A transcriber's note: words the transcriber adds about the page, kept outside the page's
    own words (the braille transcribers' form). It is a point in `text`, not a stretch of it:
    `at` is the offset it stands at (0 to `len(text)`), and `text` is the note. `Element.text`
    never holds a note's words, so every check that compares an element with its source reads
    the page's words only, and a reviewer's edit over the anchor moves the note
    (`core.inline`) instead of dropping words. On a heading, code, display maths, a glossary
    entry, a table or a figure the note is written after the block, whatever `at` is."""

    at: int = Field(ge=0)
    text: str = Field(min_length=1)
    kind: NoteKind = "slip"


class ReaderDoubt(BaseModel):
    """Something the page reader marked as doubtful in a block: the reading it wrote (`reading`:
    words, or the LaTeX of a symbol) and what else it may be (`alt`; "" when the reader says only
    that it is unclear on the page). It is the reviewer's, never the student's: the block asks
    for a decision (`reader_doubt`) and the review card lists each doubt beside the picture. Every
    doubt in a block, in whatever part of it (words, a cell, a figure's description, a formula),
    is one entry on the element that holds it."""

    reading: str
    alt: str = Field(default="", exclude_if=lambda v: not v)


class HeadingFix(BaseModel):
    level: int = Field(ge=1, le=6)
    text: str


# What else a doubtful symbol of a reading may be (`pipeline.reading_alternatives`): how many
# symbols a formula lists and how many options each has. More would be a menu, not a choice.
MAX_DOUBTS_PER_READING = 3
MAX_OPTIONS_PER_DOUBT = 3
DoubtKind = Literal["case", "greek_latin", "digit_letter", "operator", "script", "other"]


class SymbolAlternative(BaseModel):
    """One doubtful symbol of a reading: the stretch `latex[start:end]` of the reading (`symbol`,
    as a check) and the other LaTeX it may be, likeliest first. Choosing an option replaces that
    stretch (`ReadingAlternatives.apply`). `kind` says why it is doubtful, for the wording of the
    choice: a letter's case, Greek against Latin, a digit against a letter, an operator, a
    script lost or added, or something else."""

    start: int = Field(ge=0)
    end: int = Field(ge=1)
    symbol: str
    kind: DoubtKind = "other"
    options: list[str] = Field(min_length=1, max_length=MAX_OPTIONS_PER_DOUBT)

    @model_validator(mode="after")
    def _ordered(self) -> SymbolAlternative:
        if self.end <= self.start:
            raise ValueError("a symbol must end after it starts")
        return self


class ReadingAlternatives(BaseModel):
    """The doubts of one expression the page reader gave, for the review to offer as one-click
    choices (data from the reader's own answer; nothing here is a reading the page shows).

    `latex` is the reading the offsets belong to: the page reader's LaTeX as stored (after
    `\\ce` is written out and the wrappers are removed). It is the element's `Fix.equation.latex`
    for an inline equation and `Element.page_latex` for a display equation. The served reading of
    a display is `page_latex` on a page the reader built whose display is the reader's proposal
    (`IMAGE_PAGE_READER_PROPOSAL_REASON`, or a typed page); on any other it may come from the crop
    and then differ: a consumer offers the choices only for the string they belong to, never for
    another one. `symbols` are in reading order and do not overlap, and
    each `symbol` is `latex[start:end]` (enforced), so a stored value is always consistent."""

    latex: str
    symbols: list[SymbolAlternative] = Field(min_length=1, max_length=MAX_DOUBTS_PER_READING)

    @model_validator(mode="after")
    def _consistent(self) -> ReadingAlternatives:
        previous_end = 0
        for symbol in self.symbols:
            stretch = self.latex[symbol.start : symbol.end]
            if symbol.end > len(self.latex) or stretch != symbol.symbol:
                raise ValueError("a symbol must be the stretch of the reading it points at")
            if symbol.start < previous_end:
                raise ValueError("symbols must be in reading order and not overlap")
            previous_end = symbol.end
        return self

    def apply(self, symbol: int, option: int) -> str:
        """The reading with the `symbol`-th doubt's `option`-th choice in place (indexes into
        `symbols` and its `options`; IndexError when out of range)."""
        chosen = self.symbols[symbol]
        return self.latex[: chosen.start] + chosen.options[option] + self.latex[chosen.end :]

    @property
    def choices(self) -> int:
        """How many one-click choices these doubts give (every option of every symbol)."""
        return sum(len(s.options) for s in self.symbols)


# One character per letter style in `GlyphContext`: "-" is a glyph with no style to tell.
GLYPH_STYLE_CODES = {
    "italic": "i",
    "upright": "u",
    "bold": "b",
    "bold-italic": "B",
    "script": "s",
    "double-struck": "d",
    "fraktur": "f",
}
_GLYPH_STYLES = {code: style for style, code in GLYPH_STYLE_CODES.items()}


# `GlyphContext.drawn`: "-" for a typed character, else the class id of the decoded mark as one
# character (the table has about 7,000 classes, so the code points start at the CJK block).
DRAWN_TYPED = "-"
DRAWN_BASE = 0x4E00


def drawn_code(cls: int) -> str:
    return chr(DRAWN_BASE + cls)


def drawn_class(code: str) -> int:
    return ord(code) - DRAWN_BASE


class GlyphContext(BaseModel):
    """What the PDF's glyphs say about an equation, kept with it so every check of a reading
    (the equation step's, and the review screen's of an edit) compares with the same evidence.

    Three runs of glyphs, each a string of character pairs: the glyph as `Element.text` writes it
    (a bold letter as the Unicode bold letter) and the code of its letter style
    (`GLYPH_STYLE_CODES`). `span`: the glyphs under the element's box. `before` and `after`: an
    inline equation's neighbours on its row, left and right of the box, nearest first, the
    glyphs a reading that reaches past the box may cover (`text_layer_compare.extend_text_layer`).
    Written by `layout.line_glyphs`; None on an element nobody read the glyphs of."""

    span: str = ""
    before: str = ""
    after: str = ""
    # For `EQUATION_GLYPH_RECONCILE` (`pipeline.glyph_reconcile`): `tex`, the PDF is TeX-made and
    # every non-ASCII glyph of the span is in a TeX font, so the text layer names its symbols
    # exactly; `labels`, the equation numbers "(N)" printed at an edge of the box apart from the
    # formula, space-separated; `scr`, the capitals drawn in an RSFS or EUSM script face
    # (`\mathscr`, not CMSY's `\mathcal`). Empty or False when layout found none.
    tex: bool = Field(default=False, exclude_if=lambda v: not v)
    labels: str = Field(default="", exclude_if=lambda v: not v)
    scr: str = Field(default="", exclude_if=lambda v: not v)
    # For `EQUATION_FILE_FACTS` (`pipeline.file_account`), one character for each pair of `span`
    # and in its order. `how`: how the character was recovered, "-" the file's own table, "n" read
    # by the glyph's name, "f" by the font-code table, "g" a gap (the file does not name the
    # glyph), "?" any other way (a guess). `lift`: "^" raised, "v" lowered, "-" on the line, for a
    # glyph smaller than the box's text. `math_before` and `math_after`: the neighbours on the row
    # that are maths (a digit, an operator, a bracket, a maths letter), nearest first, as `before`
    # and `after`. All empty unless the setting is on.
    how: str = Field(default="", exclude_if=lambda v: not v)
    lift: str = Field(default="", exclude_if=lambda v: not v)
    math_before: str = Field(default="", exclude_if=lambda v: not v)
    math_after: str = Field(default="", exclude_if=lambda v: not v)
    # Picture equations drawn as outlines whose decode is complete (`Element.outline`): one
    # character for each pair of `span`, "-" for a character the PDF types and for a mark the
    # outline decode named the code of its class (`drawn_code`). Empty on every other span, so
    # a typed-only element is stored and hashed as before. The checks fold a decoded character
    # to its class (`DRAWN_BASE`, `text_layer_compare.fold_reading`).
    drawn: str = Field(default="", exclude_if=lambda v: not v)

    @staticmethod
    def encode(glyphs: Iterable[tuple[str, str | None]]) -> str:
        return "".join(c[:1] + GLYPH_STYLE_CODES.get(style or "", "-") for c, style in glyphs if c)

    @staticmethod
    def decode(pairs: str) -> tuple[tuple[str, str | None], ...]:
        return tuple(
            (pairs[i], _GLYPH_STYLES.get(pairs[i + 1])) for i in range(0, len(pairs) - 1, 2)
        )

    @property
    def span_glyphs(self) -> tuple[tuple[str, str | None], ...]:
        return self.decode(self.span)

    @property
    def drawn_classes(self) -> tuple[int, ...]:
        """The glyph-table class of each decoded pair of `span` (`drawn`), in order; typed pairs
        are not in it."""
        return tuple(drawn_class(code) for code in self.drawn if code != DRAWN_TYPED)

    @property
    def before_glyphs(self) -> tuple[tuple[str, str | None], ...]:
        return self.decode(self.before)

    @property
    def after_glyphs(self) -> tuple[tuple[str, str | None], ...]:
        return self.decode(self.after)


class OutlineMark(BaseModel):
    """One mark of a picture equation that layout's outline decode (`pipeline.layout.outlines`)
    named: the character its outline is, the class of the glyph table the outline belongs to
    (`pipeline/data/outline-glyphs/`: outlines that are one glyph), the letter style that class
    shares (`GLYPH_STYLE_CODES`, "-" when its members disagree), the drawing's place in the
    page's content stream (`seqno`, -1 when the drawing has none) and the mark's box in page
    points. The marks of one element are in content-stream order."""

    char: str
    cls: int = Field(ge=0)
    style: str = "-"
    seq: int = -1
    box: BBox


OutlineCause = Literal["refused", "raster", "stroke", "unmatched", "stray"]


class OutlineDecode(BaseModel):
    """What the outline decode found in the paint of a picture equation drawn as outlines.

    `marks`: the characters it decoded, in content-stream order. `rules`: the thin horizontal
    rules that match no glyph (a fraction bar, the bar of a root): no character. `refused`: the
    marks that match glyphs of the table but whose character no rule could decide.
    `complete`: at least one decoded character, and every paint item is a decoded character or
    a thin rule. `causes`, when it is not: "refused" (a refused mark, or a private-use code
    point), "raster" (a picture of pixels in it), "stroke" (a stroked path that is not a rule),
    "unmatched" (a filled contour that matches no glyph and is no thin rule), "stray" (a mark
    inside the picture's box that layout gave to no picture: its ink is in the crop, not in the
    decode). Written only on
    an element whose paint holds a mark that matched the table, and read by nobody yet."""

    marks: list[OutlineMark]
    rules: int = 0
    refused: int = 0
    complete: bool
    causes: list[OutlineCause] = Field(default_factory=list)


# A run of glyph ids on one page: (page, first, stop), the ids from `first` up to, not including,
# `stop` (docs/layout.md "Glyph ownership"). A glyph is one inked character of the page's text
# layer, numbered per page as layout first reads it (`layout.rows.number_glyphs`).
GlyphRange = tuple[int, int, int]

# Why layout let go of glyphs on purpose (`PageGlyphs.left_out`). Closed: each is recorded at the
# place that drops, and a glyph that is neither held by an element nor on the page's record with
# one of these is a fault (scripts/glyph_ownership.py lists them).
GLYPH_REASONS = (
    "hidden",  # text nobody can see: render mode 3, 5 % opacity or less, under 2 pt
    # painted over afterwards by an image or a filled shape; also white-on-white ("flat") text and
    # clip text nothing was painted through (`page_type.TextStats.covered`)
    "covered",
    "contents",  # the leaders and page numbers of a contents line (`blocks._contents_rows`)
    "teacher_tag",  # a tag at the start of a paragraph that no reader says (`_strip_teacher_tags`)
    "figure_text",  # text that is part of a drawing (a figure's own, not read as a label)
    "deck_furniture",  # a slide's headline, a bar or a slide number the deck step takes off
    "deck_step",  # an earlier step of a slide frame: the frame's last page has all of it
    "image_page",  # read by the image page pass in place of what layout read (`pipeline.run`)
    "page_kept",  # the page is kept whole as its picture: nothing on it is read
    "page_failed",  # the page could not be read (a step raised on it)
    "furniture",  # a running head or foot, a page number, a watermark (`furniture._MarginFilter`)
    "repeated_header",  # a continued table's header rows (and caption) printed again, unsaid
)


class PageGlyphs(BaseModel):
    """The glyphs of one analysed page and what layout let go of: how many glyphs the page has
    and, for each reason in `GLYPH_REASONS`, the id ranges ([first, stop) pairs) dropped for it.
    Every other glyph is held by an element (`Element.owned_glyphs`). Content-free: ids and
    counts, never text."""

    page: int = Field(ge=0)  # 0-based
    glyphs: int = Field(ge=0)
    left_out: dict[str, list[tuple[int, int]]] = Field(default_factory=dict)


class Element(BaseModel):
    """Something on a page, in document reading order."""

    # "p{page+1}-e{index}": its place on its page, fixed within one result but not between
    # two conversions (an element added above renames it). `core.uid` gives the stable one.
    id: str
    kind: Kind
    page: int  # 0-based
    bbox: BBox
    order: int  # reading-order position across the whole document
    text: str | None = None  # source text (untrusted input; never put in instructions)
    font_size: float | None = None
    bold: bool = False
    # Equation detection evidence (cheap, explainable; see pipeline/parse.py).
    score: float | None = None
    reasons: list[str] = Field(default_factory=list)
    display: Literal["block", "inline"] | None = None  # equations only
    parent_id: str | None = None  # inline equations: id of the containing paragraph
    # Display equations: the equation number printed beside it ("2.4", "(3)"), kept out
    # of the equation's bbox and text so it is not transcribed as part of the maths.
    equation_label: str | None = None
    # List items: the marker as printed ("a.", "3)", "•"), whether the list is ordered,
    # and the nesting level (1 = top level). `text` excludes the marker.
    list_marker: str | None = None
    # ... and whether the marker is set in bold while the item's words are not (the marker of
    # the right answer of a quiz): `text` excludes the marker, so no run of it says so.
    list_marker_bold: bool = Field(default=False, exclude_if=lambda v: not v)
    list_ordered: bool | None = None
    list_level: int | None = None
    caption: str | None = None  # figures: nearby "Figure N ..." text, if found
    # Figures whose caption has inline maths: the caption with an inline marker where each
    # formula was (`parent_id` of those equations is the figure). `caption` stays plain text.
    caption_marked: str | None = Field(default=None, exclude_if=lambda v: v is None)
    # Figures of a Word or LaTeX source: words of `caption` that link to a web address or to a
    # place in the document ("uri" and "internal" links, offsets into `caption`). `caption`
    # stays plain text; a PDF's captions have none.
    caption_links: list[Link] = Field(default_factory=list, exclude_if=lambda v: not v)
    # Equations: letters of `text` the PDF draws, not bold, in a font known to have a bold
    # face (Computer Modern, Times, ...), sorted, no repeats. Such a letter is known to be
    # plain, so a bold reading of it (a scalar read as a vector) is a real difference.
    # None when layout did not record it (older results, equations built outside layout).
    regular_letters: str | None = None
    # Equations: the glyphs under the box and beside it, with each letter's style, for the
    # checks of a reading against the PDF (`GlyphContext`). None when nobody read them.
    glyphs: GlyphContext | None = Field(default=None, exclude_if=lambda v: v is None)
    # Picture equations drawn as outlines: what the outline decode made of their paint
    # (`OutlineDecode`). Set by layout only where a mark of the element matched the glyph
    # table; None on every other element, and left out of the JSON then, so an element without
    # it is stored, hashed and written as before the decode existed.
    outline: OutlineDecode | None = Field(default=None, exclude_if=lambda v: v is None)
    # Equations: drawing ink lies in or against the box (a drawn shape layout reads as part of a
    # diagram, or a figure's box), recorded by layout for the decision on a box the model says
    # is no equation (`pipeline.not_equation`): characters set in a drawing are its labels, not
    # running text. False: none (and every element made before this field).
    ink_near: bool = Field(default=False, exclude_if=lambda v: not v)
    # Equations, only with the page math pass (ADR 0006): its LaTeX reading of this span
    # (a second reading, never output text), and whether the pass placed the span ("span")
    # or only layout found it on a page the pass read ("layout"). None: no pass.
    page_latex: str | None = Field(default=None, exclude_if=lambda v: v is None)
    page_status: Literal["span", "layout"] | None = Field(
        default=None, exclude_if=lambda v: v is None
    )
    # Equations, only with the page witness (`pipeline.witness_reconcile`): its LaTeX reading
    # of this formula (a second witness, never output text) and how its extent stands
    # against the element's: "match" (every edge within one glyph), "extent" (overlaps but
    # reaches further or less), "added" (the witness found it and layout did not).
    witness_latex: str | None = Field(default=None, exclude_if=lambda v: v is None)
    witness_status: Literal["match", "extent", "added"] | None = Field(
        default=None, exclude_if=lambda v: v is None
    )
    # The model that made `page_latex` and `witness_latex`, taken from the call that answered
    # (`ModelCall.served_model`), not from the settings: a main-model outage sends these
    # requests to the fallback model too, and a reading the fallback model checked against its
    # own is no check (`equation_step._owes_main_reading`). None: no such reading, or an element
    # made before these fields.
    page_model: str | None = Field(default=None, exclude_if=lambda v: v is None)
    witness_model: str | None = Field(default=None, exclude_if=lambda v: v is None)
    # A paragraph that goes on over page breaks is one element with the page and box of its
    # first part (`page`, `bbox`); this is the 0-based page of its last part. None: it ends
    # on its own page. A writer that marks page breaks writes the markers of the pages in
    # between before or after the element, never inside it.
    last_page: int | None = Field(default=None, exclude_if=lambda v: v is None)
    # Elements read from an image of a scanned or handwritten page (ADR 0007): how sure the
    # page reader said it was of this block. None for every element that came from a text
    # layer. The review tier of such an element's fix follows it (`pipeline.image_page`).
    image_confidence: Literal["high", "medium", "low"] | None = Field(
        default=None, exclude_if=lambda v: v is None
    )
    # Equations: the symbols another reading or a reader named as
    # doubtful, with what else each may be (`ReadingAlternatives`, which says which string its
    # offsets belong to). None when the reader listed none, and for everything else.
    alternatives: ReadingAlternatives | None = Field(default=None, exclude_if=lambda v: v is None)
    # Elements read by the page reader (`pipeline.page_reader_build`): how the content was made
    # ("handwritten" or "image"; None is typeset), pushed down from the block that said it, and
    # the model's own account of where it came from (`data-src`: "L3-L7" or "box:x0,y0,x1,y1"),
    # kept as a hint and never trusted for placement beyond the box it names.
    medium: Literal["handwritten", "image"] | None = Field(
        default=None, exclude_if=lambda v: v is None
    )
    source_hint: str | None = Field(default=None, exclude_if=lambda v: v is None)
    # Tables: the grid layout built from the PDF's own words and lines (source "local").
    table: TableGrid | None = None
    # Paragraphs: program code. `text` keeps its line breaks and the indentation it was
    # printed with, and is written as a code block (`<pre><code>`).
    preformatted: bool = Field(default=False, exclude_if=lambda v: not v)
    # Paragraphs: a glossary entry, a term and its definition in one paragraph. The term
    # is `text[:term_end]`, the definition the rest; consecutive entries are written as one
    # definition list. None for every other element.
    term_end: int | None = Field(default=None, exclude_if=lambda v: v is None)
    # Paragraphs: set apart from the body (`Role`). None for every other element and left out
    # of the JSON, so an element with no role is stored and written as before roles existed.
    role: Role | None = Field(default=None, exclude_if=lambda v: v is None)
    # Figures: the alt text the PDF's own tags give this picture (a tagged Word or
    # PowerPoint export), cleaned. A proposal only: the figure step shows it to the model
    # as context, and offers it to a reviewer when the model has no usable description.
    source_alt: str | None = Field(default=None, exclude_if=lambda v: v is None)
    # Links and coloured runs in `text` (offsets into `text` as stored, markers included).
    links: list[Link] = Field(default_factory=list)
    colour_runs: list[ColourRun] = Field(default_factory=list)
    # Raised and lowered runs of the text (`ScriptRun`), written as <sup> and <sub>.
    script_runs: list[ScriptRun] = Field(default_factory=list)
    # Marked runs of the text (`Run`: struck text). Left out of the JSON when empty, so an
    # element without runs is stored, cached and rendered exactly as before runs existed.
    # Every place that moves, keeps or writes the spans of an element goes through
    # `core.inline`, so no span is dropped by one place that forgot its field.
    runs: list[Run] = Field(default_factory=list, exclude_if=lambda v: not v)
    # Transcriber's notes standing in or after this element (`Note`): points in `text`, never
    # part of it. Left out of the JSON when empty, like the runs; moved by `core.inline` with
    # every other span, so no edit, combine or writer can lose one by not knowing the field.
    notes: list[Note] = Field(default_factory=list, exclude_if=lambda v: not v)
    # What the page reader marked doubtful in this element (`ReaderDoubt`), the reviewer's to
    # read. Not anchored in `text` (a figure's or a table's words have no runs), so no edit
    # moves it.
    doubts: list[ReaderDoubt] = Field(default_factory=list, exclude_if=lambda v: not v)
    # Preformatted paragraphs: what the lines are, set by whoever found them. "algorithm":
    # pseudocode, whose steps are written as a nested list (the nesting is spoken); "program":
    # code a student may copy and run, written as a `<pre>` with its spaces. None on a block
    # made before the field existed: written as a program.
    code_kind: Literal["algorithm", "program"] | None = Field(
        default=None, exclude_if=lambda v: v is None
    )
    # BCP 47 language of this passage, only when it differs from the document's
    # (`DocumentResult.lang`); written as a `lang` attribute on its block.
    lang: str | None = None
    # The glyphs of the page's text layer this element holds (docs/layout.md "Glyph ownership"):
    # ranges with the page of each (a paragraph joined across a page break holds glyphs of two
    # pages). An inline equation holds its own glyphs and the paragraph around it the rest. Set by
    # layout; empty on an element that holds none (a picture) and on every element of a result
    # stored before it existed, and left out of the JSON then.
    owned_glyphs: list[GlyphRange] = Field(default_factory=list, exclude_if=lambda v: not v)

    @field_validator("lang")
    @classmethod
    def _lang_tag(cls, value: str | None) -> str | None:
        if value is not None and not LANG_TAG.fullmatch(value):
            raise ValueError("lang must be a BCP 47 tag such as 'fr' or 'pt-BR'")
        return value


class Fix(BaseModel):
    element_id: str
    kind: Kind
    status: Status
    confidence: float | None = None  # in [0, 1]; None when nothing was proposed
    equation: EquationFix | None = None
    figure: FigureFix | None = None
    heading: HeadingFix | None = None
    table: TableFix | None = None
    checks: list[Check] = Field(default_factory=list)
    calls: list[ModelCall] = Field(default_factory=list)
    reason: str | None = None  # category code for ABSTAINED / FAILED
    # True once a reviewer accepted, edited or rejected this fix on the review screen.
    # Defaults to False so results stored before the field existed still load.
    reviewed: bool = False
    # Review tier (see `Review`). Results stored before tiers existed get it from their
    # status (`default_review`): needs_review, failed, abstained -> required, else none.
    review: Review = "none"
    # Repeated headings decided together: every heading with the same label and style that
    # needed a decision shares this id ("hg-" + the first one's element id) and the group's
    # size, and the review screen asks once for the whole group. None when on its own.
    group_key: str | None = None
    group_size: int | None = None
    # The second automated check's answers about this fix (see `Verification`). Empty
    # when it did not run, and in results stored before it existed.
    verifications: list[Verification] = Field(default_factory=list)
    # Results made before the main model read every equation first only: what asking the main
    # model again did after a cheap first reading. "same" or "changed" (its LaTeX against the
    # cheap answer's, whitespace aside), "failed" (it gave no usable answer; the cheap one
    # stood) or "skipped" (the cheap answer's only reason to be asked again was a confidence
    # just below the accept bar). Never set now. Left out of the JSON when None, so a record
    # without it is unchanged.
    escalation: str | None = Field(default=None, exclude_if=lambda v: v is None)
    # The reviewer's description in words of an item kept as an image (an equation, a
    # table, a page): written as the image's alt text instead of the PDF's own text or
    # the fixed words (T3-16). Cleaned and checked like any alt text (`web.review`); None
    # when there is none.
    described: str | None = Field(default=None, exclude_if=lambda v: v is None)
    # The sources that raised this decision, the one that opened it first (`core.triage.SOURCES`).
    # Empty is the pipeline's own flag: every result stored before sources existed. A name
    # that is not in the table is refused, so no source outside it can ask for a person.
    sources: list[str] = Field(default_factory=list, exclude_if=lambda v: not v)
    # The risk band of a required decision (`core.triage.risk_rank`), fixed when it was asked:
    # a review changes the checks and the status the band is read from, and the review order
    # must not move while a person works. None: not set (read from the fix as it is).
    band: int | None = Field(default=None, exclude_if=lambda v: v is None)

    @field_validator("sources")
    @classmethod
    def _known_sources(cls, value: list[str]) -> list[str]:
        from readablestem.core.triage import SOURCES

        unknown = [name for name in value if name not in SOURCES]
        if unknown:
            raise ValueError("not a source of decisions: " + ", ".join(unknown))
        return value

    @model_validator(mode="before")
    @classmethod
    def _review_from_status(cls, data: Any) -> Any:
        if isinstance(data, dict) and data.get("review") is None:
            return {**data, "review": default_review(data.get("status"))}
        return data

    @property
    def cost_usd(self) -> float:
        """Everything this fix cost: its model calls and its second-check requests."""
        return sum(c.cost_usd for c in self.calls) + self.verifier_cost_usd

    @property
    def verifier_cost_usd(self) -> float:
        return sum(v.cost_usd for v in self.verifications)

    @property
    def pending(self) -> bool:
        """Waiting for a person's decision (counts toward "not done yet")."""
        return self.status in PENDING_STATUSES

    @property
    def optional_note(self) -> bool:
        """Accepted automatically with an optional note no reviewer has acted on yet."""
        return self.review == "optional" and self.status is Status.ACCEPTED and not self.reviewed

    @property
    def accepted_by_reviewer(self) -> bool:
        return self.status is Status.ACCEPTED and self.reviewed

    @property
    def decided_by_reviewer(self) -> bool:
        """Accepted, edited or rejected by a reviewer (EDITED and REJECTED only come from
        review, also in results stored before `reviewed` existed)."""
        return self.reviewed or self.status in {Status.EDITED, Status.REJECTED}

    @property
    def failed_checks(self) -> list[Check]:
        return [c for c in self.checks if not c.passed]


class PageStats(BaseModel):
    page: int  # 0-based
    elements: int
    fixes: int
    cost_usd: float
    latency_ms: int


class DocumentStats(BaseModel):
    pages: int
    cost_usd: float
    latency_ms: int
    model_calls: int
    by_kind: dict[str, int] = Field(default_factory=dict)  # fixes per Kind
    by_status: dict[str, int] = Field(default_factory=dict)  # fixes per Status
    # Fixes per review tier ("required", "optional", "none") as the pipeline left them,
    # and the decisions the required ones make (a heading group counts once). Empty and
    # None in results stored before tiers existed (`core.triage` recomputes them).
    by_review: dict[str, int] = Field(default_factory=dict)
    required_decisions: int | None = None
    per_page: list[PageStats] = Field(default_factory=list)


# Notice codes known to this release (each has
# a sentence in web/messages.py NOTICE_MESSAGES). `Notice.code` stays a plain string, so a
# result written by a newer release with a code this one does not know still loads.
NOTICE_CODES = frozenset(
    {
        "table_not_rebuilt",  # a data table kept as an image of the table
        "scanned_page",  # a page that is only a picture of a page
        "code_block",  # program code, kept as plain text
        "footnote",  # a footnote, left where it falls in the text
        "colour_reference",  # the text refers to colour ("shown in red")
        "colour_used",  # text printed in colour that the converted file does not keep
        "colour_only",  # a figure tells things apart by colour alone
        "link_scheme_dropped",  # a PDF link that is not http, https or mailto: text only
        "link_text_unclear",  # link text that says nothing on its own ("click here")
        "lang_detected",  # the document language was detected from the text
        "lang_assumed",  # no language chosen or found in the text, and the file's own does not fit
        "lang_mixed",  # no one language holds most of the text: the largest is the document's
        "long_description_missing",  # a complex figure without a long description
        # a picture of writing (text or table image) described, not transcribed
        "picture_writing_not_transcribed",
        "scripts_flattened",  # raised or lowered text (an exponent, a charge) written flat
        "table_header_missing",  # a continued table with no header row, none to carry over
        "table_header_carried",  # a continued table written with the header of the part before
        # pages whose reading differs from the PDF's own text: a note for the reviewer, or a restore
        "layer_words_noted",
        "struck_text",  # text the page shows struck through, kept and marked as deleted
        "struck_not_kept",  # struck text in a table or a display equation, which carry no runs
        "form_fields",  # a fillable PDF form: its fields are read as text, not as live inputs
        "annotations_read",  # comments in the PDF's annotations, included as paragraphs
        "attachments_not_converted",  # files attached to the PDF, not converted
        "option_labels",  # answer options (A, B, C) that run together in one paragraph or item
        "rtl_text",  # right-to-left words, in the order the PDF gives them
        "text_not_on_page",  # a paragraph or list item whose words the finished page lacks
        # Hidden text and page types (pipeline.page_type, docs/layout.md "Hidden text
        # and page types"). The first four have a decision: the page's (or region's)
        # FAILED figure fix with the same reason, grouped by reason.
        "handwritten_page",  # a handwritten page, kept as an image (not converted)
        "handwriting_on_page",  # handwriting on a typed page, kept as an image of it
        "unread_page",  # drawings or images, nothing read from them: page kept as image
        "page_read_failed",  # reading the page raised: kept as an image, the rest is read
        "page_not_rendered",  # the page could not be drawn: not read, no picture, the rest is read
        "ocr_text_layer_ignored",  # a hidden tablet or OCR layer that was not used
        "hidden_text_ignored",  # invisible or covered words on a typed page, left out
        # ... and a paragraph or more of them (`page_type.HIDDEN_BLOCK`): the instructor looks
        "hidden_text_check",
        # The page's drawings were not checked for handwriting: over a count of work, or the
        # clock guard fired (`page_type.InkBudget`, plan WS14.9). Its typed text was read.
        "drawings_not_analysed",
        # The table search's CPU time for the document ran out (tables.DetectorBudget): a table
        # on this page may be read as text.
        "tables_not_searched",
        # A PDF that had to be repaired when it was opened (`source_facts.repair_notices`):
        # "file_cut_off" when its last pages are empty (`page` the first of them, `count` how
        # many; required: the owner continues with the pages before them or uploads a fresh
        # copy), "file_repaired" when it has content on every page (optional).
        "file_cut_off",
        "file_repaired",
        # A tagged PDF whose structure tree was set aside when it was uploaded (a file stored
        # before the tree was moved off the catalog, `core.structure_move`): read as an untagged
        # file.
        "structure_ignored",
        # Review edits (T3-16): a page the reviewer left out of the student file.
        "page_omitted",
        # Review edits: paragraphs or list items of a page the reviewer left out (`count`).
        "block_omitted",
        # A scanned or handwritten page converted from an image of it (ADR 0007).
        "image_page_converted",
        # ... whose own OCR text layer has words the read lacks (`image_page.layer_missing`,
        # `SCAN_LAYER_CHECK`).
        "image_page_layer_differs",
        # A second reader of handwritten equations (pipeline.image_page_reconcile) that gave
        # no reading for some equations: `count` of them, one notice for the document.
        "second_reader_unavailable",
        "second_reader_budget",
        # A page the model's page order did not reach because the document's budget ran out:
        # the rules' order stands for it (`page_order.notices`).
        "page_order_stopped",
        # ... or whose answer failed its check, whose call failed or whose image could not be
        # made: the rules' order stands.
        "page_order_unchecked",
        # LaTeX source: text LaTeXML could not read (an unknown command), kept as written.
        "source_error",
        # LaTeX source: LaTeX errors the reader could not tie to a place in the result, and
        # pictures the source names that were not found or not read (one decision each).
        "source_unplaced",
        "source_figure_missing",
        # A source job (LaTeX or Word): no compile witness ran, so its text was not compared
        # with a compiled copy (`core.page_checks`, `source.convert`).
        "source_not_compared",
        # A page saved sideways (no /Rotate) that was turned to be read (`layout.document`).
        "page_turned",
        # A typed page that carries ActualText and was read from its printed characters, the
        # two readings differing in more than spaces and hyphens (`page_type.actualtext_flag`).
        "actualtext_ignored",
        # LaTeX source: words or pictures no rule of the reader took (`source.report`
        # `SourceReport.unread_words`, `unread_pictures`): `count` of them.
        "source_unread",
        # Word or PowerPoint upload (`web.office_census`): what the PDF route left out or kept
        # open, counted from the file. Tracked changes still open are required; the rest are
        # optional. `count` is the number of changes, notes, slides or comments.
        "office_tracked_changes",
        "office_speaker_notes",
        "office_hidden_slides",
        "office_comments",
        # Word file read from the file itself (`source.docx_reader`): what the reader took
        # out of the reading or could not carry. `count`: words, boxes, parts or changes.
        "word_hidden_text",  # hidden text, left out as Word hides it
        "word_text_boxes",  # text in boxes the reader did not read (words lost, counted)
        "word_headers_footers",  # running headers and footers, not part of the text
        "word_objects",  # SmartArt, charts or embedded objects: not read
        "word_tracked_changes",  # tracked changes: the reader took the accepted text
        "word_table_flattened",  # a table too large for a grid, written as a list (`count`)
        "word_rtl_text",  # right-to-left paragraphs: words in reading order, no direction kept
    }
)


class Notice(BaseModel):
    """Something the job page lists for the instructor, beyond the review decisions.

    Content-free like `Check`: a category `code` (see `NOTICE_CODES`), where it is
    (0-based `page`, `element_id`, either may be None for the whole document) and how
    many times it occurs there (`count`). Never document text, so notices can be shown,
    logged and counted after the document is deleted; the one exception is `names` below.

    `review` places it on the job page: "required" and "none" are listed under "Not
    handled in this file", "optional" under "Worth a look". A notice never adds a
    decision of its own: when something needs one (`review="required"`, e.g. a table
    kept as an image), the decision is the `Fix` with the same `element_id`, and only
    fixes count towards `DocumentStats.required_decisions`. A required notice no fix
    stands behind (open tracked changes in a Word file, right-to-left text, answer options run
    together) keeps the job at "Ready", never "Ready to post": `web.states` lists those codes.
    """

    code: str
    page: int | None = Field(default=None, ge=0)
    element_id: str | None = None
    count: int = Field(default=1, ge=1)
    review: Review = "optional"
    # The names of the files attached to the PDF (`attachments_not_converted`, the only code
    # that has any): the owner's own words, shown on the owner's pages and kept with the
    # result, never logged or counted.
    names: list[str] = Field(default_factory=list, exclude_if=lambda v: not v)


class SourceFacts(BaseModel):
    """Numbers about the input PDF for the job page's before/after card. Content-free.

    - `tagged`: the PDF says it is tagged (/MarkInfo /Marked); None when unknown;
    - `has_lang`, `has_title`: the catalog's /Lang and the metadata title are set;
    - `bookmarks`: outline entries; `images`: images on the analysed pages;
    - `images_with_alt`: of those, how many carry alt text (tagged PDFs only, else None);
    - `equations`: equations layout found; `equations_flattened`: of those, maths whose
      text layer loses its 2-D structure (fractions, scripts, roots), so a screen reader
      would read a flat string; `bold_maths_letters`: bold letters in maths that the
      text layer gives as plain characters (a vector read as a scalar);
    - `links`: link annotations; `tables`: data tables detected.
    """

    tagged: bool | None = None
    has_lang: bool = False
    has_title: bool = False
    bookmarks: int = Field(default=0, ge=0)
    images: int = Field(default=0, ge=0)
    images_with_alt: int | None = Field(default=None, ge=0)
    equations: int = Field(default=0, ge=0)
    equations_flattened: int = Field(default=0, ge=0)
    bold_maths_letters: int = Field(default=0, ge=0)
    links: int = Field(default=0, ge=0)
    tables: int = Field(default=0, ge=0)


class PageType(BaseModel):
    """What one page is, as `pipeline.page_type` measured it. Content-free: a kind, reason
    codes and counts, never text, so it can be aggregated after the document is deleted.

    - `kind`: born_digital, mixed_ink, mixed_hidden_text, scan_no_text, scan_ocr,
      handwritten, handwritten_ocr, vector_no_text or blank (a plain string, so a kind
      from a newer release still loads);
    - `trust`: which characters may be used ("all", "visible_only", "none", "empty");
    - `route`: where the page's content would have to come from ("text_layer",
      "text_layer_and_ink_regions", "visible_text_layer", "vision_page", "nothing").
      This release reads text layers only: a "vision_page" that is handwritten or
      scanned is kept as its page image, marked "Not converted";
    - `reasons`: content-free codes ("invisible_text", "ink_writing", ...);
    - counts: visible, invisible (render mode 3 or alpha 5 % or less) and covered
      (painted, then hidden under an image or a filled shape) characters, the share of
      the page under raster images, and the ink measures.
    """

    page: int = Field(ge=0)  # 0-based
    kind: str
    trust: str = "all"
    route: str = "text_layer"
    reasons: list[str] = Field(default_factory=list)
    visible_chars: int = Field(default=0, ge=0)
    invisible_chars: int = Field(default=0, ge=0)
    covered_chars: int = Field(default=0, ge=0)
    # Painted where nobody can see it (under 2 pt, or flat on the page): left out like the two
    # above, but no sign of a text layer from a scan. Not written when 0, and 0 in a record
    # stored before it was kept.
    unseen_chars: int = Field(default=0, ge=0, exclude_if=lambda v: not v)
    image_coverage: float = Field(default=0.0, ge=0.0, le=1.0)
    ink_strokes: int = Field(default=0, ge=0)
    ink_rows: int = Field(default=0, ge=0)
    ink_repeat_share: float = Field(default=0.0, ge=0.0, le=1.0)
    ink_pen_share: float = Field(default=0.0, ge=0.0, le=1.0)
    ink_size_twins: float = Field(default=0.0, ge=0.0, le=1.0)
    annot_strokes: int = Field(default=0, ge=0)
    # Why the ink was not analysed, beside the reason "ink_not_analysed": "work" (a count of
    # work ran out, the same on every machine) or "time" (the clock guard fired). None when
    # it was analysed, and in a record stored before this was kept.
    ink_cause: str | None = Field(default=None, exclude_if=lambda v: v is None)
    producer: str = "other"  # a coarse family of the producing software, a hint only
    classifier_version: str = "page-type-v5.1"

    @property
    def untrusted_chars(self) -> int:
        return self.invisible_chars + self.covered_chars

    @property
    def left_out_chars(self) -> int:
        """Every character of the page's text layer that was left out: what the notice counts."""
        return self.untrusted_chars + self.unseen_chars


class OmittedPage(BaseModel):
    """A page the reviewer left out of review and of the student file (T3-16): a blank
    page, a cover. Its elements, fixes and notices are moved here, out of the result's
    own lists, so nothing downstream (the output, the decisions, the counts) sees them;
    putting the page back moves them home again. Nothing is deleted."""

    page: int = Field(ge=0)  # 0-based
    elements: list[Element] = Field(default_factory=list)
    fixes: list[Fix] = Field(default_factory=list)
    notices: list[Notice] = Field(default_factory=list)
    # The page was listed in `DocumentResult.image_only_pages` (kept whole as an image): it
    # is taken off that list while it is out, and put back on it with the page.
    image_only: bool = Field(default=False, exclude_if=lambda v: not v)


class LeftOutBlock(BaseModel):
    """One paragraph or list item the reviewer left out of the student file: running-head
    text, a printer's mark or a scanned line that got into the body. It is the size of one
    element of what `OmittedPage` is for a page: the element, its fixes and its own notices
    are moved here, out of the result's lists, so no writer, count or decision sees them;
    putting it back moves them home again. Nothing is deleted, and the words stay here, so
    the page's card can list it and the record can say what was taken out."""

    element: Element
    fixes: list[Fix] = Field(default_factory=list)
    notices: list[Notice] = Field(default_factory=list)


# Where `DocumentResult.lang` came from: the PDF's /Lang, detection from the text, the
# default ("en") when neither gave one, or the instructor's own choice on the job page.
LangSource = Literal["pdf", "detected", "default", "user"]


class PageMathSummary(BaseModel):
    """What the page math pass did for one document (ADR 0006). Content-free: counts and
    cost only. `cost_usd` is also in `DocumentStats.cost_usd`."""

    pages: int = 0  # pages the model was asked about
    failed: int = 0  # pages with no usable answer
    calls: int = 0
    cost_usd: float = 0.0
    proposed: int = 0  # expressions the model proposed
    verified: int = 0  # ... whose quotes held
    relocated: int = 0  # ... found elsewhere in their row than stated
    dropped: int = 0  # ... dropped, a quote that held nowhere
    overlapped: int = 0  # ... dropped, overlapping another
    applied_pages: int = 0  # pages where the plan was laid over layout
    stale_pages: int = 0  # pages whose rows changed between the two layout runs
    blocks: int = 0  # display spans placed
    inline: int = 0  # inline spans placed
    numbers: int = 0  # exercise or item numbers cut off
    labels: int = 0  # equation numbers cut off
    refused: int = 0  # display spans that would split a layout region: layout's cut is kept
    inconsistent: int = 0  # spans whose LaTeX and quoted text disagree
    absorbed: int = 0  # bracket rows taken into a placed region
    stopped_by: str | None = None  # a spend cap that ended the pass early


class PageWitnessSummary(BaseModel):
    """What the page witness did for one document. Content-free: counts and cost only.
    `cost_usd` is also in `DocumentStats.cost_usd`."""

    pages: int = 0  # maths pages the model was asked about
    failed: int = 0  # pages with no usable answer (refused, invalid, budget)
    refused: int = 0  # ... of them refused
    calls: int = 0
    split_pages: int = 0  # dense pages asked in more than one window
    unoffered_rows: int = 0  # rows left out of every window of a very dense page
    cost_usd: float = 0.0
    proposed: int = 0  # formulas the model proposed
    verified: int = 0  # ... whose quotes held
    dropped: int = 0  # ... dropped, a quote that held nowhere or an overlap
    matched: int = 0  # formulas whose extent is within one glyph of an element's
    extent_differs: int = 0  # overlapping an element, extent differs by more
    added: int = 0  # witness-only formulas made new elements (glyph evidence)
    no_glyph_evidence: int = 0  # witness-only formulas without maths glyphs: left out
    inside_text: int = 0  # witness-only formulas inside another element: left to it
    stopped_by: str | None = None  # a spend cap that ended the pass early


class PageOrderSummary(BaseModel):
    """What the page order step did for one document (`pipeline.page_order`). Content-free:
    counts and cost only. `cost_usd` is also in `DocumentStats.cost_usd`."""

    pages: int = 0  # pages the model was asked about
    failed: int = 0  # pages with no usable answer: refused, invalid, or not verified
    calls: int = 0
    cost_usd: float = 0.0
    unknown_number: int = 0  # answers dropped: a number that is no item of the page
    repeated_number: int = 0  # answers dropped: a number named twice
    no_numbers: int = 0  # answers dropped: no number named
    too_much_furniture: int = 0  # answers dropped: furniture that holds too much of the text
    unoffered_items: int = 0  # items of a long page left out of the list the model saw
    applied_pages: int = 0  # pages the verified answer was laid over layout's rules
    stale_pages: int = 0  # pages whose items changed between the two layout runs: rules kept
    runs: int = 0  # runs the applied answers made
    furniture: int = 0  # lines the answers named as furniture
    # lines the answers did not name (kept, each behind the block before it in the rules' order)
    left_out: int = 0
    bad_join: int = 0  # blocks that mixed an equation, figure or table with other items
    stopped_by: str | None = None  # a spend cap that ended the pass early
    # The pages (0-based) the cap stopped the step before it answered: the rules read them
    # (the notice `page_order_stopped`). Left out of the JSON when none.
    stopped_pages: list[int] = Field(default_factory=list, exclude_if=lambda v: not v)
    # The pages (0-based) whose answer failed its check, whose call failed or whose image could
    # not be made: the rules read them too (the notice `page_order_unchecked`). Left out of the
    # JSON when none.
    unchecked_pages: list[int] = Field(default_factory=list, exclude_if=lambda v: not v)


class ImagePageRecord(BaseModel):
    """What the image page pass did for one page (ADR 0007). Content-free: a code, counts,
    cost. `outcome` is "converted" or why the page stayed an image: a `ModelCall.outcome`
    code ("refused", "invalid_output", "timeout", "api_error", "budget_exceeded"), "empty"
    (no usable block), "no_image" (the page could not be drawn) or "error"."""

    page: int = Field(ge=0)  # 0-based
    outcome: str
    model: str = ""
    calls: int = 0
    cost_usd: float = 0.0
    latency_ms: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    blocks: int = 0
    # The blocks by kind ("paragraph": 4) as the model gave them, and what became of them.
    by_kind: dict[str, int] = Field(default_factory=dict)
    illegible: int = 0  # "[illegible]" markers in the page's text
    low_confidence: int = 0  # blocks the model called medium or low
    kept_as_image: int = 0  # blocks whose LaTeX, grid or box could not be used
    omitted: int = 0  # regions of ink the blocks leave out: each a required decision
    recovered: int = 0  # blocks read from a picture of a left-out region (not in `omitted`)
    required: int = 0  # required decisions the page's blocks start with
    optional: int = 0  # optional notes the page's blocks start with
    # The page reader's pass over this page (`pipeline.page_reader_pass`): which way the page
    # went ("page_reader", "page_reader_halves", or "page_reader_fallback" when the reader's
    # answer was not used and the page went down the image-page path), and counts of what it
    # said: doubts landed and turned into decisions, transcriber's notes kept, figures,
    # `left_out` and `unreadable` entries, attributes dropped by the parser. Content-free.
    route: str = Field(default="", exclude_if=lambda v: not v)
    reader: dict[str, int] = Field(default_factory=dict, exclude_if=lambda v: not v)


# The routes and the reasons the page reader takes a page for (`pipeline.reader_route`): a closed
# list, so a stored row is checked on load.
ReaderRoute = Literal["r1", "r2", "r3"]
ReaderReason = Literal[
    "handwritten_page",
    "scanned_page",
    "scan_with_typed_line",
    "vector_ink_page",
    "over_cap_page",
    "page_read_failed",
    "mixed_handwriting",
    "mixed_unexplained",
    "outlined_text",
    "typed_maths_symbols",
    "typed_maths_expression",
    "typed_figure",
    "typed_table",
    "text_layer_gaps",
]


class PageRoute(BaseModel):
    """Which pages the page reader takes, and why (`pipeline.reader_route.reader_routes`): one
    row per page it takes, nothing for a page that stays on today's path. Content-free: codes and
    counts. Decided once, before layout joins paragraphs over page breaks, from what layout found,
    whatever the setting says; the setting and the job's image-pages option say whether the reader
    is asked.

    - `route`: "r1" (visible content with no trustworthy reading), "r2" (typed maths the
      equation step would read) or "r3" (a typed page with no maths that the text layer cannot
      carry whole: a figure, a table, or a gap in the text layer);
    - `reason`: the first reason that holds, one code of `reader_route.READER_REASONS`;
    - `also`: the other reasons that hold. A mixed page that holds maths has the maths reason
      here, and an R1 page with no maths that has a figure, a table or a gap its R3 reasons: it is
      the reader's even when the job's image-pages option is off;
    - `figures`: figure elements layout found on the page, an estimate of the figures the
      reader will draw (a handwriting region and a page image are not counted)."""

    page: int = Field(ge=0)  # 0-based
    route: ReaderRoute
    reason: ReaderReason
    also: list[ReaderReason] = Field(default_factory=list, exclude_if=lambda v: not v)
    figures: int = 0


# The flags the report-only page checks raise (`pipeline.page_align`, `pipeline.page_math_checks`):
# a closed list, so a stored row is checked on load.
PageCheckKind = Literal[
    "omitted",
    "unsupported",
    "src-contradicted",
    "script-mismatch",
    "fraction-mismatch",
    "style-mismatch",
    "overline-mismatch",
]


# What a flag is about (`page_align.Flag.part`): the words of the page, or one structure of its
# maths.
PageCheckPart = Literal["words", "maths", "scripts", "fractions", "style", "overline", "src"]


class PageCheckFlag(BaseModel):
    """One thing a page check found. Content-free: where it is, never what the words are.

    - `part`: what it is about (`PageCheckPart`); None in a result stored before it was kept;
    - `line`: the layout line it points at ("L3", numbered as `page_math.PageRow` numbers rows:
      one per text line, rotated and empty lines not counted), when it points at one;
    - `span`: the maths span ("m2") it points at, when it is a maths flag;
    - `element`: the answer block it belongs to ("b4", the block's place in the answer's order)
      and `host`, the tag of that block ("p", "li", "td"); None for a line no block accounts for."""

    kind: PageCheckKind
    part: PageCheckPart | None = Field(default=None, exclude_if=lambda v: v is None)
    line: str | None = Field(default=None, exclude_if=lambda v: v is None)
    span: str | None = Field(default=None, exclude_if=lambda v: v is None)
    element: str | None = Field(default=None, exclude_if=lambda v: v is None)
    host: str | None = Field(default=None, exclude_if=lambda v: v is None)


class PageChecks(BaseModel):
    """What the report-only checks found on one page the page reader read (S1e). They change
    nothing a student sees. S3 measured them against the bar in the plan (precision at least
    0.5, at most 0.2 false flags a page): only "omitted" with part "words" met it, so that one
    leaves an optional note on the page (`page_reader_build.add_omitted_words_notes`) and
    every other kind stays in the log.

    - `lines`: layout lines on the page; `lines_accounted`: those a block of the answer accounts
      for, or a declared record or furniture covers;
    - `firm_tokens`: maths tokens tied to one glyph with certainty (the only ones the structure
      checks use); `cannot_tell`: maths tokens left unjudged (no glyph, or more than one that
      fits);
    - `no_text_layer`: the page has no usable text layer, so nothing was checked;
    - `failed`: the checks raised an error on this page (nothing else is recorded)."""

    page: int = Field(ge=0)  # 0-based
    lines: int = 0
    lines_accounted: int = 0
    firm_tokens: int = 0
    cannot_tell: int = 0
    no_text_layer: bool = Field(default=False, exclude_if=lambda v: not v)
    failed: bool = Field(default=False, exclude_if=lambda v: not v)
    flags: list[PageCheckFlag] = Field(default_factory=list, exclude_if=lambda v: not v)


class SecondReaderSummary(BaseModel):
    """What the second reader of handwritten equations did in one job (`pipeline.image_page_
    reconcile`). Counts and seconds only, so the parent process can log it for an operator."""

    reader: str
    considered: int = 0  # handwritten display equations it could have read
    read: int = 0  # reads that gave a reading
    agreed: int = 0
    differed: int = 0
    with_choices: int = 0  # differed, and the difference became choices on the card
    unavailable: int = 0  # no reading: an error, a timeout, an unusable answer, or no time left
    over_budget: int = 0  # not asked: the readers' own dollar share was spent
    seconds: float = 0.0
    cost_usd: float = 0.0


class ImagePagesSummary(BaseModel):
    """The image page pass for a document (ADR 0007). Content-free; `cost_usd` is also in
    `DocumentStats.cost_usd`."""

    pages: int = 0  # pages the model was asked about
    converted: int = 0
    fell_back: int = 0  # pages kept as images after the model was asked (or could not be)
    calls: int = 0
    cost_usd: float = 0.0
    blocks: int = 0
    stopped_by: str | None = None  # a spend cap that ended the pass early
    per_page: list[ImagePageRecord] = Field(default_factory=list)
    # Pages the page reader was asked about and could not read that stay as layout read them
    # (maths pages, mixed pages): counted here, not in `fell_back`, which is pages kept as images.
    left_typed: int = Field(default=0, exclude_if=lambda v: not v)
    second_reader: SecondReaderSummary | None = Field(default=None, exclude_if=lambda v: v is None)


class SourceProblem(BaseModel):
    """One line LaTeXML wrote about a source (`source.report`): an error, a fatal error, or a
    file, package or class it could not find.

    Unlike `Notice` and `Check`, this holds the instructor's own names (a command, a file
    name, a package): it is kept with the document, removed with it, and never logged; logs
    get the counts per category only. `name` and `file` are trimmed to printable characters
    and 120 of them; `file` is relative to the project ("" when LaTeXML named no file of the
    project). `what` says what a missing name is: a class or package with no binding
    ("class", "package"), a package whose binding needs the package's own file
    ("package_source"), or a file."""

    level: Literal["error", "fatal", "missing"]
    category: str
    name: str = ""
    file: str = ""
    line: int | None = None
    step: Literal["latexml", "post"] = "latexml"
    what: Literal["class", "package", "package_source", "file"] | None = None


class SourceMark(BaseModel):
    """A place in the converted document where LaTeXML left an error node (`ltx_ERROR`): the
    element that holds it (None when the reader did not place it) and whether it sits in a
    formula. `name` is the node's text (a command, as written), trimmed like `SourceProblem`.
    `decided`: a formula's error whose element holds a required decision about it (its own
    equation, or the table, heading or figure that shows the formula as written)."""

    name: str = ""
    element_id: str | None = None
    in_formula: bool = False
    decided: bool = Field(default=False, exclude_if=lambda v: not v)


class SourceFigure(BaseModel):
    """A figure whose picture could not be read: the file name the source asked for."""

    element_id: str
    name: str


class SourceReport(BaseModel):
    """What LaTeXML said about a source, and where its error nodes ended up (`source.report`).

    Three totals that should agree: `log_errors` (errors LaTeXML counted), `error_nodes`
    (error nodes in its XHTML) and the marks the reader placed; `unplaced_errors` is the
    number of error nodes the reader could not tie to an element. `counts` holds every error
    by category, content-free; `problems` keeps at most 20 named lines per category and
    `omitted` the number left out. Harmless warnings (a helper package LaTeXML's own
    bindings ask for) are counted in `warnings` and never named.

    `unread_words` and `unread_pictures` count what LaTeXML wrote that the reader neither
    read nor left out by a named rule (`source.ltx_reader.SKIP`); `unread_start` is the
    first of those words, as written."""

    problems: list[SourceProblem] = Field(default_factory=list)
    missing: list[SourceProblem] = Field(default_factory=list)
    marks: list[SourceMark] = Field(default_factory=list)
    figures: list[SourceFigure] = Field(default_factory=list)
    counts: dict[str, int] = Field(default_factory=dict)
    omitted: dict[str, int] = Field(default_factory=dict)
    warnings: int = 0
    log_errors: int = 0
    error_nodes: int = 0
    unplaced_errors: int = 0
    unread_words: int = Field(default=0, ge=0, exclude_if=lambda v: not v)
    unread_pictures: int = Field(default=0, ge=0, exclude_if=lambda v: not v)
    unread_start: str = Field(default="", exclude_if=lambda v: not v)

    @property
    def empty(self) -> bool:
        """Nothing to tell the instructor: no error, no missing file, no error node, nothing
        left unread."""
        return not (self.problems or self.missing or self.marks or self.figures) and not (
            self.log_errors or self.error_nodes or self.unread_words or self.unread_pictures
        )


class DocumentResult(BaseModel):
    """Everything the pipeline produced for one PDF. Crop images are kept separately."""

    pipeline_version: str
    prompt_versions: dict[str, str] = Field(default_factory=dict)  # step -> version
    title: str | None = None
    lang: str = "en"
    elements: list[Element] = Field(default_factory=list)
    fixes: list[Fix] = Field(default_factory=list)
    stats: DocumentStats
    html: str = ""
    # Run-level outcome, content-free like the codes above. `stopped_by` is the reason a
    # spend cap stopped model work early ("budget_daily", "budget_job_usd",
    # "budget_job_calls"): every equation and figure not done by then is FAILED with that
    # reason and keeps its original image. None when the run was not cut short.
    stopped_by: str | None = None
    # 0-based pages kept whole as a page image, flagged as not converted, because
    # nothing on them is converted: scanned and handwritten pages, and pages with
    # drawings or images from which nothing could be read (before pipeline 0.4.0's page
    # types: scanned pages only, one image covering the page and no text).
    image_only_pages: list[int] = Field(default_factory=list)
    # Static checks of `html` (pipeline.html_checks.static_checks) when it was rendered.
    html_checks: list[Check] = Field(default_factory=list)
    # 0-based page -> (width, height) in points, the frame of the element boxes (the page
    # as layout measured it, after rotation): the review screen places its marks on the
    # page images with them. Empty in results stored before it existed (the review screen
    # then asks the PDF itself).
    page_sizes: dict[int, tuple[float, float]] = Field(default_factory=dict)
    # What the job page lists beyond the review decisions (see `Notice`).
    notices: list[Notice] = Field(default_factory=list)
    # Facts about the input PDF for the before/after card. None when not measured.
    source_facts: SourceFacts | None = None
    lang_source: LangSource = "default"
    # One record per analysed page (`PageType`), in page order. Empty in results stored
    # before page types existed.
    page_types: list[PageType] = Field(default_factory=list)
    # One record per analysed page of what layout let go of (`PageGlyphs`), in page order. Left
    # out of the JSON when empty: every result stored before it existed reads the same.
    page_glyphs: list[PageGlyphs] = Field(default_factory=list, exclude_if=lambda v: not v)
    # Pages the reviewer left out (`OmittedPage`); empty for every result before the
    # option existed, and left out of the JSON then.
    omitted: list[OmittedPage] = Field(default_factory=list, exclude_if=lambda v: not v)
    # Paragraphs and list items the reviewer left out (`LeftOutBlock`); empty for every
    # result before the option existed, and left out of the JSON then.
    left_out_blocks: list[LeftOutBlock] = Field(default_factory=list, exclude_if=lambda v: not v)
    # 0-based page -> the page's printed label ("iv", "12"): the PDF's own page label, else
    # the number printed in the margin (`pipeline.page_labels`). Only pages that have one;
    # the output's page markers say the PDF position for the rest. Left out of the JSON when
    # empty, so a result stored before it existed reads the same.
    page_labels: dict[int, str] = Field(default_factory=dict, exclude_if=lambda v: not v)
    # 0-based page -> what the page reader told the reviewer about the page (a slip in a
    # question, a part it could not read, a choice it made): its `reviewer_notes`, which the
    # student's page does not carry and the review screen shows on the page (`web.routes.split`).
    # Only pages that have some; left out of the JSON when empty, so a stored result reads the same.
    reader_notes: dict[int, list[str]] = Field(default_factory=dict, exclude_if=lambda v: not v)
    # A part of a longer file: the 0-based page of that file each of this result's pages is
    # (index = this result's page), so the page markers can say "PDF page 31" for a page
    # without a printed label. Empty for a document that is not a part.
    source_pages: list[int] = Field(default_factory=list, exclude_if=lambda v: not v)
    # The page math pass (ADR 0006); None when the flag was off, and left out of the JSON.
    page_math: PageMathSummary | None = Field(default=None, exclude_if=lambda v: v is None)
    # The page witness (`pipeline.page_witness`); None when the flag was off.
    page_witness: PageWitnessSummary | None = Field(default=None, exclude_if=lambda v: v is None)
    # The page order step (`pipeline.page_order`); None when the switch was off.
    page_order: PageOrderSummary | None = Field(default=None, exclude_if=lambda v: v is None)
    # The pages the page reader takes and why (`PageRoute`); left out of the JSON when none.
    page_routes: list[PageRoute] = Field(default_factory=list, exclude_if=lambda v: not v)
    # What the report-only checks found on each page the page reader read (`PageChecks`); left
    # out of the JSON when none, which is every result with the page reader off.
    page_checks: list[PageChecks] = Field(default_factory=list, exclude_if=lambda v: not v)
    # The image page pass (ADR 0007); None when the flag was off, and left out of the JSON.
    image_pages: ImagePagesSummary | None = Field(default=None, exclude_if=lambda v: v is None)
    # Where the document came from: "pdf" (every result before this field), "latex" (a LaTeX
    # source converted by `readablestem.source`, which has no pages to show), "beamer" or "docx"
    # (a Word file read from the file itself, `source.docx_reader`). Left
    # out of the JSON for a PDF, so a stored result reads the same.
    origin: Literal["pdf", "latex", "beamer", "docx"] = Field(
        default="pdf", exclude_if=lambda v: v == "pdf"
    )
    # The symbols of the job's course the conversion was handed (`web.worker`, which hands them
    # over), for the job page's "Read with 6 symbols from ..." line. None: no record (a
    # result from before it, a document with no course, a source file), left out of the JSON;
    # an empty list: the course had no symbols then.
    notation_applied: list[AppliedSymbol] | None = Field(
        default=None, exclude_if=lambda v: v is None
    )
    # A source only: what LaTeXML reported and where its error nodes are (`SourceReport`).
    # It holds names from the source, so it lives and dies with the document. None for a PDF
    # and for a source converted before it existed, and left out of the JSON then.
    source_report: SourceReport | None = Field(default=None, exclude_if=lambda v: v is None)

    @property
    def omitted_pages(self) -> list[int]:
        """0-based pages left out, in order."""
        return sorted(o.page for o in self.omitted)

    @property
    def left_out_block_pages(self) -> list[int]:
        """0-based page of each paragraph left out, in reading order."""
        held = sorted(self.left_out_blocks, key=lambda b: (b.element.page, b.element.order))
        return [b.element.page for b in held]

    def fix_for(self, element_id: str) -> Fix | None:
        return next((f for f in self.fixes if f.element_id == element_id), None)


class CallFact(BaseModel):
    """One request a conversion sent to a model, with the page it was about. Content-free:
    codes, counts, seconds and dollars (`pipeline.step_facts`)."""

    # A `ModelCall.step`, or "second_check" (a `Verification`) or "second_reader".
    step: str
    page: int | None = None  # 0-based; None for a request about the whole document
    model: str = ""
    # Whether it is in the job's call count. A second check or second reading is not: only
    # its dollars count toward the job's limits.
    counted: bool = True
    input_tokens: int = 0  # the whole prompt, cached and cache-written tokens included
    cached_input_tokens: int = 0
    cache_creation_input_tokens: int = 0
    output_tokens: int = 0
    reasoning_tokens: int = 0
    cost_usd: float = 0.0
    seconds: float = 0.0
    attempt: int = 1
    is_fallback: bool = False
    outcome: str = "ok"
    # The part of `cost_usd` charged at the reservation, no usage having come back
    # (`ModelCall.billed_unseen_usd`): totaled apart from settled spend.
    billed_unseen_usd: float = 0.0


class StageFact(BaseModel):
    """The wall time of one stage of a job. The stages of a job do not overlap."""

    stage: str
    seconds: float


class PageStageFact(BaseModel):
    """The wall time of one step of the conversion on one page (`pipeline.step_facts.PageTrace`):
    a layout step ("read", "tables", "rows", "figures", "equations", "order", "blocks",
    "elements") or a later one that works page by page ("crops"). A step that runs more than
    once on a page is one fact with both times."""

    page: int = Field(ge=0)  # 0-based
    step: str
    seconds: float


# Why a step stopped before it had done all of its work (`NotFinished.reason`):
# - "work_budget": it had done the count of work it is allowed (the same on every machine);
# - "time_limit": a clock stopped it, so another machine may have got further;
# - "memory_limit": it would have held more memory than it may;
# - "cap_reached": the job's own limit on dollars or on model calls was reached.
NotFinishedReason = Literal["work_budget", "time_limit", "memory_limit", "cap_reached"]


class NotFinished(BaseModel):
    """A step that stopped before it had done all of its work. Content-free: the step's name,
    a page number, a code and two counts.

    A limit may stop a step; it may not quietly change what a document contains. So every
    step that stops early says so here, and a difference between two conversions of one file
    is allowed only where the slower one holds such a fact (tests/test_determinism.py)."""

    step: str
    page: int | None = None  # 0-based; None for a step over the whole document
    reason: NotFinishedReason
    done: int = 0  # units of the step's work that were done (elements, pages, reads)
    of: int = 0  # units there were to do


class ShadowFact(BaseModel):
    """What a step run in shadow said next to the answer the conversion kept
    (`pipeline.shadow`). Content-free: it holds neither answer, only whether they were the
    same, and the type of the exception when the step failed."""

    step: str
    page: int | None = None  # 0-based; None for a step over the whole document
    outcome: Literal["same", "differs", "failed"]
    error: str = ""  # the exception's class name when the outcome is "failed"
    # A step that measures a page (`Shadow.over_line`) says its figure: a share of the page's
    # words, 0 to 1. None for a step that only compares two answers.
    share: float | None = None


class TagFacts(BaseModel):
    """What reading the file's structure tree left unsaid (`pipeline.tagged.read`). Content-free:
    three counts. The conversion runs in a child whose own log is not kept, so the counts are
    told to the caller as soon as they are known (`convert_pdf(tag_observer=)`), and the worker
    logs them once when the attempt ends, whatever it ends as (`web.worker`, `job_tags`)."""

    pages_not_read: int = 0  # pages whose tags were not read (too much work, or an error)
    headings_nothing_to_say: int = 0  # stated headings whose element holds no text: no loss
    headings_could_not_give: int = 0  # stated headings with text the page could not give: a loss

    def __bool__(self) -> bool:
        return bool(
            self.pages_not_read or self.headings_nothing_to_say or self.headings_could_not_give
        )


class StepFacts(BaseModel):
    """What a conversion measured of itself (`pipeline.step_facts`). Content-free."""

    calls: list[CallFact] = Field(default_factory=list)
    stages: list[StageFact] = Field(default_factory=list)
    not_finished: list[NotFinished] = Field(default_factory=list)
    shadow: list[ShadowFact] = Field(default_factory=list)
    # The page trace: where each page's time went. Kept in the run record of a measurement
    # (`eval speed`) only: the web worker stores `calls`, `stages` and `not_finished`.
    page_steps: list[PageStageFact] = Field(default_factory=list)


class ConversionOutput(BaseModel):
    """Return value of `pipeline.run.convert_pdf`: the result plus element crops (PNG), and
    the conversion's own measurements when it made any."""

    result: DocumentResult
    crops: dict[str, bytes] = Field(default_factory=dict)  # element_id -> PNG bytes
    facts: StepFacts | None = None


# --------------------------------------------------------------------------- notation

NotationMeaning = Literal["vector", "matrix", "set", "operator", "constant", "unit", "other"]


class NotationEntry(BaseModel):
    """One entry of a course's notation memory ("bold d is a vector").

    `symbol` is what the instructor wrote ("bold d", "\\mathbf{d}", or the styled letter
    itself); `canonical` is the key it is matched by, from `core.notation.canonical_symbol`
    (a styled Unicode letter such as U+1D41D for bold d and U+211D for the reals, or a
    letter followed by a combining arrow or hat); one entry per key in a course. `note` is
    the instructor's own short wording, if any. `source`: "user" (typed on the course
    page), "review" (remembered from a review decision) or "document" (ticked from the
    notation the course's documents use).

    User content: it belongs to the instructor's course, travels to a model only fenced
    as untrusted data (like document text), and is deleted with the course or the user.
    """

    symbol: str = Field(min_length=1, max_length=64)
    canonical: str = Field(min_length=1, max_length=64)
    meaning: NotationMeaning
    note: str | None = Field(default=None, max_length=200)
    source: Literal["user", "review", "document"] = "user"


class AppliedSymbol(BaseModel):
    """One symbol a conversion was handed from its course, as the job page lists it: the key
    (`NotationEntry.canonical`) and its meaning, nothing else (not the instructor's spelling or
    note). User content: stored with the result, deleted with the job, never logged."""

    canonical: str = Field(min_length=1, max_length=64)
    meaning: NotationMeaning


# --------------------------------------------------------------------------- run options


class ConversionOptions(BaseModel):
    """Per-conversion choices beyond `Settings`: the feature flags in force and the
    course's notation. `pipeline.run.convert_pdf` takes one (from the job: the flags and
    the job's course); with none it uses `from_settings`. Steps read the one in force
    with `pipeline.options.current()`.

    Options decide what the steps produce, never how a stored result is rendered: the
    review screen re-renders the HTML from the stored result alone.
    """

    notation: list[NotationEntry] = Field(default_factory=list)
    tables: bool = False
    long_descriptions: bool = False
    colour: bool = False
    # Write struck runs (CONTENT_RUNS, on by default); off, they are counted, not written.
    content_runs: bool = True
    notation_memory: bool = False
    # A page math pass places each page's equations (ADR 0006).
    page_math: bool = False
    # A page witness reads every formula of a maths page (`pipeline.page_witness`).
    page_witness: bool = False
    # Scanned and handwritten pages are read from an image of the page (ADR 0007).
    image_pages: bool = False
    # The document is an exam or graded assessment: figure alt text describes what is
    # shown and never the result (prompt `figure_exam.md`), and the long description and
    # data table, which give values and trends, are not asked for even when
    # `long_descriptions` is on. A per-job choice (the upload form), not a deployment
    # flag, so `from_settings` leaves it off.
    exam_mode: bool = False
    # The language the person chose at upload ("Language of the document"): the document's
    # language, stated (`text_pass`). Left out of the dump, so it is no part of a step's key:
    # no step reads the language, only the text pass and the page's `lang`.
    language: str | None = Field(default=None, exclude=True)

    @classmethod
    def from_settings(cls, settings: Settings) -> ConversionOptions:
        """The flags from settings (FEATURE_*), no notation."""
        return cls(
            tables=settings.feature_tables,
            long_descriptions=settings.feature_long_descriptions,
            colour=settings.feature_colour,
            content_runs=settings.content_runs,
            notation_memory=settings.feature_notation_memory,
            page_math=settings.feature_page_math,
            page_witness=settings.feature_page_witness,
            image_pages=settings.feature_image_pages,
        )


# Stages of a conversion as the job page shows them, in order.
Stage = Literal["queued", "layout", "pages", "equations", "figures", "tables", "assemble", "checks"]


class ProgressEvent(BaseModel):
    """Live progress of one stage (`convert_pdf(stage_progress=...)`). Content-free:
    `done` of `total` units (pages or elements, per stage) and `counts`, elements found
    per kind ("equation": 12), so it can be stored on the job row (`jobs.progress_json`)."""

    stage: Stage
    done: int = Field(default=0, ge=0)
    total: int = Field(default=0, ge=0)
    counts: dict[str, int] = Field(default_factory=dict)

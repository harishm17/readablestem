"""Figure step: classify the figure and write short alt text (and, with long descriptions
on, a long description, a chart's data table and the colour-only flag).

Abstains rather than guessing: a figure the model cannot read confidently becomes
ABSTAINED and keeps a visible "needs a description" flag in the output.

Long descriptions (`ConversionOptions.long_descriptions`, FEATURE_LONG_DESCRIPTIONS; off
by default). Off, the step sends the prompt `figure.md` with the schema `FigureOutput`,
exactly as before. On, it sends `figure_long.md` with `FigureLongOutput` in the same one
call per attempt, plus the labels printed in the figure (`Element.text`) as fenced
context, and the proposal may also carry (`pipeline.figure_details`):
- `long_description`: for charts, diagrams and complex illustrations, plain text after
  the figure. A description that is not usable (markup, a URL, a placeholder or too short)
  is dropped, never shown; a chart or diagram without one gets the notice
  `long_description_missing` (optional; `long_description_missing` below). One the model
  marks unsure fails the warning check `figure.long_description`
  (`long_description_unsure`), a note: review "optional", never a decision;
- `data_table`: for charts (and any other figure whose printed values the model gave in it:
  `_table_answer`), the plotted values (`TableGrid`, source "model"). `data_basis`
  is "printed" when the model says every value is printed in the picture (data labels,
  labelled points) *and*, where the PDF's own text in the figure region is a layer
  (`figure_details.layer_covers`: for a chart or other figure at least two distinct numbers of
  its own; for a picture of a table or of writing at least two of the table's own numbers, or as
  many numbers as the table has distinct ones, and then each as often as the table has it),
  every number in the table appears in it (`figure_details.value_basis`). Where it is no layer
  (a raster picture has no text layer to hold the claim against) the claim stands, as the
  words of a scanned page do, and the warning check `figure.values_checked` fails with
  `values_printed_unchecked`, a note recording that nothing held it. A printed table goes into
  the student file; printed values that do not fit it (over 60 rows or 12 columns, a cell too
  long) are read out row by row into the long description instead, and only when that fails
  too they are the required decision `picture_writing_lost`. A picture's table that is given
  and not shown, for any reason (held against the region's text and not found, an `[unclear]`
  cell, neither a grid nor read out), is lost the one way: no data table, the rows as the model
  gave them after the description for the reviewer to correct, the same decision. Otherwise
  (values read off positions, gridlines or bar heights, or numbers the PDF does not print
  there) the warning check `figure.data_values` fails with `values_from_image`, a note (review
  "optional"): the table is kept on the fix as an optional extra the review screen offers
  ("Add the data table"), not written into the student file until a reviewer adds it
  (`figure_details.data_table_shown`). An additive extra never adds a required decision;
- `table`: for a picture of a table (`table_image`), the whole table as compact rows
  (`TablePictureOutput`: `header_rows` and, for each row, one string for each cell; a formula
  is written between `\\(` and `\\)`; a merged cell's text is in its first cell and the cells it
  covers are empty), about a tenth of the output tokens of a cell as an object (3 to 4 a
  cell, against 31 to 36); a model that gives the same rows in the chart field `data_table`
  is read the same way. It is built into the table step's own grid (`picture_grid`:
  `table_step.grid_from_output`, so maths in a cell is MathML through the table step's cell
  code, merged cells rebuilt as spans where that cannot be read two ways, `_merged`) and put
  through the table step's `structure_checks` (a grid problem, a header problem or no header
  cell) and a check that every formula became MathML; a grid that fails any of them is never
  written, and the table is read out row by row instead. Its cells are print by what it is
  (`data_basis` "printed", held against the PDF's text only where that covers it). The picture
  is delivered only when that grid is written to the student file; a title or caption in the
  long description is not the content;
- `colour_only`: the figure tells things apart by colour alone. It changes no status or
  tier (the job page lists it as the notice `colour_only`).
The alt text and the status rules below are the same either way.

Pictures of writing. All six figure prompts also offer the type `text_image` (a screenshot,
scan or photo of text, handwriting, equations or code that a student must read word for
word). It is a literal of this step's output model only: the fix gets the role `text-image`
and the type "other" (`FigureType` and `TYPE_OF_ROLE` do not change, so a stored job reads on
the release before). With long descriptions on, the long description of a `text_image` is the
transcription (capped at `TRANSCRIPTION_MAX_CHARS`, over it the transcription is dropped); a
`table_image` gives its table as `table` (one cell is one cell, not a sentence of column
headings and a value) and its long description holds only the title and notes printed with
it (in an exam, which asks for no tables, the rows are its long description). A table that
cannot be a grid (too many rows, columns or cells, rows of different lengths, a formula that
does not convert, a grid or header problem) is read out row by row into the long description
from the same cells (`_rows_as_text`, cleaned like any long description; capped at
`TRANSCRIPTION_MAX_CHARS`, with its maths rebuilt as in any transcription), and that is then
its transcription. A table answered in the chart field `data_table` is the same answer (`table`
wins when both are given), for a `table_image` and a `text_image`; the rows of any other figure,
in either field, are its values (`_table_answer`), printed only as `values_printed` says. A
`table_image` with no table in either field has nothing kept and is a decision: a long
description is never taken for its rows. Every cell goes through one rule
(`cell_intake.intake`): its maths, marked `\\(...\\)` or promoted (a `$...$` pair with maths in
it, an unspaced power, subscript or command; `$$...$$` and `\\[...\\]` read as the inline forms),
must convert; its words stay words; a backslash
that is no command, or a formula that does not convert, is unreadable. A grid with an
unreadable cell is read out as row text, and row text with one is `picture_writing_lost`.
`_details` also counts the formulas of the final long description that do not convert
(`figure_details.unconverted_maths`): any is the same decision. The fix records a transcription
as `FigureFix.transcribed` (the details say "Text of Figure N"; a `text_image`'s own transcription
stays one beside a table); a reviewer's own text for such a figure sets it too. Program code in a
transcription keeps its lines and their indentation, written between two lines of three
backticks and shown as `<pre><code>` (`figure_details.clean_long_description`). A long answer
cut off at its output limit is asked again once with `LONG_RETRY_MAX_OUTPUT_TOKENS`, which holds
the row plus its extra output (`pricing.reservation_usd`, at most its worst case) against the
job's budget (a dollar refusal waits for the job's other calls to settle first,
`core.budget.SETTLE_WAIT_ROUNDS`); when that ask gives no answer for any reason (cut off again,
a timeout, a refusal, invalid JSON, no budget), the short prompt is asked (alt text only).

Every figure ends in one `Outcome`: `grid` (a table written), `read_out` (rows as text in the
long description), `lost` (a copy asked for and not kept) or `none`. `figure_details.copy_kept`
is the one predicate for a kept copy (a data table shown, or a transcription with its
paragraphs); the low-confidence rule, `picture_writing_untranscribed` and the page reader's
`ask_for_lost_writing` all use it. A kept copy that cannot be relied on (a formula that does
not convert, `[unclear]`, the mark the prompt defines for a word that could not be read) is
the same decision, `figure.transcription`. The proposal of a lost table carries the model's
rows, raw, in its long description for the reviewer to correct. While `picture_writing_lost` is
open (`figure_details.writing_lost_open`) the fix is not acceptable as it is and `assemble`
writes no long description of the figure, so raw text reaches no draft and no student file; the
reviewer's "Save edit" closes it.

A picture of writing or of a table that was asked for and did not come back (the answers above
cut off or dropped, an empty transcription, a table that is neither a grid nor a row-by-row
transcription, one whose grid is held back because its numbers are not in the PDF's text, or
printed values given as a table that can be neither kept nor read out)
is content nobody has: the warning check `figure.transcription` fails with
`picture_writing_lost` and the figure is a required decision (`_writing_lost`), never accepted
on its alt text. A figure of role `text-image` or `table-image` that is not `transcribed` for
any other reason (long descriptions off, or one the page reader described) has the notice
`picture_writing_not_transcribed` (`picture_writing_untranscribed`; optional).

Exam mode (`ConversionOptions.exam_mode`; a per-job choice, off by default). The step sends
`figure_exam.md` with the schema `FigureTextOutput`: the alt text describes what the figure
shows and never the result (no trend, extreme, total, net quantity or value read off a
graph that is not printed in it). Long descriptions and data tables are not asked for in
an exam even when they are on, because a description of a trend or a table of values is a
result; the one exception is a `text_image` or `table_image`, whose long description is
the words it prints, copied (the printed words are the question, not a result), at the
long output limit. Everything else, the status rules included, is as above.

Routing: figures go to the main model, tiny ones (no side longer than one inch on the page:
icons, bullets, small logos) with a low-detail image. Nothing on the closed list can hold a
description against the file, so a description is delivered unmarked only when the main model
wrote it. The request goes through `models.router.call_with_fallback`; when the main model
could not answer and the cheap model's answer stands, the fix has the check
`fallback_not_reread`, which asks.

The model sees the caption and nearby text only as `context_text`, which the client
fences as untrusted data; the instructions are the constant prompt.

Status rules, in order:
1. no parsed output -> FAILED, reason "model_<outcome>";
2. confidence < settings.abstain_confidence -> ABSTAINED "low_confidence" (the prompt
   asks the model to abstain this way when it cannot read the figure), except a picture
   of writing whose copy was kept and whose alt text is not empty: that one is
   NEEDS_REVIEW "low_confidence" with its proposal (after rule 3), because its
   confidence covers every word of the copy;
3. non-decorative alt text failing an error-level check -> FAILED "invalid_alt";
4. ACCEPTED when confidence clears the bar and no check failed other than a note
   (`core.triage.REASONS`: alt text a little long, a redundant "image of"); the bar is
   settings.auto_accept_confidence, raised to DECORATIVE_ACCEPT_CONFIDENCE for
   decorative figures, because marking a figure decorative hides it from screen-reader
   users entirely. Review "optional" with notes, else "none";
5. otherwise NEEDS_REVIEW.
Rules 1-3 and 5 are review "required": the figure has no usable description yet (none
at all, one that failed a check, one the model doubts, a caption copy, or a
decorative answer that contradicts itself).
Decorative figures get `FigureFix(alt="", decorative=True)` whatever alt the model wrote.
A decorative answer that contradicts itself (a chart, diagram or table image; a figure
with a caption; or a non-empty alt) fails the warning check
`figure.decorative_consistency` (code `decorative_conflict`), so it is never ACCEPTED on
confidence alone.

Second automated check (`second_check`, ADR 0005): once a figure is ACCEPTED with alt
text, the job's verifier (the Decisions API, `models.verifier`) is asked whether the alt
text matches the image. When min(P(ok), 1 - P(factual error)) is below
settings.decisions_figure_flag_below, the warning check `figure.second_check` fails with
code `second_check_mismatch`, a note: the figure stays ACCEPTED and becomes review
"optional" ("A second automated check found a possible mismatch between the alt text and
the image"). It never makes a figure required and never changes its status or
confidence. If the check is off, has no answer (an error, a timeout, a refusal, no
budget left) or the figure is not an accepted description, the fix is exactly what it
would be without it; the answer, or why there is none, is recorded on
`Fix.verifications` either way.

With the Anthropic provider the job's verifier is the Claude check (`models.claude_verifier`,
T2-20): another Claude model, an audit prompt, yes/no answers. In shadow mode
(CLAUDE_SECOND_CHECK=shadow; the default is off) the answer is recorded with mode "shadow"
and nothing else happens: no check, no note, no change of review. Only
CLAUDE_SECOND_CHECK=enforce gives the note above, from the same threshold.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from readablestem.config import Settings
from readablestem.core import triage
from readablestem.core.budget import BudgetExceeded
from readablestem.core.types import (
    COMPLEX_ROLES,
    INFORMATIVE_ROLES,
    KEPT_ORIGINAL_STATUSES,
    ROLE_OF_TYPE,
    Check,
    Element,
    FigureFix,
    FigureRole,
    FigureType,
    Fix,
    Kind,
    ModelCall,
    Status,
    TableGrid,
    ValueBasis,
)
from readablestem.models import router
from readablestem.models.base import T, VisionClient, VisionRequest
from readablestem.models.images import shrink_png
from readablestem.models.pricing import RESERVATION_OUTPUT_TOKENS, output_token_limit
from readablestem.models.prompts import Prompt, load_prompt
from readablestem.models.verifier import figure_check_mode, figure_score, verifier_of
from readablestem.pipeline import cell_intake, figure_details, table_step
from readablestem.pipeline import options as run_options
from readablestem.pipeline.validate import check_alt, clean_alt, has_errors

PROMPT_NAME = "figure"
# "<name>-<sha8 of the prompt text>": changes whenever the prompt file changes.
PROMPT_VERSION = load_prompt(PROMPT_NAME).version
# The prompt sent instead when long descriptions are on (`ConversionOptions`).
LONG_PROMPT_NAME = "figure_long"
LONG_PROMPT_VERSION = load_prompt(LONG_PROMPT_NAME).version
# The prompt sent instead for an exam (`ConversionOptions.exam_mode`): the same output
# fields, and alt text rules that describe what is shown and never the result.
EXAM_PROMPT_NAME = "figure_exam"
EXAM_PROMPT_VERSION = load_prompt(EXAM_PROMPT_NAME).version
# The three prompts sent instead with `FIGURE_LABELS_ALWAYS`: the same, and the context
# part says what "Labels in the figure:" is for and is not.
FACTS_PROMPT_NAMES = {
    PROMPT_NAME: "figure_facts",
    LONG_PROMPT_NAME: "figure_long_facts",
    EXAM_PROMPT_NAME: "figure_exam_facts",
}

# The roles of a picture of writing (the notice `picture_writing_not_transcribed`).
WRITING_ROLES = frozenset({"text-image", "table-image"})
# The check that asks when a picture's writing or table was asked for and is not there, or a copy
# of it cannot be relied on, and the marker the prompts define for a word that could not be read.
TRANSCRIPTION_CHECK = figure_details.TRANSCRIPTION_CHECK
UNCLEAR = "[unclear]"
TINY_FIGURE_MAX_SIDE_PT = 72.0  # one inch on the page
DECORATIVE_ACCEPT_CONFIDENCE = 0.95
MAX_OUTPUT_TOKENS = 1024
# A long description and a table are up to ~1,000 tokens more, plus reasoning: an answer
# cut off by the limit fails the schema and is billed anyway. A transcription of a picture
# of writing is the longest answer: a dense typed page, ~6,000 characters of LaTeX escaped
# inside JSON, is ~7,000 characters, ~4,700 tokens at 1.5 characters a token (maths and code
# are token-dense), and the other fields ~200, so the limit leaves room for it (the longest
# of 84 measured transcriptions was 2,853 characters). A longer one is cut off (`_cut_off`).
# `models.pricing.RESERVATIONS` holds a figure call at this size (a reservation of the step
# is one number for every figure call, short or long); the limit is the one the row was sized for
# (`models.pricing.RESERVATION_OUTPUT_TOKENS`).
LONG_MAX_OUTPUT_TOKENS = RESERVATION_OUTPUT_TOKENS["figure"]
# A long answer that runs into its limit is asked again once with this much room before the
# figure is given up (`describe`): a picture of a large table or of a long page of writing is
# the answer that does not fit, and the figure is then the one place its content lives. Only the
# tokens written are billed, but the call holds the step's measured size plus the extra output it
# asks for at the model's output price (at most its worst case), because the row was sized for
# the limit above
# (`models.pricing.reservation_usd`); when the job's budget cannot hold that, the ask is skipped
# (`describe`).
LONG_RETRY_MAX_OUTPUT_TOKENS = 3 * LONG_MAX_OUTPUT_TOKENS
# (The roles that carry information by definition, "decorative" contradicting them, and the
# roles that need a long description, the notice `long_description_missing`, are
# `core.types.INFORMATIVE_ROLES` and `COMPLEX_ROLES`: the notices key on the role.)
# Which failed warning checks do not change what the description says (the fix is still
# ACCEPTED, review "optional") is the closed list `core.triage.REASONS`: a long alt text, a
# redundant "image of", the second automated check's flag (an optional tier only, its thresholds
# are not calibrated on human labels yet), a long description the model was unsure of, and a data
# table with values read from the image (it is not in the student file until a reviewer adds it).
# A caption copy is not a note: it describes nothing.


# The types the model may answer: the figure types and `text_image`, writing shown as a picture.
# `text_image` stays local to this step's output; the fix stores it as the role "text-image"
# (`_identity`), so `FigureType` and the stored results do not change.
OutputType = Literal[
    "chart", "diagram", "photo", "illustration", "table_image", "text_image", "other"
]
TEXT_IMAGE = "text_image"
# the answer types whose long description is the transcription of the writing in the picture
TRANSCRIBED_TYPES = frozenset({TEXT_IMAGE, "table_image"})


def _identity(output_type: OutputType) -> tuple[FigureRole, FigureType]:
    """The role and the type a fix stores for the model's `figure_type`."""
    if output_type == "text_image":
        return "text-image", "other"
    return ROLE_OF_TYPE[output_type], output_type


class FigureOutput(BaseModel):
    """Structured output the model must return (strict: no coercion, no extra keys)."""

    model_config = ConfigDict(strict=True, extra="forbid")

    figure_type: OutputType = Field(description="What kind of figure this is.")
    decorative: bool = Field(description="True only if the image adds no information.")
    alt: str = Field(
        description="Alt text, at most 150 characters; empty when decorative or unreadable."
    )
    confidence: float = Field(
        ge=0, le=1, description="Probability that the alt text is accurate and sufficient."
    )


class DataTableOutput(BaseModel):
    """A chart's values: column names with units, then one row per point or category."""

    model_config = ConfigDict(strict=True, extra="forbid")

    header: list[str] = Field(description='Column names with units, e.g. "Time (s)".')
    rows: list[list[str]] = Field(description="One row per point, one cell per column.")


class TablePictureOutput(BaseModel):
    """A picture of a table as compact rows: one string for each cell, so a table of hundreds
    of cells (a printed table of values) fits in the answer. A cell of maths is written between
    `\\(` and `\\)`; a merged cell's text is in its first cell and the cells it covers are
    empty strings. `pipeline.figure_step.picture_grid` turns it into the table step's own grid."""

    model_config = ConfigDict(strict=True, extra="forbid")

    header_rows: int = Field(
        ge=0, description="How many rows at the top are column headings; 0 when there are none."
    )
    rows: list[list[str]] = Field(
        description="Every row, top to bottom, header rows first; each row lists its cells."
    )


class FigureTextOutput(FigureOutput):
    """`FigureOutput` plus the long description (the exam prompt `figure_exam.md`: the words of
    a picture of writing, copied; nothing else gets one). Its `confidence` covers the copy too,
    as the long and exam prompts say; `FigureOutput` keeps its own text, which is part of every
    short figure question's key."""

    confidence: float = Field(
        ge=0,
        le=1,
        description=(
            "Probability that the alt text, and for a picture of writing or of a table the copy "
            "in long_description, is right."
        ),
    )
    long_description: str = Field(
        description=(
            "For a picture of writing or of a table (text_image, table_image): its words, "
            "copied as printed. Empty for every other figure."
        )
    )
    long_description_unsure: bool = Field(
        description="True when part of the figure could not be read clearly."
    )


class FigureLongOutput(FigureTextOutput):
    """`FigureTextOutput` plus the table and colour fields (prompt `figure_long.md`), and a
    description for the other complex figures. A chart's values are `data_table`; a picture of
    a table is `table`, compact rows of cell strings (`TablePictureOutput`), which become the
    table step's own grid, so a formula in a cell is LaTeX that becomes maths."""

    long_description: str = Field(
        description=(
            "For a picture of writing (text_image): its words, copied as printed. For a "
            "table_image: only the title, caption and notes printed with it. For other complex "
            "figures: a plain-text description. Empty when not needed."
        )
    )

    data_table: DataTableOutput | None = Field(
        description="Charts only: the values that can be read, else null."
    )
    table: TablePictureOutput | None = Field(
        description="A table_image only: its whole table, every row and column, else null."
    )
    values_printed: bool = Field(
        description="True only when every data_table value was copied from a printed number."
    )
    colour_only: bool = Field(
        description="True when series or parts are told apart by color alone."
    )


def _call(
    client: VisionClient,
    request: VisionRequest,
    schema: type[T],
    settings: Settings,
    *,
    asks_again_if_cut_off: bool = False,
) -> tuple[T | None, list[ModelCall]]:
    """One routed call (model, then its fallback). Looked up on the module at call time
    so tests can substitute the router. `asks_again_if_cut_off`: `describe` asks again with
    a short answer when this one stops at its output limit (`router.call_with_fallback`)."""
    return router.call_with_fallback(
        client, request, schema, settings=settings, asks_again_if_cut_off=asks_again_if_cut_off
    )


def is_tiny(element: Element) -> bool:
    x0, y0, x1, y1 = element.bbox
    return max(x1 - x0, y1 - y0) <= TINY_FIGURE_MAX_SIDE_PT


# The figure's printed labels sent as context: tick labels, axis titles, legend entries. Enough
# for a chart; the rest is cut. The figure answers were recorded and measured at this cap, so a
# change of it changes the request and needs the figure eval (review 160).
MAX_LABEL_CHARS = 600


def figure_context(
    element: Element, context_text: str | None, *, labels: bool = False
) -> str | None:
    """Caption plus nearby text, for `VisionRequest.context_text` (fenced by the client).
    With `labels` (long descriptions on, or `FIGURE_LABELS_ALWAYS`), also the text printed in
    the figure itself, so the model can read tick labels, category names and values exactly.
    A chart's own values are not read from the file's drawing paths."""
    caption = (element.caption or "").strip()
    nearby = (context_text or "").strip()
    printed = " ".join((element.text or "").split()) if labels else ""
    parts = []
    if element.source_alt:
        parts.append(f"Alt text in the PDF's own tags (may be wrong): {element.source_alt}")
    if caption:
        parts.append(f"Caption: {caption}")
    if nearby and nearby != caption:
        parts.append(f"Nearby text: {nearby}")
    if printed:
        parts.append(f"Labels in the figure: {printed[:MAX_LABEL_CHARS]}")
    return "\n\n".join(parts) or None


# What became of the content of a picture (its table or its writing), one value for every path:
# "grid" the table is kept as a grid; "read_out" the long description is the copy (a transcription,
# or the table's rows read out row by row); "lost" the content was given (a table, printed values)
# and neither worked, so a person is asked; "none" nothing of it was given or kept.
Outcome = Literal["grid", "read_out", "lost", "none"]


@dataclass(frozen=True)
class _Details:
    """What a long-prompt answer adds to the proposal (`FigureFix` fields)."""

    long_description: str | None = None
    data_table: TableGrid | None = None
    data_basis: ValueBasis | None = None
    colour_only: bool = False
    outcome: Outcome = "none"

    @property
    def transcribed(self) -> bool:
        """The long description is the writing of the picture (`FigureFix.transcribed`)."""
        return self.outcome == "read_out"


@dataclass
class _Candidate:
    output: FigureOutput | None
    calls: list[ModelCall]
    alt: str = ""
    checks: list[Check] = field(default_factory=list)
    details: _Details = field(default_factory=_Details)

    @property
    def confidence(self) -> float | None:
        return None if self.output is None else self.output.confidence

    @property
    def usable(self) -> bool:
        return self.output is not None and not has_errors(self.checks)


def _decorative_conflict(output: FigureOutput, element: Element) -> bool:
    """A decorative answer that its own fields (or the page) contradict."""
    return (
        _identity(output.figure_type)[0] in INFORMATIVE_ROLES
        or bool((element.caption or "").strip())
        or bool(output.alt.strip())
    )


def _evaluate(output: FigureOutput | None, calls: list[ModelCall], element: Element) -> _Candidate:
    if output is None:
        return _Candidate(output, calls)
    if output.decorative:
        conflict = _decorative_conflict(output, element)
        consistency = Check(
            name="figure.decorative_consistency",
            passed=not conflict,
            severity="warning",
            code="decorative_conflict" if conflict else None,
        )
        return _Candidate(output, calls, "", [*check_alt("", decorative=True), consistency])
    alt = clean_alt(output.alt)  # stored as validated: no bidi controls or invisible marks
    checks = check_alt(alt, decorative=False, caption=element.caption)
    if not isinstance(output, FigureTextOutput):
        return _Candidate(output, calls, alt, checks)
    details, detail_checks = _details(output, element)
    return _Candidate(output, calls, alt, [*checks, *detail_checks], details)


def _lost_check() -> Check:
    """The failed check that asks: the picture's writing or table could not be copied out, or the
    copy has a part nobody could read."""
    return Check(
        name=TRANSCRIPTION_CHECK,
        passed=False,
        severity="warning",
        code=figure_details.WRITING_LOST_CODE,
    )


def _unclear(grid: TableGrid | None, text: str | None) -> bool:
    """The marker the prompt defines for a word that could not be read, `[unclear]`, in anything
    that would be written (a cell of the shown grid, or a long description): a part is missing."""
    marked = any(UNCLEAR in cell.text.lower() for cell in grid.cells) if grid is not None else False
    return marked or UNCLEAR in (text or "").lower()


def _details(output: FigureTextOutput, element: Element) -> tuple[_Details, list[Check]]:
    """The long description, data table and colour flag of a (non-decorative) answer, and
    their checks: `figure.long_description` (a note when the model was unsure),
    `figure.data_values` (values read from the image: a note, the table an optional
    extra) and `figure.transcription` when a copy that was kept cannot be relied on (a formula that
    does not convert, an `[unclear]` mark in it): a decision. An exam answer (`FigureTextOutput`)
    keeps a long description only when it is a transcription: a description of any other figure
    would be a result."""
    checks: list[Check] = []
    text = figure_details.clean_long_description(output.long_description)
    transcribed = output.figure_type in TRANSCRIBED_TYPES
    if transcribed:
        # a transcription of writing or of a table: its URLs, tags and LaTeX are content
        long_description = text if figure_details.transcription_ok(text) else None
    elif not isinstance(output, FigureLongOutput):
        long_description = None
    else:
        long_description = text if text and figure_details.long_description_ok(text) else None
    if long_description is not None:
        unsure = output.long_description_unsure
        checks.append(
            Check(
                name="figure.long_description",
                passed=not unsure,
                severity="warning",
                code="long_description_unsure" if unsure else None,
            )
        )
    grid: TableGrid | None = None
    basis: ValueBasis | None = None
    colour_only = False
    # The long description of a picture of writing is its transcription. A table the model gave
    # (`_table_answer`) is delivered as the table itself or read out row by row into the long
    # description, which is then its transcription; the title and notes printed with a table
    # that is delivered as a grid are not its content, so they are not.
    own_copy = long_description is not None and (
        output.figure_type == TEXT_IMAGE or not isinstance(output, FigureLongOutput)
    )
    outcome: Outcome = "read_out" if own_copy else "none"
    if isinstance(output, FigureLongOutput):
        colour_only = output.colour_only
        answer = _table_answer(output, long_description or "", element.text)
        if answer.outcome == "lost":
            outcome = "lost"
        elif answer.outcome == "read_out":
            outcome = "read_out"
        elif answer.outcome == "grid" and outcome == "none":
            outcome = "grid"  # (a `text_image`'s own transcription stays its transcription)
        grid = answer.grid
        if answer.text is not None:
            long_description = answer.text
        if grid is not None:
            # The cells of a picture of a table are print by what it is, and `_table_answer` has
            # already held them against the region's text (a grid that stays is printed); the
            # values of a chart or another figure are printed only when the model says so
            # (`figure_details.value_basis`).
            picture = transcribed
            basis = (
                "printed"
                if picture
                else figure_details.value_basis(
                    grid, element.text, claims_printed=output.values_printed
                )
            )
            checks.append(
                Check(
                    name="figure.data_values",
                    passed=basis == "printed",
                    severity="warning",
                    code=None if basis == "printed" else "values_from_image",
                )
            )
            if (
                not picture
                and basis == "printed"
                and not figure_details.layer_covers(grid, element.text, picture=False)
            ):
                # (values written as print on the model's word alone: nothing in the PDF held
                # them, so the fix says so, a note, and an eval can count it)
                checks.append(
                    Check(
                        name="figure.values_checked",
                        passed=False,
                        severity="warning",
                        code="values_printed_unchecked",
                    )
                )
    # Everything that would be written: any long description (a chart's too). A grid never holds
    # `[unclear]` (`_table_answer` does not keep one that does).
    if (
        figure_details.unconverted_maths(long_description) > 0 or _unclear(None, long_description)
    ) and not any(check.name == TRANSCRIPTION_CHECK for check in checks):
        # a copy that was kept but cannot be relied on: a formula that would reach the student as
        # raw LaTeX, or a part the model could not read (`[unclear]`): a person is asked
        checks.append(_lost_check())
    details = _Details(long_description, grid, basis, colour_only, outcome)
    return details, checks


@dataclass(frozen=True)
class _TableAnswer:
    """What a model's table came to, as one `Outcome`: "grid" (`grid` is the table, kept as a
    table), "read_out" (`text` is the long description with the table's rows in it), "lost"
    (printed content was given and neither worked; `text`, when there is one, is the long
    description with the rows as the model gave them, for the reviewer to correct) or "none"."""

    outcome: Outcome = "none"
    grid: TableGrid | None = None
    text: str | None = None


def _lost_answer(description: str, table: TablePictureOutput) -> _TableAnswer:
    """The one shape of a picture's table that was given and is not shown, for any reason: no
    data table, and the long description (the proposal) is the description followed by the rows
    as the model gave them, for the reviewer to correct (None when that is no text to keep)."""
    given = figure_details.clean_long_description(
        "\n".join(part for part in (description, _rows_as_text(table, raw=True)) if part)
    )
    return _TableAnswer("lost", text=given if figure_details.transcription_ok(given) else None)


def _table_answer(
    output: FigureLongOutput, description: str, region_text: str | None = None
) -> _TableAnswer:
    """The table of a non-decorative long answer, decided by what the figure is and not by which
    field the model used. The model may give rows in either field: `table` (compact rows of cell
    strings, `header_rows` of headings) or `data_table` (the first row the headings); `table`
    wins when both are given. `description`: the long description that was kept (empty when it
    was dropped). `region_text`: the PDF's text in the figure's region. For:
    - a picture of a table or of writing (`TRANSCRIBED_TYPES`): the cells are print by what they
      are, kept as the table step's own grid (`picture_grid`) when the grid holds against the
      region's text (`figure_details.layer_covers`, the picture's case); else the table is lost
      (`_lost_answer`);
    - any other figure (a chart, a diagram, another picture): the rows are values. With
      `values_printed` and a number in the body, or for any chart, they are its data table
      (`figure_details.data_grid`), kept when it fits and printed only as the model says
      (`output.values_printed`); estimated values that do not fit are an optional extra and are
      dropped. Rows of another figure that are neither are no table. Rows in `table` with any
      number of heading rows but one are not a data grid (the chart field's first row is its
      heading, so a `table` must say the same): they are read out.
    A grid with an `[unclear]` cell is never kept, for any figure: print (a picture's table, or
    values the model says are printed) is lost, and estimated values are dropped.
    Every cell goes through the one cell rule (`cell_intake`). A table that cannot be kept
    (too big, a cell that is unreadable), whose content is print, is read out row by row into the
    long description after the title and notes (`_rows_as_text`), and that is its transcription;
    when that fails too (a cell is unreadable there as well) nobody has the content and the
    outcome is "lost", the rows as given kept as the proposal (every lost table has this one
    shape, whatever the reason). No table in either field is no
    table: a `table_image` then has nothing kept (`_writing_lost`)."""
    if output.table is not None:
        header_rows, cells = output.table.header_rows, output.table.rows
    elif output.data_table is not None:
        header_rows, cells = 1, [output.data_table.header, *output.data_table.rows]
    else:
        return _TableAnswer()
    picture = output.figure_type in TRANSCRIBED_TYPES
    printed = output.values_printed and any(
        figure_details.numbers_in(cell) for row in cells[header_rows:] for cell in row
    )
    table = TablePictureOutput(header_rows=header_rows, rows=cells)
    grid: TableGrid | None = None
    if picture:
        grid = picture_grid(table)
        if (
            grid is not None
            and figure_details.value_basis(grid, region_text, claims_printed=True, picture=True)
            != "printed"
        ):
            return _lost_answer(description, table)  # given and not shown
    elif printed or output.figure_type == "chart":
        if header_rows == 1 and cells:
            grid = figure_details.data_grid(cells[0], cells[1:])
    else:
        return _TableAnswer()
    if grid is not None and _unclear(grid, None):
        # a cell nobody could read, in any figure's table: never a grid that is shown or offered
        if picture or printed:
            return _lost_answer(description, table)  # print, given and not shown
        return _TableAnswer()  # estimated values with a gap: an extra, dropped
    if grid is not None:
        return _TableAnswer("grid", grid)
    if not (picture or printed):
        return _TableAnswer()  # estimated values that do not fit: an extra, dropped
    # content printed in the picture that the grid cannot hold (too many rows, a cell too long, a
    # cell that is unreadable) is nowhere else on the page: read out, or counted
    rows = _rows_as_text(table)
    read_out = figure_details.clean_long_description(
        "\n".join(part for part in (description, rows) if part)
    )
    if rows and figure_details.transcription_ok(read_out):
        return _TableAnswer("read_out", text=read_out)
    return _lost_answer(description, table)


def _merged(rows: list[list[str]], header_rows: int) -> dict[tuple[int, int], tuple[int, int]]:
    """The merged cells of a table picture whose covered cells are `""`, where that cannot be
    read two ways, as (row, column) -> (row_span, col_span) of the cell they belong to:
    - in a header row, the `""` cells after a filled header cell, when the next row is also a
      header row with a filled cell under each of those columns ("Density" over "(g/cm3)" and
      "(kg/m3)"): the header covers them;
    - in the first column of the body when it is a column of row-header labels (its filled cells
      are different words, no numbers: `table_step.is_label_column`, the header policy's own
      test), the `""` cells directly under a filled label, in rows that have other cells
      ("Alkali" over "Na" and "K"): the label covers those rows. A label alone in its row (a
      section row) covers nothing. A blank in a column of numbers or of repeating values is a
      missing value, not a merge.
    Any other empty cell stays an empty cell."""
    filled = [[bool(text.strip()) for text in row] for row in rows]
    width = len(rows[0])
    spans: dict[tuple[int, int], tuple[int, int]] = {}
    for r in range(min(header_rows, len(rows))):
        c = 0
        while c < width:
            end = c
            if filled[r][c] and r + 1 < header_rows and filled[r + 1][c]:
                while end + 1 < width and not filled[r][end + 1] and filled[r + 1][end + 1]:
                    end += 1
            if end > c:
                spans[(r, c)] = (1, end - c + 1)
            c = end + 1
    anchor: int | None = None
    labels = table_step.is_label_column([row[0] for row in rows[header_rows:]])
    for r in range(header_rows if labels else len(rows), len(rows)):
        others = any(filled[r][1:])
        if filled[r][0]:
            anchor = r if others else None
        elif anchor is not None and others:
            rows_covered, _ = spans.get((anchor, 0), (1, 1))
            spans[(anchor, 0)] = (rows_covered + 1, 1)
        else:
            anchor = None
    return spans


def picture_grid(table: TablePictureOutput) -> TableGrid | None:
    """The table step's own grid for a picture of a table, or None when the rows cannot be one
    that is safe to write: no rows, rows of different lengths, more than the table step's size
    limits, a cell with maths that does not convert to MathML or with LaTeX not marked as maths,
    or a grid with a structure problem (`table_step.structure_checks`: cells that overlap or
    leave gaps, headers that cover the table or sit among the data, no header cell at all, which
    the table step also asks about). The caller reads the table out row by row then.

    A merged cell is written by the model as its text in the first cell and `""` in the cells it
    covers; the spans are rebuilt only where that cannot be read two ways (`_merged`), and the
    checks then judge the rebuilt grid. The first column is a column of row headers when its
    body cells are all different words, as for any table (`table_step.grid_from_output`)."""
    if not table.rows or len({len(row) for row in table.rows}) != 1 or not table.rows[0]:
        return None
    spans = _merged(table.rows, table.header_rows)
    covered = {
        (r + dr, c + dc)
        for (r, c), (row_span, col_span) in spans.items()
        for dr in range(row_span)
        for dc in range(col_span)
        if (dr, dc) != (0, 0)
    }
    rows = []
    for r, row in enumerate(table.rows):
        cells = []
        for c, text in enumerate(row):
            if (r, c) in covered:
                continue
            header = "col" if r < table.header_rows else "row" if c == 0 else "none"
            ready = cell_intake.intake(text)
            if ready is None:
                return None
            row_span, col_span = spans.get((r, c), (1, 1))
            cells.append(cell_intake.cell_output(ready, header, row_span, col_span))
        rows.append(table_step.RowOutput(cells=cells))
    grid = table_step.grid_from_output(
        table_step.TableOutput(is_data_table=True, caption="", rows=rows), caption=None
    )
    if grid is None:
        return None
    failed = {check.code for check in table_step.structure_checks(grid) if not check.passed}
    return None if failed & {"grid_invalid", "header_problem", "no_headers"} else grid


def _rows_as_text(table: TablePictureOutput, *, raw: bool = False) -> str:
    r"""A table read out row by row, one line per row, for a table that cannot be a grid: each
    cell starts with its column heading when the table has one row of headings over rows of
    cells ("Acid: HCl; pKa: -7"), else the cells are separated by "; " and no heading is made
    up. A cell's maths stays between `\(` and `\)` (`cell_intake.intake`); "" when any cell is
    unreadable, so nothing is written that reads as something else. `raw`: the cells as the model
    gave them, unreadable ones included, which is no text for a student: only the proposal on the
    decision that asks a person to correct it (`_table_answer`)."""
    rows = []
    for row in table.rows:
        if raw:
            rows.append([" ".join(text.split()) for text in row])
            continue
        ready = [cell_intake.intake(text) for text in row]
        if None in ready:
            return ""
        rows.append([cell.marked for cell in ready if cell is not None])
    headed = table.header_rows == 1 and len(rows) > 1 and len({len(row) for row in rows}) == 1
    if headed:
        head = rows[0]
        # a cell with no value is left out, so a heading alone is never read as the value
        lines = [
            "; ".join(f"{h}: {v}" if h else v for h, v in zip(head, row, strict=True) if v)
            for row in rows[1:]
        ]
    else:
        lines = ["; ".join(row) for row in rows]
    return "\n".join(line for line in lines if line.strip("; "))


def _accept_bar(candidate: _Candidate, settings: Settings) -> float:
    """The accept bar for this answer: the bar of the model that wrote it
    (`Settings.accept_confidence_by_model`), raised for a decorative answer."""
    model = candidate.calls[-1].served_model if candidate.calls else None
    bar = settings.accept_confidence_for(model)
    if candidate.output is not None and candidate.output.decorative:
        return max(bar, DECORATIVE_ACCEPT_CONFIDENCE)
    return bar


def _tagged_proposal(
    element: Element, calls: list[ModelCall], confidence: float | None = None
) -> Fix | None:
    """When the model gave no description a student could use but the PDF's own tags have
    one (`Element.source_alt`, checked by `pipeline.tagged`): that text as the proposal, a
    decision for a reviewer, marked as taken from the tags and not checked against the
    image (check "figure.source_alt"). None when the figure has no such text."""
    if not element.source_alt:
        return None
    return Fix(
        element_id=element.id,
        kind=Kind.FIGURE,
        status=Status.NEEDS_REVIEW,
        confidence=confidence,
        figure=FigureFix(figure_type="other", alt=element.source_alt),
        checks=[
            Check(
                name="figure.source_alt",
                passed=False,
                severity="warning",
                code="source_alt_unchecked",
            )
        ],
        calls=calls,
    )


def _proposal(candidate: _Candidate) -> FigureFix | None:
    """The figure a candidate proposes: its alt text and what the long answer added."""
    if candidate.output is None:
        return None
    details = candidate.details
    role, figure_type = _identity(candidate.output.figure_type)
    return FigureFix(
        role=role,
        figure_type=figure_type,
        alt=candidate.alt,
        decorative=candidate.output.decorative,
        long_description=details.long_description,
        data_table=details.data_table,
        data_basis=details.data_basis,
        colour_only=details.colour_only,
        transcribed=details.transcribed,
    )


def _fix(
    element: Element, candidate: _Candidate, calls: list[ModelCall], settings: Settings
) -> Fix:
    def make(
        status: Status, reason: str | None = None, proposal: bool = False, review: Any = None
    ) -> Fix:
        figure = _proposal(candidate) if proposal else None
        return Fix(
            element_id=element.id,
            kind=Kind.FIGURE,
            status=status,
            confidence=candidate.confidence,
            figure=figure,
            checks=candidate.checks,
            calls=calls,
            reason=reason,
            review=review,  # None: from the status (waiting -> required)
        )

    output = candidate.output
    if output is None:
        outcome = calls[-1].outcome if calls else "skipped"
        return _tagged_proposal(element, calls) or make(Status.FAILED, f"model_{outcome}")
    doubted = output.confidence < settings.abstain_confidence
    # A kept copy of a picture's content (its text, or its table as a grid or read out) is never
    # thrown away on its confidence: the number covers every word of the copy, so a low one means
    # a person checks it (`figure_details.copy_kept`, the one test of "a copy was kept"). Nor is a
    # lost table's proposal (its rows as the model gave them, for the reviewer to correct).
    details = candidate.details
    proposed_rows = details.outcome == "lost" and bool(details.long_description)
    kept_copy = (figure_details.copy_kept(_proposal(candidate)) or proposed_rows) and bool(
        candidate.alt.strip()
    )
    if doubted and not kept_copy:
        return _tagged_proposal(element, calls, candidate.confidence) or make(
            Status.ABSTAINED, "low_confidence"
        )
    if has_errors(candidate.checks):
        return _tagged_proposal(element, calls, candidate.confidence) or make(
            Status.FAILED, "invalid_alt"
        )
    if doubted:
        return make(Status.NEEDS_REVIEW, "low_confidence", proposal=True)
    failed = [c for c in candidate.checks if not c.passed]
    notes_only = not any(triage.asks_check(Kind.FIGURE, c, element_id=element.id) for c in failed)
    if output.confidence >= _accept_bar(candidate, settings) and notes_only:
        return make(Status.ACCEPTED, proposal=True, review="optional" if failed else "none")
    return make(Status.NEEDS_REVIEW, proposal=True)


def second_check(
    fix: Fix, element: Element, png: bytes, *, client: VisionClient, settings: Settings
) -> Fix:
    """Ask the job's verifier about an accepted alt text (see the module docstring).

    Only an ACCEPTED, non-decorative figure with alt text is checked: anything else
    already needs a decision or has nothing to compare. Returns the fix with the answer
    recorded and, when it flags, a failed `figure.second_check` note and review
    "optional". Never raises (the verifier fails open).
    """
    verifier = verifier_of(client)
    mode = figure_check_mode(settings)
    figure = fix.figure
    if (
        verifier is None
        or mode == "off"
        or fix.status is not Status.ACCEPTED
        or figure is None
        or figure.decorative
        or not figure.alt
    ):
        return fix
    verdict = verifier.figure_alt(png, alt=figure.alt, caption=element.caption)
    score = figure_score(verdict.probabilities) if verdict.answered else None
    flagged = None if score is None else score < settings.decisions_figure_flag_below
    update: dict[str, Any] = {
        "verifications": [
            *fix.verifications,
            verdict.record(stage="final", mode=mode, flagged=flagged),
        ]
    }
    if flagged is not None and mode == "note":
        check = Check(
            name="figure.second_check",
            passed=not flagged,
            severity="warning",
            code="second_check_mismatch" if flagged else None,
        )
        update["checks"] = [*fix.checks, check]
        if flagged:
            update["review"] = "optional"
    return fix.model_copy(update=update)


def describe(
    element: Element,
    png: bytes,
    *,
    client: VisionClient,
    settings: Settings,
    context_text: str | None = None,
    labels: bool = False,
) -> Fix:
    """Alt text for one figure crop (and, with long descriptions on, the long
    description, data table and colour flag). Never raises for model or validation
    problems (they become FAILED/ABSTAINED fixes); raises BudgetExceeded when spend is
    refused. `labels`: the characters the PDF has under the box go with the request as the
    labels printed in the figure, whatever the settings say (a box the main model called no
    equation that is not prose, `pipeline.not_equation`)."""
    options = run_options.current()
    exam = options.exam_mode
    long = options.long_descriptions and not exam  # values and trends are results
    name = EXAM_PROMPT_NAME if exam else LONG_PROMPT_NAME if long else PROMPT_NAME
    always = settings.figure_labels_always or labels
    prompt = load_prompt(FACTS_PROMPT_NAMES[name] if always else name)
    schema: type[FigureOutput] = (
        FigureLongOutput if long else FigureTextOutput if exam else FigureOutput
    )
    # An exam asks for the transcription of a picture of writing and nothing else long.
    limit = LONG_MAX_OUTPUT_TOKENS if long or exam else MAX_OUTPUT_TOKENS
    tiny = is_tiny(element)
    context = figure_context(element, context_text, labels=long or always)
    # The model reads a reduced copy when `figure_model_max_edge_px` is set; `png` itself is
    # what the second check and everything a person sees keep using.
    sent = shrink_png(png, settings.figure_model_max_edge_px)

    def attempt(
        model: str, text: Prompt = prompt, answer: type[FigureOutput] = schema, tokens: int = limit
    ) -> _Candidate:
        asks_again = tokens > MAX_OUTPUT_TOKENS  # (a long answer: `describe` asks again itself)
        request = VisionRequest(
            step="figure",
            model=model,
            prompt_version=text.version,
            instructions=text.text,
            images=[sent],
            context_text=context,
            max_output_tokens=tokens,
            image_detail="low" if tiny else "high",
            effort=settings.anthropic_effort_figure,
        )
        output, calls = _call(client, request, answer, settings, asks_again_if_cut_off=asks_again)
        return _evaluate(output, calls, element)

    candidate = attempt(settings.main_model)
    asked_with_room = False
    fell_to_short = False
    if (long or exam) and _cut_off(candidate, limit):
        # The long answer ran into its output limit (a table or transcription longer than the
        # limit allows): the call is billed and kept in the record, and the same question is
        # asked once more with room for a longer answer (a picture of a large table is
        # content that exists nowhere else). The roomy call holds the row plus its extra output,
        # so the job's budget is asked first (the reservation is the asking): when it cannot
        # hold it the ask is skipped and the figure goes on to the short prompt below.
        asked_with_room = True
        try:
            roomy = attempt(settings.main_model, prompt, schema, LONG_RETRY_MAX_OUTPUT_TOKENS)
        except BudgetExceeded as refused:
            candidate.calls = [*candidate.calls, *router.calls_made(refused)]
        else:
            roomy.calls = [*candidate.calls, *roomy.calls]
            candidate = roomy
    if asked_with_room and candidate.output is None:
        # The roomy ask gave no answer (cut off again, a timeout, a refusal, invalid JSON, or
        # no budget for it): the figure is asked again for a short answer, so it still gets its
        # alt text (and the notice `long_description_missing`, or a decision for the writing
        # it holds, `picture_writing_lost`). An exam keeps its own prompt (the plain one would
        # describe results) and is told to leave the writing out.
        short = (
            _alt_only(prompt)
            if exam
            else load_prompt(FACTS_PROMPT_NAMES[PROMPT_NAME] if always else PROMPT_NAME)
        )
        again = attempt(settings.main_model, short, FigureOutput, MAX_OUTPUT_TOKENS)
        again.calls = [*candidate.calls, *again.calls]
        candidate = again
        fell_to_short = True
    calls = list(candidate.calls)
    if (
        (long or exam)
        and _writing_lost(candidate, fell_to_short)
        and not any(check.name == TRANSCRIPTION_CHECK for check in candidate.checks)
    ):
        # The picture holds writing or a table that was asked for and did not come back (cut
        # off, too long, unusable): nobody has the content, so a person is asked.
        candidate.checks.append(_lost_check())
    if (
        candidate.output is not None
        and candidate.calls
        and candidate.calls[-1].served_model != settings.main_model
    ):
        # The main model was asked and the router's fallback answered. Nothing on the list can
        # hold a description against the file, so it is delivered only on the main model's
        # word: a decision.
        candidate.checks.append(
            Check(
                name="figure.fallback_reading",
                passed=False,
                severity="warning",
                code="fallback_not_reread",
            )
        )
    fix = _fix(element, candidate, calls, settings)
    return second_check(fix, element, png, client=client, settings=settings)


# --------------------------------------------------------------------------- notices


ALT_ONLY = """

## This answer

An earlier answer for this picture was too long to finish. The answer format this time has
no `long_description` field, so the rules above for copying the writing do not apply: give
the other fields only, and your `confidence` this time covers the alt text only. A person
will copy the writing.
"""


def _alt_only(prompt: Prompt) -> Prompt:
    """The exam prompt asked again after a cut-off answer, for the fields of `FigureOutput`."""
    return Prompt(
        name=prompt.name, version=f"{prompt.version}-alt-only", text=prompt.text + ALT_ONLY
    )


def _cut_off(candidate: _Candidate, limit: int) -> bool:
    """No answer, and a call stopped at its output limit: an answer cut off at `max_tokens`
    fails the schema, so the call records `invalid_output` and the tokens it was billed,
    `models.pricing.output_token_limit` of them at the limit."""
    return candidate.output is None and any(
        call.outcome == "invalid_output"
        and call.output_tokens >= output_token_limit(call.model, limit)
        for call in candidate.calls
    )


def _writing_lost(candidate: _Candidate, asked_and_lost: bool) -> bool:
    """A figure whose content was asked for and nobody has: a person is asked. That is:
    - a long answer that was asked and never came back (`asked_and_lost`: cut off twice, a
      refusal, no budget for the roomy ask), whatever the short prompt then called the figure:
      the picture held what the long prompt was asked to copy out;
    - printed values or a table given and neither kept nor read out (`Outcome` "lost");
    - an answer that says the figure is a picture of writing or of a table, and no copy was kept
      (`figure_details.copy_kept`: no transcription and no table that is shown).
    Never a decorative figure."""
    output = candidate.output
    if output is None or output.decorative:
        return False
    if asked_and_lost or candidate.details.outcome == "lost":
        return True
    return output.figure_type in TRANSCRIBED_TYPES and not figure_details.copy_kept(
        _proposal(candidate)
    )


def described_with_long_prompt(fix: Fix) -> bool:
    """The fix's proposal came from the long-description prompt (the option was on)."""
    names = (LONG_PROMPT_NAME, FACTS_PROMPT_NAMES[LONG_PROMPT_NAME])
    return any(call.prompt_version.startswith(tuple(f"{n}-" for n in names)) for call in fix.calls)


def picture_writing_untranscribed(fix: Fix) -> bool:
    """For the job page's notices (`pipeline.notices`): a picture of writing (role `text-image`
    or `table-image`, whoever made the figure: this step or the page reader) that has no
    transcription, so the figure holds writing that is described and not transcribed. The
    notice `picture_writing_not_transcribed` (optional). A picture whose transcription was
    asked for and lost is also a decision (`picture_writing_lost`, `describe`), and its notice
    waits until that is answered (`pipeline.notices.from_fixes`).

    Transcribed means: a figure whose long description is recorded as the picture's text
    (`FigureFix.transcribed`: this step's answer to the long or exam prompt, or the text a
    reviewer wrote), or a table image whose grid is shown. The page reader's long text of a
    figure is a description, so a figure it made always has the notice. A figure kept as its
    original (failed, abstained, rejected) has a decision already;
    a decorative one holds no writing."""
    figure = fix.figure
    if (
        fix.kind is not Kind.FIGURE
        or figure is None
        or figure.decorative
        or figure.role not in WRITING_ROLES
        or fix.status in KEPT_ORIGINAL_STATUSES
    ):
        return False
    return not figure_details.copy_kept(figure)


def long_description_missing(fix: Fix) -> bool:
    """For the job page's notices (`pipeline.notices`): a chart or diagram described with
    long descriptions on, but without one (notice `long_description_missing`, optional).
    False for anything else, including figures described with the option off."""
    figure = fix.figure
    return (
        figure is not None
        and not figure.decorative
        and figure.role in COMPLEX_ROLES
        and not figure.long_description
        and described_with_long_prompt(fix)
    )

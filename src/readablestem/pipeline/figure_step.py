"""Figure step: alt text for one figure, and what else a student needs of it: a longer
description, the copy of a picture of writing, a table, and the colour-only flag.

What is asked. One call with `figure.md` and `FigureLongOutput`; in an exam (`ConversionOptions
.exam_mode`) `figure_exam_part.md` follows it and the schema is `FigureTextOutput`, because a
trend or a table of values is a result: an exam's only long text is the copy of a picture of
writing or of a table. The caption, the nearby text and the characters the PDF has in the figure
go along as fenced data. An answer cut off at its limit is asked again once with more room, then
for the alt text alone (`ALT_ONLY`). The main model is asked; the router's fallback answers only
when it cannot, and that asks a person.

What is kept (`_details`, with the pure parts in `pipeline.figure_details`):
- `long_description`: a description, or for a `text_image` (a type of this step only: the fix
  stores the role `text-image`) the copy of the writing, recorded as `FigureFix.transcribed`. An
  unusable one is dropped; a chart or diagram without one has the notice
  `long_description_missing`;
- `table`: decided by what the figure is (`_table_answer`). A picture's table becomes the table
  step's own grid (`picture_grid`); any other figure's rows are its values (`data_grid`). Content
  printed in the picture that no grid can hold is read out row by row into the long description.
  Values are "printed" or "estimated" (`figure_details.value_basis`); estimated ones are an
  optional extra on the review screen;
- what became of a picture's content is one `Outcome`: a grid, read out, lost or none.

What asks a person is a named reason, never how sure the model says it is: no answer, no alt
text or an unusable one, a part the model marked unsure (`long_description_unsure`), content
that was asked for and is lost or holds `[unclear]` (`picture_writing_lost`: its proposal is the
rows or text as given, and no file gets it until a person decides), values called printed that
the PDF's own text does not have (`values_not_in_text`) and any other failed check that asks
(`core.triage.REASONS`). A confidence under `settings.abstain_confidence` asks too: it is how
the prompt has the model say "I cannot tell what this shows".

Status rules, in order:
1. no parsed output -> FAILED "model_<outcome>";
2. confidence under `abstain_confidence` -> ABSTAINED "low_confidence", but NEEDS_REVIEW with
   its proposal when a copy of the picture's content was kept: the number covers every word of it;
3. alt text with an error -> FAILED "invalid_alt" (1-3: the alt text of the PDF's own tags is
   proposed when there is one, `_tagged_proposal`);
4. a failed check that asks -> NEEDS_REVIEW;
5. else ACCEPTED, review "optional" with notes and "none" without.
An answer that calls the figure decorative and describes it is taken as its description. One with
no description is `FigureFix(alt="", decorative=True)`, which `pipeline.decoration` keeps only
with evidence.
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
from readablestem.pipeline import cell_intake, figure_details, table_step
from readablestem.pipeline import options as run_options
from readablestem.pipeline.validate import check_alt, clean_alt, has_errors

PROMPT_NAME = "figure"
# "<name>-<sha8 of the prompt text>": changes whenever the prompt file changes.
PROMPT_VERSION = load_prompt(PROMPT_NAME).version
# What follows the prompt for an exam (`ConversionOptions.exam_mode`).
EXAM_PROMPT_NAME = "figure_exam_part"
# What follows either when the long answer did not come back, with the schema `FigureOutput`.
ALT_ONLY = (
    "\nAn earlier answer for this figure was too long to finish, so this time give only "
    "`figure_type`, `decorative`, `alt` and `confidence`, which then covers the alt text alone.\n"
)

# The roles of a picture of writing (the notice `picture_writing_not_transcribed`).
WRITING_ROLES = frozenset({"text-image", "table-image"})
# The check that asks when a picture's writing or table was asked for and is not there, or a copy
# of it cannot be relied on, and the marker the prompts define for a word that could not be read.
TRANSCRIPTION_CHECK = figure_details.TRANSCRIPTION_CHECK
UNCLEAR = "[unclear]"
TINY_FIGURE_MAX_SIDE_PT = 72.0  # one inch on the page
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
    """One figure."""

    model_config = ConfigDict(strict=True, extra="forbid")

    figure_type: OutputType = Field(description="What kind of figure this is.")
    decorative: bool = Field(description="True only if the image adds no information.")
    alt: str = Field(
        description="Alt text, at most 150 characters; empty when decorative or unreadable."
    )
    confidence: float = Field(ge=0, le=1, description="Probability that everything here is right.")


class FigureTableOutput(BaseModel):
    """A table as rows of cells: one string for each cell."""

    model_config = ConfigDict(strict=True, extra="forbid")

    header_rows: int = Field(
        ge=0, description="How many rows at the top are column headings; 0 when there are none."
    )
    rows: list[list[str]] = Field(
        description="Every row, top to bottom, header rows first; each row lists its cells."
    )


class FigureTextOutput(FigureOutput):
    """One figure, with its longer text."""

    long_description: str = Field(
        description="The copy or the longer description; empty when none is needed."
    )
    long_description_unsure: bool = Field(
        description="True when any part of the figure could not be read with confidence."
    )


class FigureLongOutput(FigureTextOutput):
    """One figure, with its longer text and its table."""

    table: FigureTableOutput | None = Field(
        description="The table of a table_image, or the values of a chart; else null."
    )
    values_printed: bool = Field(
        description="True only when every value of a chart's table is printed as a number."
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


def figure_context(element: Element, context_text: str | None) -> str | None:
    """Caption, nearby text and the text printed in the figure itself, for
    `VisionRequest.context_text` (fenced by the client), so the model can read tick labels,
    category names and values exactly. A chart's own values are not read from the file's
    drawing paths."""
    caption = (element.caption or "").strip()
    nearby = (context_text or "").strip()
    printed = " ".join((element.text or "").split())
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
    """What an answer adds to its alt text in the proposal (`FigureFix` fields)."""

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


def _decorative(output: FigureOutput) -> bool:
    """Called decorative, and not described all the same."""
    return output.decorative and not clean_alt(output.alt)


def _decorative_conflict(output: FigureOutput, element: Element) -> bool:
    """A decorative answer that its own fields (or the page) contradict."""
    return _identity(output.figure_type)[0] in INFORMATIVE_ROLES or bool(
        (element.caption or "").strip()
    )


def _evaluate(output: FigureOutput | None, calls: list[ModelCall], element: Element) -> _Candidate:
    if output is None:
        return _Candidate(output, calls)
    if _decorative(output):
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
    their checks. An exam answer (`FigureTextOutput`) keeps a long description only when it is
    the copy of a picture: a description of any other figure would be a result."""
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
    unsure = output.long_description_unsure
    if unsure or long_description is not None:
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
            # (a picture's cells are print by what they are, and `_table_answer` has held them
            # against the figure's text: a grid that stays is printed)
            claimed = transcribed or output.values_printed
            basis = figure_details.value_basis(grid, element.text, claims_printed=claimed)
            checks.append(
                Check(
                    name="figure.data_values",
                    passed=basis == "printed",
                    severity="warning",
                    code=None if basis == "printed" else "values_from_image",
                )
            )
            missing = figure_details.missing_from_text(grid, element.text)
            if output.values_printed and not transcribed and missing != []:
                # printed on the model's word alone: a note when the PDF has no numbers there to
                # hold it against, a decision when it has and these are not among them
                checks.append(
                    Check(
                        name="figure.values_checked",
                        passed=False,
                        severity="warning",
                        code="values_printed_unchecked"
                        if missing is None
                        else "values_not_in_text",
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


def _lost_answer(description: str, table: FigureTableOutput) -> _TableAnswer:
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
    """The table of a non-decorative answer, decided by what the figure is. `description`: the
    long description that was kept (empty when it was dropped). `region_text`: the PDF's text in
    the figure's region.
    - A picture of a table or of writing (`TRANSCRIBED_TYPES`): the cells are print, kept as the
      table step's own grid (`picture_grid`) unless the region's text has numbers and lacks one
      of the table's: the table is then lost (`_lost_answer`), which asks.
    - Any other figure: the rows are values, kept as its data table (`figure_details.data_grid`)
      for a chart, or when the model says they are printed.
    A grid with an `[unclear]` cell is never kept. Print that no grid can hold (too big, an
    unreadable cell, a chart without its one heading row) is read out row by row into the long
    description, and when a cell is unreadable there too it is lost; estimated values that no
    grid can hold are an extra and are dropped. No table is no table: a `table_image` then has
    nothing kept (`_writing_lost`)."""
    table = output.table
    if table is None:
        return _TableAnswer()
    header_rows, cells = table.header_rows, table.rows
    picture = output.figure_type in TRANSCRIBED_TYPES
    printed = output.values_printed and any(
        figure_details.numbers_in(cell) for row in cells[header_rows:] for cell in row
    )
    grid: TableGrid | None = None
    if picture:
        grid = picture_grid(table)
        if grid is not None and figure_details.missing_from_text(grid, region_text):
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


def picture_grid(table: FigureTableOutput) -> TableGrid | None:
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


def _rows_as_text(table: FigureTableOutput, *, raw: bool = False) -> str:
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
        decorative=_decorative(candidate.output),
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
    if notes_only:
        return make(Status.ACCEPTED, proposal=True, review="optional" if failed else "none")
    return make(Status.NEEDS_REVIEW, proposal=True)


def describe(
    element: Element,
    png: bytes,
    *,
    client: VisionClient,
    settings: Settings,
    context_text: str | None = None,
) -> Fix:
    """What a student needs of one figure crop (the module's docstring). Never raises for model
    or validation problems (they become FAILED/ABSTAINED fixes); raises BudgetExceeded when
    spend is refused."""
    prompt = load_prompt(PROMPT_NAME)
    schema: type[FigureOutput] = FigureLongOutput
    if run_options.current().exam_mode:
        prompt = _with_exam_part(prompt)
        schema = FigureTextOutput
    limit = LONG_MAX_OUTPUT_TOKENS
    tiny = is_tiny(element)
    context = figure_context(element, context_text)
    # The model reads a reduced copy when `figure_model_max_edge_px` is set; `png` itself is
    # what everything a person sees keeps using.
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
        )
        output, calls = _call(client, request, answer, settings, asks_again_if_cut_off=asks_again)
        return _evaluate(output, calls, element)

    model = settings.model_for("figure")
    candidate = attempt(model)
    asked_with_room = False
    fell_to_short = False
    if _cut_off(candidate, limit):
        # The long answer ran into its output limit (a table or transcription longer than the
        # limit allows): the call is billed and kept in the record, and the same question is
        # asked once more with room for a longer answer (a picture of a large table is
        # content that exists nowhere else). The roomy call holds the row plus its extra output,
        # so the job's budget is asked first (the reservation is the asking): when it cannot
        # hold it the ask is skipped and the figure goes on to the short ask below.
        asked_with_room = True
        try:
            roomy = attempt(model, prompt, schema, LONG_RETRY_MAX_OUTPUT_TOKENS)
        except BudgetExceeded as refused:
            candidate.calls = [*candidate.calls, *router.calls_made(refused)]
        else:
            roomy.calls = [*candidate.calls, *roomy.calls]
            candidate = roomy
    if asked_with_room and candidate.output is None:
        # The roomy ask gave no answer (cut off again, a timeout, a refusal, invalid JSON, or
        # no budget for it): the figure is asked for its alt text alone, so it still gets one,
        # and a person is asked for the content (`picture_writing_lost`).
        again = attempt(model, _alt_only(prompt), FigureOutput, MAX_OUTPUT_TOKENS)
        again.calls = [*candidate.calls, *again.calls]
        candidate = again
        fell_to_short = True
    calls = list(candidate.calls)
    if _writing_lost(candidate, fell_to_short) and not any(
        check.name == TRANSCRIPTION_CHECK for check in candidate.checks
    ):
        # The picture holds writing or a table that was asked for and did not come back (cut
        # off, too long, unusable): nobody has the content, so a person is asked.
        candidate.checks.append(_lost_check())
    if (
        candidate.output is not None
        and candidate.calls
        and candidate.calls[-1].served_model != model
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
    return _fix(element, candidate, calls, settings)


# --------------------------------------------------------------------------- notices


def _with_exam_part(prompt: Prompt) -> Prompt:
    part = load_prompt(EXAM_PROMPT_NAME)
    return Prompt(prompt.name, f"{prompt.version}+{part.version}", f"{prompt.text}\n{part.text}")


def _alt_only(prompt: Prompt) -> Prompt:
    """The same prompt asked again after a cut-off answer, for the fields of `FigureOutput`."""
    return Prompt(prompt.name, f"{prompt.version}-alt-only", prompt.text + ALT_ONLY)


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


def _asked_for_a_description(fix: Fix) -> bool:
    """The figure step was asked for a long description, by this prompt or by the ones a stored
    job names (`figure_long-...`); an exam's version always names the exam."""
    versions = [call.prompt_version for call in fix.calls]
    return any(v.startswith("figure") and "exam" not in v for v in versions)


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
    """For the job page's notices (`pipeline.notices`): a chart or diagram asked for a long
    description, but without one (notice `long_description_missing`, optional). False for
    anything else, including the figures of an exam, which are asked for none."""
    figure = fix.figure
    return (
        figure is not None
        and not figure.decorative
        and figure.role in COMPLEX_ROLES
        and not figure.long_description
        and _asked_for_a_description(fix)
    )

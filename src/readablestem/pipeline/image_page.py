"""A page read from its picture, as elements and fixes (ADR 0007).

Every page of a PDF is read by the page reader. `page_reader_build` walks its answer and makes the
page's elements through what is here: the builder that places boxes on the page (`_Builder`,
`Ink`), a formula of a sentence, a display equation, a table's grid, the checks that say why a
block has its review tier, and the page as it leaves the build (`Built`). A block is a decision
only for a reason that was checked (the closed list `core.triage.REASONS`).

- A display equation is an equation element with the picture-of-an-equation reason, no text and
  the reader's LaTeX as `Element.page_latex`. On a page with a text layer that LaTeX is the
  equation's reading. On a page without one it is the proposal (`READER_PROPOSAL_REASON`) and the
  equation step reads the crop of its box as the check, so a disagreement is a required decision
  that shows both (`EquationFix.other_latex`, source "crop"). See `_add_equation`.
- A table's grid goes through the table step's grid constructor and structure checks; the fix is
  required when one of them asks. A grid that is not a grid is kept as the table's image (FAILED
  `invalid_table`), required.
- A heading's fix is made by the heading step; `tier_headings` then applies the tier of words
  read from a picture.
- Words are an element with a fix of kind PARAGRAPH, required for an `[illegible]` marker or an
  inline formula that did not validate. An inline formula is an inline equation element put
  through the same LaTeX and MathML checks and accepted without a decision of its own. One that
  does not validate stays in the text as its LaTeX in square brackets.
- A part of the page the reader said it left out is a figure element
  (`IMAGE_PAGE_OMISSION_REASON`) with a required decision (`image_page.omitted_region`).

The page also gets one figure element for the whole page (`ORIGINAL_REASON`): the output writes it
as the "show the original page" toggle after the page's notice. A typed page whose words were held
against its own text layer loses it (`held_against_layer`).

Nothing the model says is trusted as it comes: text is scrubbed like every piece of document text
(the inline-marker brackets become look-alikes, so a scan cannot fake an equation marker), and
LaTeX and MathML go through the validators.
"""

from __future__ import annotations

import logging
import unicodedata
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Literal

import numpy as np

from readablestem.core import triage, types
from readablestem.core.budget import BudgetExceeded
from readablestem.core.images import open_within_budget
from readablestem.core.page_checks import make
from readablestem.core.types import (
    IMAGE_PAGE_OMISSION_REASON,
    BBox,
    Check,
    Element,
    EquationFix,
    FigureFix,
    Fix,
    ImagePageRecord,
    ImagePagesSummary,
    Kind,
    ModelCall,
    Notice,
    Status,
    TableFix,
)
from readablestem.pipeline import (
    equation_images,
    equation_step,
    table_step,
)
from readablestem.pipeline.maths_marks import formulas
from readablestem.pipeline.speech import SPEECH_VERSION
from readablestem.pipeline.validate import has_errors

log = logging.getLogger(__name__)

# `Element.reasons` of everything made from an image page, of the page's own picture, and of
# an equation whose box could not be used (so it has no second reading).
IMAGE_PAGE_REASON = types.IMAGE_PAGE_REASON
ORIGINAL_REASON = types.IMAGE_PAGE_ORIGINAL_REASON
NO_BOX_REASON = types.IMAGE_PAGE_NO_BOX_REASON
NO_CROP_REASON = types.IMAGE_PAGE_NO_CROP_REASON
READER_PROPOSAL_REASON = types.IMAGE_PAGE_READER_PROPOSAL_REASON
ILLEGIBLE = "[illegible]"

# What a confidence word is worth as `Fix.confidence`. The page reader gives none: its readings are
# "high" (a doubt it has is a mark of its own), and only a stored result holds the others.
CONFIDENCE_VALUE = {"high": 0.95, "medium": 0.7, "low": 0.4}
# The box is grown by this many thousandths of the page's width/height, then trimmed to the
# ink inside it (never beyond what was grown).
BOX_PAD = 12
INK_PAD_PX = 5


@dataclass(frozen=True)
class Cell:
    """One printed cell of a table (`_grid_rows` makes every span at least 1)."""

    text: str
    latex: str  # math-mode LaTeX of the whole cell when it holds mathematics; else empty
    header: Literal["col", "row", "none"]
    row_span: int
    col_span: int


@dataclass(frozen=True)
class Row:
    cells: list[Cell]


@dataclass(frozen=True)
class PageRead:
    """What asking the model about one page gave besides its content: every call made for it, the
    outcome code (`ModelCall.outcome`, or "no_image") and the model that answered."""

    page: int
    calls: list[ModelCall]
    outcome: str
    model: str


# -------------------------------------------------------------------------- the ink


class Ink:
    """The page picture as a mask of ink, to trim a block's box to what is drawn in it."""

    def __init__(self, png: bytes) -> None:
        with open_within_budget(png) as image:
            gray = np.asarray(image.convert("L"), dtype=np.uint8)
        self.height, self.width = gray.shape
        paper = float(np.percentile(gray, 90))
        # Ink is clearly darker than the paper: a scan's grain and a photo's shading are not.
        self.mask = gray < max(40.0, paper - 70.0)

    def region(self, units: tuple[int, int, int, int]) -> tuple[int, int, int, int]:
        """The box (thousandths) as pixels, grown by `BOX_PAD`, trimmed to its ink."""
        x0, y0, x1, y1 = units
        px0 = max(0, round((x0 - BOX_PAD) / 1000 * self.width))
        px1 = min(self.width, round((x1 + BOX_PAD) / 1000 * self.width))
        py0 = max(0, round((y0 - BOX_PAD) / 1000 * self.height))
        py1 = min(self.height, round((y1 + BOX_PAD) / 1000 * self.height))
        if px1 - px0 < 2 or py1 - py0 < 2:
            return px0, py0, px1, py1
        sub = self.mask[py0:py1, px0:px1]
        cols = np.nonzero(sub.sum(axis=0) >= 2)[0]
        rows = np.nonzero(sub.sum(axis=1) >= 2)[0]
        if cols.size == 0 or rows.size == 0:  # nothing drawn there: the grown box stands
            return px0, py0, px1, py1
        return (
            max(px0, px0 + int(cols[0]) - INK_PAD_PX),
            max(py0, py0 + int(rows[0]) - INK_PAD_PX),
            min(px1, px0 + int(cols[-1]) + 1 + INK_PAD_PX),
            min(py1, py0 + int(rows[-1]) + 1 + INK_PAD_PX),
        )


Units = tuple[int, int, int, int]  # a box in thousandths of the page


def _units(units: Units | None) -> Units | None:
    """The box clamped to 0-1000, or None when it has no area."""
    if units is None:
        return None
    x0, y0, x1, y1 = (min(1000, max(0, v)) for v in units)
    if x1 - x0 < 2 or y1 - y0 < 2:
        return None
    return x0, y0, x1, y1


# ------------------------------------------------------------------------- the text

_NEUTRAL = {
    **dict.fromkeys(map(ord, "­​‌‍⁠﻿")),
    ord("⟦"): "〚",  # an inline-marker bracket becomes its look-alike
    ord("⟧"): "〛",
}


def scrub(text: str) -> str:
    """Model text as document text: invisible characters out, control characters out, the
    marker brackets neutralised (`layout._TEXT_MAP`'s rule). Spaces are kept."""
    text = text.translate(_NEUTRAL)
    return "".join(c for c in text if c.isspace() or unicodedata.category(c) not in {"Cc", "Cf"})


def _clean_literal(text: str) -> str:
    return " ".join(scrub(text).split())


def count_illegible(text: str) -> int:
    return text.count(ILLEGIBLE)


# ------------------------------------------------------------------------- building


@dataclass
class Built:
    """One page turned into elements and the fixes decided without a model: everything except
    the display equations (the equation step reads their crops) and the headings (the heading
    step). `elements` are in reading order with `order` counting from 0 on this page; ids are
    "p{page+1}-e{n}"."""

    page: int
    elements: list[Element]
    fixes: dict[str, Fix]
    record: ImagePageRecord
    # A page read by the page reader (`page_reader_build`): what it said about the page besides
    # its content (the transcriber's notes, what it left out, its page label), in memory for
    # the step after this one; the record holds only counts. None for every other page.
    reader_report: object | None = None
    # The ids of the page's footnotes (`Notice` "footnote"), read by the page reader.
    footnotes: list[str] = field(default_factory=list)
    # The ids of the list items the page reader gave a printed label.
    labelled: frozenset[str] = frozenset()


@dataclass
class _Builder:
    page: int
    box: BBox
    ink: Ink | None
    elements: list[Element] = field(default_factory=list)
    fixes: dict[str, Fix] = field(default_factory=dict)
    next_index: int = 0
    kept_as_image: int = 0
    illegible: int = 0
    omitted: int = 0
    model: str | None = None  # the model that read the page (`Element.page_model`)
    # The ids of the elements whose box could not be placed on the page (they carry the page's own
    # box): the page reader's build records them as it makes them, beside `elements`.
    unplaced: set[str] = field(default_factory=set)

    def new_id(self) -> str:
        eid = f"p{self.page + 1}-e{self.next_index}"
        self.next_index += 1
        return eid

    def bbox(self, units: Units | None) -> tuple[BBox, bool]:
        """A box in points, and whether it came from a usable box (an unusable one is the whole
        page)."""
        return self.bbox_units(_units(units))

    def bbox_units(self, units: Units | None) -> tuple[BBox, bool]:
        """`bbox` for a box known to lie on the page (None: no usable box)."""
        if units is None:
            return self.box, False
        x0, y0, x1, y1 = self.box
        width, height = x1 - x0, y1 - y0
        if self.ink is not None:
            px0, py0, px1, py1 = self.ink.region(units)
            fx0, fy0 = px0 / self.ink.width, py0 / self.ink.height
            fx1, fy1 = px1 / self.ink.width, py1 / self.ink.height
        else:
            fx0, fy0, fx1, fy1 = (v / 1000 for v in units)
        return (
            (
                round(x0 + fx0 * width, 2),
                round(y0 + fy0 * height, 2),
                round(x0 + fx1 * width, 2),
                round(y0 + fy1 * height, 2),
            ),
            True,
        )

    def add(self, element: Element) -> None:
        self.elements.append(element.model_copy(update={"order": len(self.elements)}))


def _inline_equation(latex: str, parent: str, box: BBox, builder: _Builder) -> Element | None:
    """The inline equation element and its fix for one formula run, or None when the LaTeX
    does not validate (the formula then stays in the text)."""
    cleaned = equation_step.strip_trailing_punctuation(equation_step.read_latex(latex))
    if not cleaned.strip():
        return None
    mathml, checks = equation_step._convert(cleaned, "inline")
    if mathml is None or has_errors(checks):
        return None
    speech, speech_check = equation_step._speech(mathml)
    element_id = builder.new_id()
    element = Element(
        id=element_id,
        kind=Kind.EQUATION,
        page=builder.page,
        bbox=box,
        order=0,
        display="inline",
        parent_id=parent,
        reasons=[IMAGE_PAGE_REASON, NO_CROP_REASON],
        image_confidence="high",
    )
    # (a reading with no speech asks: the student would hear nothing where the formula is)
    asks = triage.asks_check(Kind.EQUATION, speech_check, element_id=element_id)
    builder.fixes[element_id] = Fix(
        element_id=element_id,
        kind=Kind.EQUATION,
        status=Status.NEEDS_REVIEW if asks else Status.ACCEPTED,
        confidence=CONFIDENCE_VALUE["high"],
        equation=EquationFix(
            latex=cleaned,
            mathml=mathml,
            speech=speech,
            speech_version=SPEECH_VERSION,
            display="inline",
        ),
        checks=[*checks, speech_check],
        review="required" if asks else "none",
    )
    return element


def spoken_caption(text: str) -> tuple[str | None, int]:
    r"""A table's caption with each `\( \)` formula said in words, for what has no place for
    maths (`TableGrid.caption_latex` keeps the formulas beside it). With it, how many formulas did
    not validate: each asks, as one in a paragraph does."""
    pieces: list[str] = []
    invalid = 0
    at = 0
    for found in formulas(text):
        pieces.append(scrub(text[at : found.start]))
        at = found.end
        latex = found.latex
        cleaned = equation_step.strip_trailing_punctuation(equation_step.read_latex(latex))
        mathml = equation_step._convert(cleaned, "inline")[0] if cleaned.strip() else None
        speech = equation_step._speech(mathml)[0] if mathml is not None else ""
        invalid += mathml is None
        pieces.append(f" {speech or _clean_literal(latex)} ")
    pieces.append(scrub(text[at:]))
    return " ".join("".join(pieces).split()) or None, invalid


def _tier_checks(kind: Kind, illegible: int, invalid_inline: int = 0) -> tuple[list[Check], bool]:
    """The checks that say why a block has its tier, and whether it is required: whether any
    of them asks (`core.triage.REASONS`). The first (`no_text_layer`) is on every block: nothing
    can confirm a reading made from an image, so every one is at least a note (words say it once
    for the page, `_tier_of`). An `[illegible]` marker or an inline formula that did not validate
    asks."""
    checks = [
        Check(name="image_page.no_text_layer", passed=False, severity="warning", code="image_page")
    ]
    if illegible:
        checks.append(
            Check(name="image_page.illegible", passed=False, severity="warning", code="illegible")
        )
    if invalid_inline:
        checks.append(
            Check(
                name="image_page.inline_math",
                passed=False,
                severity="warning",
                code="inline_math_invalid",
            )
        )
    return checks, any(triage.asks_check(kind, c) for c in checks)


def _tier_of(checks: list[Check], required: bool) -> Literal["required", "optional", "none"]:
    """The tier of words read from a picture (prose, a heading). Where the only note is that the
    page was read from a picture, the page's own notice (`image_page_converted`) says it once for
    every line of it: a note on each line would bury the ones that point at something."""
    if required:
        return "required"
    noted = any(not c.passed and c.name not in NO_TEXT_LAYER_CHECKS for c in checks)
    return "optional" if noted else "none"


def _prose_fix(element: Element, illegible: int, invalid_inline: int) -> Fix:
    checks, required = _tier_checks(Kind.PARAGRAPH, illegible, invalid_inline)
    return Fix(
        element_id=element.id,
        kind=Kind.PARAGRAPH,
        status=Status.NEEDS_REVIEW if required else Status.ACCEPTED,
        confidence=CONFIDENCE_VALUE["high"],
        checks=checks,
        review=_tier_of(checks, required),
    )


def _add_equation(
    latex: str, label: str, units: Units | None, builder: _Builder, *, typed: bool
) -> None:
    """A display equation. `typed`: the page has a text layer, which the reader quoted from.

    - Typed: the reader's LaTeX is the equation's reading, made now, with no crop call and no
      judge of a crop, like a formula in a sentence (the second look compares the page, and a page
      it did not get to says so: `second_look_missing`). A LaTeX that does not validate or convert
      leaves the equation to the equation step, which reads the crop of its box.
    - Not typed (a page without a text layer): the reader's LaTeX is the proposal and the equation
      step reads the crop as the check. The element carries `READER_PROPOSAL_REASON`, which that
      step reads (`equation_step._serve_reader_reading`). With a LaTeX that does not convert the
      crop's reading is the proposal; without a usable box there is no crop, and the reader's
      LaTeX stands with a note that nothing checked it."""
    latex = equation_step.read_latex(latex)
    if not latex.strip():
        return
    box, usable = builder.bbox(units)
    mathml, checks = equation_step.convert_reading(latex, "block")
    reading = mathml is not None and not has_errors(checks)
    element_id = builder.new_id()
    reasons = [equation_images.REASON, IMAGE_PAGE_REASON]
    if not usable:
        reasons.append(NO_BOX_REASON)
    elif not typed and reading:
        reasons.append(READER_PROPOSAL_REASON)
    element = Element(
        id=element_id,
        kind=Kind.EQUATION,
        page=builder.page,
        bbox=box,
        order=0,
        display="block",
        equation_label=_clean_literal(label) or None,
        reasons=reasons,
        image_confidence="high",
        page_latex=latex if reading else None,
        page_status="span" if reading and usable else None,
        page_model=builder.model if reading else None,
    )
    builder.add(element)
    if usable and not (typed and reading):
        return  # the equation step reads the crop of the box
    if reading and mathml is not None:
        speech, speech_check = equation_step._speech(mathml)
        notes = []
        if not typed:  # a scan: nothing to hold the one reading against
            notes = [
                Check(
                    name="equation.no_text_layer",
                    passed=False,
                    severity="warning",
                    code=equation_step.NO_TEXT_LAYER_CODE,
                ),
                Check(
                    name="image_page.single_reading",
                    passed=False,
                    severity="warning",
                    code="single_reading_no_box",
                ),
            ]
        checks = [*checks, speech_check, *notes]
        # (a reading with no speech asks: the student would hear nothing where the formula is)
        asks = triage.asks_check(Kind.EQUATION, speech_check, element_id=element_id)
        fix = Fix(
            element_id=element_id,
            kind=Kind.EQUATION,
            status=Status.NEEDS_REVIEW if asks else Status.ACCEPTED,
            confidence=CONFIDENCE_VALUE["high"] if typed else 0.6,
            equation=EquationFix(
                latex=latex,
                mathml=mathml,
                speech=speech,
                speech_version=SPEECH_VERSION,
                display="block",
            ),
            checks=checks,
            review="required" if asks else "none" if all(c.passed for c in checks) else "optional",
        )
    else:
        fix = Fix(
            element_id=element_id,
            kind=Kind.EQUATION,
            status=Status.FAILED,
            reason="invalid_latex",
            checks=checks,
            review=triage.required("invalid_latex", Kind.EQUATION, element_id=element_id),
        )
        builder.kept_as_image += 1
    builder.fixes[element_id] = fix


def _grid_rows(rows: list[Row]) -> list[table_step.RowOutput]:
    """The model's rows as the table step's, every span at least 1."""
    return [
        table_step.RowOutput(
            cells=[
                table_step.CellOutput(
                    text=c.text,
                    latex=c.latex,
                    header=c.header,
                    row_span=max(1, c.row_span),
                    col_span=max(1, c.col_span),
                )
                for c in row.cells
            ]
        )
        for row in rows
    ]


def _add_table(
    rows: list[Row],
    caption: str,
    units: Units | None,
    builder: _Builder,
    *,
    caption_latex: str | None = None,
) -> None:
    """A table. `caption` is said in words; `caption_latex` is the same caption with its formulas
    kept as LaTeX (`TableGrid.caption_latex`)."""
    box, _ = builder.bbox(units)
    spoken, invalid_caption = spoken_caption(caption)
    output = table_step.TableOutput(is_data_table=True, caption=spoken or "", rows=_grid_rows(rows))
    grid = table_step.grid_from_output(output, caption=spoken, page_read=True)
    if grid is not None and spoken and caption_latex:
        grid.caption_latex = caption_latex
    element_id = builder.new_id()
    element = Element(
        id=element_id,
        kind=Kind.TABLE,
        page=builder.page,
        bbox=box,
        order=0,
        caption=spoken,
        reasons=[IMAGE_PAGE_REASON],
        image_confidence="high",
    )
    builder.add(element)
    if grid is None or not grid.cells:
        builder.kept_as_image += 1
        builder.fixes[element_id] = Fix(
            element_id=element_id,
            kind=Kind.TABLE,
            status=Status.FAILED,
            reason="invalid_table",
            review=triage.required("invalid_table", Kind.TABLE, element_id=element_id),
        )
        return
    checks = [*table_step.structure_checks(grid, page_read=True), *table_step.flattened_check(grid)]
    maths = [c for c in grid.cells if c.latex]
    if maths:
        invalid = any(c.mathml is None for c in maths)
        checks.append(
            Check(
                name="table.math",
                passed=not invalid,
                severity="error",
                code="invalid_latex" if invalid else None,
            )
        )
    checks.append(
        Check(name="table.no_text_layer", passed=False, severity="warning", code="no_text_layer")
    )
    if invalid_caption:
        checks.append(
            Check(
                name="image_page.inline_math",
                passed=False,
                severity="warning",
                code="inline_math_invalid",
            )
        )
    required = any(triage.asks_check(Kind.TABLE, c, element_id=element_id) for c in checks)
    builder.fixes[element_id] = Fix(
        element_id=element_id,
        kind=Kind.TABLE,
        status=Status.NEEDS_REVIEW if required else Status.ACCEPTED,
        confidence=CONFIDENCE_VALUE["high"],
        table=TableFix(grid=grid),
        checks=checks,
        review="required" if required else "optional",
    )


def _original_figure(builder: _Builder) -> Element:
    """The figure for the whole page, the original behind the conversion (the output's "show
    the original page" toggle). First in the page. It has no fix: there is nothing to decide
    about it, and the steps leave it alone (`is_original`)."""
    element_id = builder.new_id()
    element = Element(
        id=element_id,
        kind=Kind.FIGURE,
        page=builder.page,
        bbox=builder.box,
        order=0,
        reasons=[ORIGINAL_REASON],
    )
    return element


def add_omitted_region(builder: _Builder, bbox: BBox) -> None:
    """A figure element with a required decision for a stretch of the page nothing accounts
    for, placed after the last element above it. The caller renumbers `order` afterwards."""
    element_id = builder.new_id()
    element = Element(
        id=element_id,
        kind=Kind.FIGURE,
        page=builder.page,
        bbox=bbox,
        order=0,
        reasons=[IMAGE_PAGE_OMISSION_REASON],
    )
    above = [
        i
        for i, e in enumerate(builder.elements)
        if i > 0 and e.bbox is not None and e.bbox[1] <= bbox[1]
    ]
    builder.elements.insert((above[-1] if above else 0) + 1, element)
    builder.fixes[element_id] = Fix(
        element_id=element_id,
        kind=Kind.FIGURE,
        status=Status.NEEDS_REVIEW,
        confidence=0.3,
        figure=FigureFix(figure_type="other", alt=""),
        checks=[
            Check(
                name="image_page.omitted_region",
                passed=False,
                severity="warning",
                code="omitted_region",
            )
        ],
        review=triage.required("omitted_region", Kind.FIGURE, element_id=element_id),
    )
    builder.omitted += 1


# ------------------------------------------------------------------------ the headings


def tier_headings(fixes: Sequence[Fix], elements: Sequence[Element]) -> None:
    """Apply the image page tier to the heading fixes of elements read from an image (in
    place): never below an optional note; required when the text carries an `[illegible]`
    marker. A page held against its own text layer
    (no original, `held_against_layer`) has no no-text-layer note."""
    by_id = {e.id: e for e in elements}
    pictured = {e.page for e in elements if is_original(e)}
    for fix in fixes:
        element = by_id.get(fix.element_id)
        if fix.kind is not Kind.HEADING or element is None or element.image_confidence is None:
            continue
        text = element.text or ""
        checks, required = _tier_checks(Kind.HEADING, count_illegible(text))
        if element.page not in pictured:
            checks = [c for c in checks if c.name not in NO_TEXT_LAYER_CHECKS]
        fix.checks = [*fix.checks, *checks]
        if fix.status is Status.ACCEPTED and required:
            fix.status = Status.NEEDS_REVIEW
        if checks and (fix.review == "none" or (fix.review == "optional" and required)):
            fix.review = _tier_of(checks, required)
        if fix.confidence is not None:
            fix.confidence = min(fix.confidence, CONFIDENCE_VALUE["high"])


# ------------------------------------------------------------------------------ pages


def rescued(fix: Fix, element: Element) -> Fix:
    """A display equation of an image page whose crop could not be read (the equation step
    abstained or failed: the box may be misplaced) keeps the page reader's own reading as a
    proposal, with no second reading, as when there was no box at all. What it says is what
    happened: a crop reader that said this is not an equation disagrees with the page reader
    (`page_reading_mismatch`, two readers: it asks); one that gave up (`low_confidence`), failed
    or answered with an invalid reading disagrees with nobody, so the page reader's reading
    stands with the note `single_reading_crop_failed`. The tier is what the closed list says of
    those checks (`triage.asks_check`). Any other fix, and a step that stopped for a spend cap,
    is returned as it is."""
    if (
        IMAGE_PAGE_REASON not in element.reasons
        or element.kind is not Kind.EQUATION
        or element.display != "block"
        or fix.status not in (Status.ABSTAINED, Status.FAILED)
        or (fix.reason or "").startswith("budget_")
        or not element.page_latex
    ):
        return fix
    mathml, checks = equation_step._convert(element.page_latex, "block")
    if mathml is None or has_errors(checks):
        return fix
    speech, speech_check = equation_step._speech(mathml)
    disagrees = fix.reason == "not_equation"
    checks = [
        *checks,
        speech_check,
        Check(
            name="equation.no_text_layer",
            passed=False,
            severity="warning",
            code=equation_step.NO_TEXT_LAYER_CODE,
        ),
        Check(
            name="image_page.single_reading",
            passed=False,
            severity="warning",
            code="single_reading_crop_failed",
        ),
        *(
            [
                Check(
                    name=equation_step.PAGE_READING,
                    passed=False,
                    severity="warning",
                    code=equation_step.PAGE_READING_CODE,
                )
            ]
            if disagrees
            else []
        ),
    ]
    asks = any(triage.asks_check(Kind.EQUATION, c, element_id=element.id) for c in checks)
    return fix.model_copy(
        update={
            "status": Status.NEEDS_REVIEW if asks else Status.ACCEPTED,
            "reason": None,
            "review": "required" if asks else "optional",
            "confidence": min(CONFIDENCE_VALUE.get(element.image_confidence or "low", 0.4), 0.6),
            "equation": EquationFix(
                latex=element.page_latex,
                mathml=mathml,
                speech=speech,
                speech_version=SPEECH_VERSION,
                display="block",
            ),
            "checks": checks,
        }
    )


def is_original(element: Element) -> bool:
    """The figure that stands for a converted page's own picture."""
    return ORIGINAL_REASON in element.reasons


# The checks that say nothing in the PDF can confirm a block: false on a page whose words the
# layer check compared with its own text layer.
NO_TEXT_LAYER_CHECKS = frozenset(
    {"image_page.no_text_layer", "table.no_text_layer", "equation.no_text_layer"}
)


def by_hand(built: Built) -> bool:
    """Did the page reader mark anything on the page as written by hand: a block, a figure, words
    inside a block, or words in a table's cell? No text layer holds those."""
    if any(e.medium == "handwritten" for e in built.elements):
        return True
    cells = [c for f in built.fixes.values() if f.table is not None for c in f.table.grid.cells]
    kinds = {r.kind for e in built.elements for r in e.runs} | {
        r.kind for c in cells for r in c.runs
    }
    return "handwritten" in kinds or any("handwritten" in p.marks for c in cells for p in c.parts)


def held_against_layer(built: Built) -> None:
    """A typed page the reader built whose words were held against its own text layer
    (`page_reader_layer_check`), with nothing `by_hand`, was not read from a picture, in place: it
    loses the page's
    original (and with it the student's "read from a picture" note, the about sentence and the
    `image_page_converted` notice) and the no-text-layer checks; an optional fix with no failed
    check left asks nobody, as a block of the same page built by layout would."""
    built.elements = [e for e in built.elements if not is_original(e)]
    for key, fix in built.fixes.items():
        checks = [c for c in fix.checks if c.name not in NO_TEXT_LAYER_CHECKS]
        if len(checks) == len(fix.checks):
            continue
        review = fix.review
        if review == "optional" and all(c.passed for c in checks):
            review = "none"
        built.fixes[key] = fix.model_copy(update={"checks": checks, "review": review})


def wants_crop(element: Element, fixes: Mapping[str, Fix]) -> bool:
    """Is this element, decided without a model, one whose region the review screen shows?
    A prose block that needs a decision (its crop is what the person checks it against)."""
    return triage.is_read_prose(element) and triage.has_picture(element, fixes.get(element.id))


def no_crop(element: Element, fixes: Mapping[str, Fix]) -> bool:
    """An inline equation of an image page: no region of its own, nothing to crop."""
    return NO_CROP_REASON in element.reasons and element.id in fixes


def record_of(read: PageRead, built: Built | None) -> ImagePageRecord:
    """The page's record: `built.record` with its calls' cost, or why the page stayed an image."""
    cost = round(sum(c.cost_usd for c in read.calls), 8)
    if built is not None:
        base = built.record
    else:
        base = ImagePageRecord(page=read.page, outcome=read.outcome, route="page_reader")
    return base.model_copy(
        update={
            "model": read.model if read.calls else "",
            "calls": sum(1 for c in read.calls if not c.shared),
            "cost_usd": cost,
            "latency_ms": sum(c.latency_ms for c in read.calls),
            "input_tokens": sum(c.input_tokens for c in read.calls),
            "output_tokens": sum(c.output_tokens for c in read.calls),
        }
    )


def summarise(
    reads: Mapping[int, PageRead],
    built: Mapping[int, Built],
    stopped: BudgetExceeded | None,
) -> ImagePagesSummary:
    records = [record_of(reads[p], built.get(p)) for p in sorted(reads)]
    converted = sum(1 for r in records if r.outcome == "converted")
    return ImagePagesSummary(
        pages=len(records),
        converted=converted,
        fell_back=len(records) - converted,
        calls=sum(r.calls for r in records),
        cost_usd=round(sum(r.cost_usd for r in records), 8),
        blocks=sum(r.blocks for r in records),
        stopped_by=stopped.scope if stopped is not None else None,
        per_page=records,
    )


def final_counts(
    summary: ImagePagesSummary, elements: Sequence[Element], fixes: Sequence[Fix]
) -> None:
    """Set each converted page's decisions and notes from the finished fixes (the headings'
    and the equation step's included), in place. Decisions are counted as the review
    counts them (`triage.units`: a group is one)."""
    page_of = {e.id: e.page for e in elements}
    for record in summary.per_page:
        if record.outcome != "converted":
            continue
        mine = [f for f in fixes if page_of.get(f.element_id) == record.page]
        record.required = len(triage.units(f for f in mine if triage.tier_for(f) == "required"))
        record.optional = sum(1 for f in mine if f.review == "optional")


def notices(built: Mapping[int, Built]) -> list[Notice]:
    """One content-free notice per page converted from its image (a page that keeps its
    original, `is_original`): how many blocks were read from the image."""
    return [
        make("image_page_converted", page=page, count=max(1, b.record.blocks))
        for page, b in sorted(built.items())
        if any(is_original(e) for e in b.elements)
    ]

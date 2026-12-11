"""One-click choices for a doubtful symbol on the review card (`Element.alternatives`).

When a second reader read a handwritten equation differently in a few symbols
(`pipeline.image_page_reconcile`), the card offers each other reading as a button: "Use capital
X". Each button posts an ordinary edit with the whole LaTeX that choice gives, so it goes
through the same checks, audit record and undo as typed LaTeX. Nothing is chosen for the
person, and the buttons appear only while the decision is open and only for the reading they
were made for (`ReadingAlternatives.latex` is the fix's current LaTeX: after an edit, or an
undo to another reading, they would point at the wrong characters and are not shown).

The words of a button say what the choice means, from its kind and the way the symbol is
spoken ("capital X", "Greek rho", "the digit 1"), because a screen reader user chooses by what
is heard. Below the button, how the whole equation would then be read aloud.

An equation whose two readings differ (`EquationFix.other_latex`: the page witness's against the
crop's, `pipeline.witness_reconcile`; or the page reader's against the crop's on a page without a
text layer, `pipeline.equation_step._serve_reader_reading`) gets the same machinery:
`other_reading_for` shows the other reading (rendered, and how it is said) with one button for
the whole of it, and the symbols in which it differs (`reading_alternatives.from_reading` on the
proposal and `other_latex`) as the same chips. Typed and handwritten cards therefore behave
alike: nothing chosen for the person, each choice an ordinary edit, shown only while the
decision is open and for the proposal the other reading was made against.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from markupsafe import Markup

from readablestem.config import Settings
from readablestem.core.types import Element, Fix, ReadingAlternatives, SymbolAlternative
from readablestem.pipeline import reading_alternatives
from readablestem.pipeline.speech import CAP, in_full_words
from readablestem.pipeline.validate import has_errors
from readablestem.web.mathml import try_sanitize_mathml

# The check that says the witness also read the formula's start and end differently.
WITNESS_EXTENT_CODE = "witness_extent_differs"
READER_CROP_CODE = "reader_crop_mismatch"


@dataclass(frozen=True)
class Chip:
    phrase: str  # what the choice means: "capital X"
    latex: str  # the whole equation with this choice in place (posted as an edit)
    speech: str  # that equation read aloud, roughly ("" when it could not be made)


@dataclass(frozen=True)
class ChipGroup:
    symbol: str  # the proposal's LaTeX for this symbol
    which: str  # "the 2nd " when the symbol stands more than once, else ""
    said: str  # ... and how it is spoken
    chips: list[Chip]


@dataclass(frozen=True)
class Chips:
    groups: list[ChipGroup]

    @property
    def count(self) -> int:
        return sum(len(g.chips) for g in self.groups)


def _say(latex: str, display: str = "inline") -> str:
    """How `latex` is read aloud (the product's own speech), or "" when it does not convert."""
    from readablestem.pipeline import equation_step

    mathml, _ = equation_step._convert(latex, "block" if display == "block" else "inline")
    if mathml is None:
        return ""
    return equation_step._speech(mathml)[0] or ""


def phrase(symbol: SymbolAlternative, option: str) -> str:
    """What choosing `option` for `symbol` means, in words."""
    said = _say(option) or option
    greek = option.startswith("\\") and option[1:].isalpha()
    if symbol.kind == "case":
        return in_full_words(said) if said.startswith(f"{CAP} ") else f"small {said}"
    if symbol.kind == "greek_latin":
        return f"Greek {said}" if greek else f"the letter {said}"
    if symbol.kind == "digit_letter":
        return f"the digit {said}" if option.strip().isdigit() else f"the letter {said}"
    if symbol.kind == "script":
        raised = any(mark in option for mark in "^_")
        return f"with a raised or lowered part: {said}" if raised else f"without it: {said}"
    return said


def _ordinal(n: int) -> str:
    suffix = "th" if 10 <= n % 100 <= 20 else {1: "st", 2: "nd", 3: "rd"}.get(n % 10, "th")
    return f"{n}{suffix}"


def _which(reading: ReadingAlternatives, symbol: SymbolAlternative) -> str:
    """ "the 2nd " when the symbol stands more than once in the reading (`x + x`), found from
    where this one starts, so the person knows which of them is meant."""
    seen, found = 0, 0
    while span := reading_alternatives.find_symbol(reading.latex, symbol.symbol, seen + 1):
        seen += 1
        if span[0] == symbol.start:
            found = seen
    return f"the {_ordinal(found)} " if seen > 1 and found else ""


def _group(reading: ReadingAlternatives, index: int) -> ChipGroup:
    symbol = reading.symbols[index]
    chips = []
    for number, option in enumerate(symbol.options):
        whole = reading.apply(index, number)
        chips.append(Chip(phrase(symbol, option), whole, _say(whole, "block")))
    return ChipGroup(
        symbol.symbol, _which(reading, symbol), _say(symbol.symbol) or symbol.symbol, chips
    )


def _chips(reading: ReadingAlternatives) -> Chips:
    return Chips([_group(reading, i) for i in range(len(reading.symbols))])


def chips_for(element: Element | None, fix: Fix) -> Chips | None:
    """The choices to show for this decision, or None (no alternatives, nothing waiting, or
    the reading they were made for is no longer the fix's)."""
    reading = element.alternatives if element is not None else None
    if reading is None or not fix.pending or fix.equation is None:
        return None
    if fix.equation.latex != reading.latex:
        return None
    return _chips(reading)


@dataclass(frozen=True)
class OtherReading:
    """The reading the proposal was not chosen over, for the card: its LaTeX (posted as an
    edit by "Use the other reading"), the rendered formula, how it is said, where it came from
    ("page_witness": the reading of the whole page; "crop": the reading of the picture of the
    formula), why the item is asked, and the symbols in which it differs as chips (None when
    it differs in too much for single symbols, or in one symbol only: then the button for the
    whole reading is the same choice)."""

    latex: str
    mathml: Markup
    speech: str
    source: Literal["crop", "page_witness"]
    why: str
    chips: Chips | None


def _why(fix: Fix, source: str) -> str:
    if source == "crop" and any(c.code == READER_CROP_CODE and not c.passed for c in fix.checks):
        lead = (
            "The proposal above is the reading of the whole page. A close-up of this "
            "formula's box was read too and differs; this is the close-up's reading."
        )
    elif source == "crop":
        lead = (
            "A second reading, of the whole page, read this formula differently, and it is the "
            "proposal above. This is the reading from the picture of the formula."
        )
    else:
        lead = (
            "A second reading, of the whole page, read this formula differently. The proposal "
            "above is the reading closer to the characters in the PDF."
        )
    if any(c.code == WITNESS_EXTENT_CODE and not c.passed for c in fix.checks):
        lead += (
            " It also marks where the formula starts and ends differently, so it may cover "
            "more or less than this item."
        )
    return lead + " Look at the picture, then choose."


ALL_SOURCES: frozenset[str] = frozenset({"crop", "page_witness"})


def sources_on(settings: Settings) -> frozenset[str]:
    """The `EquationFix.other_source`s whose reading the card shows and whose one-click choice
    is accepted: "page_witness" with `FEATURE_PAGE_WITNESS`; "crop" with `FEATURE_PAGE_READER`
    (the reader's reading is the proposal and the crop's is the other) and also with the witness
    (it settles a disagreement with the crop's reading as the other one, too)."""
    on: set[str] = set()
    if settings.feature_page_witness:
        on |= ALL_SOURCES
    if settings.feature_page_reader:
        on.add("crop")
    return frozenset(on)


def other_reading_for(fix: Fix, *, sources: frozenset[str] = ALL_SOURCES) -> OtherReading | None:
    """The other reading of an equation to show on its card, or None: its source is not among
    the `sources` that are on (`sources_on`), nothing is waiting, there is no other reading, or
    it is the proposal's own LaTeX or does not convert (a button that would be refused is no
    choice). The other reading is stored with the proposal it was made against, so after an edit
    (which replaces the equation) or an Undo to another reading it is not shown."""
    equation = fix.equation
    if (
        not fix.pending
        or equation is None
        or not equation.other_latex
        or (equation.other_source or "page_witness") not in sources
    ):
        return None
    other = equation.other_latex
    if other.strip() == equation.latex.strip():
        return None
    from readablestem.pipeline import equation_step

    display = "block" if equation.display == "block" else "inline"
    mathml, checks = equation_step._convert(other, display)
    safe = try_sanitize_mathml(mathml) if mathml is not None and not has_errors(checks) else None
    if mathml is None or safe is None:
        return None
    source = equation.other_source or "page_witness"
    chips = None
    found = reading_alternatives.from_reading(equation.latex, other, display)
    if found is not None:
        grouped = _chips(found)
        if not (grouped.count == 1 and grouped.groups[0].chips[0].latex.strip() == other.strip()):
            chips = grouped
    return OtherReading(
        latex=other,
        mathml=safe,
        speech=equation_step._speech(mathml)[0] or "",
        source=source,
        why=_why(fix, source),
        chips=chips,
    )


def offered_witness_latex(fix: Fix, *, sources: frozenset[str] = ALL_SOURCES) -> set[str]:
    """The whole LaTeX each choice of the other reading would give: the reading itself and
    each chip. What `web.review` checks before it records an edit as such a choice."""
    other = other_reading_for(fix, sources=sources)
    if other is None:
        return set()
    return {
        other.latex,
        *(c.latex for g in (other.chips.groups if other.chips else []) for c in g.chips),
    }


def doubt_notes(element: Element | None) -> list[str]:
    """What the reader was unsure of in a block, one line each, for the review card: the
    reading it wrote, and the other reading (or "unclear" when it gave none). The student's
    page shows none of it (it is the reviewer's to look at, beside the block's picture)."""
    if element is None:
        return []
    return [
        f"{d.reading} (or: {d.alt})" if d.alt else f"{d.reading} (unclear on the page)"
        for d in element.doubts
    ]


def slip_notes(element: Element | None, fix: Fix | None) -> list[str]:
    """The reader's notes of kind "slip" on a block and on the cells of its table, which the
    student's page does not show (`inline_text.STUDENT_NOTE_KINDS`): the reviewer reads them
    beside the block's picture and decides whether any of them is something to write. `fix` is
    the block's fix, if it has one (a block with none has no cells to look in)."""
    notes = list(element.notes) if element is not None else []
    if fix is not None and fix.table is not None:
        notes += [n for cell in fix.table.grid.cells for n in cell.notes]
    return [n.text for n in notes if n.kind == "slip"]

"""One-click choices for a doubtful symbol on the review card (`Element.alternatives`).

When the page reader names a symbol it was unsure of and what else it may be
(`pipeline.page_reader_build`, through `reading_alternatives.resolve_doubts`), the card offers
each other reading as a button: "Use capital X". Each button posts an ordinary edit with the
whole LaTeX that choice gives, so it goes through the same checks, audit record and undo as
typed LaTeX. Nothing is chosen for the person, and the buttons appear only while the decision is
open and only for the reading they were made for (`ReadingAlternatives.latex` is the fix's
current LaTeX: after an edit, or an undo to another reading, they would point at the wrong
characters and are not shown).

The words of a button say what the choice means, from its kind and the way the symbol is
spoken ("capital X", "Greek rho", "the digit 1"), because a screen reader user chooses by what
is heard. Below the button, how the whole equation would then be read aloud.

An equation whose two readings differ (`EquationFix.other_latex`: the page reader's against the
crop's on a page without a text layer, `pipeline.equation_step._serve_reader_reading`) gets the
same machinery:
`other_reading_for` shows the other reading (rendered, and how it is said) with one button for
the whole of it, and the symbols in which it differs (`reading_alternatives.from_reading` on the
proposal and `other_latex`) as the same chips. Typed and handwritten cards therefore behave
alike: nothing chosen for the person, each choice an ordinary edit, shown only while the
decision is open and for the proposal the other reading was made against.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass

from markupsafe import Markup

from readablestem.core import triage
from readablestem.core.types import (
    Element,
    FigureFix,
    Fix,
    Kind,
    OtherSource,
    ReadingAlternatives,
    SymbolAlternative,
)
from readablestem.pipeline import figure_details, reading_alternatives
from readablestem.pipeline.checked_words import join_words
from readablestem.pipeline.speech import CAP, in_full_words
from readablestem.pipeline.validate import has_errors
from readablestem.web.mathml import try_sanitize_mathml


@dataclass(frozen=True)
class Chip:
    phrase: str  # what the choice means: "capital X"
    latex: str  # the whole equation with this choice in place (posted as an edit)
    speech: str  # that equation read aloud, roughly ("" when it could not be made)
    name: str  # the symbol alone, as the card's question names it: "capital X", "x sub i"


@dataclass(frozen=True)
class ChipGroup:
    symbol: str  # the proposal's LaTeX for this symbol
    which: str  # "the 2nd " when the symbol stands more than once, else ""
    said: str  # ... and how it is spoken
    name: str  # ... and named beside the choices ("small x" or "capital X")
    chips: list[Chip]
    mathml: Markup | None = None  # ... and drawn (None: the LaTeX is shown)


@dataclass(frozen=True)
class Chips:
    groups: list[ChipGroup]

    @property
    def count(self) -> int:
        return sum(len(g.chips) for g in self.groups)


def say(latex: str, display: str = "inline") -> str:
    """How `latex` is read aloud (the product's own speech), or "" when it does not convert."""
    from readablestem.pipeline import equation_step

    mathml, _ = equation_step._convert(latex, "block" if display == "block" else "inline")
    if mathml is None:
        return ""
    return equation_step._speech(mathml)[0] or ""


def phrase(symbol: SymbolAlternative, option: str) -> str:
    """What choosing `option` for `symbol` means, in words."""
    said = say(option) or option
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


def _name(symbol: SymbolAlternative, option: str) -> str:
    """`option` as the card's question names it: `phrase`, but a raised or lowered part is
    said ("x sub i"), not described."""
    return say(option) or option if symbol.kind == "script" else phrase(symbol, option)


def _drawn(latex: str) -> Markup | None:
    from readablestem.pipeline import equation_step

    mathml, checks = equation_step._convert(latex, "inline")
    return try_sanitize_mathml(mathml) if mathml is not None and not has_errors(checks) else None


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
        said = say(whole, "block")
        chips.append(Chip(phrase(symbol, option), whole, said, _name(symbol, option)))
    return ChipGroup(
        symbol.symbol,
        _which(reading, symbol),
        say(symbol.symbol) or symbol.symbol,
        _name(symbol, symbol.symbol),
        chips,
        _drawn(symbol.symbol),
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
    edit by "Use version B"), the rendered formula, how it is said, where it came from
    ("crop": the reading of the picture of the formula; "page_reader": the page reader's
    reading, after the reviewer had it read again), why the item is
    asked, and the symbols in which it differs as chips (None when it differs in too much for
    single symbols, or in one symbol only: then the button for the whole reading is the same
    choice)."""

    latex: str
    mathml: Markup
    speech: str
    source: OtherSource
    why: str
    chips: Chips | None


def _why(source: str) -> str:
    if source == "page_reader":
        lead = (
            "The student page has the reading of a close-up of the formula. This is the reading of "
            "the whole page."
        )
    else:
        lead = (
            "The student page has the reading of the whole page. A close-up of this "
            "formula's box was read too and differs; this is the close-up's reading."
        )
    return lead + " Look at the picture, then choose."


def other_reading_for(fix: Fix) -> OtherReading | None:
    """The other reading of an equation to show on its card, or None: nothing is waiting, there
    is no other reading, or it is the proposal's own LaTeX or does not convert (a button that
    would be refused is no choice). It is shown whatever the settings are now: it was stored with
    the decision. The other reading is stored with the proposal it was made against, so after an
    edit (which replaces the equation) or an Undo to another reading it is not shown."""
    equation = fix.equation
    if not fix.pending or equation is None or not equation.other_latex:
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
    source = equation.other_source
    if source is None:
        return None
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
        why=_why(source),
        chips=chips,
    )


def offered_other_latex(fix: Fix) -> set[str]:
    """The whole LaTeX each choice of the other reading would give: the reading itself and
    each chip. What `web.review` checks before it records an edit as such a choice."""
    other = other_reading_for(fix)
    if other is None:
        return set()
    return {
        other.latex,
        *(c.latex for g in (other.chips.groups if other.chips else []) for c in g.chips),
    }


def _whole_word(texts: list[str], reading: str, alt: str) -> tuple[str, str]:
    """The two readings with the rest of the word they stand in: a reader that doubts two
    letters marks only those ("ce", not "cœ"), which nobody can find in a table. As they are
    when they stand in no word of `texts`, or in different ones."""
    found = {
        (text[m.start() : at], text[at + len(reading) : m.end()])
        for text in texts
        for m in re.finditer(r"[^\W\d_]+", text)
        for at in range(m.start(), m.end())
        if text.startswith(reading, at) and at + len(reading) <= m.end()
    }
    if len(found) != 1 or not (reading.isalpha() and alt.isalpha()):
        return reading, alt
    before, after = found.pop()
    return before + reading + after, before + alt + after


@dataclass(frozen=True)
class DoubtNote:
    reading: str  # what the reader wrote
    alt: str  # ... and what else it may be ("" when it gave none)
    stands: bool  # what the student page has is `reading`
    read_again: bool = False  # a close-up has read the block since, and has other words

    def said(self) -> str:
        if self.read_again and self.alt:
            return f"This was first read as “{self.reading}” or “{self.alt}”"
        if self.alt:
            return f"“{self.reading}” may be “{self.alt}”"
        return f"“{self.reading}” is hard to read"


def _on_page(element: Element, fix: Fix | None) -> list[str]:
    """The words, or the LaTeX, that students get for a block."""
    if fix is not None and fix.equation is not None:
        return [fix.equation.latex]
    texts = [element.text, element.caption]
    if fix is not None and fix.table is not None:
        texts += [c.text for c in fix.table.grid.cells]
    if fix is not None and fix.figure is not None:
        texts += _figure_words(fix.figure)
    return [t for t in texts if t]


def _figure_words(figure: FigureFix) -> list[str | None]:
    grids = [g for g in (figure.data_table, *figure.more_tables) if g is not None]
    return [figure.alt, figure.long_description, *(c.text for g in grids for c in g.cells)]


def _read_again(fix: Fix | None) -> bool:
    """Has a close-up written other words for a figure than the reading its doubts come from?
    Which of the doubted places it changed is not known, so none is taken to stand."""
    figure = fix.figure if fix is not None else None
    before = figure.first_reading if figure is not None else None
    if figure is None or before is None:
        return False
    return _figure_words(figure) != _figure_words(before)


def _stands(reading: str, texts: list[str]) -> bool:
    """Is `reading` in `texts` as words of its own ("10" is not in "100", nor in "10.5")?"""
    whole = re.escape(" ".join(reading.split()))
    before = r"(?<![^\W_])(?<!\d[.,])" if reading[:1].isalnum() else ""
    after = r"(?![^\W_])(?![.,]\d)" if reading[-1:].isalnum() else ""
    return any(re.search(before + whole + after, " ".join(t.split())) for t in texts)


def doubts_of(
    element: Element | None, fix: Fix | None = None, chips: Chips | None = None
) -> list[DoubtNote]:
    """What the reader was unsure of in a block, for the review card, a formula's as it is read
    aloud, and letters with the word they stand in (`fix` has a table's words). Not a
    doubt whose other reading is one of the card's choices (`chips`). The student's page shows
    none of it (it is the reviewer's to look at, beside the block's picture)."""
    if element is None:
        return []
    symbols = element.kind is Kind.EQUATION
    choices = element.alternatives.symbols if chips and element.alternatives else []
    texts = _on_page(element, fix)
    again = _read_again(fix)
    found = []
    for doubt in element.doubts:
        if doubt.alt and any(
            doubt.reading in s.symbol and any(doubt.alt in o for o in s.options) for s in choices
        ):
            continue
        reading, alt = doubt.reading, doubt.alt
        # A figure's labels may hold a symbol; an equation's aside is about its printed number,
        # said in words.
        if (symbols and not doubt.aside) or "\\" in reading + alt:
            stands = any(reading in t for t in texts)
            reading, alt = say(reading) or reading, say(alt) or alt if alt else ""
        else:
            reading, alt = _whole_word(texts, reading, alt)
            stands = _stands(reading, texts)
        found.append(DoubtNote(reading, alt, stands and not again, again))
    return list(dict.fromkeys(found))


@dataclass(frozen=True)
class SharedDoubt:
    """The symbols that several places of a page are all unsure of, named for one question."""

    read: str  # "“Greek omega”", as the student page has them
    other: str  # "“the letter w”"
    many: bool  # more than one symbol


def shared_doubt(
    places: Iterable[tuple[Fix, Element | None]],
) -> SharedDoubt | None:
    """What the waiting `places` of one group ask (`triage.join_places`), or None when one of them
    asks about anything else."""
    pairs: list[tuple[str, str]] = []
    for fix, element in places:
        symbols = triage.doubted_symbols(fix, element)
        if symbols is None:
            return None
        pairs += sorted(symbols - set(pairs))
    if not pairs:
        return None
    read, other = [], []
    for symbol, option in pairs:
        named = reading_alternatives.symbol_of(symbol, option)
        read.append(f"“{_name(named, symbol)}”")
        other.append(f"“{_name(named, option)}”")
    return SharedDoubt(
        join_words(list(dict.fromkeys(read))),
        join_words(list(dict.fromkeys(other))),
        len(pairs) > 1,
    )


ASKED_CHARS = 40  # a longer reading is not put into the question


def one_doubt(chips: Chips | None, doubts: list[DoubtNote]) -> tuple[str, str] | None:
    """(the question, the words of the button that keeps the reading) for an item with exactly
    one doubt, so that the card asks about that and not about the whole item; None with none or
    several, with one too long for a heading, or when the student page does not have the
    reading (the button would then keep something else)."""
    groups = chips.groups if chips else []
    if len(groups) + len(doubts) != 1:
        return None
    which = ""
    if groups:
        read, others, which = groups[0].name, [c.name for c in groups[0].chips], groups[0].which
    elif not doubts[0].stands:
        return None
    else:
        read, others = doubts[0].reading, [doubts[0].alt] if doubts[0].alt else []
    if not read or any(len(words) > ASKED_CHARS for words in (read, *others)):
        return None
    either = " or ".join(f"“{o}”" for o in others)
    if which:
        question = f"Is {which}“{read}” right, or is it {either}?"
    elif others:
        question = f"Does the PDF have “{read}” or {either} here?"
    else:
        question = f"Is “{read}” what the PDF says?"
    return question, f"Keep “{read}”"


def slip_notes(element: Element | None, fix: Fix | None) -> list[Markup]:
    """The reader's notes of kind "slip" on a block and on the cells of its table, which the
    student's page does not show (`inline_text.STUDENT_NOTE_KINDS`): the reviewer reads them
    beside the block's picture and decides whether any of them is something to write. `fix` is
    the block's fix, if it has one (a block with none has no cells to look in). Each as HTML: a
    formula in it is maths."""
    notes = list(element.notes) if element is not None else []
    if fix is not None and fix.table is not None:
        notes += [n for cell in fix.table.grid.cells for n in cell.notes]
    return [Markup(figure_details.rich_text(n.text)) for n in notes if n.kind == "slip"]


def layer_notes(element: Element | None) -> list[str]:
    """The tool's own notes of kind "layer" on a block: the words it put back from the page's
    own text, and a number, sign or unit that differs from it. The student's page shows
    none of them (`inline_text.STUDENT_NOTE_KINDS`): the reviewer checks each against the
    picture."""
    return [n.text for n in element.notes if n.kind == "layer"] if element is not None else []

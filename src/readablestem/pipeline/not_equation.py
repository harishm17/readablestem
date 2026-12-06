"""A box the main model says is not an equation goes back to what the PDF has there.

Only the main model's verdict counts (a cheap model's "not an equation" is read again by the
main one, `equation_step._needs_escalation`; a verdict the main model could not confirm stays
a decision, `UNCONFIRMED_CODE`). The verdict is the trigger; what the PDF has under the box then
decides the route, by one rule (`is_prose`):

- typed characters that are prose: the box becomes words (`to_text`): a display equation a
  paragraph where it stands, one inside a line the words of the line it was cut from. Nobody
  has to decide it.
- no typed characters (a picture), or characters that are not prose (the typed labels of a
  drawing, a scatter of single letters, mostly symbols): a display box goes to the figure step
  (`as_figure`, called by `run._run_step`), which describes it as any other picture, with its
  characters in reach of the description. Turning them into a paragraph would read a drawing's
  labels aloud as running text, with no figure and no mark.
- where neither can be done (a table's cell, a box inside a line that has no prose, a mark gone
  from its line, a block of an image page) the fix keeps its decision.

`to_text` is the one function that puts words back. The review's "Not an equation" action
(`web.page_edits.not_an_equation`) calls the same one without the prose rule: a person chose it.
"""

from __future__ import annotations

import re
import unicodedata
from typing import Final

from readablestem.core.types import IMAGE_PAGE_REASON, Element, Fix, Kind, Status, inline_marker
from readablestem.pipeline.text_words import clean_text, remap_spans

REASON: Final = "not_equation"
# A check on the fix of a "not an equation" verdict only the cheap model gave, when the main
# model could not be asked again: the verdict does not count, a person decides.
UNCONFIRMED_CODE: Final = "not_equation_unconfirmed"

# Why a box cannot be put back as words.
NO_TEXT: Final = "no_text"
IN_TABLE: Final = "in_table"
NOT_WHERE: Final = "not_where"

# The one rule of what is prose (`is_prose`). Measured on the 15 stored boxes, 2026-12-05: what
# the main model called plain words had letters in runs of two or more (or was one letter or
# word alone) and no symbols; what it called a drawing's labels or a relation had a scatter of
# single letters, no letters at all, or a third of its characters were symbols. Words that are
# each one character (spaced single letters or symbols) are labels: no prose has that shape.
PROSE_MIN_WORD_LETTERS: Final = 0.6  # of its letters, in word-like runs (two or more in a row)
PROSE_MAX_SYMBOLS: Final = 0.2  # of its characters
PROSE_MIN_LINE: Final = 6  # characters per merged line, from three merged lines on
_MERGED_LINES = re.compile(r"^(\d+) lines merged$")
_MATH_ALPHANUMERIC = range(0x1D400, 0x1D800)  # the italic and bold letters of maths fonts

# What an element keeps when it stops being an equation: where it is, how it is drawn and its
# words. Everything the equation step and the equation checks put on it goes.
EQUATION_ONLY: Final = {
    "score": None,
    "reasons": [],
    "display": None,
    "parent_id": None,
    "equation_label": None,
    "regular_letters": None,
    "glyphs": None,
    "page_latex": None,
    "page_status": None,
    "witness_latex": None,
    "witness_status": None,
    "page_model": None,
    "witness_model": None,
    "alternatives": None,
}


class NotPossible(Exception):
    """The box cannot be put back as words: `code` is `NO_TEXT`, `IN_TABLE` or `NOT_WHERE`."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


def typed_words(element: Element) -> str:
    """The characters the PDF has under the box, as words ("" for a picture)."""
    return clean_text(element.text or "", preformatted=False)


def _letter(char: str) -> bool:
    return (
        char.isalpha()
        and ord(char) not in _MATH_ALPHANUMERIC
        and unicodedata.category(char) != "Lm"  # a modifier letter is an accent, not a letter
    )


def _symbol(char: str) -> bool:
    """A maths or drawing symbol: an operator, an arrow, a private-use or unassigned character,
    a letter of a maths font. Ordinary punctuation, digits and currency signs are not."""
    return ord(char) in _MATH_ALPHANUMERIC or unicodedata.category(char) in {
        "Sm",
        "So",
        "Sk",
        "Co",
        "Cn",
        "Cs",
        "Lm",
    }


def is_prose(element: Element) -> bool:
    """Are the typed characters under the box prose, words a student can hear as running text?
    Word-like letter runs (most of its letters in runs of two or more, counted inside each
    space-separated token, so neighbouring labels never join into a word: `F1 F2 m g θ` and
    `A B C AB BC` are a drawing's labels; a box of one run, a letter or a word, is one), not
    mostly symbols, not a row of single letters or symbols set apart by spaces (a drawing's
    labels: taking the spaces out would make them one word), and not a scatter of many short
    lines layout merged (`N lines merged`: from three on, at least `PROSE_MIN_LINE` characters
    a line). False for no characters at all. One rule, stated here:
    `settle` and `to_figure` both ask it."""
    words = typed_words(element).split()
    compact = "".join(words)
    if not compact:
        return False
    if len(words) >= 2 and all(len(w) == 1 for w in words):
        return False
    runs: list[int] = []
    for word in words:
        run = 0
        for char in word:
            if _letter(char):
                run += 1
            elif run:
                runs.append(run)
                run = 0
        if run:
            runs.append(run)
    letters = sum(runs)
    if not letters:
        return False
    word_letters = sum(r for r in runs if r >= 2 or len(runs) == 1)
    if word_letters / letters < PROSE_MIN_WORD_LETTERS:
        return False
    if sum(_symbol(c) for c in compact) / len(compact) > PROSE_MAX_SYMBOLS:
        return False
    lines = max(
        (int(m.group(1)) for r in element.reasons if (m := _MERGED_LINES.match(r))), default=1
    )
    return lines < 3 or len(compact) / lines >= PROSE_MIN_LINE


def to_text(elements: list[Element], element_id: str) -> tuple[list[Element], list[str]]:
    """The elements with this equation put back as words, and the ids of the elements that
    changed or went (the equation's own, and the paragraph it was cut from). Raises
    `NotPossible` with nothing changed: no characters under the box, a table's cell, or a line
    that is not there any more."""
    element = next((e for e in elements if e.id == element_id), None)
    if element is None or element.kind is not Kind.EQUATION:
        raise LookupError(element_id)
    glyphs = typed_words(element)
    if not glyphs:
        raise NotPossible(NO_TEXT)
    from readablestem.pipeline import table_math  # (it imports the steps: not at load)

    if table_math.tie_of(elements, element_id) is not None:
        raise NotPossible(IN_TABLE)
    inline = element.display == "inline"
    marker = inline_marker(element_id)
    parent = next((e for e in elements if e.id == element.parent_id), None) if inline else None
    if inline and (
        parent is None
        or parent.kind not in {Kind.PARAGRAPH, Kind.LIST_ITEM}
        or (parent.text or "").count(marker) != 1
    ):
        raise NotPossible(NOT_WHERE)
    if inline and parent is not None:
        old = parent.text or ""
        new = old.replace(marker, glyphs)
        update, _ = remap_spans(old, new, parent)
        changed = [
            e.model_copy(update={"text": new, **update}) if e.id == parent.id else e
            for e in elements
            if e.id != element_id
        ]
        return changed, [element_id, parent.id]
    words = f"{glyphs} {clean_text(element.equation_label or '', preformatted=False)}".strip()
    changed = [
        e.model_copy(update={"kind": Kind.PARAGRAPH, "text": words, **EQUATION_ONLY})
        if e.id == element_id
        else e
        for e in elements
    ]
    return changed, [element_id]


def to_figure(fix: Fix, element: Element, *, tied: bool) -> bool:
    """A confirmed "not an equation" for a display box that is not prose (no characters under it,
    or characters that are a drawing's labels, `is_prose`): the figure step describes it. (A box
    inside a line stays a decision: its mark is in the line. So does a table's cell, `tied`, and a
    block of a page read as an image: its crop's "not an equation" is the second reader
    disagreeing with the page reader, `image_page.rescued`.)"""
    return (
        confirmed(fix)
        and element.display != "inline"
        and not tied
        and IMAGE_PAGE_REASON not in element.reasons
        and not is_prose(element)
    )


def as_figure(element: Element) -> Element:
    """The same box as a figure, for the figure step."""
    return element.model_copy(update={"kind": Kind.FIGURE, **EQUATION_ONLY})


def confirmed(fix: Fix) -> bool:
    """The fix is a "not an equation" verdict the main model gave."""
    return (
        fix.kind is Kind.EQUATION
        and fix.status is Status.ABSTAINED
        and fix.reason == REASON
        and not any(c.code == UNCONFIRMED_CODE for c in fix.checks if not c.passed)
    )


def settle(
    elements: list[Element], fixes: dict[str, Fix]
) -> tuple[list[Element], dict[str, Fix], list[tuple[int, Fix]]]:
    """Every confirmed verdict whose box holds prose put back as words, its fix gone. Returns the
    elements, the fixes and the dropped fixes with their pages (their requests were paid for:
    the caller counts them). A box that cannot be put back (a table's cell, a line that is gone,
    characters that are not prose in a line) keeps its fix, and a person decides; a display box
    that is not prose is a figure by now (`to_figure`, `run._run_step`)."""
    dropped: list[tuple[int, Fix]] = []
    for fix in list(fixes.values()):
        if not confirmed(fix):
            continue
        at = next((e for e in elements if e.id == fix.element_id), None)
        page = at.page if at is not None else 0
        if at is not None and (IMAGE_PAGE_REASON in at.reasons or not is_prose(at)):
            continue  # (see `to_figure`)
        try:
            elements, _ = to_text(elements, fix.element_id)
        except (NotPossible, LookupError):
            continue
        dropped.append((page, fixes.pop(fix.element_id)))
    return elements, fixes, dropped

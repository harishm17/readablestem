"""A box the main model says is not an equation goes back to what the PDF has there.

Only the main model's verdict counts (a cheap model's "not an equation" is read again by the
main one, `equation_step._needs_escalation`; a verdict the main model could not confirm stays
a decision, `UNCONFIRMED_CODE`). What the PDF has under the box then decides:

- typed characters: the box becomes words (`to_text`): a display equation a paragraph where it
  stands, one inside a line the words of the line it was cut from. Nobody has to decide it.
- no typed characters (a picture): the figure step describes the box (`as_figure`, called by
  `run._run_step`), as any other picture is.

`to_text` is the one function for this. The review's "Not an equation" action
(`web.page_edits.not_an_equation`) calls the same one, so a person's click and the pipeline's
verdict give the same page.
"""

from __future__ import annotations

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


def is_picture(fix: Fix, element: Element, *, tied: bool) -> bool:
    """A confirmed "not an equation" for a display box with no characters under it: the figure
    step describes it. (A box inside a line stays a decision: its mark is in the line. So does
    a table's cell, `tied`, and a block of a page read as an image: its crop's "not an
    equation" is the second reader disagreeing with the page reader, `image_page.rescued`.)"""
    return (
        confirmed(fix)
        and element.display != "inline"
        and not tied
        and not typed_words(element)
        and IMAGE_PAGE_REASON not in element.reasons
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
    """Every confirmed verdict that has characters under its box put back as words, its fix
    gone. Returns the elements, the fixes and the dropped fixes with their pages (their
    requests were paid for: the caller counts them). A box that cannot be put back (a table's
    cell, a line that is gone) keeps its fix, and a person decides."""
    dropped: list[tuple[int, Fix]] = []
    for fix in list(fixes.values()):
        if not confirmed(fix):
            continue
        at = next((e for e in elements if e.id == fix.element_id), None)
        page = at.page if at is not None else 0
        if at is not None and IMAGE_PAGE_REASON in at.reasons:
            continue  # (see `is_picture`)
        try:
            elements, _ = to_text(elements, fix.element_id)
        except (NotPossible, LookupError):
            continue
        dropped.append((page, fixes.pop(fix.element_id)))
    return elements, fixes, dropped

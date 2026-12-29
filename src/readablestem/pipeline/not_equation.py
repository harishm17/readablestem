"""An equation that is not one goes back to the words the PDF has under its box.

`to_text` is the one function that puts words back: the review's "Not an equation" action
(`web.page_edits.not_an_equation`), a person's choice. A display equation becomes a paragraph where
it stands, one inside a line the words of the line it was cut from. The crop reader's own "not an
equation" asks a person and moves nothing (`equation_step`, `image_page.rescued`).
"""

from __future__ import annotations

from typing import Final

from readablestem.core.types import Element, Kind, inline_marker
from readablestem.pipeline.text_words import clean_text, remap_spans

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
    "ink_near": False,
    "page_latex": None,
    "page_status": None,
    "page_model": None,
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

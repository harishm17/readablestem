"""Words as they are stored: typed or read text cleaned the way the PDF's own text is, and a
span (a link, a colour, a raised run) moved to where its words are after the text changed.

One place for the review's text edits (`web.page_edits`) and for the pipeline's own change of
a box to words (`pipeline.not_equation`).
"""

from __future__ import annotations

import re
import unicodedata
from collections import Counter
from difflib import SequenceMatcher
from functools import cache
from typing import Any

from readablestem.core import inline
from readablestem.core.types import Element
from readablestem.pipeline import validate

# Characters a PDF or a pasted text can carry that mean nothing to a reader (controls,
# NUL: Postgres refuses it in JSON); newline and tab stay for program code.
CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f]")


def clean_text(typed: str, *, preformatted: bool) -> str:
    """Typed words as they are stored: controls and invisible format characters out. Whitespace
    collapsed to single spaces, as the PDF's text is; program code keeps its lines and
    indentation (trailing blanks off)."""
    text = CONTROL.sub("", typed.replace("\r\n", "\n").replace("\r", "\n"))
    if not preformatted:
        return validate.clean_alt(text)
    kept = "".join(c for c in text if unicodedata.category(c) != "Cf")
    return "\n".join(line.rstrip() for line in kept.split("\n")).strip("\n")


def _char_map(old: str, new: str) -> list[int | None]:
    """For each character of `old`, where it is in `new` when the two texts agree there."""
    mapping: list[int | None] = [None] * len(old)
    for tag, i1, i2, j1, _ in SequenceMatcher(None, old, new, autojunk=False).get_opcodes():
        if tag == "equal":
            for n in range(i2 - i1):
                mapping[i1 + n] = j1 + n
    return mapping


def _moved(mapping: list[int | None], start: int, end: int) -> tuple[int, int] | None:
    """A span [start, end) of the old text in the new one: only when every character of it
    is still there, side by side."""
    if not 0 <= start < end <= len(mapping):
        return None
    first, last = mapping[start], mapping[end - 1]
    if first is None or last is None or last - first != end - 1 - start:
        return None
    if any(mapping[i] != first + i - start for i in range(start, end)):
        return None
    return first, last + 1


def remap_spans(old: str, new: str, element: Element) -> tuple[dict[str, Any], Counter[str]]:
    """The element's spans (links, colour, raised and lowered runs, struck text and the
    transcriber's notes: `core.inline`) and glossary term, moved to where their words are in the
    new text. A span whose words were changed is dropped (it would cover other words). Returns
    (fields to update, how many spans were dropped, by kind: "link", "deleted", ...)."""
    # (made for the first span: a text without one is not compared)
    mapping = cache(lambda: _char_map(old, new))
    update, dropped = inline.moved(
        element, lambda start, end: _moved(mapping(), start, end), length=len(new)
    )
    if element.term_end is not None:
        # The glossary term stays a term only while its own words are unchanged; then the
        # definition may change freely.
        end = element.term_end
        update["term_end"] = end if new[:end] == old[:end] else None
    return update, dropped

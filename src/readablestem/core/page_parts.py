"""A text that goes on over page breaks, by page.

Such a text is one element on the page it starts on (`Element.page`, `last_page`), and
`Element.later_parts` says where the words of each further page begin. `piece` is a stretch of a
text as an element of its own, on the page its words are on; `around` cuts a text into what
stands before a page, on it and after it.
"""

from __future__ import annotations

from collections import Counter
from typing import Any

from readablestem.core import inline
from readablestem.core.types import BBox, Element, Kind, LaterPart


def _by_page(element: Element) -> list[tuple[int, int, int, BBox]]:
    """(page, start, stop, box) of each page's words, in order."""
    starts = [(element.page, 0, element.bbox)]
    starts += [(p.page, p.at, p.bbox) for p in element.later_parts]
    stops = [at for _, at, _ in starts[1:]] + [len(element.text or "")]
    return [(page, at, stop, box) for (page, at, box), stop in zip(starts, stops, strict=True)]


def piece(element: Element, start: int, stop: int) -> tuple[Element, Counter[str]]:
    """The words [start, stop) of `element` as an element, with the same id: its spans, and the
    page and box of the part it lies on. And how many spans were dropped, by kind."""
    update: dict[str, Any]
    update, dropped = inline.moved(
        element, lambda a, b: (a - start, b - start) if start <= a and b <= stop else None
    )
    if element.later_parts:
        mine = [
            (page, max(a, start) - start, box)
            for page, a, b, box in _by_page(element)
            if max(a, start) < min(b, stop)
        ]
        pages = {page for page, _, _ in mine}
        update |= {
            "page": mine[0][0],
            "bbox": mine[0][2],
            "last_page": mine[-1][0] if len(mine) > 1 else None,
            "later_parts": [LaterPart(page=p, at=at, bbox=box) for p, at, box in mine[1:]],
            "owned_glyphs": [g for g in element.owned_glyphs if g[0] in pages],
        }
    if element.term_end is not None and not (start == 0 and element.term_end < stop):
        update["term_end"] = None
    return element.model_copy(update={"text": (element.text or "")[start:stop], **update}), dropped


def around(element: Element, page: int) -> list[Element]:
    """`element` cut into its words before `page`, on it and after it, each with the element's
    own id; [] when it has no words on both sides of an edge of that page. What does not begin
    the text is a paragraph: the marker of a list item is printed with its first words."""
    found: list[Element] = []
    text = element.text or ""
    groups: dict[int, list[tuple[int, int]]] = {}
    for number, start, stop, _ in _by_page(element):
        groups.setdefault((number > page) - (number < page), []).append((start, stop))
    if len(groups) < 2 or 0 not in groups:
        return []
    for side in sorted(groups):
        start, stop = groups[side][0][0], groups[side][-1][1]
        words = text[start:stop]
        start, stop = stop - len(words.lstrip()), start + len(words.rstrip())
        if start >= stop:
            continue
        made, _ = piece(element, start, stop)
        if found:
            made = made.model_copy(
                update={
                    "kind": Kind.PARAGRAPH,
                    "list_marker": None,
                    "list_marker_bold": False,
                    "list_ordered": None,
                    "list_level": None,
                }
            )
        found.append(made)
    return found if len(found) > 1 else []

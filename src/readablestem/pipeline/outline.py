"""The PDF's own outline (its bookmarks) and what it says about the headings.

The page reader sees one page at a time, so a subsection that opens a page looks to it like a
section. The outline names the sections of the whole file, each with its depth and its page. `mark`
notes the depth on each heading that is an entry (`REASON_ENTRY`), and
`heading_series.level_outline` makes levels of the depths. Only an outline that agrees with the
pages is used, and it makes no line a heading.

`REASON_OUTLINE` and `REASON_OUTLINE_WEAK` are in older stored results only: they give a level, not
a depth (`pdf_pages.tagged_level`, `weak_level`).
"""

from __future__ import annotations

import logging
import re
import unicodedata
from collections import defaultdict
from collections.abc import Collection, Sequence

import pymupdf

from readablestem.core.types import INLINE_MARKER_RE, Element, Kind

log = logging.getLogger(__name__)

REASON_OUTLINE = "outline heading h"
REASON_OUTLINE_WEAK = "outline candidate h"
REASON_ENTRY = "outline depth "  # with the depth of the entry, 1 the highest

MIN_MATCH_SHARE = 0.6  # of the entries on the pages converted that must be a heading there
MAX_ENTRIES = 5000  # a hostile outline is not walked
MAX_TITLE_CHARS = 200
_OPENING_NUMBERS = re.compile(
    r"^\W*(?:(?:[^\W\d_]+\s+)?(?:\d+(?:\.\d+)*|[ivxlc]+|[a-z])(?!\w)\W*(?=\w))+"
)


def _depth(element: Element, prefix: str) -> int | None:
    for reason in element.reasons:
        if reason.startswith(prefix) and reason[len(prefix) :].isdigit():
            return int(reason[len(prefix) :])
    return None


def weak_level(element: Element) -> int | None:
    """The level of a weak outline promotion (`REASON_OUTLINE_WEAK`), else None."""
    return _depth(element, REASON_OUTLINE_WEAK)


def entry_depth(element: Element) -> int | None:
    """How deep in the outline this heading is, 1 the highest; None when it is no entry."""
    return _depth(element, REASON_ENTRY)


def read(pdf_bytes: bytes) -> list[tuple[int, str, int]]:
    """The outline as (depth, title, 0-based page); none when there is none or it is damaged."""
    try:
        with pymupdf.open(stream=pdf_bytes, filetype="pdf") as doc:
            entries = doc.get_toc(simple=True)[:MAX_ENTRIES]
        return [(int(depth), str(title), int(page) - 1) for depth, title, page in entries]
    except Exception as exc:  # the conversion goes on without it
        log.warning("the outline could not be read: %s", type(exc).__name__)
        return []


def _key(text: str) -> str:
    """The letters and digits of a title, without the number that opens it, alone or after one word:
    many outlines leave it out ("Forces" for "3.1 Forces" and for "Chapter 3 Forces"). Every such
    opening goes, in any case: "A Force" is "2.1 A FORCE", and "Case 1: Rest" "4.5 Case 1: Rest"."""
    folded = unicodedata.normalize("NFKC", INLINE_MARKER_RE.sub("", text)).casefold()
    key = "".join(c for c in _OPENING_NUMBERS.sub("", folded) if c.isalnum())
    return key.lstrip("0123456789") or key


def mark(
    elements: list[Element], entries: Sequence[tuple[int, str, int]], pages: Collection[int]
) -> list[Element]:
    """The elements with the outline's depth on each heading that is an entry on its page. The same
    list when the outline cannot be trusted or says nothing about levels: under `MIN_MATCH_SHARE` of
    the entries on `pages` are a heading there (another edition's outline, one entry for each page),
    or those that are have one depth."""
    wanted: defaultdict[tuple[int, str], list[int]] = defaultdict(list)
    for depth, title, page in entries:
        if page in pages and len(title) <= MAX_TITLE_CHARS and (key := _key(title)):
            wanted[page, key].append(depth)
    headings: defaultdict[tuple[int, str], list[Element]] = defaultdict(list)
    for e in sorted(elements, key=lambda e: e.order):
        if e.kind is Kind.HEADING:
            headings[e.page, _key(e.text or "")].append(e)
    found: list[tuple[int, Element]] = []
    for at, depths in wanted.items():
        # "5 Forces" and "5.1 Forces" on one page, and one heading: which of them, nothing says
        if len(headings[at]) >= len(depths) or len(set(depths)) == 1:
            found += zip(depths, headings[at], strict=False)
    asked = sum(map(len, wanted.values()))
    if len(found) < MIN_MATCH_SHARE * asked or len({depth for depth, _ in found}) < 2:
        return elements
    note = {e.id: f"{REASON_ENTRY}{depth}" for depth, e in found}
    return [
        e.model_copy(update={"reasons": [*e.reasons, note[e.id]]}) if e.id in note else e
        for e in elements
    ]

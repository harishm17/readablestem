"""Which element owns which printed character (docs/layout.md "Glyph ownership").

A glyph is one inked character of a page's text layer, numbered per page by
`rows.number_glyphs`; `_Char.gid` carries the number through layout. Every element says which
glyphs it holds (`Element.owned_glyphs`, as ranges), and every glyph no element holds is on the
page's record with the reason layout let go of it (`PageGlyphs`). This module holds the two
small things the steps share: the ledger a page's drops are written in, and the ranges.
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Protocol

from readablestem.core.types import GLYPH_REASONS, Element, GlyphRange, PageGlyphs


def runs(ids: Iterable[int]) -> list[tuple[int, int]]:
    """Sorted, merged `(first, stop)` ranges of the glyph ids in `ids` (a range holds the ids
    from `first` up to, not including, `stop`; an id of -1 is no glyph and is skipped)."""
    out: list[tuple[int, int]] = []
    for gid in sorted({i for i in ids if i >= 0}):
        if out and out[-1][1] == gid:
            out[-1] = (out[-1][0], gid + 1)
        else:
            out.append((gid, gid + 1))
    return out


def union(*groups: Iterable[GlyphRange]) -> list[GlyphRange]:
    """The ranges of several elements as one element's: the formula a step makes of two
    equations holds the glyphs of both."""
    by_page: dict[int, set[int]] = {}
    for group in groups:
        for page, first, stop in group:
            by_page.setdefault(page, set()).update(range(first, stop))
    return held(by_page)


def held(by_page: dict[int, set[int]]) -> list[GlyphRange]:
    """The ranges an element holds, with the page of each, in page then id order."""
    return [
        (page, first, stop) for page, ids in sorted(by_page.items()) for first, stop in runs(ids)
    ]


class PageLedger:
    """What layout let go of on one page, written where it does: the number of glyphs the page
    has and, for each reason (`GLYPH_REASONS`), the ids of the glyphs dropped for it. A glyph is
    dropped for one reason (`drop` keeps that rule); the later account reads the record against
    the elements' ranges."""

    __slots__ = ("lost", "total")

    def __init__(self, total: int = 0) -> None:
        self.total = total
        self.lost: dict[str, set[int]] = {}

    def drop(self, reason: str, ids: Iterable[int]) -> None:
        """Record `ids` as dropped for `reason`, except those that already have a reason: the
        first reason stands. That is the right order for every caller: the reasons layout
        gives while it reads a page (`hidden`, `covered`, then what the page's steps drop) say
        what a glyph is, and those the account gives last (`deck_step`, `image_page`, `page_kept`
        and `page_failed` in `close`) say only that the page or step as a whole was not read;
        a glyph never has the first kind and then needs the second to replace it."""
        if reason not in GLYPH_REASONS:
            raise ValueError(f"not a reason a glyph is dropped for: {reason}")
        found = {i for i in ids if i >= 0}.difference(*self.lost.values())
        if found:
            self.lost.setdefault(reason, set()).update(found)

    def record(self, page: int) -> PageGlyphs:
        return PageGlyphs(
            page=page,
            glyphs=self.total,
            left_out={r: runs(ids) for r, ids in sorted(self.lost.items()) if ids},
        )


# Reasons whose glyphs an element may claim back later: a row dropped as furniture that a figure
# takes as its label. The glyphs of the other reasons stay in rows no element is made from, or
# are taken out of the element that has their row (`elements._page_elements`).
RECLAIMED = ("furniture", "figure_text")


def settle(ledgers: dict[int, PageLedger], elements: Iterable[Element]) -> None:
    """Take from each page's ledger the glyphs an element holds after all (`RECLAIMED`): a row
    dropped as furniture that a figure claimed back as its label is the figure's, not left
    out."""
    taken: dict[int, set[int]] = {}
    for element in elements:
        for page, first, stop in element.owned_glyphs:
            taken.setdefault(page, set()).update(range(first, stop))
    for page, ledger in ledgers.items():
        mine = taken.get(page)
        if mine:
            for reason in RECLAIMED:
                if reason in ledger.lost:
                    ledger.lost[reason].difference_update(mine)


def close(
    ledgers: dict[int, PageLedger], elements: Iterable[Element], unread: dict[int, str]
) -> None:
    """The last of a page's account, once its elements are final. A page layout did not read for
    text (`unread`: page -> why, "page_kept" or "page_failed") has no element: every glyph not
    already on its record is left out for that reason."""
    held: dict[int, set[int]] = {}
    for element in elements:
        for page, first, stop in element.owned_glyphs:
            held.setdefault(page, set()).update(range(first, stop))
    for page, reason in unread.items():
        ledger = ledgers.get(page)
        if ledger is None:
            continue
        done = held.get(page, set())
        ledger.drop(reason, (g for g in range(ledger.total) if g not in done))


class Glyphed(Protocol):
    """A character that may carry the number of the glyph it was read from (`_Char.gid`, -1
    for a character layout made)."""

    @property
    def gid(self) -> int: ...


def hold(by_page: dict[int, set[int]], page: int, chars: Iterable[Glyphed]) -> None:
    """Add the glyphs of `chars` (layout's `_Char`s on `page`) to `by_page`; a character layout
    made has no id and holds nothing."""
    ids = {c.gid for c in chars if c.gid >= 0}
    if ids:
        by_page.setdefault(page, set()).update(ids)


def release(by_page: dict[int, set[int]], page: int, chars: Iterable[Glyphed]) -> None:
    """Take the glyphs of `chars` off what `page` holds in `by_page`: an inline equation's own
    glyphs are not also the paragraph's."""
    if page in by_page:
        by_page[page].difference_update(c.gid for c in chars)

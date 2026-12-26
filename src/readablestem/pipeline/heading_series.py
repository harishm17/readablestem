"""Numbered headings of one series ("Problem #1", "Problem #2"; "II. Methods", "III. Results").

A series names parts of a file, never the file, so its first heading is not the title
(`of_one_series`, for `assemble.title_plan`). And its headings are siblings, so they have one level
in the whole file (`level_series`, for `heading_step`): the page reader sees one page at a time, and
a page that opens with "Problem #5" has nothing on it that says the problem is not the page's title.
"""

from __future__ import annotations

import re
from collections import Counter, defaultdict
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass

from readablestem.core.types import INLINE_MARKER_RE, Element
from readablestem.pipeline.layout import page_read_level

_NUMBERED = re.compile(
    r"\W*(?P<name>(?:[^\W\d_]+(?:[\s-]+|(?=[#♯№]))){0,6})"
    r"(?:(?:[#♯№]\s*)?(?P<digit>\d+(?:[.-]\d+)*)"
    r"|(?P<roman>[IVXLC]+)(?=[.:)]|$)|(?P<letter>[A-Z])(?=[.:)]|$)|\((?P<part>[ivxlc]+|[a-z])\))"
    r"(?!\w)"
)


@dataclass(frozen=True)
class _Numbered:
    name: str
    kinds: frozenset[str]  # "C." is a Roman numeral and a letter
    number: str

    @property
    def depth(self) -> int:
        """How many numbers: 1 for "3", 2 for "3.1" and "3-1"."""
        return len(re.split(r"[.-]", self.number))


def _read(heading: str) -> _Numbered | None:
    found = _NUMBERED.match(INLINE_MARKER_RE.sub(" ", heading))
    if found is None:
        return None
    name, kind = found["name"].casefold().strip(" -"), found.lastgroup or ""
    if not name and re.fullmatch(r"(?:19|20)\d\d", found[kind]):
        return None  # a year alone numbers nothing
    kinds = {kind, "letter"} if kind == "roman" and len(found[kind]) == 1 else {kind}
    return _Numbered(name, frozenset(kinds), found[kind])


def of_one_series(text: str, others: Iterable[str]) -> bool:
    """Is a numbered heading one of a series: does another heading start with the same words and
    another number ("Problem 156." of the problems, "Case (i)" of the cases)?"""
    mine = _read(text)
    return mine is not None and any(
        mine.name == other.name and mine.kinds & other.kinds and mine.number != other.number
        for other in map(_read, others)
        if other is not None
    )


def level_series(headings: Sequence[Element], levels: Mapping[str, int]) -> dict[str, int]:
    """The levels with every series at one level: the one most of its headings have, the deeper
    of two as common (a page's first heading is often read as its title), and below the series it
    divides ("Problem 3-1" under "Problem 3"). Only a level the page reader gave is changed, and
    what stands under that heading on its page moves with it. `headings` are in reading order."""
    read = {h.id: found for h in headings if (found := _read(h.text or ""))}
    romans = {n.name for n in read.values() if n.kinds == {"roman"}}
    series: defaultdict[tuple[str, str, int], list[str]] = defaultdict(list)
    for heading_id, n in read.items():
        kind = "roman" if "roman" in n.kinds and n.name in romans else min(n.kinds)
        series[n.name, kind, n.depth].append(heading_id)
    level_of: dict[str, int] = {}
    settled: dict[tuple[str, str, int], int] = {}
    for key, ids in sorted(series.items()):  # a series before the ones that divide it
        if len({read[i].number for i in ids}) < 2:
            continue
        counts = Counter(levels[i] for i in ids)
        above = settled.get((key[0], key[1], key[2] - 1), 0)
        settled[key] = max(above + 1, max((n, level) for level, n in counts.items())[1])
        level_of.update(dict.fromkeys(ids, settled[key]))
    out = dict(levels)
    page, base, shift = None, 0, 0  # the last heading of a series on this page, and its move
    for h in headings:
        if page_read_level(h) is None:
            page = None
            continue
        level = levels[h.id]
        if h.id in level_of:
            page, base, shift = h.page, level, level_of[h.id] - level
        elif h.page != page or level <= base:
            page = None
            continue
        out[h.id] = max(1, min(6, level + shift))
    return out

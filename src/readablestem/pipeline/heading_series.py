"""Numbered headings of one series ("Problem #1", "Problem #2"; "II. Methods", "III. Results").

A series names parts of a file, never the file, so its first heading is not the title
(`of_one_series`, for `assemble.title_plan`). And its headings are siblings, so they have one level
(`level_series`, for `heading_step`): the page reader sees one page at a time, and a page that opens
with "Problem #5" has nothing on it that says the problem is not the page's title. Within a page the
reader saw which heading stands under which, so a series all on one page is left as it was read.

Headings that share a name are one series in the whole file. Numbers with no name ("2. Methods")
are one list only while they run on: the steps of a procedure, or the exercises of the next chapter,
start at 1 again and are a list of their own.
"""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace

from readablestem.core.types import INLINE_MARKER_RE, Element
from readablestem.pipeline.layout import page_read_level

_NUMBERED = re.compile(
    r"\W*(?P<name>(?:[^\W\d_]+(?:[\s-]+|(?=[#♯№]))){0,6})"
    r"(?:(?:[#♯№]\s*)?(?P<digit>\d+(?:[.-]\d+)*)"
    r"|(?P<roman>[IVXLC]+)(?=[.:)]|$)|(?P<letter>[A-Z])(?=[.:)]|$)|\((?P<part>[ivxlc]+|[a-z])\))"
    r"(?!\w)"
)


_ROMAN = {"i": 1, "v": 5, "x": 10, "l": 50, "c": 100}


@dataclass(frozen=True)
class _Numbered:
    name: str
    number: str
    places: Mapping[str, int]  # by kind of number; "C." is the third letter and a Roman hundred

    @property
    def parent(self) -> str:
        """The number it divides: "3" for "3.1" and "3-1", none for "3"."""
        return self.number[: len(self.number) - len(re.split(r"[.-]", self.number)[-1])][:-1]

    @property
    def depth(self) -> int:
        """How many numbers: 1 for "3", 2 for "3.1" and "3-1"."""
        return len(re.split(r"[.-]", self.number))


@dataclass
class _List:
    """Numbered headings with no name that run on: their ids, and the last one's place."""

    ids: list[str] = field(default_factory=list)
    places: Mapping[str, int] = field(default_factory=dict)

    def next(self, n: _Numbered) -> dict[str, int]:
        return {k: at for k, at in n.places.items() if self.places.get(k) == at - 1}


def _read(heading: str) -> _Numbered | None:
    found = _NUMBERED.match(INLINE_MARKER_RE.sub(" ", heading))
    if found is None:
        return None
    name, kind = found["name"].casefold().strip(" -"), found.lastgroup or ""
    number = found[kind]
    if not name and re.fullmatch(r"(?:19|20)\d\d", number):
        return None  # a year alone numbers nothing
    if kind == "digit":
        return _Numbered(name, number, {"digit": int(re.split(r"[.-]", number)[-1])})
    places: dict[str, int] = {}
    mark = "(" if kind == "part" else ""
    if len(number) == 1:
        places[f"{mark}letter"] = ord(number)
    if kind != "letter" and not set(number.lower()) - set(_ROMAN):
        values = [_ROMAN[sign] for sign in number.lower()]
        after = [*values[1:], 0]
        places[f"{mark}roman"] = sum(-a if a < b else a for a, b in zip(values, after, strict=True))
    return _Numbered(name, number, places)


def of_one_series(text: str, others: Iterable[str]) -> bool:
    """Is a numbered heading one of a series: does another heading start with the same words and
    another number ("Problem 156." of the problems, "Case (i)" of the cases)?"""
    mine = _read(text)
    return mine is not None and any(
        mine.name == other.name
        and mine.places.keys() & other.places.keys()
        and mine.number != other.number
        for other in map(_read, others)
        if other is not None
    )


def _numbered(headings: Sequence[Element]) -> dict[str, _Numbered]:
    """What each numbered heading says, by id. "Week 3-4" is a range, so number 3, unless the file
    has a "Week 3" that it divides or a "Week 3-5" beside it."""
    read = {h.id: found for h in headings if (found := _read(h.text or ""))}
    held = {(n.name, n.number) for n in read.values()}
    beside = Counter((name, number.split("-")[0]) for name, number in held if "-" in number)

    def meant(n: _Numbered) -> _Numbered:
        first = n.number.split("-")[0]
        if not re.fullmatch(r"\d+-\d+", n.number) or (n.name, first) in held:
            return n
        if beside[n.name, first] > 1:
            return n
        return replace(n, number=first, places={"digit": int(first)})

    return {i: meant(n) for i, n in read.items()}


def _lists(
    headings: Sequence[Element], read: Mapping[str, _Numbered], levels: Mapping[str, int]
) -> list[list[str]]:
    """The ids of each series, the one that begins first before the ones within it."""
    alone = {(n.name, next(iter(n.places))) for n in read.values() if len(n.places) == 1}
    named: dict[tuple[str, str, int], list[str]] = {}
    ran: list[_List] = []
    running: list[_List] = []  # the lists that may still go on, the innermost last
    for h in headings:
        if (n := read.get(h.id)) is None:
            continue
        if n.name or n.depth > 1:
            kind = next((k for k in n.places if (n.name, k) in alone), min(n.places))
            named.setdefault((n.name, kind, n.depth), []).append(h.id)
            continue
        fits = [at for at, one in enumerate(running) if one.next(n)]
        if fits:  # the list at the level nearest to the one read, the innermost of two as near
            at = min(fits, key=lambda at: (abs(levels[running[at].ids[-1]] - levels[h.id]), -at))
            del running[at + 1 :]
            running[at].places = running[at].next(n)
        else:
            running = [one for one in running if levels[one.ids[-1]] < levels[h.id]]
            running.append(_List(places=n.places))
            ran.append(running[-1])
        running[-1].ids.append(h.id)
    order = {h.id: at for at, h in enumerate(headings)}
    return sorted([*named.values(), *(one.ids for one in ran)], key=lambda ids: order[ids[0]])


def level_series(headings: Sequence[Element], levels: Mapping[str, int]) -> dict[str, int]:
    """The levels with every series at one level: the one most of its headings have, the deeper
    of two as common (a page's first heading is often read as its title), and below the series it
    divides ("Problem 3-1" under "Problem 3"). Only a level the page reader gave is changed, and
    what stands under that heading on its page moves with it, before the series it holds are
    looked at. `headings` are in reading order."""
    read = _numbered(headings)
    page_of = {h.id: h.page for h in headings}
    out = dict(levels)
    placed: set[str] = set()
    for ids in _lists(headings, read, levels):
        if len({read[i].number for i in ids}) < 2 or len({page_of[i] for i in ids}) < 2:
            continue
        divided = {(read[i].name, read[i].parent) for i in ids}
        above = [out[i] for i, n in read.items() if (n.name, n.number) in divided]
        counts = Counter(out[i] for i in ids)
        usual = max((n, level) for level, n in counts.items())[1]
        out = _moved(headings, out, ids, max(usual, min(above, default=0) + 1), placed)
        placed.update(ids)
    return out


def _moved(
    headings: Sequence[Element],
    levels: Mapping[str, int],
    ids: Collection[str],
    to: int,
    placed: Collection[str],
) -> dict[str, int]:
    """The levels with the headings `ids` at level `to`, each with what stands under it on its
    page, up to a heading that has its place (`placed`)."""
    out = dict(levels)
    page, base, shift = None, 0, 0  # the last of `ids` on this page, and its move
    for h in headings:
        level = levels[h.id]
        if page_read_level(h) is None:
            page = None
        elif h.id in ids:
            page, base, shift = h.page, level, to - level
            out[h.id] = min(6, to)
        elif h.page == page and level > base and h.id not in placed:
            out[h.id] = max(1, min(6, level + shift))
        else:
            page = None
    return out

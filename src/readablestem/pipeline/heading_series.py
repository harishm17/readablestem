"""Numbered headings of one series ("Problem #1", "Problem #2"; "II. Methods", "III. Results").

A series names parts of a file, never the file, so its first heading is not the title
(`of_one_series`, for `assemble.title_plan`). And its headings are siblings, so they have one level
(`level_series`, for `heading_step`): the page reader sees one page at a time, and a page that opens
with "Problem #5" has nothing on it that says the problem is not the page's title. Within a page the
reader saw which heading stands under which, so a series all on one page is left as it was read.

Headings that share a name are one series until a number comes again. Numbers with no name
("2. Methods") are one list only while they run on. The steps of the next procedure, or the
exercises of the next chapter, start at 1 again and are a series of their own.

Before that, the headings that the PDF's own outline names, numbered or not, get the levels it
states (`level_outline`), and no series moves them.
"""

from __future__ import annotations

import re
from collections import Counter, defaultdict
from collections.abc import Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from itertools import combinations

from readablestem.core.types import INLINE_MARKER_RE, Element
from readablestem.pipeline.outline import entry_depth
from readablestem.pipeline.pdf_pages import page_read_level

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
    """The ids of each series, the one that begins first before the ones within it. A number that
    comes again ("Step 1" of the next experiment) starts a series of its own; the last one said
    again ("Problem 3 (continued)") does not."""
    alone = {(n.name, next(iter(n.places))) for n in read.values() if len(n.places) == 1}
    named: dict[tuple[str, str, int], list[str]] = {}
    numbers: dict[tuple[str, str, int], set[str]] = {}  # those in each of `named`
    found: list[list[str]] = []
    running: list[_List] = []  # the lists that may still go on, the innermost last
    for h in headings:
        if (n := read.get(h.id)) is None:
            continue
        if n.name or n.depth > 1:
            kind = next((k for k in n.places if (n.name, k) in alone), min(n.places))
            key = (n.name, kind, n.depth)
            ids = named.get(key, [])
            if not ids or (n.number in numbers[key] and n.number != read[ids[-1]].number):
                ids = named[key] = []
                numbers[key] = set()
                found.append(ids)
            ids.append(h.id)
            numbers[key].add(n.number)
            continue
        fits = [at for at, one in enumerate(running) if one.next(n)]
        if fits:  # the list at the level nearest to the one read, the innermost of two as near
            at = min(fits, key=lambda at: (abs(levels[running[at].ids[-1]] - levels[h.id]), -at))
            del running[at + 1 :]
            running[at].places = running[at].next(n)
        else:
            running = [one for one in running if levels[one.ids[-1]] < levels[h.id]]
            running.append(_List(places=n.places))
            found.append(running[-1].ids)
        running[-1].ids.append(h.id)
    return found


def level_outline(
    headings: Sequence[Element], levels: Mapping[str, int]
) -> tuple[dict[str, int], set[str]]:
    """The levels with the PDF's outline followed, and the ids of the headings it places
    (`outline.mark`). Its highest entries get the level most of them were read at, of those whose
    own page shows a heading they stand under where there are any (the deeper of two as common), and
    each deeper entry that much below. A heading that is no entry moves as the entry before it on
    its page does, else as the first one after it there, else as the last one before its page,
    unless it was read above that entry: a chapter that the outline names in other words stays above
    its sections. The levels stay as they were, with no ids, where the PDF's tags give a level,
    or where most pairs of entries on one page were read in another order than the outline's: there
    the reader saw which stands under which. `headings` are in reading order."""
    depth = {h.id: at for h in headings if (at := entry_depth(h)) is not None}
    if len(set(depth.values())) < 2 or any(page_read_level(h) is None for h in headings):
        return dict(levels), set()
    on_page: defaultdict[int, list[str]] = defaultdict(list)
    for h in headings:
        if h.id in depth:
            on_page[h.page].append(h.id)

    def order(of: Mapping[str, int], a: str, b: str) -> int:
        return (of[a] > of[b]) - (of[a] < of[b])

    pairs = [pair for ids in on_page.values() for pair in combinations(ids, 2)]
    if 2 * sum(order(depth, *pair) != order(levels, *pair) for pair in pairs) > len(pairs):
        return dict(levels), set()
    highest = min(depth.values())
    sections = {i: levels[i] for i, at in depth.items() if at == highest}
    place = {h.id: n for n, h in enumerate(headings)}
    counts = Counter(levels[i] for i in _under(headings, place, levels, sections) or sections)
    top = max((n, level) for level, n in counts.items())[1]
    to = {i: min(6, top + at - highest) for i, at in depth.items()}
    out: dict[str, int] = {}
    last: Element | None = None  # the entry before this heading, on any page
    for h in headings:
        if h.id in to:
            out[h.id], last = to[h.id], h
            continue
        level = levels[h.id]
        beside = last.id if last is not None else None
        if (last is None or last.page != h.page) and h.page in on_page:
            beside = on_page[h.page][0]
        if beside is not None and level >= levels[beside]:
            level += to[beside] - levels[beside]
        out[h.id] = max(1, min(6, level))
    return out, set(to)


def level_series(
    headings: Sequence[Element], levels: Mapping[str, int], outlined: Collection[str] = ()
) -> dict[str, int]:
    """The levels with every series at one level: the one most of its headings have, of those whose
    own page shows a heading they stand under where there are any (a page's first heading is often
    read as its title), the deeper of two as common; and below the heading the series divides
    ("Problem 3-1" under "Problem 3"). A heading that would then stand under another one than its
    page shows keeps the level it was read at. Only a level the page reader gave is changed, and
    what stands under that heading on its page moves with it, before the series it holds are
    looked at. A series that starts again after a new heading, on pages that show nothing above it
    ("Step 1" of "Experiment B"), goes as deep as the series of that name before it; not where its
    headings hold others and those before held none ("Week 1" of a schedule and week 1 itself).
    Those `level_outline` placed (`outlined`) stay. `headings` are in reading order."""
    read = _numbered(headings)
    page_of = {h.id: h.page for h in headings}
    place = {h.id: n for n, h in enumerate(headings)}
    out = dict(levels)
    placed: set[str] = set()
    last: dict[tuple[str, int], tuple[int, list[str]]] = {}  # each name's last series, its level

    def hold(ids: Sequence[str]) -> bool:
        after = ((i, h) for i in ids for h in headings[place[i] + 1 : place[i] + 2])
        return any(h.page == page_of[i] and out[h.id] > out[i] for i, h in after)

    for ids in _lists(headings, read, levels):
        under = _under(headings, place, out, {i: out[i] for i in ids})
        counts = Counter(out[i] for i in under or ids)
        usual = max((n, level) for level, n in counts.items())[1]
        again = False
        if name := read[ids[0]].name:
            level, earlier = last.get((name, read[ids[0]].depth), (0, ids))
            between = headings[place[earlier[-1]] + 1 : place[ids[0]]]
            again = (
                any(usual < out[h.id] < level for h in between)
                and not under
                and (hold(earlier) or not hold(ids))
            )
            usual = level if again else usual
            last[name, read[ids[0]].depth] = (usual, ids)
        alone = len({read[i].number for i in ids}) < 2 or len({page_of[i] for i in ids}) < 2
        if alone and not again:
            continue
        divided = _divided(headings, place, out, ids, read, usual)
        to = max(usual, min((out[i] for i in divided), default=0) + 1)
        then = _under(headings, place, out, dict.fromkeys(ids, to))
        moving = [i for i in ids if i not in under or then.get(i) in {under[i], *divided}]
        _move(headings, place, out, dict.fromkeys(moving, to), placed, outlined)
        placed.update(ids)
    return out


def _under(
    headings: Sequence[Element],
    place: Mapping[str, int],
    levels: Mapping[str, int],
    at: Mapping[str, int],
) -> dict[str, str]:
    """The heading that each of `at`, at the level it names, stands under on its page, the others
    of `at` left out; no entry for one that stands under none. `place`: where each heading is in
    `headings`."""
    out: dict[str, str] = {}
    for i, level in at.items():
        for n in range(place[i] - 1, -1, -1):
            above = headings[n]
            if above.page != headings[place[i]].page:
                break
            if levels[above.id] < level and above.id not in at:
                out[i] = above.id
                break
    return out


def _divided(
    headings: Sequence[Element],
    place: Mapping[str, int],
    levels: Mapping[str, int],
    ids: Sequence[str],
    read: Mapping[str, _Numbered],
    usual: int,
) -> set[str]:
    """The headings that `ids` divide: "3" before "3.1", in whose part of the file "3.1" is, and
    no deeper than the series (the third of a list of steps is no section 3). A series read at
    level 1, each heading as its page's title, says nothing of what is above it. A heading whose
    own page shows it within the series ("2." of the exercises of 2.1), or shows one of the series
    after it and not below it, is not one the series divides."""
    wanted = {i: (read[i].name, read[i].parent) for i in ids}
    if not any(parent for _, parent in wanted.values()):
        return set()
    on_page: defaultdict[int, list[str]] = defaultdict(list)
    for i in ids:
        on_page[headings[place[i]].page].append(i)

    def apart(above: Element) -> bool:
        return any(
            levels[i] < levels[above.id] + (place[i] > place[above.id])
            for i in on_page.get(above.page, ())
        )

    out: set[str] = set()
    top = usual if usual > 1 else 6
    parts: list[Element] = []  # the headings whose part of the file this place is in
    held: defaultdict[tuple[str, str], list[Element]] = defaultdict(list)  # those, by number
    for h in headings[: place[ids[-1]] + 1]:
        if h.id in wanted:
            found = (e for e in held[wanted[h.id]] if levels[e.id] <= top and not apart(e))
            if (first := next(found, None)) is not None:
                out.add(first.id)
            continue
        while parts and levels[parts[-1].id] > levels[h.id]:
            ended = parts.pop()
            if (said := read.get(ended.id)) is not None:
                held[said.name, said.number].pop()
        parts.append(h)
        if (said := read.get(h.id)) is not None:
            held[said.name, said.number].append(h)
    return out


def _move(
    headings: Sequence[Element],
    place: Mapping[str, int],
    levels: dict[str, int],
    to: Mapping[str, int],
    placed: Collection[str],
    outlined: Collection[str],
) -> None:
    """Puts each heading of `to` at the level it names in `levels`, with what stands under it on
    its page, up to a heading that has its place (`placed`). One whose level the PDF states, in its
    tags or its outline (`outlined`), does not move."""

    def stated(h: Element) -> bool:
        return h.id in outlined or page_read_level(h) is None

    for i in to:
        first = headings[place[i]]
        if stated(first):
            continue
        base, shift = levels[i], to[i] - levels[i]
        levels[i] = min(6, to[i])
        for n in range(place[i] + 1, len(headings)):
            h = headings[n]
            if h.page != first.page or h.id in to or h.id in placed or stated(h):
                break
            if levels[h.id] <= base:
                break
            levels[h.id] = max(1, min(6, levels[h.id] + shift))

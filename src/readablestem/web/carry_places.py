"""Which equation of a new conversion of the same file is which, for those that have no picture.

A page that is read whole has no crop for the equations inside its lines, so `carry.fingerprint`
has nothing to compare for them. In the same file they are known by where they stand and what was
read there: the page and the box, the words of the block around them, their number in that block,
and the LaTeX the tool read (not what a person made of it). All of it has to be the same, and on
both sides only one equation may have it: two that cannot be told apart are not matched, because
a decision on the wrong equation is worse than one more question.

An equation in the same place with another reading is a changed item (`Matched.replaced`): it does
not get the decision, and `carry.carry_decisions` asks about it again.

Only for a job converted again and for the same file uploaded again. In a revised file the same
place says nothing about what stands there.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Callable, Hashable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from readablestem.core.types import INLINE_MARKER_RE, DocumentResult, Element, Fix, Kind, Status
from readablestem.web import carry, carry_edits
from readablestem.web.review import STRUCTURE_KEY

# (id, the snapshot before, the snapshot after) of a `ReviewEdit`.
Change = tuple[str, dict[str, Any] | None, dict[str, Any] | None]


@dataclass
class Matched:
    """`old` and `new` are the crops of both sides, with one made-up digest for the two sides of
    each matched pair, so that every rule that compares pictures finds them the same. `replaced`:
    the new equation in the place of an earlier one that was read otherwise, by the earlier id."""

    old: dict[str, carry.Crop]
    new: dict[str, carry.Crop]
    replaced: dict[str, str] = field(default_factory=dict)


@dataclass(frozen=True)
class _Place:
    page: int
    box: tuple[float, ...]
    words: str  # of the block, without its equations
    number: int  # among the equations of the block
    reading: str | None  # None: not known, a person changed it and nothing says what it was


def _spaced(text: str) -> str:
    return " ".join(text.split())


def _latex(snapshot: Mapping[str, Any] | None) -> str | None:
    equation = (snapshot or {}).get("equation")
    return equation.get("latex") if isinstance(equation, dict) else None


def decided_without_picture(result: DocumentResult, crops: Mapping[str, carry.Crop]) -> list[Fix]:
    """The fixes a person decided on equations with no picture, on the pages left out too."""
    fixes = [*result.fixes, *(f for page in result.omitted for f in page.fixes)]
    fixes += [f for block in result.left_out_blocks for f in block.fixes]
    return [
        f
        for f in fixes
        if f.kind is Kind.EQUATION and carry._decided(f) and not crops.get(f.element_id)
    ]


def tool_readings(fixes: Sequence[Fix], latest_first: Iterable[Change]) -> dict[str, str | None]:
    """What the tool had read for each decided equation: walked back from its LaTeX as it stands
    through its review edits. None when a person changed it and no edit leads to what it says."""
    now: dict[str, str | None] = {
        f.element_id: f.equation.latex for f in fixes if f.equation is not None
    }
    known = {f.element_id for f in fixes if f.status is Status.ACCEPTED and not f.by_hand}
    for element_id, before, after in latest_first:
        if (latex := _latex(after)) is not None and latex == now.get(element_id):
            now[element_id] = _latex(before)
            known.add(element_id)
    return {f.element_id: now.get(f.element_id) if f.element_id in known else None for f in fixes}


def _blocks(result: DocumentResult, rows: Sequence[carry_edits.EditRow]) -> dict[str, str]:
    """The text of each block with equations in it, as the tool left it: before a person changed
    its words or split it."""
    mine: defaultdict[str, list[carry_edits.EditRow]] = defaultdict(list)
    for row in rows:
        mine[row.element_id].append(row)

    def was(element: Element) -> str:
        origin = carry_edits.origin_of(element, mine[element.id]) if element.id in mine else None
        return origin.text if origin else element.text or element.caption_marked or ""

    blocks = {e.id: was(e) for e in result.elements if e.kind is not Kind.EQUATION}
    for row in reversed(carry_edits._split_rows(list(rows))):
        parts = ((row.after or {}).get(STRUCTURE_KEY) or {}).get("elements") or {}
        whole = carry_edits._held(row, "before", row.element_id)
        if whole is None or not all(part in blocks for part in parts):
            continue  # undone
        try:
            text = was(Element.model_validate(whole))
        except ValueError:  # a snapshot this code cannot read
            continue
        blocks = {i: said for i, said in blocks.items() if i not in parts} | {row.element_id: text}
    return blocks


def _places(
    result: DocumentResult,
    crops: Mapping[str, carry.Crop],
    rows: Sequence[carry_edits.EditRow],
    readings: Mapping[str, str | None],
) -> dict[str, _Place]:
    stands = {
        name: (_spaced(INLINE_MARKER_RE.sub(" \N{REPLACEMENT CHARACTER} ", text)), number)
        for text in _blocks(result, rows).values()
        for number, name in enumerate(INLINE_MARKER_RE.findall(text))
    }
    latex = {f.element_id: f.equation.latex for f in result.fixes if f.equation is not None}
    places: dict[str, _Place] = {}
    for element in result.elements:
        if element.kind is not Kind.EQUATION or crops.get(element.id):
            continue
        words, number = stands.get(element.id, ("", 0))
        read = readings[element.id] if element.id in readings else latex.get(element.id)
        places[element.id] = _Place(
            element.page,
            tuple(round(v, 1) for v in element.bbox),
            words,
            number,
            None if read is None else f"{element.display} {_spaced(read)}",
        )
    return places


def _only_ones(
    old: Mapping[str, _Place],
    new: Mapping[str, _Place],
    key: Callable[[_Place], Hashable | None],
) -> dict[str, str]:
    """The new id by the old one where `key` names exactly one equation on both sides."""

    def named(places: Mapping[str, _Place]) -> dict[Hashable, list[str]]:
        found: defaultdict[Hashable, list[str]] = defaultdict(list)
        for element_id, place in places.items():
            if (name := key(place)) is not None:
                found[name].append(element_id)
        return found

    there = named(new)
    return {
        ids[0]: there[name][0]
        for name, ids in named(old).items()
        if len(ids) == 1 and len(there.get(name, ())) == 1
    }


def match(
    old: DocumentResult,
    old_crops: Mapping[str, carry.Crop],
    rows: Sequence[carry_edits.EditRow],
    readings: Mapping[str, str | None],
    new: DocumentResult,
    new_crops: Mapping[str, carry.Crop],
) -> Matched:
    """Match the equations without a picture of two conversions of one file. Call it before
    anything is carried: `new` is as the pipeline made it."""
    before = _places(old, old_crops, rows, readings)
    after = _places(new, new_crops, (), {})
    matched = Matched(dict(old_crops), dict(new_crops))
    same = _only_ones(before, after, lambda p: p if p.reading is not None else None)
    for number, (old_id, new_id) in enumerate(same.items()):
        matched.old[old_id] = matched.new[new_id] = f"place {number}"
    for key in (
        lambda p: (p.page, p.box, p.reading),
        lambda p: (p.page, p.words, p.number) if p.words else None,
        lambda p: (p.page, p.box),
    ):
        taken = {*same.values(), *matched.replaced.values()}
        matched.replaced |= _only_ones(
            {i: p for i, p in before.items() if i not in same and i not in matched.replaced},
            {i: p for i, p in after.items() if i not in taken},
            key,
        )
    return matched

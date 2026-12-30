"""Carry the reviewer's structural edits over to a new conversion of the same file (T3-1,
T3-2 with T3-5 and T3-16).

`web.carry` carries *decisions* on fixes. The review screen also lets a person change what
no fix covers: the words of a paragraph, a paragraph made a heading, a picture or an
equation the tool missed, a page left out. A new conversion (a revised PDF, or a document
tried again) starts from the pipeline's output and does not have them. They are put back
here, and only onto an item that is the same as the one they were made on:

- **Words and headings** are matched by what the item said *before* the edits (read back
  from the earlier version's `ReviewEdit` rows, checked against the result as it stands),
  its kind, size and weight, and by position when several say the same. Changed words are put
  back, and a paragraph left out again, only where the words were exactly the same before the
  edit, case included, with the same equations in the same order (`carry.same_words`: the
  same pictures, or matched by `web.carry_places` where they have none).
- **Pictures and equations added by hand** are put back only where the page, drawn in the
  region, looks exactly as it did (the caller compares the two PDFs: `Unchanged`), the
  same page, and where the tool has found nothing in that place this time. A picture the
  tool now finds itself is its own item, and the hand-made one is not added twice.
- **"Not an equation"** is made again on the equation that has the same picture and the
  same words under it, when exactly one waiting equation of the new file does.
- **Pages left out** are left out again only when the page looks exactly as it did.

Anything else is counted as not carried (`EditsCarried.dropped`) and the instructor is told
that some edits need to be made again. Nothing here reads a model, spends money or writes
text of the document anywhere but into the new result; the report holds ids and counts.
A try-again compares a file with itself, so the page looks the same by definition.
"""

from __future__ import annotations

import math
import re
from collections import Counter, defaultdict
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import Any

from readablestem.core import uid
from readablestem.core.types import (
    INLINE_MARKER_RE,
    DocumentResult,
    Element,
    Fix,
    Kind,
)
from readablestem.web import carry, page_edits
from readablestem.web.review import STRUCTURE_KEY, ReviewInvalid, _recount

Box = tuple[float, float, float, float]
# Does page `page` (0-based), or its region `box`, look the same in the earlier and in the
# new file? Rendering failed or not knowing counts as no.
Unchanged = Callable[[int, "Box | None"], bool]

# What a carried edit is called in the report and on the record (`ReviewEdit.after`).
TEXT = "text"
HEADING = "heading"
ROLE = "role"
BLOCK_LEFT_OUT = "block_left_out"
BLOCK_SPLIT = "block_split"
PICTURE = "picture"
EQUATION = "equation"
PAGE_LEFT_OUT = "page_left_out"
NOT_EQUATION = "not_equation"
# A page operation that is never made again (a try-again or a revision starts from the
# pipeline's reading): an equation read again. It is listed, by name and page, as not re-applied.
READ_AGAIN = "read_again"
KINDS = (
    TEXT,
    HEADING,
    ROLE,
    BLOCK_LEFT_OUT,
    BLOCK_SPLIT,
    PICTURE,
    EQUATION,
    PAGE_LEFT_OUT,
    NOT_EQUATION,
)
CARRIED_KEY = "carried_edit"

# `ReviewEdit.action` values of the edits that change the text or the kind of an element.
TEXT_ACTIONS = frozenset({"edit_text", "make_heading"})
ADDED_ID = re.compile(r"p\d+-x\d+")
# Added items a try-again or a revision may bring back in one go (page_edits.MAX_ADDED).
MAX_CHECKS = 60


@dataclass(frozen=True)
class EditRow:
    """The parts of an earlier `ReviewEdit` this module reads."""

    element_id: str
    action: str
    before: dict[str, Any] | None
    after: dict[str, Any] | None


@dataclass
class EditsCarried:
    """What was put on the new result: (kind, id in the new result) pairs (a page left out
    is `page_edits.page_key`), how many earlier edits were not carried, which ones (kind and
    1-based page of the earlier file; None when the page is not known), and the crops of
    the pictures and equations added back. `changes` holds, for the kinds a later revision reads
    back from rows (words, heading, role, "not an equation"), the structural change that made
    each one on the new result, by (kind, id in the new result): the worker stores it with the
    carried row, so the edit has the snapshots a person's own edit has (`edit_row`)."""

    items: list[tuple[str, str]] = field(default_factory=list)
    dropped: int = 0
    not_applied: list[tuple[str, int | None]] = field(default_factory=list)
    crops: dict[str, bytes] = field(default_factory=dict)
    # The earlier ids whose changed words were not put back: a decision on such an item was made
    # on words the new file does not have (`carry.carry_decisions`).
    reworded: set[str] = field(default_factory=set)
    changes: dict[tuple[str, str], page_edits.StructureChange] = field(default_factory=dict)
    # The earlier ids whose edits were made again: the decision they answered needs no other.
    made: set[str] = field(default_factory=set)
    # The new ids that still ask, with the edit made: an error was found there since.
    asked: list[str] = field(default_factory=list)
    # The new id of each item a person's edit is about, and of the equations in its words, by the
    # earlier id, whether the edit was made again or not (`web.carry_rows`).
    became: dict[str, str] = field(default_factory=dict)

    def drop(self, kind: str, page: int | None) -> None:
        """An earlier edit that was not made again: `page` is 0-based, as an element's."""
        self.dropped += 1
        self.not_applied.append((kind, None if page is None else page + 1))

    def extend(self, other: EditsCarried) -> None:
        self.items.extend(other.items)
        self.dropped += other.dropped
        self.not_applied.extend(other.not_applied)
        self.crops.update(other.crops)
        self.reworded.update(other.reworded)
        self.changes.update(other.changes)
        self.made.update(other.made)
        self.asked.extend(other.asked)
        self.became.update(other.became)

    @property
    def lost_work(self) -> bool:
        """Is a change the person made not in the new file? Not an equation read again or given
        back to the text: those rows are listed at every conversion, done again or not."""
        return any(kind not in (READ_AGAIN, NOT_EQUATION) for kind, _ in self.not_applied)

    @property
    def ids(self) -> list[str]:
        return [element_id for _, element_id in self.items]


# The kinds of carried edit that a later revision reads back from the new job's rows, and the
# structural action each one is read as. Pictures, equations, paragraphs and pages left out are
# carried from the result as it stands, so they need no row.
ROW_ACTIONS = {
    TEXT: "edit_text",
    HEADING: "make_heading",
    ROLE: "set_role",
    NOT_EQUATION: "not_equation",
    BLOCK_SPLIT: "split_block",
}


def edit_row(
    element_id: str, action: str, before: dict[str, Any] | None, after: dict[str, Any] | None
) -> EditRow | None:
    """A stored `ReviewEdit` as carry-over reads it, or None for a row it has no use for. An edit
    that was itself carried onto this version is read as the edit it was (the carried row keeps
    its snapshots), so it goes on to the next revision like one made by hand. A carried row of
    an older release has no snapshots: it is kept as `carried`, and `_carry_unreadable` says it
    could not be made again."""
    if action != carry.CARRIED_ACTION:
        return EditRow(element_id, action, before, after)
    kind = (after or {}).get(CARRIED_KEY)
    if kind not in ROW_ACTIONS:
        return None
    if isinstance((before or {}).get(STRUCTURE_KEY), dict):
        return EditRow(element_id, ROW_ACTIONS[kind], before, after)
    return EditRow(element_id, carry.CARRIED_ACTION, before, after)


def with_omitted_back(result: DocumentResult) -> DocumentResult:
    """A copy of `result` with the elements and fixes of the pages left out in its own lists,
    so decisions and edits made before a page was left out are found like any other (on a
    paragraph that was cut at the page's edge too: it is whole again). The
    copy knows which pages were out (`omitted_pages`) and which paragraphs (`left_out_blocks`;
    the paragraphs are in the lists too, so what was decided or edited on one is found)."""
    copy = result.model_copy(deep=True)
    page_edits.put_back(copy, copy.omitted)
    for block in copy.left_out_blocks:
        copy.elements.append(block.element)
        copy.fixes.extend(block.fixes)
    return copy


# --------------------------------------------------------------------------- the words


def _state(snapshot: dict[str, Any] | None, element_id: str) -> tuple[str, str] | None:
    """(kind, text) of an element as a structural snapshot (`page_edits.capture`) held it."""
    structure = (snapshot or {}).get(STRUCTURE_KEY)
    if not isinstance(structure, dict):
        return None
    held = (structure.get("elements") or {}).get(element_id)
    if not isinstance(held, dict):
        return None
    return str(held.get("kind", "")), str(held.get("text") or "")


@dataclass(frozen=True)
class Origin:
    """What an edited element was before the edits: its kind and text, and which edits
    (oldest first) were made on it."""

    kind: str
    text: str
    ops: tuple[str, ...]


def origin_of(element: Element, rows: list[EditRow]) -> Origin | None:
    """Walk back from the element as it stands through the `edit_text` and `make_heading`
    rows whose result is that state, to what it was before the first. None when no row
    leads to the state (nothing was edited, or the rows no longer describe it). The rows are
    in the order they were made."""
    mine = [r for r in rows if r.element_id == element.id and r.action in TEXT_ACTIONS]
    current = (element.kind.value, element.text or "")
    used: set[int] = set()
    ops: list[str] = []
    while True:
        found = [
            n
            for n, r in enumerate(mine)
            if n not in used
            and _state(r.after, element.id) == current
            and _state(r.before, element.id) not in (None, current)
        ]
        if not found:
            break
        n = found[-1]  # the latest edit that left it like this
        used.add(n)
        ops.append(mine[n].action)
        previous = _state(mine[n].before, element.id)
        assert previous is not None
        current = previous
    if not ops:
        return None
    return Origin(current[0], current[1], tuple(reversed(ops)))


def _role_in(snapshot: dict[str, Any] | None, element_id: str) -> tuple[bool, str | None]:
    """(found, role) of an element as a structural snapshot held it."""
    structure = (snapshot or {}).get(STRUCTURE_KEY)
    held = ((structure or {}).get("elements") or {}).get(element_id) if structure else None
    if not isinstance(held, dict):
        return False, None
    role = held.get("role")
    return True, role if isinstance(role, str) else None


def role_edit(element: Element, rows: list[EditRow]) -> tuple[bool, str | None]:
    """Did a person set or clear this paragraph's role, and does the result as it stands show
    it? (True, the role, None for "neither") when the latest `set_role` row of the element
    left the role it has now; (False, None) otherwise (no such row, or it was undone). The rows
    are in the order they were made."""
    for row in reversed([r for r in rows if r.element_id == element.id and r.action == "set_role"]):
        had_before, before = _role_in(row.before, element.id)
        had_after, after = _role_in(row.after, element.id)
        if had_before and had_after and before != after and after == element.role:
            return True, after
    return False, None


def _said(element: Element, origin: Origin | None = None) -> str:
    """The content of a text item as stable ids see it (`core.uid.fingerprint`), or of what
    it said before the edits (`origin`). Inline equations count by place, not by id, so a
    paragraph whose equations were renumbered by an item added above it is still found."""
    if origin is not None:
        if origin.kind not in Kind:  # a snapshot this code cannot read: matches nothing
            return "?"
        element = element.model_copy(update={"kind": Kind(origin.kind), "text": origin.text})
    return uid.fingerprint(element)


def _same_look(a: Element, b: Element) -> bool:
    """Size and weight agree (a heading is told from a paragraph by them)."""
    return abs((a.font_size or 0.0) - (b.font_size or 0.0)) < 0.5 and a.bold == b.bold


def _markers(text: str) -> list[str]:
    return [m.group(1) for m in INLINE_MARKER_RE.finditer(text)]


def _typed_text(
    old_element: Element, origin: Origin, names: Mapping[str, str], new: DocumentResult, new_id: str
) -> str | None:
    """The edited text of `old_element`, as the box in the review shows it for the new element
    ("[equation N]" for each inline equation), or None when the edit did not keep its
    equations. `names`: the new id of each equation of the words before the edit."""
    text = old_element.text or ""
    if sorted(_markers(text)) != sorted(_markers(origin.text)):
        return None
    tokens, _ = page_edits.equation_tokens(new, page_edits.text_element(new, new_id))
    return INLINE_MARKER_RE.sub(lambda m: tokens[names[m.group(1)]], text)


def _pair(
    old: DocumentResult, new: DocumentResult, was: Mapping[str, tuple[Element, Origin | None]]
) -> dict[str, str]:
    """The block of the new file each edited block of the earlier one is, by id: the one that says
    what it said before the edits, at the same size and weight. `was` has each edited block as
    it was. Two that said the same are told apart by the words around them (`carry.order_apart`),
    and only when the new file has as many of them: one more or fewer, and which one is which is
    a guess."""
    said_old = Counter(
        _said(*was.get(e.id, (e, None))) for e in old.elements if e.kind in page_edits.TEXT_KINDS
    )
    said_new: defaultdict[str, list[Element]] = defaultdict(list)
    for element in new.elements:
        if element.kind in page_edits.TEXT_KINDS:
            said_new[_said(element)].append(element)
    said = {i: origin.text for i, (_, origin) in was.items() if origin is not None}
    apart = carry.order_apart(old, new, said)
    pairs = [
        (
            apart(old_id, candidate.id),
            carry._distance(old, block, new, candidate),
            old_id,
            candidate.id,
        )
        for old_id, (block, origin) in was.items()
        if len(said_new[key := _said(block, origin)]) == said_old[key]
        for candidate in said_new[key]
        if _same_look(block, candidate)
        and (said_old[key] == 1 or apart(old_id, candidate.id) < math.inf)
    ]
    matched: dict[str, str] = {}
    for *_, old_id, new_id in sorted(pairs):
        if old_id not in matched and new_id not in matched.values():
            matched[old_id] = new_id
    return matched


def _carry_words(
    old: DocumentResult,
    old_crops: Mapping[str, carry.Crop],
    new: DocumentResult,
    new_crops: Mapping[str, carry.Crop],
    rows: list[EditRow],
) -> EditsCarried:
    out = EditsCarried()
    edited: dict[str, Origin] = {}
    roles: dict[str, str | None] = {}
    gone = {b.element.id for b in old.left_out_blocks}
    for element in old.elements:
        if element.kind not in page_edits.TEXT_KINDS:
            continue
        origin = origin_of(element, rows)
        has_role, role = role_edit(element, rows)
        if has_role:
            roles[element.id] = role
        if origin or has_role or element.id in gone:
            edited[element.id] = origin or Origin(element.kind.value, element.text or "", ())
    if not edited and not rows:
        return out
    old_by = {e.id: e for e in old.elements}
    was = {i: (old_by[i], origin) for i, origin in edited.items()}
    matched = _pair(old, new, was)
    # Where an edit was undone or not kept, only its rows follow the block.
    touched = {i: (old_by[i], None) for i in {row.element_id for row in rows} & old_by.keys()}
    new_by = {e.id: e for e in new.elements}
    for old_id, new_id in (_pair(old, new, touched | was) | matched).items():
        if old_id in matched or new_id not in matched.values():
            said = edited[old_id].text if old_id in edited else old_by[old_id].text or ""
            now = _markers(new_by[new_id].text or "")
            out.became |= zip([old_id, *_markers(said)], [new_id, *now], strict=False)

    old_fixes = {f.element_id: f for f in old.fixes}
    for old_id, origin in edited.items():
        new_id = matched.get(old_id)
        kinds = None
        if new_id is not None:
            kinds = _apply_words(
                old,
                old_crops,
                old_by[old_id],
                origin,
                old_fixes.get(old_id),
                new,
                new_crops,
                new_id,
                set_role=old_id in roles,
                role=roles.get(old_id),
                leave_out=old_id in gone,
            )
        if kinds is None or new_id is None:
            # The edits of one paragraph are made together or not at all: each is a change
            # the person made, so each is listed.
            lost = [
                kind
                for kind, was_made in (
                    (HEADING, "make_heading" in origin.ops),
                    (TEXT, old_by[old_id].text != origin.text),
                    (ROLE, old_id in roles),
                    (BLOCK_LEFT_OUT, old_id in gone),
                )
                if was_made
            ]
            for kind in lost:
                out.drop(kind, old_by[old_id].page)
            if TEXT in lost:
                out.reworded.add(old_id)
        else:
            carried, changes = kinds
            out.made.add(old_id)
            out.items.extend((kind, new_id) for kind in carried)
            out.changes.update({(kind, new_id): change for kind, change in changes.items()})
    return out


def _apply_words(
    old: DocumentResult,
    old_crops: Mapping[str, carry.Crop],
    old_element: Element,
    origin: Origin,
    old_fix: Fix | None,
    new: DocumentResult,
    new_crops: Mapping[str, carry.Crop],
    new_id: str,
    *,
    set_role: bool = False,
    role: str | None = None,
    leave_out: bool = False,
) -> tuple[list[str], dict[str, page_edits.StructureChange]] | None:
    """The edits of one item on its counterpart: the kind of each one made (HEADING, TEXT, ROLE,
    BLOCK_LEFT_OUT, one per change the person made) and the structural change of each that
    made one, None when they were not (the result is left as it was). A paragraph left out is
    left out again last, and only where `page_edits.leave_out_block` allows it: a new file that
    has another decision open on it, a link to it or an equation in it keeps it, and the change is
    listed as not made again. So is one where an error was found since (`carry.found_since`)."""
    new_element = next(e for e in new.elements if e.id == new_id)
    if leave_out and carry.found_since(old, new_element, (old_element,)):
        return None
    typed = None
    if old_element.text != origin.text or leave_out:
        names = carry.same_words(
            origin.text,
            {e.id: e for e in old.elements},
            old_crops,
            new_element.text,
            {e.id: e for e in new.elements},
            new_crops,
        )
        if names is None:
            return None
        if old_element.text != origin.text:
            typed = _typed_text(old_element, origin, names, new, new_id)
            if typed is None:
                return None
    level = None
    if "make_heading" in origin.ops:
        if old_fix is None or old_fix.heading is None or old_element.kind is not Kind.HEADING:
            return None
        level = old_fix.heading.level
    before = page_edits.capture(
        new, elements=[new_id], fixes=[new_id], orders=True, blocks=leave_out
    )
    changes: dict[str, page_edits.StructureChange] = {}
    try:
        if level is not None:
            changes[HEADING] = page_edits.make_heading(new, new_id, str(level))
        if typed is not None:
            try:
                changes[TEXT] = page_edits.edit_text(new, new_id, typed)
            except ReviewInvalid as exc:
                # "Nothing changed": the new file already says it. Anything else is a refusal.
                if not all(e.message == page_edits.NOTHING_CHANGED for e in exc.errors):
                    raise
        if set_role:
            try:
                changes[ROLE] = page_edits.set_role(new, new_id, role)
            except ReviewInvalid as exc:
                # The new file already has that role (or none), or says nothing to set one on.
                if not all(e.message == page_edits.NOTHING_CHANGED for e in exc.errors):
                    raise
        if leave_out:
            page_edits.leave_out_block(new, new_id)
    except (ReviewInvalid, LookupError):
        page_edits.restore(new, before)
        return None
    kinds = [
        kind
        for kind, made in (
            (HEADING, level is not None),
            (TEXT, typed is not None),
            (ROLE, set_role),
            (BLOCK_LEFT_OUT, leave_out),
        )
        if made
    ]
    return kinds, changes


# --------------------------------------------------------------------------- a block split


def _split_rows(rows: list[EditRow]) -> list[EditRow]:
    """The latest `split_block` row of each block, in the order they were made (a block split,
    undone and split again has two rows; the later one is what the file says)."""
    latest: dict[str, EditRow] = {}
    for row in rows:
        if row.action == "split_block":
            latest.pop(row.element_id, None)
            latest[row.element_id] = row
    return list(latest.values())


def _held(row: EditRow, side: str, element_id: str) -> dict[str, Any] | None:
    held = ((getattr(row, side) or {}).get(STRUCTURE_KEY) or {}).get("elements") or {}
    return held.get(element_id) if isinstance(held.get(element_id), dict) else None


def _carry_split(
    old: DocumentResult,
    old_crops: Mapping[str, carry.Crop],
    new: DocumentResult,
    new_crops: Mapping[str, carry.Crop],
    rows: list[EditRow],
) -> EditsCarried:
    """A paragraph or list item split into parts (`page_edits.split_block`) is split again at
    the same lines in the paragraph of the new file it is (`_pair`); words changed before the
    split are changed first. A split that was undone left no parts and is not carried; one
    whose parts were changed since is listed as not made again, as is one with no paragraph to
    match."""
    out = EditsCarried()
    by_id = {e.id: e for e in old.elements}
    for row in _split_rows(rows):
        after = (row.after or {}).get(STRUCTURE_KEY) or {}
        parts = [i for i, d in (after.get("elements") or {}).items() if isinstance(d, dict)]
        if not parts or any(i not in by_id for i in parts):
            continue  # undone: nothing was left of it
        page = by_id[row.element_id].page if row.element_id in by_id else None
        lines = (row.after or {}).get("lines")
        try:
            before = Element.model_validate(_held(row, "before", row.element_id))
        except ValueError:
            out.drop(BLOCK_SPLIT, page)
            continue
        origin = origin_of(before, rows)
        lost = [BLOCK_SPLIT] if origin is None else [TEXT, BLOCK_SPLIT]
        new_id = _pair(old, new, {before.id: (before, origin)}).get(before.id)
        if any(by_id[i].text != after["elements"][i].get("text") for i in parts):
            new_id = None  # a part was changed since: not what was split
        if new_id is not None and origin is not None:
            words = _apply_words(old, old_crops, before, origin, None, new, new_crops, new_id)
            if words is None:
                new_id = None
            else:
                lost.remove(TEXT)
                out.items.append((TEXT, new_id))
                out.changes.update({(kind, new_id): change for kind, change in words[1].items()})
        if new_id is not None and isinstance(lines, list):
            try:
                change = page_edits.split_block(new, new_id, "\n".join(map(str, lines)))
            except (ReviewInvalid, LookupError):
                pass
            else:
                lost.remove(BLOCK_SPLIT)
                out.made.add(before.id)
                out.items.append((BLOCK_SPLIT, new_id))
                out.became |= zip(parts, change.after[STRUCTURE_KEY]["elements"], strict=False)
                out.changes[(BLOCK_SPLIT, new_id)] = change
        for kind in lost:
            out.drop(kind, page)
        if TEXT in lost:
            out.reworded.add(before.id)
    return out


# --------------------------------------------------------------------------- added items


def _clip(box: Box) -> Box:
    pad = 4.0
    return (box[0] - pad, box[1] - pad, box[2] + pad, box[3] + pad)


def _found_there_now(old: DocumentResult, added: Element, new: DocumentResult) -> bool:
    """The tool found something in the added item's place this time that it had not found
    there before (a try-again that read a page it could not read, a better detection): that
    is its own item, and the one made by hand is not added beside it. Items that were there
    when the instructor drew the region (a caption it overlaps) do not count."""
    others = [e for e in old.elements if e.id != added.id]
    for found in new.elements:
        if carry._share(added, found) < carry.SAME_PLACE:
            continue
        if not any(
            e.kind is found.kind and carry._share(e, found) >= carry.SAME_PLACE for e in others
        ):
            return True
    return False


def _added_by_hand(old: DocumentResult) -> list[Element]:
    """The pictures and equations added by hand to the earlier version, in reading order."""
    added = [
        e
        for e in old.elements
        if ADDED_ID.fullmatch(e.id) and e.kind in (Kind.FIGURE, Kind.EQUATION)
    ]
    return sorted(added, key=lambda e: e.order)


def regions_compared(old: DocumentResult) -> list[tuple[int, Box | None]]:
    """The places `carry_structure` and `carry_omitted` ask `Unchanged` about, for the earlier
    version with its omitted pages back: the region of each added picture or equation, and
    each page left out. A snapshot of the earlier version keeps how these looked
    (`web.carry_snapshot`), so the question can be answered once that file is gone."""
    asked: list[tuple[int, Box | None]] = [
        (e.page, _clip(e.bbox)) for e in _added_by_hand(old)[:MAX_CHECKS]
    ]
    return asked + [(page, None) for page in old.omitted_pages]


def _carry_added(
    old: DocumentResult,
    old_crops: Mapping[str, carry.Crop],
    new: DocumentResult,
    unchanged: Unchanged,
    job_pages: int,
) -> EditsCarried:
    out = EditsCarried()
    pages = page_edits.page_count(new, job_pages)
    fixes = {f.element_id: f for f in old.fixes}
    for index, element in enumerate(_added_by_hand(old)):
        fix = fixes.get(element.id)
        png = old_crops.get(element.id)
        kind = PICTURE if element.kind is Kind.FIGURE else EQUATION
        if (
            fix is None
            or not isinstance(png, bytes)  # the picture itself, not only its digest
            or index >= MAX_CHECKS
            or element.page >= pages
            or element.page in new.omitted_pages
            or page_edits.added_count(new) >= page_edits.MAX_ADDED
            or _found_there_now(old, element, new)
            or not unchanged(element.page, _clip(element.bbox))
        ):
            out.drop(kind, element.page)
            continue
        new_id = page_edits.next_added_id(new, element.page)
        page_edits.insert_element(new, element.model_copy(update={"id": new_id, "order": 0}))
        new.fixes.append(fix.model_copy(deep=True, update={"element_id": new_id}))
        out.crops[new_id] = png
        out.became[element.id] = new_id
        out.items.append((kind, new_id))
    if out.items:
        _recount(new)
    return out


# --------------------------------------------------------------------------- not an equation


def _held_element(row: EditRow) -> Element | None:
    """The equation as it was when it was given back to the text (the row's `before`)."""
    structure = (row.before or {}).get(STRUCTURE_KEY)
    held = ((structure or {}).get("elements") or {}).get(row.element_id)
    if not isinstance(held, dict):
        return None
    try:
        element = Element.model_validate(held)
    except ValueError:
        return None
    return element if element.kind is Kind.EQUATION else None


def _carry_not_equation(
    old: DocumentResult,
    old_crops: Mapping[str, carry.Crop],
    new: DocumentResult,
    new_crops: Mapping[str, carry.Crop],
    rows: list[EditRow],
) -> EditsCarried:
    """Give the equations back to the text again, but not one where an error was found since
    (`carry.found_since`): the edit would take the question away with the equation."""
    out = EditsCarried()
    for row in rows:
        if row.action != NOT_EQUATION:
            continue
        held = _held_element(row)
        png = old_crops.get(row.element_id)
        if held is None or not png:
            out.drop(NOT_EQUATION, held.page if held is not None else None)
            continue
        print_ = carry.fingerprint(held, {held.id: png})
        waiting = {f.element_id for f in new.fixes if f.kind is Kind.EQUATION and f.pending}
        found = [
            e
            for e in new.elements
            if e.id in waiting
            and e.kind is Kind.EQUATION
            and (e.text or "") == (held.text or "")
            and carry.fingerprint(e, new_crops) == print_
        ]
        if len(found) != 1 or carry.found_since(old, found[0], (held,)):
            out.drop(NOT_EQUATION, held.page)
            continue
        try:
            change = page_edits.not_an_equation(new, found[0].id)
        except (ReviewInvalid, LookupError):
            out.drop(NOT_EQUATION, held.page)
            continue
        out.items.append((NOT_EQUATION, found[0].id))
        out.became[row.element_id] = found[0].id
        out.changes[(NOT_EQUATION, found[0].id)] = change
    return out


# --------------------------------------------------------------------------- read again


def _carry_read_again(old: DocumentResult, rows: list[EditRow]) -> EditsCarried:
    """An equation read again is not made again: the new file has the tool's own reading.
    It is listed as not re-applied, unless it was undone (a structural undo row on the same
    item takes back the latest edit before it)."""
    out = EditsCarried()
    made: defaultdict[str, list[str]] = defaultdict(list)
    for row in rows:
        if row.action == READ_AGAIN:
            made[row.element_id].append(row.action)
        elif row.action == "undo" and STRUCTURE_KEY in (row.before or {}) and made[row.element_id]:
            made[row.element_id].pop()
    pages = {e.id: e.page for e in old.elements}
    for element_id, actions in made.items():
        for _ in actions:
            out.drop(READ_AGAIN, pages.get(element_id))
    return out


# --------------------------------------------------------------------------- older carried rows


def _carry_unreadable(old: DocumentResult, rows: list[EditRow]) -> EditsCarried:
    """Edits an earlier release carried onto the earlier version and kept no snapshot of (a
    `carried` row with nothing to read the edit back from): they cannot be made again, and the
    instructor is told, by name and page, as for any edit that is not carried. An item the
    person has edited again since has its own rows and is carried from those."""
    out = EditsCarried()
    pages = {e.id: e.page for e in old.elements}
    again = {(r.element_id, r.action) for r in rows if r.action != carry.CARRIED_ACTION}
    for row in rows:
        if row.action != carry.CARRIED_ACTION:
            continue
        kind = str((row.after or {}).get(CARRIED_KEY) or "edit")
        if (row.element_id, ROW_ACTIONS.get(kind, "")) in again:
            continue
        out.drop(kind, pages.get(row.element_id))
    return out


# --------------------------------------------------------------------------- the whole


def carry_structure(
    old: DocumentResult,
    old_crops: Mapping[str, carry.Crop],
    new: DocumentResult,
    new_crops: Mapping[str, carry.Crop],
    rows: list[EditRow],
    unchanged: Unchanged,
    *,
    job_pages: int = 0,
) -> EditsCarried:
    """Put the earlier edits to words, headings and added items on `new` (in place). Call it
    before `carry.carry_decisions`, so the decisions on a heading made by hand or an
    equation added by hand find their item. `old` has the pages left out put back
    (`with_omitted_back`); `rows` are the earlier version's structural `ReviewEdit`s in the
    order they were made. An edit made again answers no question the person had not seen: a
    block where an error was found since asks for a decision still, with the edit on it."""
    wrong = {e.id for e in new.elements if carry.found_since(old, e)}
    asks = {
        fix.element_id: fix.model_copy(deep=True)
        for fix in new.fixes
        if fix.pending and fix.element_id in wrong
    }
    out = _carry_words(old, old_crops, new, new_crops, rows)
    out.extend(_carry_split(old, old_crops, new, new_crops, rows))
    added = _carry_added(old, old_crops, new, unchanged, job_pages)
    out.extend(added)
    out.extend(_carry_not_equation(old, old_crops, new, new_crops, rows))
    out.extend(_carry_read_again(old, rows))
    out.extend(_carry_unreadable(old, rows))
    for fix in new.fixes:
        if (was := asks.get(fix.element_id)) is not None and not fix.pending:
            fix.status, fix.reviewed, fix.review = was.status, was.reviewed, was.review
            fix.reason, fix.sources, fix.checks = was.reason, was.sources, was.checks
            out.asked.append(fix.element_id)
    _recount(new)
    return out


def carry_omitted(
    old: DocumentResult, new: DocumentResult, unchanged: Unchanged, *, job_pages: int = 0
) -> EditsCarried:
    """Leave out again the pages that were left out, where the page looks exactly as it did.
    Call it last: the decisions on a page's items are carried first, so putting the page
    back later shows them."""
    out = EditsCarried()
    pages = page_edits.page_count(new, job_pages)
    for page in old.omitted_pages:
        if page >= pages or page in new.omitted_pages or not unchanged(page, None):
            out.drop(PAGE_LEFT_OUT, page)
            continue
        try:
            page_edits.omit_page(new, page, pages=pages)
        except ReviewInvalid:
            out.drop(PAGE_LEFT_OUT, page)
            continue
        out.items.append((PAGE_LEFT_OUT, page_edits.page_key(page)))
    return out

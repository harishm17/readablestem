"""Carry decisions over from an earlier version of a document onto a revised one (T3-2).

An instructor who fixes a typo and uploads the PDF again should not have to decide the same
equations and figures twice. The earlier version's decisions (the ones a person made on the
review screen: accepted, edited, kept as the original) are carried onto the new conversion
when, and only when, the item is the same item:

- **Same item** means the same kind and the same content fingerprint. For an equation, a
  figure or a table that is the SHA-256 of its crop (the picture cut from the page), plus
  the display mode of an equation and the caption of a figure, which the figure's alt text
  is written for. For a heading it is its words, size and weight. For a paragraph or list item
  with a decision it is its words. A crop that differs by a
  single pixel is a different fingerprint: a changed item never inherits a decision. An equation
  with no crop (one inside a line of a page that is read whole) is the same only in the same
  file, or on a page that looks the same in both, by its place and by what was read there
  (`web.carry_places`).
- **The same item is not the same words.** The fingerprint is the one stable ids are made from:
  it folds case ("Dose in mg", "Dose in Mg") and counts an inline equation without saying which
  one. That finds the item. A decision that copies or affirms words is carried only when the
  words are the same exactly, whitespace aside, and the formulas in them are the same pictures
  (`same_words`): the accept or rejection of a paragraph or list item, words a person wrote in a
  heading, and a figure's description, written for its caption. Otherwise the person is asked
  again. What a decision did not change is the new document's own: a heading level goes onto the
  new heading's words, a table edit keeps the new table's caption, and no carried value names an
  inline equation by its id in the earlier version.
- **Position** chooses between items that share a fingerprint (the same small figure on
  twenty pages): the nearest one on the page and in the reading order is matched first, one
  earlier item to one new item. It also finds the items that *changed*: an earlier decided
  item with no match, and a new item waiting for a decision in the same place, is shown to
  the instructor as "changed, decide again".
- A decision to *accept* is carried only if the tool proposes the same thing now. The tool
  can propose another reading of the same picture; an accept of the old proposal says
  nothing about the new one. An edit (the instructor's own text) or a rejection (keep the
  original) belongs to the picture and is carried either way.
- An answer about words read from the picture of a page (the reader's doubt, words it could not
  read) is carried only where the picture of the paragraph or list item is the same too, and
  every doubt there is one the person was shown (`_asked_anew`). Of the other kinds, an accept
  is not carried where the reader has another doubt now, and a changed level or table asks.
- A heading level is carried only if the output would still write that level there.
- An image the instructor described in words (T3-16) is a rejection that holds the
  description: it is carried with the decision, onto the same picture only.
- The edits no fix covers (the words of a paragraph, a heading made by hand, a picture or
  equation added by hand, a page left out) are carried by `web.carry_edits`, under the same
  rule: only onto an item that is unchanged.

Nothing here reads a model, and the report holds element ids and counts, never text. The
changes are returned as `web.review.ReviewChange`-like records so the caller can store a
`ReviewEdit` for each and write the HTML again.
"""

from __future__ import annotations

import hashlib
import math
from collections import Counter, defaultdict
from collections.abc import Callable, Collection, Iterable, Mapping
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from readablestem.core import triage, uid
from readablestem.core.types import (
    INLINE_MARKER_RE,
    PENDING_STATUSES,
    DocumentResult,
    Element,
    Fix,
    HeadingFix,
    Kind,
    Status,
    TableFix,
    inline_marker,
)
from readablestem.pipeline.notices import TEXT_DECISION_KINDS, about_words

if TYPE_CHECKING:
    from readablestem.web.db import Job

# A decision is carried only onto the kinds a person decides on the review screen.
CARRIED_KINDS = (Kind.EQUATION, Kind.FIGURE, Kind.TABLE, Kind.HEADING)
# Pages count for more than the place on a page when two items are compared.
PAGE_WEIGHT = 2.0
# How much of the smaller box an earlier item and a new one must share to be "the same
# place" when their content differs.
SAME_PLACE = 0.5
# `ReviewEdit.action` of a carried decision. Kept apart from "accept", "edit" and "reject"
# (usage counts show "review:carried") and without a write number, so Undo never takes
# back a whole carry at once.
CARRIED_ACTION = "carried"
# What an earlier change by hand was, as the list of changes not made again names it
# (`web.carry_edits` kinds).
NOT_REAPPLIED_WORDS = {
    "text": "words you changed",
    "heading": "paragraph you made a heading",
    "role": "paragraph you made a sidebar or a quotation",
    "block_left_out": "paragraph you left out",
    "block_split": "paragraph you split into parts",
    "picture": "picture you added",
    "equation": "equation you marked",
    "page_left_out": "page you left out",
    "not_equation": "equation you gave back to the text",
    "read_again": "equation you had read again",
}


@dataclass
class CarryReport:
    """What happened to the earlier decisions, as element ids of the *new* document."""

    carried: list[str] = field(default_factory=list)
    # The same picture, but the tool now proposes something else: decide again.
    suggestion_changed: list[str] = field(default_factory=list)
    # An item in the place of an earlier decided item, with other content: decide again.
    changed: list[str] = field(default_factory=list)
    # Waiting for a decision, with nothing like it in the earlier version.
    new: list[str] = field(default_factory=list)
    # Earlier decisions whose item is no longer in the document.
    removed: int = 0
    # The 1-based pages of the earlier version they were on.
    removed_pages: list[int] = field(default_factory=list)
    # Edits to words, headings, added pictures and equations and pages left out (T3-5,
    # T3-16, `web.carry_edits`): the ids they were put on in the new document, and how many
    # earlier ones were not carried because the item they were made on changed.
    edits: list[str] = field(default_factory=list)
    edits_dropped: int = 0
    # Which of them, by kind and 1-based page (None: the page is not known).
    edits_not_applied: list[tuple[str, int | None]] = field(default_factory=list)
    # The new id of each item found again, by the earlier id. Not stored (`web.carry_rows`).
    became: dict[str, str] = field(default_factory=dict)

    def to_json(self) -> dict[str, Any]:
        return {
            "carried": self.carried,
            "suggestion_changed": self.suggestion_changed,
            "changed": self.changed,
            "new": self.new,
            "removed": self.removed,
            "removed_pages": self.removed_pages,
            "edits": self.edits,
            "edits_dropped": self.edits_dropped,
            "edits_not_applied": [list(item) for item in self.edits_not_applied],
        }

    @classmethod
    def from_json(cls, data: object) -> CarryReport:
        if not isinstance(data, dict):
            return cls()

        def ids(name: str) -> list[str]:
            value = data.get(name)
            return [v for v in value if isinstance(v, str)] if isinstance(value, list) else []

        removed = data.get("removed")
        pages = data.get("removed_pages")
        pages = pages if isinstance(pages, list) else []
        dropped = data.get("edits_dropped")
        held = data.get("edits_not_applied")
        not_applied: list[tuple[str, int | None]] = []
        for item in held if isinstance(held, list) else []:
            if (
                isinstance(item, list)
                and len(item) == 2
                and item[0] in NOT_REAPPLIED_WORDS
                and (item[1] is None or isinstance(item[1], int))
            ):
                not_applied.append((item[0], item[1]))
        return cls(
            carried=ids("carried"),
            suggestion_changed=ids("suggestion_changed"),
            changed=ids("changed"),
            new=ids("new"),
            removed=removed if isinstance(removed, int) and removed > 0 else 0,
            removed_pages=[p for p in pages if isinstance(p, int)],
            edits=ids("edits"),
            edits_dropped=dropped if isinstance(dropped, int) and dropped > 0 else 0,
            edits_not_applied=not_applied,
        )


@dataclass(frozen=True)
class CarriedChange:
    """One decision put onto the new document: the fix before and after, as the snapshots
    a `ReviewEdit` keeps (`web.review.snapshot`)."""

    element_id: str
    before: dict[str, Any]
    after: dict[str, Any]


# --------------------------------------------------------------------------- fingerprints


def _words(text: str | None) -> str:
    return uid.words(text)


# The picture of an item (its crop), or only its SHA-256 as hex: all a fingerprint needs of
# it, and all the snapshot of an earlier version keeps (`web.carry_snapshot`).
Crop = bytes | str


def crop_digest(png: bytes) -> str:
    return hashlib.sha256(png).hexdigest()


def fingerprint(element: Element, crops: Mapping[str, Crop]) -> str | None:
    """The content of one item, or None when it has nothing to compare (no crop, no
    words). Two items with the same fingerprint are the same item. It is the fingerprint
    stable ids are made from (`core.uid.fingerprint`), with the crop as the content of an
    equation, a figure or a table. Two equations with no crop that `web.carry_places` matched
    have one made-up digest in `crops`."""
    if element.kind in (Kind.HEADING, Kind.PARAGRAPH, Kind.LIST_ITEM):
        if not _words(element.text):
            return None
        return uid.fingerprint(element)
    if element.kind in (Kind.EQUATION, Kind.FIGURE, Kind.TABLE):
        png = crops.get(element.id)
        if not png:
            return None
        return uid.fingerprint(element, crop_sha=png if isinstance(png, str) else crop_digest(png))
    return None


def _spaced(text: str | None) -> str:
    """Text with whitespace collapsed and nothing else changed."""
    return " ".join((text or "").split())


def _renamed(text: str, names: Mapping[str, str]) -> str:
    """`text` with its inline equations named by their ids in the new document."""
    return INLINE_MARKER_RE.sub(lambda m: inline_marker(names.get(m[1], m[1])), text)


def same_words(
    old_text: str | None,
    old_elements: Mapping[str, Element],
    old_crops: Mapping[str, Crop],
    new_text: str | None,
    new_elements: Mapping[str, Element],
    new_crops: Mapping[str, Crop],
) -> dict[str, str] | None:
    """Do the two texts say exactly the same thing: the same words, case included (whitespace
    aside), and the same pictures behind their inline equations, in the same order? Then the
    new id of each of those equations by its old one, else None. An equation with no picture is
    not known to be the same, unless `web.carry_places` matched it."""
    before = INLINE_MARKER_RE.findall(old_text or "")
    after = INLINE_MARKER_RE.findall(new_text or "")
    if len(before) != len(after):
        return None
    names: dict[str, str] = {}
    for a, b in zip(before, after, strict=True):
        if a not in old_elements or b not in new_elements:
            return None
        print_ = fingerprint(old_elements[a], old_crops)
        if print_ is None or print_ != fingerprint(new_elements[b], new_crops):
            return None
        names[a] = b
    return names if _spaced(_renamed(old_text or "", names)) == _spaced(new_text) else None


# --------------------------------------------------------------------------- position


def _frame(result: DocumentResult, page: int) -> tuple[float, float]:
    width, height = result.page_sizes.get(page, (612.0, 792.0))
    return (width or 612.0, height or 792.0)


def _centre(result: DocumentResult, element: Element) -> tuple[float, float]:
    width, height = _frame(result, element.page)
    x0, y0, x1, y1 = element.bbox
    return ((x0 + x1) / 2 / width, (y0 + y1) / 2 / height)


def _distance(old: DocumentResult, a: Element, new: DocumentResult, b: Element) -> float:
    """How far apart two items sit: pages first, then the place on the page."""
    ax, ay = _centre(old, a)
    bx, by = _centre(new, b)
    return abs(a.page - b.page) * PAGE_WEIGHT + abs(ax - bx) + abs(ay - by)


def _alone(
    result: DocumentResult, elements: Iterable[Element], crops: Mapping[str, Crop]
) -> dict[tuple[object, ...], str]:
    """The id of each of these items by its picture and its place, where only one has the two."""
    spots = {e.id: (_look(e.id, crops), e.page, _centre(result, e)) for e in elements}
    count = Counter(spots.values())
    return {spot: element_id for element_id, spot in spots.items() if count[spot] == 1}


def order_apart(
    old: DocumentResult, new: DocumentResult, was: Mapping[str, str] | None = None
) -> Callable[[str, str], float]:
    """How far an item of the new file stands from the place of an earlier one, by their ids: in
    items, counted from the nearest words before or after both that each file has once (failing
    those, from an end of the file, which says less). Infinite when neither is the same. A page
    number says nothing where a page was put in or taken out."""

    def read(result: DocumentResult) -> tuple[list[str], list[str]]:
        items = sorted(result.elements, key=lambda e: e.order)
        texts = ((was or {}).get(e.id, e.text) if result is old else e.text for e in items)
        words = (INLINE_MARKER_RE.sub(" ", text or "") for text in texts)
        return [e.id for e in items], [" ".join(w.split()) for w in words]

    (old_ids, old_words), (new_ids, new_words) = read(old), read(new)
    counts = Counter(old_words), Counter(new_words)
    both = {w for w in old_words if w and w in counts[1]}  # not a picture added, a part, a new line
    once = {w for w in both if all(count[w] == 1 for count in counts)}

    def around(ids: list[str], words: list[str]) -> dict[str, list[tuple[str, int]]]:
        found: dict[str, list[tuple[str, int]]] = {i: [] for i in ids}
        for step in (1, -1):
            last, since = "", 0  # an end of the file
            for element_id, said in list(zip(ids, words, strict=True))[::step]:
                since += said in both
                found[element_id].append((last, since))
                if said in once:
                    last, since = said, 0
        return found

    before, after = around(old_ids, old_words), around(new_ids, new_words)

    def apart(old_id: str, new_id: str) -> float:
        sides = zip(before[old_id], after[new_id], strict=True)
        far = (abs(n - m) + (0 if a else len(old_ids)) for (a, n), (b, m) in sides if a == b)
        return min(far, default=math.inf)

    return apart


def _share(a: Element, b: Element) -> float:
    """The part of the smaller box that the two boxes share (0 on different pages)."""
    if a.page != b.page:
        return 0.0
    ax0, ay0, ax1, ay1 = a.bbox
    bx0, by0, bx1, by1 = b.bbox
    width = min(ax1, bx1) - max(ax0, bx0)
    height = min(ay1, by1) - max(ay0, by0)
    if width <= 0 or height <= 0:
        return 0.0
    smaller = min((ax1 - ax0) * (ay1 - ay0), (bx1 - bx0) * (by1 - by0))
    return (width * height) / smaller if smaller > 0 else 0.0


# --------------------------------------------------------------------------- the decision


def _decided(fix: Fix) -> bool:
    """A person's decision that can be carried: accepted, edited or rejected on the review
    screen (the tool's own automatic acceptance is not one), or their change to an item that
    still waits for its decision (`Fix.by_hand`)."""
    return fix.by_hand or (fix.decided_by_reviewer and not fix.pending)


def _proposal(fix: Fix) -> dict[str, Any]:
    """What the tool proposes for the item, for the "same proposal" test. An equation's MathML
    and speech are made from its LaTeX by code that changes between pipeline versions (the
    MathML shape for screen readers, the speech rules), so only the LaTeX and the display mode
    are the proposal: the same reading with another shape is not a new suggestion."""
    proposal = fix.model_dump(
        mode="json", include={"equation", "figure", "heading", "table"}, exclude_none=True
    )
    equation = proposal.get("equation")
    if equation is not None:
        proposal["equation"] = {k: equation.get(k) for k in ("latex", "display")}
    return proposal


def found_since(old: DocumentResult, element: Element, told: Iterable[Element] = ()) -> bool:
    """Does this element of the new document have an error (`Element.findings`) that nobody has
    answered in `old`: one that was not there, or one that still waits there? Whatever a person
    decided on the element before, they are asked again. `told`: blocks a person took out of
    `old` as they were then, with the errors shown on them. The same error may be explained in
    other words by the next look, so only what the version says and the page shows count."""
    now = {
        (f.version_says, f.page_shows) for f in element.findings if triage.finding_asks(f, element)
    }
    if not now:  # most elements: the rest reads the whole earlier version
        return False
    waiting = {fix.element_id for fix in old.fixes if fix.pending}
    waiting -= {block.element.id for block in old.left_out_blocks}  # to leave it out is an answer

    def said(elements: Iterable[Element]) -> set[tuple[str, str]]:
        return {(f.version_says, f.page_shows) for e in elements for f in e.findings}

    # The parts of a split block both hold its error, and only one of them asks.
    unanswered = said(e for e in old.elements if e.id in waiting)
    return not now <= said([*old.elements, *told]) - unanswered


def _list_once(ids: list[str], element_id: str) -> None:
    if element_id not in ids:
        ids.append(element_id)


def _same_proposal(old: Fix, new: Fix) -> bool:
    """Does the tool propose now what `old` (its ids already the new document's) held?"""
    if new.kind in TEXT_DECISION_KINDS:
        return True  # the proposal is the element's own words (`_onto`: they are the same)
    return _proposal(old) == _proposal(new) and bool(_proposal(new))


def _carried(fix: Fix) -> bool:
    """A fix of a kind a person decides on the review screen: the four kinds, and a paragraph
    or list item only for a decision about its words (`pipeline.notices.about_words`) or about
    how they were read, not for the note every paragraph of a scanned page has."""
    return fix.kind in CARRIED_KINDS or about_words(fix) or bool(_reading_asks(fix))


def _reading_asks(fix: Fix) -> set[str]:
    """What the reading of a paragraph or list item asks a person (`reader_doubt`, ...). What the
    second look found has a rule of its own (`found_since`)."""
    if fix.kind not in TEXT_DECISION_KINDS:
        return set()
    asking = (c for c in fix.checks if triage.asks_check(fix.kind, c, element_id=fix.element_id))
    return {c.code or c.name for c in asking} - {"second_look"}


def _doubts(element: Element) -> Counter[tuple[str, str | int]]:
    """The reader's doubts about a block, and their places in its words (without the ids of the
    equations before them, which may move)."""
    at = {r.start: r.alt for r in element.runs if r.kind == "unsure"}
    words = {n: INLINE_MARKER_RE.sub("", (element.text or "")[:n]) for n in at}
    said = [(d.reading, d.alt) for d in element.doubts if not d.aside]
    return Counter([*said, *((alt, len(words[n])) for n, alt in at.items())])


def _asked_anew(old_fix: Fix, old: Element, fix: Fix, new: Element, *, same_look: bool) -> bool:
    """Does the reading of this item ask something the person was not shown on the earlier one:
    for a paragraph or list item another picture, another question or another doubt, for any
    other kind another doubt? A formula or description the person wrote answers every doubt; a
    level or a cell they changed says nothing about the rest."""
    known = _doubts(new) <= _doubts(old)
    if fix.kind not in TEXT_DECISION_KINDS:
        settled = old_fix.status is Status.REJECTED or (
            old_fix.status is Status.EDITED and fix.kind not in (Kind.HEADING, Kind.TABLE)
        )
        return fix.pending and not settled and not known
    if fix.pending and fix.reason not in (None, old_fix.reason):
        return True  # a question without a check of its own, such as words not on the page
    asks = _reading_asks(fix)
    return bool(asks) and not (known and same_look and asks <= _reading_asks(old_fix))


def _look(element_id: str, crops: Mapping[str, Crop]) -> str | None:
    """The digest of an item's picture, None when it has none."""
    png = crops.get(element_id)
    return crop_digest(png) if isinstance(png, bytes) else png


def _wants_decision(fix: Fix) -> bool:
    return fix.status in PENDING_STATUSES


def _silent(fix: Fix) -> bool:
    return fix.kind in TEXT_DECISION_KINDS and not _wants_decision(fix)


def _table_onto(table: TableFix, element: Element, new: Fix, *, edited: bool) -> TableFix:
    """An earlier table's grid for the new document: a cell that is also an equation names the
    new one (`TableCell.equation_id`). An `edited` grid takes the new caption: the picture of
    the table does not hold it, and the table card does not change it."""
    local = element.table
    ids = {(c.row, c.col): c.equation_id for c in local.cells} if local is not None else {}
    update: dict[str, Any] = {
        "cells": [
            c.model_copy(update={"equation_id": ids.get((c.row, c.col))}) if c.equation_id else c
            for c in table.grid.cells
        ]
    }
    if edited:
        proposed = new.table.grid if new.table is not None else local
        update["caption"] = proposed.caption if proposed is not None else element.caption
        update["caption_latex"] = proposed.caption_latex if proposed is not None else None
        update["caption_links"] = list(proposed.caption_links) if proposed is not None else []
    return TableFix(grid=table.grid.model_copy(deep=True, update=update))


def _decided_words(element: Element) -> str | None:
    """The words of the page a decision on this item rests on: a figure's caption, else its
    text."""
    if element.kind is Kind.FIGURE:
        return element.caption_marked or element.caption
    return element.text


def _onto(
    old: Fix,
    old_element: Element,
    new: Fix,
    new_element: Element,
    names: Mapping[str, str] | None,
    *,
    reworded: bool,
) -> Fix | None:
    """The earlier decision as it reads on the new item, or None when the words it copies or
    affirms are not the new item's (ask again). `names` is `same_words` of the two items' text
    (a figure's caption), `reworded` whether a person changed the earlier heading's words by a
    page edit that was not made again on this one."""
    update: dict[str, Any] = {}
    rejected = old.status is Status.REJECTED
    if new.kind in TEXT_DECISION_KINDS:
        if names is None:
            return None
    elif new.kind is Kind.FIGURE:
        if names is None:
            if not rejected or old.described:
                return None
            update["figure"] = new.figure  # kept as a picture: nothing of the words is used
    elif new.kind is Kind.HEADING:
        if rejected:
            update["heading"] = new.heading  # not a heading: its words are the element's own
        elif old.heading is not None:
            own = _spaced(old.heading.text) != _spaced(old_element.text)
            if names is not None:
                text = _renamed(old.heading.text, names)
                if set(INLINE_MARKER_RE.findall(old.heading.text)) - set(names):
                    return None
            elif own or reworded or old.status is Status.ACCEPTED:
                return None
            else:  # the person chose the level: the words are the new document's
                proposed = new.heading.text if new.heading is not None else ""
                text = proposed if proposed.strip() else _spaced(new_element.text)
            update["heading"] = HeadingFix(level=old.heading.level, text=text)
    elif new.kind is Kind.TABLE and old.table is not None:
        edited = old.status is not Status.ACCEPTED
        update["table"] = _table_onto(old.table, new_element, new, edited=edited)
    return old.model_copy(update=update)


def carry_decisions(
    old: DocumentResult,
    old_crops: Mapping[str, Crop],
    new: DocumentResult,
    new_crops: Mapping[str, Crop],
    *,
    reworded: Collection[str] = (),
    made: Collection[str] = (),
    asked: Collection[str] = (),
    replaced: Mapping[str, str] | None = None,
) -> tuple[CarryReport, list[CarriedChange]]:
    """Put the decisions made on `old` onto `new` (in place) where the item is the same. Where
    an error was found since (`found_since`), an edit is kept and its item asks again, and any
    other decision is not used. An edit to an item that still waited (`Fix.by_hand`) is kept too,
    and the item still asks.
    `reworded` are the earlier ids whose words a person changed and `carry_edits` could not
    change again, `made` those whose edits it made again, and `asked` the new ids it left to
    be decided (`EditsCarried`). `replaced`: the new equation in the place of an earlier one that
    was read otherwise, by the earlier id (`carry_places`). Where a person had decided the earlier
    one, the new one asks, also when the tool would not have asked.

    Returns the report and the changes made. The caller stores a `ReviewEdit` per change,
    writes the HTML again from `new` and keeps the report.
    """
    from readablestem.web import review

    report = CarryReport(suggestion_changed=list(asked))
    changes: list[CarriedChange] = []
    old_elements = {e.id: e for e in old.elements}
    new_elements = {e.id: e for e in new.elements}

    old_fixes: dict[str, Fix] = {}
    for fix in old.fixes:
        if _carried(fix) and fix.element_id in old_elements:
            old_fixes.setdefault(fix.element_id, fix)
    new_fixes: dict[str, Fix] = {}
    for fix in new.fixes:
        # A paragraph that asks nothing now is still the one that was asked about before.
        if (_carried(fix) or fix.kind in TEXT_DECISION_KINDS) and fix.element_id in new_elements:
            new_fixes.setdefault(fix.element_id, fix)

    # Fingerprints of both sides, by kind.
    old_by_print: defaultdict[str, list[str]] = defaultdict(list)
    for element_id in old_fixes:
        if (print_ := fingerprint(old_elements[element_id], old_crops)) is not None:
            old_by_print[print_].append(element_id)
    new_print: dict[str, str] = {}
    new_by_print: defaultdict[str, list[str]] = defaultdict(list)
    for element_id in new_fixes:
        if (print_ := fingerprint(new_elements[element_id], new_crops)) is not None:
            new_print[element_id] = print_
            new_by_print[print_].append(element_id)

    # One earlier item to one new item with the same fingerprint, the nearest pairs first (of
    # paragraphs with the same words, those with the same picture before them; of several, only
    # one with the same words before or after it). Words kept as a
    # picture have none to keep where nothing is asked: that decision is listed as not used.
    apart = order_apart(old, new)

    def usable(o: str, n: str) -> bool:
        return not (old_fixes[o].status is Status.REJECTED and _silent(new_fixes[n]))

    matched: dict[str, str] = {}  # new id -> old id
    for print_, new_ids in new_by_print.items():
        old_ids = old_by_print.get(print_, [])
        one = len(old_ids) == len(new_ids) == 1
        if len(old_ids) * len(new_ids) > 1:
            # Of many alike, one that alone has its picture and place in both files, with the same
            # words around it, comes before every other pair it is in below: it is matched here.
            then = _alone(old, [old_elements[o] for o in old_ids], old_crops)
            now = _alone(new, [new_elements[n] for n in new_ids], new_crops)
            still = {
                now[spot]: then[spot]
                for spot in now
                if spot in then
                and apart(then[spot], now[spot]) == 0
                and usable(then[spot], now[spot])
            }
            matched |= still
            new_ids = [n for n in new_ids if n not in still]
            held = set(still.values())
            old_ids = [o for o in old_ids if o not in held]
        pairs = sorted(
            (
                _look(o, old_crops) != _look(n, new_crops),
                apart(o, n),
                _distance(old, old_elements[o], new, new_elements[n]),
                n,
                o,
            )
            for n in new_ids
            for o in old_ids
            if usable(o, n)
            and (one or old_fixes[o].kind not in TEXT_DECISION_KINDS or apart(o, n) < math.inf)
        )
        used_old: set[str] = set()
        for *_, n, o in pairs:
            if n in matched or o in used_old:
                continue
            matched[n] = o
            used_old.add(o)

    report.became = {**(replaced or {}), **{o: n for n, o in matched.items()}}

    # Reading order, so a heading's level is checked against the headings before it.
    order = {e.id: e.order for e in new.elements}
    for new_id in sorted(matched, key=lambda i: order.get(i, 0)):
        old_id = matched[new_id]
        old_fix, fix = old_fixes[old_id], new_fixes[new_id]
        if not _decided(old_fix):
            continue
        if (
            old_fix.status is Status.REJECTED
            and fix.kind is Kind.EQUATION
            and review.reject_keeps(new.origin, fix, new_elements[new_id]) == "nothing"
        ):
            # No picture to keep: the equation would be in no file, so the person is asked.
            report.changed.append(new_id)
            fix.status, fix.reviewed, fix.review = Status.NEEDS_REVIEW, False, "required"
            triage.stamp([fix])
            continue
        waited = old_fix.pending
        if old_fix.by_hand and old_fix.status is not Status.REJECTED:
            old_fix = old_fix.model_copy(update={"status": Status.EDITED})
        accepted = old_fix.status is Status.ACCEPTED
        if accepted and not _wants_decision(fix):
            continue  # already accepted by the tool: nothing to carry, nothing lost
        old_element, element = old_elements[old_id], new_elements[new_id]
        names = same_words(
            _decided_words(old_element),
            old_elements,
            old_crops,
            _decided_words(element),
            new_elements,
            new_crops,
        )
        decided = _onto(old_fix, old_element, fix, element, names, reworded=old_id in reworded)
        look = _look(new_id, new_crops)
        same_look = look is not None and look == _look(old_id, old_crops)
        ask = found_since(old, element) or waited
        ask = ask or _asked_anew(old_fix, old_element, fix, element, same_look=same_look)
        if (
            decided is None
            or (accepted and not _same_proposal(decided, fix))
            or (ask and decided.status is not Status.EDITED)
        ):
            if fix.kind in TEXT_DECISION_KINDS:  # said on the document page in every case, once
                report.suggestion_changed = [i for i in report.suggestion_changed if i != new_id]
                report.changed.append(new_id)
            else:
                _list_once(report.suggestion_changed, new_id)
            continue
        before = review.snapshot(fix)
        _put_decision(fix, decided)
        if (
            fix.kind is Kind.HEADING
            and fix.heading is not None
            and fix.status is not Status.REJECTED
        ):
            written = review.heading_level_written(new, new_id, fix.heading.level)
            if written != fix.heading.level:  # the outline here is not the one it was decided in
                _put_back(fix, before)
                _list_once(report.suggestion_changed, new_id)
                continue
        if ask:
            fix.status, fix.reviewed = Status.NEEDS_REVIEW, False
            _list_once(report.suggestion_changed, new_id)
        else:
            report.carried.append(new_id)
        changes.append(CarriedChange(new_id, before, review.snapshot(fix)))
    if changes:
        review._recount(new)

    # Earlier decisions with no counterpart, and where a changed item sits.
    paired_old = set(matched.values())
    unmatched_old = [
        o for o, fix in old_fixes.items() if _decided(fix) and o not in paired_old and o not in made
    ]
    waiting_new = [
        n
        for n, fix in new_fixes.items()
        if _wants_decision(fix) and n not in matched and n not in report.carried
    ]
    taken: set[str] = set()
    for old_id in unmatched_old:
        there = new_fixes.get((replaced or {}).get(old_id, ""))
        if there is not None and there.element_id not in matched:
            if _settled_by(old_fixes[old_id], there):
                continue
            taken.add(there.element_id)
            report.changed.append(there.element_id)
            if not there.pending:
                there.status, there.reviewed, there.review = Status.NEEDS_REVIEW, False, "required"
                triage.stamp([there])
            continue
        element = old_elements[old_id]
        place = max(
            (
                (_share(element, new_elements[n]), n)
                for n in waiting_new
                if n not in taken and new_elements[n].kind is element.kind
            ),
            default=(0.0, ""),
        )
        if place[0] >= SAME_PLACE:
            taken.add(place[1])
            report.changed.append(place[1])
        else:
            report.removed += 1
            report.removed_pages = sorted({*report.removed_pages, element.page + 1})
    if report.changed:
        review._recount(new)
    # Waiting items with nothing like them before.
    already = {*report.changed, *report.suggestion_changed}
    report.new = [n for n in waiting_new if n not in already]
    return report, changes


def _settled_by(old: Fix, new: Fix) -> bool:
    """Does the other reading the tool now has of an equation leave nothing to ask: the tool is
    sure of it, and it is what the person had typed?"""
    decided = old.status is not Status.REJECTED and not new.pending
    return decided and _proposal(old) == _proposal(new)


def _put_decision(target: Fix, source: Fix) -> None:
    """Copy what a decision can change from `source` onto `target` (`web.review.snapshot`'s
    fields), so the new fix reads exactly as the earlier one did after the decision.

    An accept is carried only where the tool proposes the same thing now (`_same_proposal`), so
    the new fix already has that proposal, made by the current pipeline (its MathML shape and
    reading): only the decision is copied, not the earlier result. An edit or a rejection is the
    person's own words and is copied whole, as `_onto` made it for the new item."""
    if source.status is Status.ACCEPTED:
        target.status = source.status
        target.reviewed = True
        return
    for name in ("equation", "figure", "heading", "table"):
        value = getattr(source, name)
        setattr(target, name, value.model_copy(deep=True) if value is not None else None)
    target.checks = [c.model_copy(deep=True) for c in source.checks]
    target.described = source.described  # the reviewer's words for an image kept as a picture
    target.by_hand = source.status is Status.EDITED
    target.status = source.status
    target.reviewed = True


def _put_back(fix: Fix, before: dict[str, Any]) -> None:
    later = {"described", "by_hand"}  # not in the snapshot of a fix that has none
    restored = Fix.model_validate(fix.model_dump(mode="json", exclude=later) | before)
    for name in ("equation", "figure", "heading", "table", "checks", "status", "reviewed", *later):
        setattr(fix, name, getattr(restored, name))


# --------------------------------------------------------------------------- the page


def told_again(job: Job) -> bool:
    """Is the job's report about the document converted again, and not about a revised upload?"""
    return bool((job.carried_json or {}).get("again"))


@dataclass(frozen=True)
class CarrySummary:
    """The carry report in decisions (a group is one), for the job
    page. Counted from the fixes as they are now: a carried decision the person has since
    changed is still "carried over" (it was), but a decision that is still waiting counts
    where it stands."""

    carried: int
    changed: int
    new: int
    removed: int
    changed_ids: list[str]
    new_ids: list[str]
    removed_pages: list[int]
    waiting: int  # of the changed and new ones, how many are still waiting now
    edits: int = 0  # edits to words, headings, added items and pages left out, carried
    edits_dropped: int = 0  # earlier edits whose item changed: to be made again
    not_applied: list[str] = field(default_factory=list)  # "Page 3: picture you added"

    @property
    def any(self) -> bool:
        return bool(
            self.carried
            or self.changed
            or self.new
            or self.removed
            or self.edits
            or self.edits_dropped
        )


def summary(report: CarryReport, result: DocumentResult) -> CarrySummary:
    fixes = {f.element_id: f for f in result.fixes}

    def count(ids: list[str]) -> int:
        return len(triage.units(fixes[i] for i in ids if i in fixes))

    changed_ids = [*report.changed, *report.suggestion_changed]
    waiting = triage.units(
        fixes[i] for i in [*changed_ids, *report.new] if i in fixes and fixes[i].pending
    )
    return CarrySummary(
        carried=count(report.carried),
        changed=count(changed_ids),
        new=count(report.new),
        removed=report.removed,
        changed_ids=changed_ids,
        new_ids=list(report.new),
        removed_pages=report.removed_pages,
        waiting=len(waiting),
        edits=len(report.edits),
        edits_dropped=report.edits_dropped,
        not_applied=[
            f"Page {page}: {words}" if page else words.capitalize()
            for kind, page in sorted(
                report.edits_not_applied, key=lambda item: (item[1] or 0, item[0])
            )
            for words in [NOT_REAPPLIED_WORDS[kind]]
        ],
    )

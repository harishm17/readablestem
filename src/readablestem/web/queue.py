"""The review screen's queue: the decisions the pipeline asked for, numbered, in order.

A reviewer makes decisions, not fixes: a fix that needs a decision is one, and so are the
fixes that share a `Fix.group_key`: the places of one page with the same doubt and the same
answer ("sg-" keys, `core.triage.join_places`), a stored result's repeated headings, and the
pages (or the pieces of handwriting) kept as images for one reason ("pg-" keys,
`web.review.is_kept_image`). The queue holds every decision the pipeline asked for
(`core.triage.tier_for`), in risk order (`core.triage.risk_rank`): band 1 first (what a
student cannot get any other way), then what may be wrong, then the weaker flags, and inside a
band in page and reading order. It is numbered from 1. A table kept as an image is a decision
like any other (keep the image, or use the grid read from the PDF). Numbers do not change
while the reviewer works (a decision's band is fixed when it is asked, `Fix.band`), so
"Decision 2 of 3" names the same thing before and after decision 1 is made; a decision is
*open* while any of its fixes is still waiting.

Counts are in decisions everywhere: the sentence at the top, the progress, the page list
(an open decision counts on the page of its first fix still waiting, so the pages add up
to the total) and the job page.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass

from readablestem.core import triage
from readablestem.core.types import DocumentResult, Element, Fix, Kind
from readablestem.web.review import (
    GROUP_KINDS,
    group_fixes,
    is_group_key,
    is_kept_image,
    is_page_group_key,
    is_same_group_key,
)


@dataclass(frozen=True)
class Decision:
    """One decision: a single fix, every place of a page with one doubt and one answer, every
    heading of a group, or every page kept as an image for one reason (reading order)."""

    # The element id, or the group key: "sg-p1-e4" (places of a page), "hg-p1-e7" (headings),
    # "pg-p2-e0" (pages).
    key: str
    number: int  # 1-based position in the queue
    kind: Kind
    fixes: tuple[Fix, ...]

    @property
    def is_group(self) -> bool:
        """A group of repeated headings."""
        return is_group_key(self.key)

    @property
    def is_page_group(self) -> bool:
        """Pages (or handwriting) kept as images for one reason."""
        return is_page_group_key(self.key)

    @property
    def is_same_group(self) -> bool:
        """Places of one page with the same doubt and the same answer."""
        return is_same_group_key(self.key)

    @property
    def open(self) -> bool:
        return any(f.pending for f in self.fixes)

    @property
    def waiting(self) -> list[Fix]:
        return [f for f in self.fixes if f.pending]

    @property
    def lead(self) -> Fix:
        """The fix the decision is shown with: the first one still waiting, else the
        first one."""
        return next(iter(self.waiting), self.fixes[0])


def _asked(fix: Fix) -> bool:
    return fix.kind in GROUP_KINDS and triage.tier_for(fix) == "required"


def decisions(result: DocumentResult) -> list[Decision]:
    """Every decision the pipeline asked for, in risk order, numbered from 1. A decision's band
    is fixed when it is asked (`Fix.band`), so deciding it does not move it or the others."""
    far = (1 << 30, 1 << 30)  # a fix whose element is missing goes last in its kind
    rank = {e.id: (e.page, e.order) for e in result.elements}
    ordered = [
        fix
        for group in group_fixes(result)
        for fix in sorted(
            (*group.pending, *group.optional, *group.done),
            key=lambda f: rank.get(f.element_id, far),
        )
        if _asked(fix)
    ]
    out: list[Decision] = []
    asked = sorted(
        triage.units(ordered),
        key=lambda u: (triage.risk_rank(u[0]), rank.get(u[0].element_id, far)),
    )
    for number, unit in enumerate(asked, start=1):
        first = unit[0]
        key = first.group_key
        if key and not (
            is_same_group_key(key) or first.kind is Kind.HEADING or is_kept_image(first)
        ):
            key = None
        out.append(Decision(key or first.element_id, number, first.kind, tuple(unit)))
    return out


def find(queue: list[Decision], key: str) -> Decision | None:
    """The decision named by `key`: its own key, or the id of any of its fixes."""
    for decision in queue:
        if decision.key == key or any(f.element_id == key for f in decision.fixes):
            return decision
    return None


def first_open(queue: list[Decision]) -> Decision | None:
    return next((d for d in queue if d.open), None)


def next_open(queue: list[Decision], after: Decision | None) -> Decision | None:
    """The next open decision after `after` in queue order, wrapping round; None when
    every decision is made."""
    if after is None:
        return first_open(queue)
    later = [d for d in queue if d.number > after.number and d.open]
    earlier = [d for d in queue if d.number < after.number and d.open]
    return next(iter(later or earlier), None)


def previous(queue: list[Decision], current: Decision | None) -> Decision | None:
    if current is None or current.number <= 1:
        return None
    return queue[current.number - 2]


def following(queue: list[Decision], current: Decision | None) -> Decision | None:
    if current is None or current.number >= len(queue):
        return None
    return queue[current.number]


def page_of(fix: Fix, elements: dict[str, Element]) -> int | None:
    """0-based page of a fix's element, None when the element is missing."""
    element = elements.get(fix.element_id)
    return element.page if element is not None else None


def open_by_page(queue: list[Decision], elements: dict[str, Element]) -> dict[int, int]:
    """0-based page -> open decisions on it, each counted once, on the page of its first
    fix still waiting; the pages kept as images for one reason count their decision on
    each of their pages (each page is waiting for it)."""
    counts: dict[int, int] = {}
    for decision in queue:
        if not decision.open:
            continue
        fixes = decision.waiting if decision.is_page_group else [decision.lead]
        pages = {page for f in fixes if (page := page_of(f, elements)) is not None}
        for page in pages:
            counts[page] = counts.get(page, 0) + 1
    return counts


def stopping_words(fixes: Iterable[Fix]) -> str:
    """The sentence at the stopping line (`core.triage.stopping_line`), or "" while a decision
    of the first three bands is open or nothing lower is left. It says what is left and that
    the document is still a draft: a reading of the lower bands can be wrong too, and nothing
    is shared while a decision is open."""
    line = triage.stopping_line(fixes)
    if not line.reached:
        return ""
    left = (
        "1 lower-risk decision is"
        if line.below_open == 1
        else (f"{line.below_open} lower-risk decisions are")
    )
    return (
        f"The higher-risk decisions are made. {left} left (a reading that passed every check "
        "with lower confidence, or a heading that repeats). The document stays a draft until "
        "every decision is made."
    )

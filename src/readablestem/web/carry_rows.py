"""A person's review edits follow their items when a document is converted again.

A `ReviewEdit` names its item by `Element.id`, a position: one block more above it, and the id
names another item. So when the new conversion is stored, each row and the ids in its snapshots
are changed to the id the item has now. No row is added: it is still the edit that person made,
at that time. An id whose item is not in the new file is marked (`GONE`): it then names nothing,
also when another item gets the id later, and carry-over does not read the row again.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from functools import cache
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from readablestem.core.types import INLINE_MARKER_RE, DocumentResult, inline_marker
from readablestem.web import carry, page_edits
from readablestem.web.db import Job, ReviewEdit
from readablestem.web.review import bump_result_version

GONE = "-gone"


def follow(
    session: Session, job: Job, became: Mapping[str, str], old: DocumentResult, new: DocumentResult
) -> None:
    """Change the job's rows, and an earlier report, to the ids of `new`. `became`: the new id of
    each item that was matched, by the earlier id. One not matched keeps its id where the same
    kind of item is in its place. When a row had to change, the document counts as written: a
    page drawn before, and Undo of the write before, name the old ids."""
    was, now = ({e.id: e for e in page_edits._everything(r)} for r in (old, new))
    taken = set(became.values())

    @cache
    def name(element_id: str) -> str:
        before, there = was.get(element_id), now.get(element_id)
        if element_id in became or (before is None and there is None):  # or not an item's id
            return became.get(element_id, element_id)
        if before is None or there is None:
            return element_id + GONE
        same = before.kind is there.kind and element_id not in taken
        same = same and carry._share(before, there) >= carry.SAME_PLACE
        return element_id if same else element_id + GONE

    changed = []
    for row in session.scalars(select(ReviewEdit).where(ReviewEdit.job_id == job.id)):
        said = [row.element_id, row.before, row.after]
        if (named := _named(said, name)) != said:
            changed.append((row, named))
    for row, named in changed:  # all of them, or none when one cannot be read
        row.element_id, row.before, row.after = named
    if changed:
        bump_result_version(job)
        if job.carried_json:
            job.carried_json = {k: _named(v, name) for k, v in job.carried_json.items()}


def _named(value: Any, name: Callable[[str], str], key: str = "id") -> Any:
    """`value` (an id, or a snapshot of a row) with each id in it as `name` gives it: the keys, the
    fields that hold one, and the inline equations of a text."""
    if isinstance(value, dict):
        return {name(k): _named(v, name, k) for k, v in value.items()}
    if isinstance(value, list):
        return [_named(v, name, key) for v in value]
    if not isinstance(value, str):
        return value
    if key == "id" or key.endswith("_id"):
        return name(value)
    return INLINE_MARKER_RE.sub(lambda m: inline_marker(name(m[1])), value)

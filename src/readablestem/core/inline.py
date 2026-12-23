"""The inline spans of an element, in one place (content model, decision 7).

An element's `text` is one plain string; what parts of it mean is kept beside it as spans,
offsets into `text` as stored (inline markers included): links (`Element.links`), raised and
lowered runs (`script_runs`) and marked runs (`runs`: struck text), and transcriber's notes
(`notes`: points, not stretches, and never part of the text). Every place that keeps spans
through a change of the text (a reviewer's text
edit, the ids rewritten when parts are combined), that empties them, or that writes them
(`pipeline.inline_text`, the LaTeX reader) goes through this module instead of naming the
fields one by one. The places where a further page's words begin (`Element.later_parts`) are
points of the text too and move with the spans. So a span kind added to `Element` is added
here once, and no edit, combine or writer can lose it silently by not knowing its field.

- `spans`: every span of an element, by field, for a writer;
- `moved`: every span moved to where its words are after a change of the text, with what
  was dropped because its words are gone, counted by kind;
- `cleared`: the update that takes every span off (an element whose text is gone);
- `add`: put one span on an element, in the field of its type (a reader filling spans).

A note is a point. It moves to the character before it when that one is still there (the
note comes after it), else to the one after it (the note comes before it), else to the end of
the block; it is never turned into text, and a reviewer's edit over its anchor cannot lose it.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from readablestem.core.types import Element, Link, Note, Run, ScriptRun

# Every field of `Element` that holds spans of its text (stretches: a start and an end).
SPAN_FIELDS = ("links", "script_runs", "runs")
# The field of the notes (points).
NOTE_FIELD = "notes"
# The field of the page breaks inside the text (points).
PARTS_FIELD = "later_parts"

type Span = Link | ScriptRun | Run | Note
# Where the span [start, end) of the old text is in the new one, or None when its words are
# not all there any more (the span is then dropped: it would cover other words).
type Move = Callable[[int, int], tuple[int, int] | None]


@dataclass(frozen=True)
class Spans:
    """An element's spans, each kind in the order it was stored."""

    links: tuple[Link, ...] = ()
    scripts: tuple[ScriptRun, ...] = ()
    runs: tuple[Run, ...] = ()
    notes: tuple[Note, ...] = ()

    def __bool__(self) -> bool:
        return bool(self.links or self.scripts or self.runs or self.notes)


def spans(element: Element) -> Spans:
    return Spans(
        tuple(element.links),
        tuple(element.script_runs),
        tuple(element.runs),
        tuple(element.notes),
    )


def kind_of(span: Span) -> str:
    """What a span is, as a count of dropped spans names it: "link", "script", "note", or a
    run's own kind ("deleted")."""
    if isinstance(span, Link):
        return "link"
    if isinstance(span, ScriptRun):
        return "script"
    if isinstance(span, Note):
        return "note"
    return span.kind


def point_moved(move: Move, at: int, length: int | None) -> int | None:
    """Where the point `at` of the old text is in the new one: just after the character before
    it when `move` says that one is still there, else just before the character after it,
    else `length` (the end of the new text; None: the point has no place and is dropped)."""
    if at > 0 and (place := move(at - 1, at)) is not None:
        return place[1]
    if (place := move(at, at + 1)) is not None:
        return place[0]
    return length


def moved(
    element: Element,
    move: Move,
    *,
    target: Callable[[str], str] | None = None,
    length: int | None = None,
) -> tuple[dict[str, Any], Counter[str]]:
    """Every span of `element` moved by `move`, as an update for `element.model_copy`, and
    how many were dropped by kind (`kind_of`). `target` renames the element a link points
    at (combine rewrites ids); a web link has no target and keeps its address. `length` is
    the length of the new text: a note whose neighbours are both gone goes to its end (None:
    such a note is dropped, for a caller that cuts the text into parts, where another part
    keeps it)."""
    update: dict[str, Any] = {}
    dropped: Counter[str] = Counter()
    for name in SPAN_FIELDS:
        kept = []
        for span in getattr(element, name):
            place = move(span.start, span.end)
            if place is None:
                dropped[kind_of(span)] += 1
                continue
            change: dict[str, Any] = {"start": place[0], "end": place[1]}
            if target is not None and isinstance(span, Link) and span.target_id:
                change["target_id"] = target(span.target_id)
            kept.append(span.model_copy(update=change))
        update[name] = kept
    notes = []
    for note in element.notes:
        at = point_moved(move, note.at, length)
        if at is None:
            dropped["note"] += 1
            continue
        notes.append(note.model_copy(update={"at": at}))
    update[NOTE_FIELD] = notes
    places = [(part, point_moved(move, part.at, length)) for part in element.later_parts]
    update[PARTS_FIELD] = [
        part.model_copy(update={"at": at}) for part, at in places if at is not None
    ]
    return update, dropped


def cleared() -> dict[str, Any]:
    """The update that takes every span off an element (its text is gone)."""
    return {name: [] for name in (*SPAN_FIELDS, NOTE_FIELD, PARTS_FIELD)}


def add(element: Element, span: Span) -> None:
    """Put `span` on `element`, in the field that holds its type."""
    if isinstance(span, Link):
        element.links.append(span)
    elif isinstance(span, ScriptRun):
        element.script_runs.append(span)
    elif isinstance(span, Note):
        element.notes.append(span)
    else:
        element.runs.append(span)

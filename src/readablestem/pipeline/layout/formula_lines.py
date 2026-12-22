"""The text lines of a group of formulas drawn as outlines, read from the rows beside them.

Outlined marks are grouped into formulas by distance alone (`figures._cluster` at
`FORMULA_GAP`, 12 pt in both directions), and two lines of text are about 6 pt apart: the
ink of formulas on different lines of text would be one picture, and the reading would take it
for one formula, the words around it in the wrong order. `lines_of` is the one place that says
which marks stand on which line, for every place that groups outlined marks
(`figures._inline_formulas` and `_formulas_in_a_box`, `page._leftover_drawings`,
`inline_runs._row_pieces`).

A group's ink is merged into bands, one per run of marks whose paths overlap vertically. A
tall mark (a bracket, a brace, a radical) across two lines merges them into one band. Each band
goes with the row of the page's text it stands beside (`_lines_by_rows`), as a raster picture's
lines do. Two such lines are different formulas (`_kept_together`) when either has words beside
it (an inline formula belongs to its own line, and is cut from the display lines above and below
it), when the lower one starts a list item (an item tag at its left: `lists.is_item_tag`, the one
recogniser the list code reads, so "(a)", "c)" and "49. [T]" are told from a formula's own
characters) or when both have an equation number of their own beside them (a numbered `align`:
each line is its own equation, and keeps its own number as its label; one number for a whole
display, beside one line or centred between them, cuts nothing). Otherwise they are the same text
and stay one formula: the steps of a worked derivation under a sentence, an aligned display with
one number, the second line of an exercise's formula that wraps with no marker of its own.

A line of ink is cut once more where a word of the page's text stands between its marks
(`_split_at_words`, `Prose.words`: typed characters that are no part of a formula,
`apart.set_apart`): the ink of "f(x) for all x" with its words typed is two formulas, and the
picture of each holds only its own marks.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Protocol

from readablestem.core.types import BBox, union
from readablestem.pipeline.layout.drawings import is_equation_number
from readablestem.pipeline.layout.glyphs import _Char
from readablestem.pipeline.layout.lists import is_item_tag
from readablestem.pipeline.layout.shared import _Path, _Row

# A row stands beside a line of formula ink when it covers this share of its own height of the
# line's vertical extent and is within a row size of it sideways (the test `_row_lanes` makes
# for a raster picture); a list marker is at the line's left within MARKER_REACH row sizes.
BESIDE_COVER = 0.6
MARKER_REACH = 3.0


class Prose(Protocol):
    """What the page's text says about a row (`figures._Prose`): `row` holds a word, not only
    maths (the call); `words(row)` are its typed characters that are no part of a formula
    (`apart.set_apart`)."""

    def __call__(self, row: _Row) -> bool: ...

    def words(self, row: _Row) -> Sequence[_Char]: ...


def _box_of(paths: Sequence[_Path]) -> BBox:
    return union(p.bbox for p in paths)


def _bands(paths: Sequence[_Path]) -> list[list[_Path]]:
    """`paths` as runs whose vertical extents overlap, top to bottom."""
    bands: list[list[_Path]] = []
    bottom = 0.0
    for path in sorted(paths, key=lambda p: p.bbox[1]):
        if bands and path.bbox[1] <= bottom:
            bands[-1].append(path)
            bottom = max(bottom, path.bbox[3])
        else:
            bands.append([path])
            bottom = path.bbox[3]
    return bands


def _alongside(box: BBox, row: _Row) -> bool:
    """Is `row` on the line of the ink in `box`: not vertical or absorbed, and covering
    BESIDE_COVER of the smaller of the two heights of it?"""
    if row.vertical or row.absorbed:
        return False
    return min(row.y1, box[3]) - max(row.y0, box[1]) >= BESIDE_COVER * min(
        row.height, box[3] - box[1]
    )


def _item_marker(box: BBox, row: _Row) -> bool:
    """Is `row` a list marker or exercise number at the left of the ink in `box`? A new item
    starts there."""
    return (
        _alongside(box, row)
        and (row.marker is not None or row.exercise_number or is_item_tag(_ink(row)))
        and row.x1 <= box[0] + 2
        and box[0] - row.x1 <= MARKER_REACH * row.size
    )


def _numbered(box: BBox, row: _Row) -> bool:
    """Is `row` an equation number of its own at the right of the ink in `box`, on its line? The
    same "(1)" is an item tag at the left of the ink (`_item_marker`): the side tells them apart."""
    return _alongside(box, row) and is_equation_number(_ink(row)) and row.x0 >= box[2] - 2


def _words_beside(box: BBox, row: _Row, has_prose: Prose) -> bool:
    """Is `row` words standing beside the ink in `box`, within a row size of it sideways?"""
    return (
        _alongside(box, row)
        and max(row.x0 - box[2], box[0] - row.x1) <= row.size
        and has_prose(row)
    )


def _beside(box: BBox, row: _Row, has_prose: Prose) -> bool:
    """Does `row` say that the ink in `box` is a line of its own: words beside it on its line, a
    list marker or exercise number at its left, or an equation number at its right?"""
    return _item_marker(box, row) or _words_beside(box, row, has_prose) or _numbered(box, row)


def _lines_by_rows(
    bands: Sequence[Sequence[_Path]], rows: Sequence[_Row], has_prose: Prose
) -> list[list[_Path]]:
    """`bands` grouped by the row of text each stands beside (`_beside`, the row it overlaps
    most); a band beside no row (a sum's limit, an accent) goes with the nearest band that is."""
    boxes = [_box_of(band) for band in bands]
    owners: dict[int, _Row] = {}
    for i, box in enumerate(boxes):
        beside = [r for r in rows if _beside(box, r, has_prose)]
        if beside:
            owners[i] = max(beside, key=lambda r: min(r.y1, box[3]) - max(r.y0, box[1]))
    lines: list[list[_Path]] = []
    last: _Row | None = None
    for band, box in zip(bands, boxes, strict=True):
        near = min(
            owners,
            key=lambda k: max(boxes[k][1] - box[3], box[1] - boxes[k][3]),
            default=None,
        )
        row = None if near is None else owners[near]
        if not lines or row is not last:
            lines.append([])
        lines[-1].extend(band)
        last = row
    return lines


def _ink(row: _Row) -> str:
    return "".join(c.c for c in row.ink)


def lines_of(paths: Sequence[_Path], rows: Sequence[_Row], has_prose: Prose) -> list[list[_Path]]:
    """`paths`, the marks of formulas drawn as outlines, as one list to a formula, top to
    bottom and left to right: the lines of text they stand on, each boundary between two lines
    cut only when the rows near them (`rows`) say the lines are different text (see the module's
    text), and a line cut again where a word of the text stands between its ink
    (`_split_at_words`); `[paths]` when they stand on one line with no word in it. A path is
    never split: one that reaches across two lines keeps them in one band."""
    lines = _lines_by_rows(_bands(paths), rows, has_prose)
    formulas = [list(paths)] if len(lines) < 2 else _kept_together(lines, rows, has_prose)
    return [part for formula in formulas for part in _split_at_words(formula, rows, has_prose)]


def _split_at_words(
    paths: Sequence[_Path], rows: Sequence[_Row], has_prose: Prose
) -> list[list[_Path]]:
    """`paths` cut wherever a word of the page's text (`Prose.words`: a typed character that is
    no part of a formula) stands in a gap of their ink, on their line: the ink of "f(x) for all
    x" with its words typed is two formulas, and the picture of each holds its own marks only. A
    typed maths character in the gap (an equals sign) is no word and cuts nothing; nor is a
    word under a mark that reaches across it (a radical's bar)."""
    box = _box_of(paths)
    centres = sorted(
        (c.x0 + c.x1) / 2
        for r in rows
        if _alongside(box, r)
        for c in has_prose.words(r)
        if box[0] < (c.x0 + c.x1) / 2 < box[2] and box[1] <= (c.y0 + c.y1) / 2 <= box[3]
    )
    if not centres:
        return [list(paths)]
    parts: list[list[_Path]] = []
    reach = float("-inf")
    for path in sorted(paths, key=lambda p: p.bbox[0]):
        if not parts or (path.bbox[0] > reach and any(reach < x < path.bbox[0] for x in centres)):
            parts.append([])
        parts[-1].append(path)
        reach = max(reach, path.bbox[2])
    return parts


def _kept_together(
    lines: Sequence[Sequence[_Path]], rows: Sequence[_Row], has_prose: Prose
) -> list[list[_Path]]:
    """`lines` as one list to a formula: two consecutive lines are cut when the rule above says
    they are different text, and are one list otherwise."""
    boxes = [_box_of(line) for line in lines]
    words = [any(_words_beside(box, r, has_prose) for r in rows) for box in boxes]
    items = [any(_item_marker(box, r) for r in rows) for box in boxes]
    numbers = [any(_numbered(box, r) for r in rows) for box in boxes]
    formulas = [list(lines[0])]
    for i in range(1, len(lines)):
        if words[i - 1] or words[i] or items[i] or (numbers[i - 1] and numbers[i]):
            formulas.append(list(lines[i]))
        else:
            formulas[-1].extend(lines[i])
    return formulas

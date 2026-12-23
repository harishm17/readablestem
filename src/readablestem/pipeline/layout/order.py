"""The parts of reading order that the region tree (`regions.py`) asks: top-down order inside a
region and the section break.
"""

from __future__ import annotations

import bisect
from collections.abc import Iterable, Sequence

from readablestem.core.types import BBox


class _ColumnExtent:
    """Where one column has content: bridged bands, plus item tops and bottoms."""

    def __init__(self, boxes: list[BBox], body: float) -> None:
        self.bands = _bands(boxes, 2.0 * body)
        self.band_tops = [y0 for y0, _ in self.bands]
        # The column's text width: a line as wide as that is a line of a paragraph.
        self.width = max((b[2] for b in boxes), default=0.0) - min(
            (b[0] for b in boxes), default=0.0
        )
        self.tops = sorted(b[1] for b in boxes)
        self.bottoms = sorted(b[3] for b in boxes)

    def overlaps(self, y0: float, y1: float) -> bool:
        k = bisect.bisect_left(self.band_tops, y1) - 1  # last band starting above y1
        return k >= 0 and self.bands[k][1] > y0

    def first_top_from(self, y: float) -> float | None:
        k = bisect.bisect_left(self.tops, y)
        return self.tops[k] if k < len(self.tops) else None

    def last_bottom_to(self, y: float) -> float | None:
        k = bisect.bisect_right(self.bottoms, y)
        return self.bottoms[k - 1] if k else None


FULL_LINE = 0.9  # share of its column's width at which a single item is a full line of text


def _section_break(box: BBox, own: _ColumnExtent, other: _ColumnExtent, body: float) -> bool:
    """Is this narrow item really full-width: a heading at a break across both columns?

    The other column must have nothing beside it but more content below, the item must
    stand apart from its own column's content above (a block gap, not the next line of a
    paragraph), and both columns must resume below it at about the same height. A
    heading inside one column, beside a large gap in the other (space around an equation
    or before a Word "Heading 1"), fails the last test and stays in its column.
    """
    if other.overlaps(box[1], box[3]):
        return False
    if box[2] - box[0] >= FULL_LINE * own.width:
        return False  # a line of a paragraph, as wide as its column; a heading is shorter
    other_below = other.first_top_from(box[3])
    if other_below is None:
        return False
    above = own.last_bottom_to(box[1] + 0.25 * body)
    if above is not None and box[1] - above < 0.8 * body:
        return False  # the next line of a paragraph, not a block on its own
    own_below = own.first_top_from(box[3] - 0.25 * body)
    return own_below is not None and other_below >= own_below - 0.5 * body


def _bands(boxes: list[BBox], bridge: float) -> list[tuple[float, float]]:
    """Vertical extents of one column, closing gaps smaller than `bridge`."""
    bands: list[list[float]] = []
    for _, y0, _, y1 in sorted(boxes, key=lambda b: b[1]):
        if bands and y0 <= bands[-1][1] + bridge:
            bands[-1][1] = max(bands[-1][1], y1)
        else:
            bands.append([y0, y1])
    return [(a, b) for a, b in bands]


def _top_down(boxes: Sequence[BBox], members: Iterable[int], *, earlier: bool = False) -> list[int]:
    """Top to bottom; items overlapping vertically by half their height go left to right.

    Only items of comparable height share a line: a tall box (a panel or figure with text
    inside or beside it) would otherwise pull everything it spans into one "line" and
    order it by x instead of top to bottom.

    With `earlier` an item that misses the last line because its height is
    more than three times that of the line's first item (or the other way round), and that
    starts above the bottom of that first item (it stands beside it, not under it), goes to
    the line before that one if it fits there (one line back, no further). Three figures side
    by side whose tops differ by a few points with a short row between two of them (the label
    of one) were three lines, because the short row, sorted between them, could not share a
    line with a figure: the figure on the right of the row was read after the one on its left,
    and the third before them both. Items that miss the last line for any other reason start
    a line, as before.
    """
    ordered = sorted(members, key=lambda i: (boxes[i][1], boxes[i][0]))
    lines: list[list[int]] = []
    for i in ordered:
        box = boxes[i]
        target: list[int] | None = None
        for k, line in enumerate(reversed(lines)):
            anchor = boxes[line[0]]
            overlap = min(anchor[3], box[3]) - max(anchor[1], box[1])
            smaller = min(anchor[3] - anchor[1], box[3] - box[1])
            larger = max(anchor[3] - anchor[1], box[3] - box[1])
            if smaller > 0 and overlap >= 0.5 * smaller and larger <= 3 * smaller:
                target = line
                break
            if not (earlier and k == 0 and larger > 3 * smaller and box[1] < anchor[3]):
                break  # no reason to look further back
        if target is None:
            lines.append([i])
        else:
            target.append(i)
    return [i for line in lines for i in sorted(line, key=lambda i: boxes[i][0])]

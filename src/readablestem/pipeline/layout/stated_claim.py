"""The tables a tagged page states, claimed in place of the detector's for the same table.

`run` is the stated-table step of `layout.tables._claim_tables`. For each `Table` the file states
(`stated_tables`) that the page bears out, it makes the page's table from the stated grid: the
rows and columns the file gives, where the page paints them, and the words of the page in the
cells. A table the page does not bear out is searched again by the detector on its own part of
the page, so a table that fails a check is no worse off than before, and a neighbour it was
merged with is not lost. What the file does not state is left to the detector as before."""

from __future__ import annotations

import logging
from collections.abc import Callable, Sequence
from typing import cast

import pymupdf

from readablestem.core.types import BBox
from readablestem.pipeline import tables
from readablestem.pipeline.layout import stated
from readablestem.pipeline.layout import stated_tables as stt
from readablestem.pipeline.layout.context import _Document
from readablestem.pipeline.layout.inline_runs import _classify_row, _too_little_for_equation
from readablestem.pipeline.layout.lists import is_item_tag
from readablestem.pipeline.layout.rows import _merge_baselines
from readablestem.pipeline.layout.shared import _Row

log = logging.getLogger(__name__)

REASON_STATED = "stated table grid"
REASON_STATED_FALLBACK = "stated grid refused: scoped detector"
CAPTION_BAND = 48.0  # points above and below a refused table that its search takes lines in
SCOPE_SHARE = 0.7  # a detector box this far inside a refused table's part is the table's own

# How far a table's painted extent may reach past its characters. A grid's last row or column
# of text is a few points short of the rule that closes it; the search for the rule is bounded
# so a hostile page cannot make it long, but it stops where the page says the table stops (a
# character the tree gives to something else, another table, the table's own border), not at a
# distance. Fitted on 37 tables from three producers (Word, PDFMaker, Quartz): 48 points or 1.5
# cells for the first step, 6 points for a rule that continues one already reached.
FIRST_STEP = 48.0
CHAIN_GAP = 6.0
MAX_STEPS = 10
RULE_THIN = 3.0  # points: a rule or a rule's thickness this thin
RULE_SHARE = (
    0.5  # of the box's height or width: a line is a rule of the grid where its pieces cover it
)

# A row with no character, no fill and no rule across it is the whitespace between two rows, not
# a row of the table (a worksheet row to write in is taller, or has a rule). Fitted on the five
# census tables that have one.
SPACER_MAX_HEIGHT = 24.0
SPACER_RULE_SHARE = 0.6  # of the table's width, for a rule inside a row or on both its edges
SPACER_FILL_SHARE = 0.3  # of the row's height

# A path or a rule is part of a Figure of the table where this share of it is inside the Figure (or
# of the Figure inside it): a drawing in a cell is not the table's border.
FIGURE_SHARE = 0.8
CELL = 8.0  # points: the side of a square of `_Boxes`' grid

Obstacles = list[BBox]
Spend = Callable[[int], None]  # takes units of work from the page's budget (`stated._Tree.spend`)


def _centre(b: BBox) -> tuple[float, float]:
    return (b[0] + b[2]) / 2, (b[1] + b[3]) / 2


def _box_in(box: BBox, outer: BBox, share: float) -> bool:
    """Is at least `share` of `box` inside `outer`?"""
    ix = min(box[2], outer[2]) - max(box[0], outer[0])
    iy = min(box[3], outer[3]) - max(box[1], outer[1])
    area = max((box[2] - box[0]) * (box[3] - box[1]), 1e-6)
    return ix > 0 and iy > 0 and ix * iy >= share * area


def _centre_in(b: BBox, box: BBox, pad: float = 0.0) -> bool:
    cx, cy = _centre(b)
    return box[0] - pad <= cx <= box[2] + pad and box[1] - pad <= cy <= box[3] + pad


class _Boxes:
    """The boxes of a table's Figures on a grid of `CELL`-point squares, so that asking about one
    path costs the Figures near it and not all of them (a table of thousands of Figures and a
    page of thousands of rules would otherwise be thousands of times thousands of questions).
    Both questions rest on one fact: a box with `FIGURE_SHARE` (over a half) of its area in
    another has its centre in it. Registering the boxes and every question are charged, so a page
    that still asks too much (all its Figures in one square) runs out of budget (`spend`)."""

    def __init__(self, boxes: Sequence[BBox], width: float, height: float, spend: Spend) -> None:
        self.boxes = list(boxes)
        self.spend = spend
        self.nx, self.ny = int(width // CELL) + 1, int(height // CELL) + 1
        self.holding: dict[tuple[int, int], list[int]] = {}  # square -> the boxes that touch it
        self.centred: dict[tuple[int, int], list[int]] = {}  # square -> the boxes centred in it
        self.asked: dict[tuple[str, BBox], bool] = {}  # the answers given: a path is asked of often
        for k, b in enumerate(self.boxes):
            (i0, j0), (i1, j1) = self._cell(b[0], b[1]), self._cell(b[2], b[3])
            spend((i1 - i0 + 1) * (j1 - j0 + 1))
            for i in range(i0, i1 + 1):
                for j in range(j0, j1 + 1):
                    self.holding.setdefault((i, j), []).append(k)
            self.centred.setdefault(self._cell(*_centre(b)), []).append(k)

    def _cell(self, x: float, y: float) -> tuple[int, int]:
        return min(max(int(x // CELL), 0), self.nx - 1), min(max(int(y // CELL), 0), self.ny - 1)

    def holds(self, box: BBox) -> bool:
        """Is `box` (a path's) `FIGURE_SHARE` inside one of the Figures?"""
        if ("holds", box) not in self.asked:
            near = self.holding.get(self._cell(*_centre(box)), ())
            self.spend(len(near) + 1)
            self.asked["holds", box] = any(_box_in(box, self.boxes[k], FIGURE_SHARE) for k in near)
        return self.asked["holds", box]

    def inside(self, box: BBox) -> bool:
        """Is one of the Figures `FIGURE_SHARE` inside `box`?"""
        if ("inside", box) in self.asked:
            return self.asked["inside", box]
        (i0, j0), (i1, j1) = self._cell(box[0], box[1]), self._cell(box[2], box[3])
        squares = (i1 - i0 + 1) * (j1 - j0 + 1)
        if squares > len(self.centred):  # fewer squares hold a Figure's centre than the box spans
            near = [
                k
                for (i, j), ks in self.centred.items()
                if i0 <= i <= i1 and j0 <= j <= j1
                for k in ks
            ]
        else:
            near = [
                k
                for i in range(i0, i1 + 1)
                for j in range(j0, j1 + 1)
                for k in self.centred.get((i, j), ())
            ]
        self.spend(min(squares, len(self.centred)) + len(near) + 1)
        self.asked["inside", box] = any(_box_in(self.boxes[k], box, FIGURE_SHARE) for k in near)
        return self.asked["inside", box]

    def at(self, x: float, y: float) -> bool:
        """Does the point lie in one of the Figures?"""
        near = self.holding.get(self._cell(x, y), ())
        self.spend(len(near) + 1)
        return any(
            self.boxes[k][0] <= x <= self.boxes[k][2] and self.boxes[k][1] <= y <= self.boxes[k][3]
            for k in near
        )


def _limits(box: BBox, obstacles: Obstacles, page: BBox) -> BBox:
    """How far the box may grow on each side (x0, y0, x1, y1) before it leaves the page or takes in
    something the page says is not the table's: the nearest obstacle beyond each side that
    overlaps the box's span there. An obstacle is beyond a side by its centre; it limits growth
    there even where its edge is a point or two inside the box (a line of text close under the
    last row). One that holds the box's own centre is beyond no side: it is the extent of a
    refused table whose cells lie scattered over the page, with this table among them, and the
    characters in it are obstacles of their own."""
    x0, y0, x1, y1 = box
    left, top, right, bottom = page
    bx, by = _centre(box)
    for o in obstacles:
        if o[0] <= bx <= o[2] and o[1] <= by <= o[3]:
            continue
        cx, cy = _centre(o)
        across = min(o[2], x1) - max(o[0], x0) > 0
        along = min(o[3], y1) - max(o[1], y0) > 0
        if across and cy <= y0:
            top = max(top, o[3])
        elif across and cy >= y1:
            bottom = min(bottom, o[1])
        if along and cx <= x0:
            left = max(left, o[2])
        elif along and cx >= x1:
            right = min(right, o[0])
    return min(left, x0), min(top, y0), max(right, x1), max(bottom, y1)


def _extend(
    box: BBox,
    paths: Sequence[tables.PathLike],
    taken: set[int],
    figures: _Boxes,
    pitch: tuple[float, float],
    obstacles: Obstacles,
    page: BBox,
    charge: Spend,
    shape: tuple[int, int] = (0, 0),
    bare: tuple[bool, bool, bool, bool] = (False, False, False, False),
) -> BBox:
    """The painted extent of a stated grid: the box of its characters grown along the rules and
    shading that continue it. A side whose edge lies on a drawn rule (the table's own border) is
    where the table stops there, unless the table states columns (rows) beyond the characters on
    that side (`bare`: left, top, right, bottom): a rule the text of the next column sits flush
    against is then the edge of an empty column, not the border, and the box goes on over the
    empty columns' rules to the drawn border. On the others the first step takes, per side, the
    nearest rule within one row (column) pitch, the cell padding beyond the last text; later steps
    only a rule within `CHAIN_GAP` of the edge reached, except along a direction in which the box
    spans fewer columns (rows) than the table states (`shape`: columns, rows): an empty column has
    no text to put the box beside its rule. Growth never takes a rule or fill that another table
    has claimed (`taken`), or one in a Figure of the table (`figures`: a drawing in a cell is not
    its border), and never crosses what `_limits` says: the page's edge, a neighbour, a character
    the tree gives to something else. A side that is closed on a rule takes the rule's middle
    only within those limits."""
    px, py = pitch
    reach = max(px * max(shape[0], 1), py * max(shape[1], 1)) + MAX_STEPS * CHAIN_GAP
    window = (box[0] - reach, box[1] - reach, box[2] + reach, box[3] + reach)
    charge(len(paths))
    near = [
        (i, p)
        for i, p in enumerate(paths)
        if i not in taken
        and p.bbox[2] >= window[0]
        and p.bbox[0] <= window[2]
        and p.bbox[3] >= window[1]
        and p.bbox[1] <= window[3]
        and not figures.holds(p.bbox)
    ]
    candidates = []
    for _, p in near:
        x0, y0, x1, y1 = p.bbox
        w, h = x1 - x0, y1 - y0
        if p.curved:  # a rounded frame around the grid
            if _box_in(box, p.bbox, 0.9) and w * h <= 1.5 * (box[2] - box[0]) * (box[3] - box[1]):
                candidates.append(("f", x0, y0, x1, y1))
        elif h <= RULE_THIN and w > 2 * RULE_THIN and p.kind != "vrule":
            candidates.append(("h", x0, y0, x1, y1))
        elif w <= RULE_THIN and h > 2 * RULE_THIN and p.kind != "hrule":
            candidates.append(("v", x0, y0, x1, y1))
        elif w > RULE_THIN and h > RULE_THIN:
            if p.kind == "shape" and not p.filled:  # a ruled cell: its sides are rules
                candidates += [
                    ("c", x0, y0, x1, y1),
                    ("h", x0, y0, x1, y0),
                    ("h", x0, y1, x1, y1),
                    ("v", x0, y0, x0, y1),
                    ("v", x1, y0, x1, y1),
                ]
            else:
                candidates.append(("f", x0, y0, x1, y1))
    bx0, by0, bx1, by1 = box
    charge(len(obstacles))
    sx0, sy0, sx1, sy1 = _limits(box, obstacles, page)
    # a side that lies on a rule is closed; the box reaches the rule's middle where it is just out
    closed = [False] * 4  # left, top, right, bottom
    for kind, x0, y0, x1, y1 in candidates:
        if kind == "h" and min(x1, bx1) - max(x0, bx0) >= 0.5 * min(x1 - x0, bx1 - bx0):
            yy = (y0 + y1) / 2
            if abs(yy - by0) <= RULE_THIN and not bare[1]:
                closed[1], by0 = True, min(by0, max(yy, sy0))
            if abs(yy - by1) <= RULE_THIN and not bare[3]:
                closed[3], by1 = True, max(by1, min(yy, sy1))
        elif kind == "v" and min(y1, by1) - max(y0, by0) >= 0.5 * min(y1 - y0, by1 - by0):
            xx = (x0 + x1) / 2
            if abs(xx - bx0) <= RULE_THIN and not bare[0]:
                closed[0], bx0 = True, min(bx0, max(xx, sx0))
            if abs(xx - bx1) <= RULE_THIN and not bare[2]:
                closed[2], bx1 = True, max(bx1, min(xx, sx1))
    for step in range(MAX_STEPS):
        before = (bx0, by0, bx1, by1)
        charge(len(obstacles))
        lx0, ly0, lx1, ly1 = _limits(before, obstacles, page)
        bw, bh = bx1 - bx0, by1 - by0
        spanned_x, spanned_y = {0.0}, {0.0}  # the rules inside the box, by position
        for kind, x0, y0, x1, y1 in candidates:
            xx, yy = (x0 + x1) / 2, (y0 + y1) / 2
            if (
                kind == "v"
                and min(y1, by1) - max(y0, by0) >= 0.5 * min(y1 - y0, bh)
                and bx0 + RULE_THIN < xx < bx1 - RULE_THIN
            ):
                spanned_x.add(round(xx))
            elif (
                kind == "h"
                and min(x1, bx1) - max(x0, bx0) >= 0.5 * min(x1 - x0, bw)
                and by0 + RULE_THIN < yy < by1 - RULE_THIN
            ):
                spanned_y.add(round(yy))
        # the next column (row) is as wide (high) as those the box has, by up to half again
        reach_x = px if step == 0 else CHAIN_GAP
        reach_y = py if step == 0 else CHAIN_GAP
        if step and len(spanned_x) < shape[0]:
            reach_x = max(px, 1.5 * bw / len(spanned_x))
        if step and len(spanned_y) < shape[1]:
            reach_y = max(py, 1.5 * bh / len(spanned_y))
        # per side: the nearest rule beyond the edge, within reach (and inside the limits)
        best: dict[str, tuple[float, float]] = {}

        def offer(
            side: str, distance: float, where: float, best: dict[str, tuple[float, float]] = best
        ) -> None:
            if distance < best.get(side, (1e9, 0.0))[0]:
                best[side] = (distance, where)

        for kind, x0, y0, x1, y1 in candidates:
            ox, oy = min(x1, bx1) - max(x0, bx0), min(y1, by1) - max(y0, by0)
            if kind == "h" and ox >= 0.5 * min(x1 - x0, bw):
                yy = (y0 + y1) / 2
                if not closed[1] and ly0 <= yy < by0 and by0 - yy <= reach_y:
                    offer("top", by0 - yy, yy)
                elif not closed[3] and by1 < yy <= ly1 and yy - by1 <= reach_y:
                    offer("bottom", yy - by1, yy)
            elif kind == "v" and oy >= 0.5 * min(y1 - y0, bh):
                xx = (x0 + x1) / 2
                if not closed[0] and lx0 <= xx < bx0 and bx0 - xx <= reach_x:
                    offer("left", bx0 - xx, xx)
                elif not closed[2] and bx1 < xx <= lx1 and xx - bx1 <= reach_x:
                    offer("right", xx - bx1, xx)
            elif kind == "c" and ox > 0 and oy > 0:
                # a ruled cell that lies along a row (column) of the grid is the grid's: its far
                # side is where the grid goes on to
                if oy >= 0.5 * min(y1 - y0, bh):
                    if not closed[0] and x0 < bx0:
                        offer("left", 0.0, max(x0, lx0))
                    if not closed[2] and x1 > bx1:
                        offer("right", 0.0, min(x1, lx1))
                if ox >= 0.5 * min(x1 - x0, bw):
                    if not closed[1] and y0 < by0:
                        offer("top", 0.0, max(y0, ly0))
                    if not closed[3] and y1 > by1:
                        offer("bottom", 0.0, min(y1, ly1))
            elif kind == "f" and ox > 0 and oy > 0:
                if ox * oy >= 0.5 * min((x1 - x0) * (y1 - y0), bw * bh):  # shading under the grid
                    if not closed[0] and x0 < bx0:
                        offer("left", 0.0, max(x0, lx0))
                    if not closed[1] and y0 < by0:
                        offer("top", 0.0, max(y0, ly0))
                    if not closed[2] and x1 > bx1:
                        offer("right", 0.0, min(x1, lx1))
                    if not closed[3] and y1 > by1:
                        offer("bottom", 0.0, min(y1, ly1))
        if "top" in best:
            by0 = min(by0, best["top"][1])
        if "bottom" in best:
            by1 = max(by1, best["bottom"][1])
        if "left" in best:
            bx0 = min(bx0, best["left"][1])
        if "right" in best:
            bx1 = max(bx1, best["right"][1])
        if (bx0, by0, bx1, by1) == before:
            break
    return bx0, by0, bx1, by1


def _on_frame(p: tables.PathLike, box: BBox) -> bool:
    """Is the path the table's own frame: a rule no longer than the box that lies along one of its
    edges, a ruled cell no larger than the box that lies over it by more than a rule's thickness
    (either may reach out of the box where growth was stopped), or a path that is
    `FIGURE_SHARE` inside the box padded by 3 points? A path that only touches that band (a
    drawing close under the table) is not the table's."""
    b = p.bbox
    width, height = box[2] - box[0], box[3] - box[1]
    w, h = b[2] - b[0], b[3] - b[1]
    if h <= RULE_THIN and w <= width:  # a horizontal rule on the top or the bottom edge
        along = min(b[2], box[2]) - max(b[0], box[0]) >= 0.5 * min(w, width)
        if along and min(abs(b[1] - box[1]), abs(b[3] - box[3])) <= RULE_THIN:
            return True
    if w <= RULE_THIN and h <= height:  # a vertical one, on the left or the right edge
        along = min(b[3], box[3]) - max(b[1], box[1]) >= 0.5 * min(h, height)
        if along and min(abs(b[0] - box[0]), abs(b[2] - box[2])) <= RULE_THIN:
            return True
    if p.kind == "shape" and not p.filled and w <= width and h <= height:
        lies = (min(b[2], box[2]) - max(b[0], box[0]), min(b[3], box[3]) - max(b[1], box[1]))
        if min(lies) > RULE_THIN:
            return True
    return _box_in(b, (box[0] - 3, box[1] - 3, box[2] + 3, box[3] + 3), FIGURE_SHARE)


def _claim_paths(
    paths: Sequence[tables.PathLike], box: BBox, taken: set[int], figures: _Boxes, charge: Spend
) -> set[int]:
    """`tables._claimed_paths` for the grid's painted extent, less what another table claimed and
    what a Figure of the table holds (a drawing in a cell stays a drawing), with the rounded
    frame that is the table's outline, and with the pieces of the table's own frame that reach
    out of the box where growth was stopped (`_on_frame`: a rule along its edge, a cell's
    rectangle): left behind they would be a figure over the table. A drawing that only lies close
    to the box is not the table's."""
    charge(2 * len(paths))
    claimed = {i for i in tables._claimed_paths(paths, box) if i not in taken}
    width, height = box[2] - box[0], box[3] - box[1]
    for i, p in enumerate(paths):
        b = p.bbox
        if i in taken:
            continue
        if p.curved:
            frame = (
                box[0] - 3 <= b[0]
                and b[2] <= box[2] + 3
                and box[1] - 3 <= b[1]
                and b[3] <= box[3] + 3
                and (b[2] - b[0]) * (b[3] - b[1]) >= 0.9 * width * height
            )
        else:
            frame = _on_frame(p, box)
        if frame and not figures.holds(b):
            claimed.add(i)
    return {
        i for i in claimed if not (figures.holds(paths[i].bbox) or figures.inside(paths[i].bbox))
    }


def _rules(
    view: tables._PageView, box: BBox, figures: _Boxes, charge: Spend
) -> tuple[list[float], list[float]]:
    """The positions of the drawn rules inside the box that cover most of its height (vertical) or
    width (horizontal): where the page paints the grid's interior edges, less the box's own edges
    and those a Figure holds. A line is read by the coverage of its pieces (`tables._merged_rules`,
    gaps allowed), not by the chains `tables._rules` needs for a column rule: a grid drawn cell by
    cell, with a gap between its rows, has rules the chains do not find."""
    x0, y0, x1, y1 = box
    charge(len(view.vsegs) + len(view.hsegs))
    vertical = tables._merged_rules(view.vsegs, y0, y1, (x0, x1))
    horizontal = tables._merged_rules(view.hsegs, x0, x1, (y0, y1))
    return (
        [
            x
            for x, covered in vertical
            if x0 < x < x1
            and covered >= RULE_SHARE * (y1 - y0)
            and not figures.at(x, (y0 + y1) / 2)
        ],
        [
            y
            for y, covered in horizontal
            if y0 < y < y1
            and covered >= RULE_SHARE * (x1 - x0)
            and not figures.at((x0 + x1) / 2, y)
        ],
    )


def _spacer_rows(
    cells: list[stt.Cell],
    lattice: stt.Lattice,
    paths: Sequence[tables.PathLike],
    figures: _Boxes,
    charge: Spend,
) -> set[int]:
    """The rows (from the lattice's first) that are whitespace between two rows: no character in
    any cell, no taller than `SPACER_MAX_HEIGHT`, no fill under a share of their height, no rule
    inside them or on both their edges. At least two rows stay."""
    xs, ys = lattice.xs, lattice.ys
    rows = lattice.last - lattice.first + 1
    inked = [0] * rows
    for c in cells:
        inked[c.r - lattice.first] += c.nchars
    tw = max(xs[-1] - xs[0], 1e-6)
    charge(len(paths))
    near = [
        p
        for p in paths
        if p.bbox[2] >= xs[0] - 2
        and p.bbox[0] <= xs[-1] + 2
        and p.bbox[3] >= ys[0] - 2
        and p.bbox[1] <= ys[-1] + 2
        and not figures.holds(p.bbox)
    ]
    drop = set()
    for k in range(rows):
        y0, y1 = ys[k], ys[k + 1]
        h = max(y1 - y0, 1e-6)
        if inked[k] or h > SPACER_MAX_HEIGHT:
            continue
        top = bot = mid = 0.0
        filled = False
        for p in near:
            x0, py0, px1, py1 = p.bbox
            w, ph = px1 - x0, py1 - py0
            if (
                ph > 2.5
                and p.filled
                and min(py1, y1) - max(py0, y0) > SPACER_FILL_SHARE * h
                and w > 0.2 * tw
            ):
                filled = True
            if ph <= 2.5 and w > 2.5:
                yy = (py0 + py1) / 2
                covered = min(px1, xs[-1]) - max(x0, xs[0])
                if y0 + 2.5 < yy < y1 - 2.5:
                    mid += covered
                if abs(yy - y0) <= 2.5:
                    top += covered
                if abs(yy - y1) <= 2.5:
                    bot += covered
        if filled or mid >= SPACER_RULE_SHARE * tw:
            continue
        if top >= SPACER_RULE_SHARE * tw and bot >= SPACER_RULE_SHARE * tw:
            continue
        drop.add(k)
    return set() if len(drop) >= rows - 1 else drop


def _header_rows(st: stt.STable, cells: list[stt.Cell], first: int) -> int:
    """The header rows the file states: the leading rows (from `first`) in a `THead`, or whose
    cells are all `TH` (Word marks `TH` only where "repeat header row" is set, so a table
    can have none and still have a header row: see `run`)."""
    count = 0
    by_row: dict[int, list[stt.Cell]] = {}
    for c in cells:
        by_row.setdefault(c.r, []).append(c)
    r = first
    while r in by_row and (st.heads[r] or all(c.th for c in by_row[r])):
        count += 1
        r += 1
    return count


def _build(
    st: stt.STable,
    decision: stt.Decision,
    text_box: BBox,
    lattice: stt.Lattice,
    figures: _Boxes,
    view: tables._PageView,
    paths: Sequence[tables.PathLike],
    proposal: tables.Proposal | None,
    clean: Callable[[str], str],
    spend: Spend,
) -> tables.PageTable | None:
    """The `PageTable` of an accepted stated grid: the lattice's slots, the page's words by
    `tables.fill`. The header rows are the file's own where it states them; where it does not
    (a table whose header row Word did not mark), the detector's evidence for the same table
    (`tables._header_rows_at`). Either way `tables._with_headers` checks them against the page as
    for any table: a row that holds a value ("20", "2 kg") reads as data, so the file's statement
    of it as a header is not followed."""
    xs, ys, first = lattice.xs, lattice.ys, lattice.first
    rows = lattice.last - first + 1
    cells = decision.cells
    dropped = _spacer_rows(cells, lattice, paths, figures, spend)
    new_row = {}
    for k in range(rows):
        if k not in dropped:
            new_row[k] = len(new_row)
    slots = []
    for c in cells:
        k = c.r - first
        if k in dropped:
            continue
        c0, c1 = (0, st.cols) if c.merged else (c.c, c.c + 1)
        slots.append(tables.Slot(new_row[k], c0, 1, c1 - c0, (xs[c0], ys[k], xs[c1], ys[k + 1])))
    picks = view.picks_in(text_box)  # what the table takes: its cells say these, no others
    text = tables._text_grid(view, text_box, xs[1:-1], picks=picks)
    stated = _header_rows(st, cells, first)
    header = len([k for k in range(min(stated, rows)) if k not in dropped])
    if not stated and proposal is not None:
        header = tables._header_rows_at(slots, proposal)
    grid = tables.fill(slots, text.words, header_rows=header, clean=clean)
    if grid is None:
        return None
    return tables.PageTable(
        bbox=tables._rounded(lattice.box),
        grid=grid,
        caption=None,
        lines=set(picks),
        paths=set(),
        reasons=[REASON_STATED],
        picks=picks,
        column_edges=tables._column_edges(grid),
        layout_grid=False,
    )


def _equation_cells(
    tree: stated._Tree, frags: Sequence[_Row], document: _Document
) -> Callable[[stt.Cell], bool]:
    """Whether the page's own path writes a cell's characters as a display equation. The page's
    lines are merged into rows (`rows._merge_baselines`: a name and a formula that stand within
    four font sizes of each other are one row of prose, set wider apart they are two rows) and
    each row is classified as the page's own path does (`inline_runs._classify_row`: "math"), and
    a row the block step turns back into a paragraph is no equation (`_too_little_for_equation`:
    "-2", "B+"); a cell is an equation where a glyph of it is in such a row. It is worked out
    once, on the first cell asked, and charged to the page. What the page's path has beyond this
    (the column gutter, the list markers that need a sibling row, a stacked fraction's rules) is
    not known here: the gutter and the rules are left out, and a row that is only a list label
    ("a)", `lists.is_item_tag`) is a marker there, not a formula."""
    centres: list[tuple[float, float]] | None = None

    def math_centres() -> list[tuple[float, float]]:
        copies = [_Row(list(line.chars), line.vertical, diagonal=line.diagonal) for line in frags]
        found = []
        for row in _merge_baselines(copies, None):
            _classify_row(row, document=document)
            if (
                row.kind == "math"
                and not is_item_tag("".join(c.c for c in row.ink))
                and not _too_little_for_equation([row], row.ink)
            ):
                found.extend(((c.x0 + c.x1) / 2, (c.y0 + c.y1) / 2) for c in row.ink)
        return found

    def is_equation(cell: stt.Cell) -> bool:
        nonlocal centres
        if cell.box is None:
            return False
        if centres is None:
            tree.spend(sum(len(line.chars) for line in frags), 1)
            centres = math_centres()
        tree.spend(len(centres), 1)
        x0, y0, x1, y1 = cell.box
        return any(x0 <= x <= x1 and y0 <= y <= y1 for x, y in centres)

    return is_equation


def run(
    page: pymupdf.Page,
    number: int,
    frags: Sequence[tables.LineLike],
    paths: Sequence[tables.PathLike],
    *,
    clean: Callable[[str], str],
    document: _Document,
    accept: Callable[[list[tables.PageTable]], list[tables.PageTable]] | None,
    prefilter: bool,
) -> list[tables.PageTable] | None:
    """The page's tables where its file states a table the page can be read for, else None (the
    page's tables are then the detector's, as they were: byte for byte). Never raises."""
    try:
        return _run(
            page,
            number,
            frags,
            paths,
            clean=clean,
            document=document,
            accept=accept,
            prefilter=prefilter,
        )
    except Exception as exc:
        log.warning("stated tables: a page was left to the detector: %s", type(exc).__name__)
        return None


def _run(
    page: pymupdf.Page,
    number: int,
    frags: Sequence[tables.LineLike],
    paths: Sequence[tables.PathLike],
    *,
    clean: Callable[[str], str],
    document: _Document,
    accept: Callable[[list[tables.PageTable]], list[tables.PageTable]] | None,
    prefilter: bool,
) -> list[tables.PageTable] | None:
    if tables._page_turn(frags):  # the stated boxes are the page's own, not the turned copy's
        return None
    sts = stt.read(page)
    if not sts:
        return None
    width, height = page.rect.width, page.rect.height
    equation = _equation_cells(sts[0].chars.tree, cast("Sequence[_Row]", frags), document)
    decisions = [stt.decide(st, width, height, equation) for st in sts]
    accepted = [i for i, d in enumerate(decisions) if d.kind == stt.ACCEPT]
    refused = [
        i for i, d in enumerate(decisions) if d.kind == stt.REFUSE and sts[i].region is not None
    ]
    log.debug(
        "stated tables: %d stated, %d to build, %d refused (%s)",
        len(sts),
        len(accepted),
        len(refused),
        " ".join(sorted({d.why for d in decisions if d.kind == stt.REFUSE})),
    )
    if not accepted and not refused:
        return None  # layout tables only: the page's own text, as before
    view = tables._PageView.of(page, frags, paths)
    tree = sts[0].chars.tree

    def spend(units: int) -> None:
        tree.spend(units, 1)

    source = document.detector_sources.get(number, "page")
    # the detector reads a page the prefilter would leave to the text as it does the page's own
    # search: not at all (`layout.tables._claim_tables`)
    detected: list[tables.Proposal] = []
    if not prefilter or tables.may_hold_table(page, frags, paths):
        detected = tables._detected(page, document.detector, source)
    page_area = width * height

    # the accepted tables, top to bottom: each grows over what the page paints around it
    built: dict[int, tables.PageTable] = {}
    taken: set[int] = set()
    grown_boxes: list[BBox] = []
    for i in sorted(accepted, key=lambda k: _top(decisions[k])):
        st, decision = sts[i], decisions[i]
        lattice = decision.lattice
        assert lattice is not None
        text_box = _box(decision)
        others = [s.region for j, s in enumerate(sts) if j != i and s.region is not None]
        others += [_box(decisions[j]) for j in accepted if j != i]
        obstacles = [*stt.foreign_boxes(st), *others, *grown_boxes]
        figures = _Boxes(st.figures, width, height, spend)
        guess = lattice.box  # with the columns that have no character placed by the others' width
        pitch = (
            max(FIRST_STEP, 1.5 * (guess[2] - guess[0]) / max(st.cols, 1)),
            max(FIRST_STEP, 1.5 * (guess[3] - guess[1]) / max(st.rows, 1)),
        )
        grown = _extend(
            text_box,
            paths,
            taken,
            figures,
            pitch,
            obstacles,
            (0.0, 0.0, width, height),
            spend,
            (st.cols, st.rows),
            _bare(decision, st.cols),
        )
        if (grown[2] - grown[0]) * (grown[3] - grown[1]) > stt.MAX_PAGE_SHARE * page_area or (
            stt.foreign_in(st, grown)
        ):
            grown = text_box
        vrules, hrules = _rules(view, grown, figures, spend)
        final = stt.build_lattice(
            decision.cells,
            st.cols,
            lattice.first,
            lattice.last,
            width,
            height,
            vrules=vrules,
            hrules=hrules,
            outer=grown,
        )
        if isinstance(final, str):
            final = stt.build_lattice(
                decision.cells, st.cols, lattice.first, lattice.last, width, height, outer=grown
            )
        if isinstance(final, str):
            final = lattice
        near = [p for p in detected if tables._overlaps(p.bbox, text_box)]
        proposal = max(
            near, key=lambda p: tables._area(tables._intersection(p.bbox, text_box)), default=None
        )
        table = _build(st, decision, text_box, final, figures, view, paths, proposal, clean, spend)
        if table is None:
            if sts[i].region is not None:
                refused.append(i)
            continue
        # a column with no character and no drawn rules is placed by a guess that can lie outside
        # the grown box: the table's box takes in its cells, where the page says nothing against it
        reached = stt._union([grown, *(c.bbox for c in table.grid.cells if c.bbox)])
        if reached != grown:
            if (reached[2] - reached[0]) * (reached[3] - reached[1]) > stt.MAX_PAGE_SHARE * (
                page_area
            ) or stt.foreign_in(st, reached):
                if st.region is not None:
                    refused.append(i)
                continue
            grown = reached
        spend(len(frags))
        table.bbox = tables._rounded(grown)
        table.paths = _claim_paths(paths, grown, taken, figures, spend)
        taken |= table.paths
        grown_boxes.append(grown)
        built[i] = table
    tables._attach_captions(view, list(built.values()), clean)
    for table in built.values():
        table.at_top = tables._at_top(view, table)
        table.at_foot = tables._at_foot(view, table)
    if accept is not None and built:  # the page's region tree, asked of these as of any table
        kept = accept(list(built.values()))
        for i in [i for i, t in built.items() if not any(t is k for k in kept)]:
            refused.append(i)
            del built[i]
    accepted_tables = list(built.values())
    used_lines: set[int] = set().union(*(t.lines for t in accepted_tables))
    used_paths: set[int] = set().union(*(t.paths for t in accepted_tables))

    # the detector's boxes on the page, shared out: not twice for an accepted table, each refused
    # table's own to its own search, the rest to the page's
    regions: dict[int, BBox] = {}
    for i in refused:
        r = sts[i].region
        if r is not None:
            regions[i] = (r[0] - stt.PAD, r[1] - stt.PAD, r[2] + stt.PAD, r[3] + stt.PAD)
    page_wide: list[tables.Proposal] = []
    scoped: dict[int, list[tables.Proposal]] = {i: [] for i in regions}
    straddling: dict[int, list[tables.Proposal]] = {i: [] for i in regions}  # header evidence only
    for p in detected:
        if any(tables._overlaps(p.bbox, t.bbox) for t in accepted_tables):
            log.debug("stated tables: a detector box was dropped: %s", _digits(p.bbox))
            continue
        hit = [i for i, r in regions.items() if tables._overlaps(p.bbox, r)]
        if not hit:
            page_wide.append(p)
            continue
        inside = [i for i in hit if _box_in(p.bbox, regions[i], SCOPE_SHARE)]
        if inside:
            scoped[inside[0]].append(p)
        else:
            straddling[hit[0]].append(p)
            log.debug(
                "stated tables: a detector box straddles a refused table: %s", _digits(p.bbox)
            )

    # a refused table is searched on its own part of the page
    hidden_lines: set[int] = set()
    found_here: list[tables.PageTable] = []
    for i, region in regions.items():
        band = (region[0], region[1] - CAPTION_BAND, region[2], region[3] + CAPTION_BAND)
        spend(len(frags) + len(paths))
        lines = []
        for k, f in enumerate(frags):
            if k in used_lines:
                continue
            cx, cy = _centre(f.bbox)
            if _centre_in(f.bbox, region, stt.PAD) or (
                region[0] <= cx <= region[2] and band[1] <= cy <= band[3]
            ):
                lines.append(k)
        mine = {k for k in lines if _centre_in(frags[k].bbox, region, stt.PAD)}
        st = sts[i]
        others = [s.region for j, s in enumerate(sts) if j != i and s.region is not None]
        extent = _extend(
            region,
            paths,
            used_paths,
            _Boxes([], width, height, spend),
            (FIRST_STEP, FIRST_STEP),
            [*stt.foreign_boxes(st), *others, *(t.bbox for t in accepted_tables)],
            (0.0, 0.0, width, height),
            spend,
        )
        if (extent[2] - extent[0]) * (extent[3] - extent[1]) > stt.MAX_PAGE_SHARE * page_area:
            extent = region
        drawn = [
            k
            for k, p in enumerate(paths)
            if k not in used_paths
            and extent[0] - 3 <= p.bbox[0]
            and p.bbox[2] <= extent[2] + 3
            and extent[1] - 3 <= p.bbox[1]
            and p.bbox[3] <= extent[3] + 3
        ]
        got = tables.find(
            page,
            [frags[k] for k in lines],
            [paths[k] for k in drawn],
            clean=clean,
            budget=document.detector,
            detector=source,
            detected=scoped[i],
            extra=[] if scoped[i] else [tables.Proposal(region, [], 0, "detector")],
        )
        for t in got:
            t.lines = {lines[k] for k in t.lines}
            t.picks = {lines[k]: v for k, v in t.picks.items()}
            t.paths = {drawn[k] for k in t.paths}
            if t.grid.header_rows == 0:  # a straddling box's header rows are evidence, not a grid
                _header_from(t, straddling[i])
        if accept is not None:
            got = accept(got)
        if got:
            hidden_lines |= mine
        else:  # a refused table the search of its own part finds nothing in is the page's again
            page_wide.extend([*scoped[i], *straddling[i]])
        for t in got:
            t.reasons.append(REASON_STATED_FALLBACK)
            used_lines |= t.lines  # a line a table took is not offered to the next search
        found_here.extend(got)
    used_paths |= set().union(*(t.paths for t in found_here))

    # the page's own search, on what is left of the page
    left_lines = [k for k in range(len(frags)) if k not in used_lines and k not in hidden_lines]
    left_paths = [k for k in range(len(paths)) if k not in used_paths]
    rest: list[tables.PageTable] = []
    if not prefilter or tables.may_hold_table(
        page, [frags[k] for k in left_lines], [paths[k] for k in left_paths]
    ):
        rest = tables.find(
            page,
            [frags[k] for k in left_lines],
            [paths[k] for k in left_paths],
            clean=clean,
            budget=document.detector,
            detector=source,
            detected=page_wide,
        )
        for t in rest:
            t.lines = {left_lines[k] for k in t.lines}
            t.picks = {left_lines[k]: v for k, v in t.picks.items()}
            t.paths = {left_paths[k] for k in t.paths}
        if accept is not None:
            rest = accept(rest)
    out: list[tables.PageTable] = []
    for t in sorted([*accepted_tables, *found_here, *rest], key=lambda t: (t.bbox[1], t.bbox[0])):
        if any(tables._overlaps(t.bbox, o.bbox) for o in out):
            log.debug("stated tables: a table overlapped one above it: %s", _digits(t.bbox))
            continue
        out.append(t)
    return out


def _header_from(table: tables.PageTable, boxes: Sequence[tables.Proposal]) -> None:
    """Header rows for a table built on a refused table's own region, from the detector boxes that
    overlapped it and were wider (the evidence `tables._header_rows_at` reads off a box)."""
    grid = table.grid
    slots = [
        tables.Slot(c.row, c.col, c.row_span, c.col_span, c.bbox)
        for c in grid.cells
        if c.bbox is not None
    ]
    for p in boxes:
        count = tables._header_rows_at(slots, p)
        if count:
            table.grid = tables._with_headers(grid, count)
            return


def _box(decision: stt.Decision) -> BBox:
    """The box of the characters of the table's cells (the lattice's, where none has any): a
    column with no character is placed by a guess, and the painted extent is found from what is
    there."""
    assert decision.lattice is not None
    boxes = [c.box for c in decision.cells if c.box is not None]
    return stt._union(boxes) if boxes else decision.lattice.box


def _top(decision: stt.Decision) -> float:
    return _box(decision)[1]


def _bare(decision: stt.Decision, cols: int) -> tuple[bool, bool, bool, bool]:
    """Per side (left, top, right, bottom): does the table state a column (row) beyond the
    characters of its cells there? Where it does, the rule beside the characters is the edge of an
    empty column and not the table's border (`_extend`). A merged row's cell is in no column."""
    lattice = decision.lattice
    assert lattice is not None
    held = [c for c in decision.cells if c.box is not None]
    columns = [c.c for c in held if not c.merged]
    rows = [c.r for c in held]
    return (
        bool(columns) and min(columns) > 0,
        bool(rows) and min(rows) > lattice.first,
        bool(columns) and max(columns) < cols - 1,
        bool(rows) and max(rows) < lattice.last,
    )


def _digits(box: BBox) -> str:
    return " ".join(f"{v:.0f}" for v in box)

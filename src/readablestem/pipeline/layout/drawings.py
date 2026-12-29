"""The vector drawings of a page as paths (`_page_paths`): rules, root signs and shapes, which of
them are frames or paper rules, and which are a plot's axes or a ruler.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

import pymupdf

from readablestem.core.types import BBox
from readablestem.pipeline import page_type
from readablestem.pipeline.layout.shared import (
    _Display,
    _Path,
    _Straight,
)

MIN_IMAGE_PT = 12.0  # ... and so are images drawn smaller than this on the page
MIN_DRAWING_PT = 24.0  # a vector figure is at least this big on both sides
FRAME_LINE_BAND = 0.05  # every point of a frame lies this share of its smaller side (at
#                         least MIN_IMAGE_PT) from its box's edge: double lines, rounded
#                         corners, corner ticks and curls
RULE_THICKNESS = 1.6  # a fraction bar or table rule is at most this thick
MIN_BARS = 2  # a filled drawing of this many rectangles may be a table's borders ...
MAX_BAR_ITEMS = 1000  # ... unless it has more items than this


def _page_paths(
    page: pymupdf.Page,
    drawings: list[dict] | None = None,
    seen: Sequence[tuple[bool, bool]] | None = None,
) -> list[_Path]:
    """Visible vector paths, classified. `get_cdrawings` (plain tuples) is several times
    faster than `get_drawings` on plots with thousands of markers; the same list is
    shared with the page type's ink analysis. Near-white paint counts only on something
    darker (`page_type.paint_visibility`: a dark slide's white diagram is seen, a white box
    on the white page is not)."""
    display = _Display.of(page)
    width_pt, height_pt = page.rect.width, page.rect.height
    frame = page.cropbox  # the drawings' own (unrotated) frame
    paths: list[_Path] = []
    lines: list[list[_Straight]] = []  # each path's horizontal and vertical lines
    drawings = drawings if drawings is not None else page.get_cdrawings()
    if page_type.too_complex(drawings):
        return []  # not read: the page keeps its image (`page_type.PAGE_MAX_PATHS`)
    if seen is None:
        seen = page_type.paint_visibility(drawings, page_type.image_boxes(page)[0])
    for source, drawing in enumerate(drawings):
        filled, stroked = seen[source]
        if not (stroked or filled):
            continue  # white boxes and invisible paths
        items = drawing.get("items") or []
        box = display.box(_drawing_bounds(drawing["rect"], items))
        if box[2] < 0 or box[3] < 0 or box[0] > width_pt or box[1] > height_pt:
            continue  # outside the CropBox: not visible on the page
        segments = []
        curved = False
        straight = 0.0  # length of horizontal and vertical lines
        for item in items:
            if item[0] == "l":
                (px, py), (qx, qy) = display.point(*item[1]), display.point(*item[2])
                segments.append((px, py, qx, qy))
                if abs(px - qx) > 0.5 and abs(py - qy) > 0.5:
                    curved = True
                else:
                    straight += abs(px - qx) + abs(py - qy)
            elif item[0] == "c":
                curved = True
        width, height = box[2] - box[0], box[3] - box[1]
        if curved and straight >= 0.6 * 2 * (width + height):
            curved = False  # a rounded rectangle (a callout box): its corners are not a plot
        if height <= RULE_THICKNESS and width >= 3:
            kind = "hrule"
        elif width <= RULE_THICKNESS and height >= 3:
            kind = "vrule"
        elif _radical_like(segments, box, items):
            kind = "radical"
        else:
            kind = "shape"
        border = (
            kind == "shape"
            and not filled
            and (_rectangle_outline(items, segments, box) or _border_like(items, display, box))
        )
        rules = kind == "shape" and page_type.paper_rules(drawing, frame.width, frame.height)
        fill = filled and kind == "shape"
        if fill and not curved and MIN_BARS <= len(items) <= MAX_BAR_ITEMS:
            # Thin boxes throughout (a Word table's borders, drawn as filled boxes) are rules
            # drawn as one path, like paper rules, not bars.
            boxes = _rects_of(items, display)
            rules = rules or (bool(boxes) and all(map(_thin_box, boxes)))
        paint = drawing.get("color") if stroked else drawing.get("fill")
        path = _Path(box, kind, curved, fill, source, border, rules, _rgb(paint))
        paths.append(path)
        lines.append(_straight_lines(path, segments))
    _mark_axes(paths, lines)
    return paths


def _thin_box(box: BBox) -> bool:
    """Is the box as thin as a rule (`RULE_THICKNESS`) and long enough to be one?"""
    width, height = box[2] - box[0], box[3] - box[1]
    return (height <= RULE_THICKNESS and width >= 3) or (width <= RULE_THICKNESS and height >= 3)


def _rects_of(items: Sequence[Any], display: _Display) -> tuple[BBox, ...]:
    """The `re` and four-point `qu` items of a filled drawing as display boxes, or nothing
    unless it is rectangles throughout and there are at least `MIN_BARS` of them."""
    out: list[BBox] = []
    for item in items:
        if item[0] == "re":
            out.append(display.box(item[1]))
        elif item[0] == "qu":
            xs, ys = zip(*(display.point(*q) for q in item[1]), strict=True)
            out.append((min(xs), min(ys), max(xs), max(ys)))
        else:
            return ()
    return tuple(out) if len(out) >= MIN_BARS else ()


def _rgb(paint: Sequence[float] | None) -> tuple[float, float, float]:
    """A drawing's colour as sRGB components 0..1 (grey and CMYK converted)."""
    if not paint:
        return (0.0, 0.0, 0.0)
    if len(paint) == 1:
        return (paint[0], paint[0], paint[0])
    if len(paint) == 4:
        c, m, y, k = paint
        return ((1 - c) * (1 - k), (1 - m) * (1 - k), (1 - y) * (1 - k))
    return (paint[0], paint[1], paint[2])


def _drawing_bounds(rect: Sequence[float], items: Sequence[Any]) -> tuple[float, ...]:
    """The box of every point of a drawing (unrotated frame). MuPDF's `rect` leaves out the
    start of a subpath that begins away from where the last one ended: the axes of a plot
    drawn as one path, "80 75 m 640 75 l 80 335 m 80 75 l S", would read as the x-axis
    alone. Curves count their control points, as `rect` does."""
    x0, y0, x1, y1 = rect[0], rect[1], rect[2], rect[3]
    for item in items:
        op = item[0]
        if op == "re":
            points = ((item[1][0], item[1][1]), (item[1][2], item[1][3]))
        elif op == "qu":
            points = item[1]
        else:  # "l" and "c": their points
            points = item[1:]
        for x, y in points:
            if x < x0:
                x0 = x
            elif x > x1:
                x1 = x
            if y < y0:
                y0 = y
            elif y > y1:
                y1 = y
    return x0, y0, x1, y1


AXIS_MIN_PT = 48.0  # pt: each of a plot's two axes is at least this long
AXIS_CLOSE_PT = 4.5  # pt: a long line's end this close to an axis's far end closes a box
TICK_MAX_PT = 16.0  # pt: a tick mark across or on a ruler's line is at most this long
RULER_TICKS = 3  # tick marks at different places make a line a ruler (a frame's corner marks are 2)
STRAIGHT_MIN_PT = 3.0  # pt: shorter horizontal and vertical lines are not looked at
AXES_MAX_LINES = 20_000  # a page with more straight lines (a grid, hatching) is not looked at
PATH_MAX_LINES = 200  # nor are the lines of a path with more (a grid drawn as one path)


def _straight_lines(
    path: _Path, segments: list[tuple[float, float, float, float]]
) -> list[_Straight]:
    """The horizontal and vertical lines of a path at least STRAIGHT_MIN_PT long; a rule
    drawn as a thin filled rectangle is its middle line. A line drawn there and back (as
    MuPDF reports a closed one-segment path) is one line."""
    if not segments and path.kind in ("hrule", "vrule"):
        x0, y0, x1, y1 = path.bbox
        if path.kind == "hrule":
            return [_Straight(True, (y0 + y1) / 2, x0, x1)]
        return [_Straight(False, (x0 + x1) / 2, y0, y1)]
    found: dict[tuple[bool, int, int, int], _Straight] = {}
    for px, py, qx, qy in segments:
        if abs(py - qy) <= 0.5 and abs(px - qx) >= STRAIGHT_MIN_PT:
            line = _Straight(True, (py + qy) / 2, min(px, qx), max(px, qx))
        elif abs(px - qx) <= 0.5 and abs(py - qy) >= STRAIGHT_MIN_PT:
            line = _Straight(False, (px + qx) / 2, min(py, qy), max(py, qy))
        else:
            continue
        found.setdefault((line.horizontal, round(line.c), round(line.lo), round(line.hi)), line)
        if len(found) > PATH_MAX_LINES:
            return []
    return list(found.values())


def _mark_axes(paths: list[_Path], lines: list[list[_Straight]]) -> None:
    """Flag the paths that hold a plot's axes (`_Path.axis`) or a ruler (`_Path.ruler`),
    whether each line is its own path or one path holds them all.

    Axes: a horizontal and a vertical line, each at least AXIS_MIN_PT long, meeting end to
    end at a corner (JOIN_PT), with nothing else at that corner or at their other ends: an
    L. A frame drawn line by line meets itself at every corner; a U or a staircase has
    more than two lines. A ruler: a line at least AXIS_MIN_PT long that RULER_TICKS or more
    short perpendicular lines (TICK_MAX_PT, at most a quarter of it) cross or end on, at
    different places along it, where a tick that ends on it has its other end free (a
    table's row has its column rules end on the rules above and below: not ticks). An axis
    or a ruler is never page furniture (`_page_furniture`): a y-axis near the page's edge
    and as tall as the page is no side of a frame, a timeline across its top no header rule."""
    unique: dict[tuple[bool, int, int, int], tuple[_Straight, list[int]]] = {}
    for owner, own in enumerate(lines):
        for line in own:
            key = (line.horizontal, round(line.c), round(line.lo), round(line.hi))
            unique.setdefault(key, (line, []))[1].append(owner)
    flat = list(unique.values())
    if not flat or len(flat) > AXES_MAX_LINES:
        return
    ends: dict[tuple[int, int], list[int]] = {}
    for k, (line, _) in enumerate(flat):
        for x, y in line.ends():
            ends.setdefault((int(x // JOIN_PT), int(y // JOIN_PT)), []).append(k)

    def meeting(k: int, point: tuple[float, float]) -> set[int]:
        """The other lines with an end within JOIN_PT of `point`."""
        x, y = point
        bx, by = int(x // JOIN_PT), int(y // JOIN_PT)
        found = set()
        for dx in (-1, 0, 1):
            for dy in (-1, 0, 1):
                for m in ends.get((bx + dx, by + dy), ()):
                    if m != k and any(
                        abs(ex - x) <= JOIN_PT and abs(ey - y) <= JOIN_PT
                        for ex, ey in flat[m][0].ends()
                    ):
                        found.add(m)
        return found

    def flag(k: int, attribute: str) -> None:
        for owner in flat[k][1]:
            setattr(paths[owner], attribute, True)

    long = [k for k, (line, _) in enumerate(flat) if line.hi - line.lo >= AXIS_MIN_PT]

    def closed_by(point: tuple[float, float], horizontal: bool) -> bool:
        """A long line of that orientation has an end within AXIS_CLOSE_PT of `point`: the
        L is part of a box whose corners do not quite meet (a report's box of four lines), not
        axes."""
        x, y = point
        return any(
            flat[j][0].horizontal == horizontal
            and any(
                abs(ex - x) <= AXIS_CLOSE_PT and abs(ey - y) <= AXIS_CLOSE_PT
                for ex, ey in flat[j][0].ends()
            )
            for j in long
        )

    for k in long:
        line = flat[k][0]
        if not line.horizontal:
            continue
        for corner, other in (line.ends(), line.ends()[::-1]):
            met = meeting(k, corner)
            if len(met) != 1:
                continue
            (m,) = met
            upright = flat[m][0]
            if upright.horizontal or upright.hi - upright.lo < AXIS_MIN_PT or meeting(k, other):
                continue
            near, far = upright.ends()
            if abs(near[0] - corner[0]) > JOIN_PT or abs(near[1] - corner[1]) > JOIN_PT:
                near, far = far, near
            if closed_by(other, False) or closed_by(far, True):
                continue
            if meeting(m, near) == {k} and not meeting(m, far):
                flag(k, "axis")
                flag(m, "axis")
    # Rulers: short lines by orientation, in bands of TICK_MAX_PT of their middle.
    short: dict[tuple[bool, int], list[int]] = {}
    for k, (line, _) in enumerate(flat):
        if line.hi - line.lo <= TICK_MAX_PT:
            middle = (line.lo + line.hi) / 2
            short.setdefault((line.horizontal, int(middle // TICK_MAX_PT)), []).append(k)
    across: dict[tuple[bool, int], list[int]] = {}  # every line, by orientation and place
    for k, (line, _) in enumerate(flat):
        across.setdefault((line.horizontal, int(line.c // JOIN_PT)), []).append(k)

    def on_parallel(point: tuple[float, float], horizontal: bool, skip: int) -> bool:
        """`point` lies on a line of that orientation other than `skip`."""
        x, y = point
        c, t = (y, x) if horizontal else (x, y)
        for b in (int(c // JOIN_PT) - 1, int(c // JOIN_PT), int(c // JOIN_PT) + 1):
            for m in across.get((horizontal, b), ()):
                other = flat[m][0]
                if (
                    m != skip
                    and abs(other.c - c) <= JOIN_PT
                    and other.lo - JOIN_PT <= t <= other.hi + JOIN_PT
                ):
                    return True
        return False

    for k in long:
        line = flat[k][0]
        length = line.hi - line.lo
        band = int(line.c // TICK_MAX_PT)
        ticks: list[int] = []
        places: set[int] = set()
        for b in (band - 1, band, band + 1):
            for t in short.get((not line.horizontal, b), ()):
                tick = flat[t][0]
                if tick.hi - tick.lo > length / 4:
                    continue
                if not line.lo - JOIN_PT <= tick.c <= line.hi + JOIN_PT:
                    continue  # beyond the line's ends
                if tick.lo > line.c + JOIN_PT or tick.hi < line.c - JOIN_PT:
                    continue  # does not reach it
                if not (tick.lo < line.c - 1 and tick.hi > line.c + 1):  # ends on it
                    free = tick.hi if abs(tick.lo - line.c) <= JOIN_PT else tick.lo
                    point = (tick.c, free) if line.horizontal else (free, tick.c)
                    if on_parallel(point, line.horizontal, k):
                        continue  # a column rule between two rules, not a tick
                ticks.append(t)
                places.add(round(tick.c))
        if len(places) >= RULER_TICKS:
            flag(k, "ruler")
            for t in ticks:
                flag(t, "ruler")


def _border_like(items: Sequence[Any], display: _Display, box: BBox) -> bool:
    """The path runs along the edges of its own box only, all four of them: the shape of a
    frame, single or double, with square, rounded, ticked or curled corners, drawn as one
    path. Each line or curve stays near one edge (all its points within the band of that
    edge; a rounded corner is near both of its edges), and each rectangle or quad lies
    along all four. A plot's grid, axes or curves drawn in the same path cross the inside;
    a plot's two axes drawn as one L-shaped path run along two edges only."""
    x0, y0, x1, y1 = box
    band = max(MIN_IMAGE_PT, FRAME_LINE_BAND * min(x1 - x0, y1 - y0))
    if min(x1 - x0, y1 - y0) <= 4 * band:
        return False  # too small or too thin to tell its edges from its inside
    edges = [
        lambda q: q[0] - x0,
        lambda q: x1 - q[0],
        lambda q: q[1] - y0,
        lambda q: y1 - q[1],
    ]
    along = [False] * 4
    for item in items:
        if item[0] in ("re", "qu"):
            corners = (
                [(item[1][0], item[1][1]), (item[1][2], item[1][3])]
                if item[0] == "re"
                else list(item[1])
            )
            points = [display.point(*c) for c in corners]
            xs, ys = [q[0] for q in points], [q[1] for q in points]
            if max(min(xs) - x0, x1 - max(xs), min(ys) - y0, y1 - max(ys)) > band:
                return False
            along = [True] * 4
            continue
        points = [display.point(*q) for q in item[1:]]
        near = [all(distance(q) <= band for q in points) for distance in edges]
        if not any(near):
            return False
        along = [a or n for a, n in zip(along, near, strict=True)]
    return all(along)


def _rectangle_outline(
    items: Sequence[Any], segments: list[tuple[float, float, float, float]], box: BBox
) -> bool:
    """One upright rectangle and nothing else: a single "re" item, or four or five
    horizontal and vertical lines along the edges of the path's box (a page frame drawn
    line by line, closed or not)."""
    if len(items) == 1 and items[0][0] == "re":
        return True
    if len(segments) != len(items) or not 4 <= len(segments) <= 5:
        return False
    x0, y0, x1, y1 = box
    for px, py, qx, qy in segments:
        on_x = abs(px - qx) <= 0.5 and min(abs(px - x0), abs(px - x1)) <= 0.5
        on_y = abs(py - qy) <= 0.5 and min(abs(py - y0), abs(py - y1)) <= 0.5
        if not (on_x or on_y):
            return False
    return True


def _radical_like(
    segments: list[tuple[float, float, float, float]], box: BBox, items: Sequence[object]
) -> bool:
    """A stroked square-root sign: lines only, a steep diagonal and a bar along the top."""
    if len(segments) < 2 or len(segments) != len(items) or box[3] - box[1] > 60:
        return False
    top = box[1]
    bar = any(
        abs(y0 - y1) <= 0.6 and abs(x1 - x0) >= 4 and abs(y0 - top) <= 1.0
        for x0, y0, x1, y1 in segments
    )
    steep = any(
        abs(y1 - y0) >= 4 and abs(y1 - y0) >= 2 * abs(x1 - x0) > 0.5 for x0, y0, x1, y1 in segments
    )
    return bar and steep


JOIN_PT = 1.5  # pt: line ends this close meet (a corner of a staircase, a connector's end)

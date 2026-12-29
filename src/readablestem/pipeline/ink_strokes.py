"""Vector ink to ordered pen strokes: what a notes app drew on a PDF page, as point lists.

Why this exists: iPad and other notes apps export handwriting as vector paths, so the page
still holds the pen's trace. `page_type` already tells such a page apart (it decides
`handwritten`); this module reads the trace itself, so a later step can hand a recogniser
strokes (or a sharp re-render of just the ink) instead of a pixel crop. Nothing calls it
from the pipeline yet. Pure PyMuPDF and numpy; no model, no network, deterministic.

Three ways of drawing ink are read (docs/layout.md "Vector ink and strokes"):

- `path`: a stroked polyline or Bezier path with a pen width (one path per stroke, or one
  short segment per path object, which are chained). The path is the stroke.
- `samples`: one small filled shape per pen sample (GoodNotes). Consecutive, touching
  shapes in paint order of one colour are one stroke; the shape centres are its points.
- `outline`: a filled outline of the whole stroke, several to a path object (PencilKit).
  The two long edges are paired and averaged: the centre-line is the stroke.

Page furniture is dropped before anything is grouped: page-wide rules, evenly spaced
parallel lines (ruled and squared paper), dashed lines, exactly axis-aligned frames and
cells, dot grids, and filled backgrounds. Colour is never a reason to drop a stroke, so
pastel ink survives a pastel template. The result keeps paint order (the pen order), the
colour and opacity.

Limits (measured on synthetic ink only; the first real exports are for the probe to
settle): the stroke direction of an outline is a guess (the outline's first point is taken
as the start), fast pen samples that do not touch split a stroke, crossing short ticks
may join, there is no time or pressure, and a rule drawn by hand across more than half the
page is taken for paper.
"""

from __future__ import annotations

import math
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass

import pymupdf

BBox = tuple[float, float, float, float]
Point = tuple[float, float]

# ---------------------------------------------------------------------------- limits


JOIN_TOL = 0.3  # pt: a segment that starts this close to where the last ended continues it

# Filled shapes. A "short" shape is compact (its perimeter is at most SHORT_PERIMETER x its
# longest side: a disc is 3.1, a capsule or a tick 2 to 3) and small.
SHORT_MAX = 12.0  # pt
SHORT_PERIMETER = 3.6
RIBBON_MAX_RATIO = 0.3  # mean width 2A/P over longest side; a pen outline is ~0.1, a disc 0.5
RIBBON_MIN_POINTS = 8  # below this a long thin shape is a rectangle: its mid-line is the stroke
TICK_RATIO = 0.15  # a short shape this thin (width over length) is a tick, never a pen sample
RUN_MIN = 3  # touching short shapes in a row that make a sampled stroke (fewer: single marks)
RUN_GAP = 0.35  # touching: bbox gap at most this x the smaller shape, and never under 0.3 pt

AXIS_TOL = 0.4  # pt: "exactly horizontal or vertical"
LATTICE_FILL = 0.6  # a lattice of points has this share of its x-by-y positions occupied
LATTICE_MIN = 12
LATTICE_GRID = 0.3  # pt: coordinates are compared at this resolution


# ---------------------------------------------------------------------------- result


# ---------------------------------------------------------------------------- reading


@dataclass
class Prim:
    """A subpath that may be ink, in paint order."""

    kind: str  # "stroked", "short" or "outline"
    pts: list[Point]
    colour: str
    opacity: float
    width: float
    order: int
    drawing: int
    closed: bool = False
    size: float = 0.0  # short: longest side
    elong: float = 1.0  # short: mean width over longest side (small: a tick, not a dot)


def _bbox(pts: Sequence[Point]) -> BBox:
    xs = [p[0] for p in pts]
    ys = [p[1] for p in pts]
    return (min(xs), min(ys), max(xs), max(ys))


def _shape(pts: Sequence[Point]) -> tuple[float, float, float]:
    """Longest bbox side, perimeter and area of a closed polygon."""
    x0, y0, x1, y1 = _bbox(pts)
    perimeter = area2 = 0.0
    n = len(pts)
    for i in range(n):
        a, b = pts[i], pts[(i + 1) % n]
        perimeter += math.dist(a, b)
        area2 += a[0] * b[1] - b[0] * a[1]
    return max(x1 - x0, y1 - y0), perimeter, abs(area2) / 2


def _exact_rect(pts: Sequence[Point]) -> bool:
    """Four or five points that are the corners of an axis-aligned rectangle."""
    if not 4 <= len(pts) <= 5:
        return False
    xs = sorted({round(p[0] / AXIS_TOL) for p in pts})
    ys = sorted({round(p[1] / AXIS_TOL) for p in pts})
    return len(xs) <= 2 and len(ys) <= 2


def filled_prim(
    pts: list[Point],
    colour: str,
    opacity: float,
    order: int,
    di: int,
    frame: pymupdf.Rect,
    dropped: Counter,
) -> Prim | None:
    """Classify a filled subpath: a short shape (a pen sample or tick), a whole-stroke
    outline, or something that is not ink."""
    if len(pts) < 3:
        return None
    longest, perimeter, area = _shape(pts)
    if perimeter <= 0 or longest <= 0:
        return None
    mean_width = 2 * area / perimeter
    elong = mean_width / longest
    if _exact_rect(pts) and longest >= 0.25 * min(frame.width, frame.height):
        dropped["background"] += 1  # rules drawn as filled bars, shaded areas, paper
        return None
    if longest <= SHORT_MAX and perimeter <= SHORT_PERIMETER * longest:
        return Prim("short", pts, colour, opacity, mean_width, order, di, True, longest, elong)
    if elong <= RIBBON_MAX_RATIO and (len(pts) >= RIBBON_MIN_POINTS or _exact_rect(pts)):
        return Prim("outline", pts, colour, opacity, mean_width, order, di, True, longest, elong)
    dropped["blob"] += 1  # a disc, a region, a shaded shape: not a pen outline
    return None


# ---------------------------------------------------------------------------- furniture


def _lattice(points: Sequence[Point]) -> bool:
    """Points on a regular lattice (a dot grid): most of the x-by-y positions are taken. Ink
    never repeats its coordinates like that."""
    n = len(points)
    if n < LATTICE_MIN:
        return False
    ux = len({round(p[0] / LATTICE_GRID) for p in points})
    uy = len({round(p[1] / LATTICE_GRID) for p in points})
    return ux >= 3 and uy >= 3 and n >= LATTICE_FILL * ux * uy


def dot_grid_members(
    prims: Sequence[Prim | None],
    gone: set[int] | frozenset[int] = frozenset(),
    dropped: Counter | None = None,
) -> set[int]:
    """Indexes of the short shapes that sit on a lattice (a dot grid), by drawing and by
    colour and size. Not ink: shared with the page-type probe."""
    by_key: dict[tuple, list[int]] = {}
    centres: dict[int, Point] = {}
    for i, p in enumerate(prims):
        if p is not None and p.kind == "short" and i not in gone:
            centres[i] = centre(p.pts)
            by_key.setdefault(("d", p.drawing), []).append(i)
            by_key.setdefault(("c", p.colour, round(p.size, 1)), []).append(i)
    found: set[int] = set()
    for members in by_key.values():
        live = [i for i in members if i not in found]
        if _lattice([centres[i] for i in live]):
            found.update(live)
            if dropped is not None:
                dropped["dot_grid"] += len(live)
    return found


# ---------------------------------------------------------------------------- strokes


def centre(pts: Sequence[Point]) -> Point:
    x0, y0, x1, y1 = _bbox(pts)
    return ((x0 + x1) / 2, (y0 + y1) / 2)


def _touch(a: Prim, b: Prim) -> bool:
    ax0, ay0, ax1, ay1 = _bbox(a.pts)
    bx0, by0, bx1, by1 = _bbox(b.pts)
    gap = max(JOIN_TOL, RUN_GAP * min(a.size, b.size))
    return ax0 - gap <= bx1 and bx0 - gap <= ax1 and ay0 - gap <= by1 and by0 - gap <= ay1


def sample_run_end(prims: Sequence[Prim | None], i: int) -> int:
    """End (exclusive) of the run of per-sample pen shapes that starts at `prims[i]`: short
    shapes in paint order, not ticks, in one colour and opacity, each touching the last.
    `len >= RUN_MIN` makes a sampled stroke (`is_sample_stroke`). None separates shapes of
    other kinds. The one definition of a pen stroke drawn as filled samples."""
    p = prims[i]
    j = i + 1
    if p is None or p.kind != "short" or p.elong <= TICK_RATIO:
        return j
    last = p
    while j < len(prims):
        q = prims[j]
        if (
            q is None
            or q.kind != "short"
            or q.elong <= TICK_RATIO
            or (q.colour, q.opacity) != (p.colour, p.opacity)
            or not _touch(last, q)
        ):
            break
        last = q
        j += 1
    return j


def is_sample_stroke(run: Sequence[Prim]) -> bool:
    return len(run) >= RUN_MIN

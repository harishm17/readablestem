"""The writing on a handwritten vector page that the image page pass left out (ADR 0007).

A notes app exports handwriting as vector paths, and `ink_strokes` reads them back as strokes. On
a page `page_type` calls handwritten and `ink_strokes` analysed, a group of strokes no block of the
reading accounts for is a stretch of writing the reader left out, and becomes the same figure with a
required decision that `image_page_omission` makes on a raster page. It works from the strokes, so
pale ink counts. Every other page goes through the pass as before. No model, no network; the
standard library on top of `ink_strokes`.

The strokes are not used to check the reading itself: checks of each letter's case and of each
raised or lowered mark found about half or fewer of the errors put in, and were removed in pipeline
0.5.37 (docs/eval-handwriting.md, "Leftover ink from strokes").
"""

from __future__ import annotations

import logging
import statistics
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass

from readablestem.core.types import BBox
from readablestem.pipeline import image_page_omission as omission
from readablestem.pipeline import page_type
from readablestem.pipeline.ink_strokes import Stroke

log = logging.getLogger(__name__)

# ----------------------------------------------------------------------------- limits

MIN_STROKES = 3  # a page with fewer strokes is not handwriting we can measure
MAX_GLYPH_PAIRS = 2_000_000  # candidate stroke pairs the grouping may look at on one page

# Set on the vector dev set (docs/eval-handwriting.md, "Leftover ink from strokes"), in units of
# the strokes' own size, so ink of any size gets the same test.
GLUE_X = 0.4  # strokes whose x-ranges overlap this much of the narrower one are one glyph ...
GLUE_Y = 0.7  # ... if no further apart vertically than this many median stroke sizes
COVER_PAD = 1.2  # a glyph this many glyph heights from every block's box is not covered
JOIN_GAP_X = 3.0  # leftover glyphs this many glyph heights apart sideways are one stretch
JOIN_GAP_Y = 1.5
MIN_LEFTOVER_GLYPHS = 3
MERGE_Y = 0.12  # stretches this close (page height) are reported as one
BAND = 0.05  # top and bottom strips of the page where a short line is a header or footer
REGION_MARGIN = 0.012  # of the page, round a stretch's strokes
MAX_REGIONS = omission.PARAMS.max_regions


# --------------------------------------------------------------------------- the page


@dataclass(frozen=True)
class VectorPage:
    """The pen strokes of one handwritten page, in page points (y down)."""

    page: int
    strokes: tuple[Stroke, ...]
    frame: BBox  # the page's box in points


def analyse(
    pdf_bytes: bytes,
    pages: Iterable[int],
    kinds: Mapping[int, str],
    *,
    stopped: dict[int, str] | None = None,
) -> dict[int, VectorPage]:
    """The strokes of each of `pages` (0-based) whose `page_type` kind (`kinds`) is handwritten
    and that `ink_strokes` analysed within its budget (`page_type.InkBudget`, counted per
    page). Any other page, and one that fails, is left out: it is read from its picture as
    before. A page the budget stopped is put in `stopped` with its cause, for the caller's
    "not finished" facts."""
    from readablestem.pipeline import layout

    budget = page_type.InkBudget()
    found: dict[int, VectorPage] = {}
    for number in sorted(set(pages)):
        if kinds.get(number) not in page_type.HANDWRITTEN_KINDS:
            continue
        try:
            ink, frame = layout.page_ink(pdf_bytes, number, budget=budget)
        except Exception as exc:  # strokes are never worth failing a conversion for
            log.warning("page ink failed: %s", type(exc).__name__)
            continue
        if not ink.analysed and stopped is not None:
            stopped[number] = ink.cause or page_type.INK_WORK
        if ink.analysed and len(ink.strokes) >= MIN_STROKES:
            found[number] = VectorPage(number, tuple(ink.strokes), frame)
    return found


# ------------------------------------------------------------------------ the glyphs


@dataclass(frozen=True)
class Glyph:
    """Strokes that are one written symbol: x-ranges that overlap (the two bars of "=", the dot
    of "i", the strokes of "x"), close in height."""

    box: BBox

    @property
    def w(self) -> float:
        return self.box[2] - self.box[0]

    @property
    def h(self) -> float:
        return self.box[3] - self.box[1]

    @property
    def cx(self) -> float:
        return (self.box[0] + self.box[2]) / 2

    @property
    def cy(self) -> float:
        return (self.box[1] + self.box[3]) / 2


def _size(box: BBox) -> float:
    return max(box[2] - box[0], box[3] - box[1])


def glyphs(strokes: Sequence[Stroke]) -> list[Glyph] | None:
    """The glyphs of `strokes`, left to right (then top to bottom). None when the strokes
    cannot be grouped within `MAX_GLYPH_PAIRS` comparisons (not writing, or too much of it
    for a page's check)."""
    n = len(strokes)
    if n == 0:
        return []
    boxes = [s.bbox for s in strokes]
    median = statistics.median(_size(b) for b in boxes) or 1.0
    reach_y = GLUE_Y * median
    cell = max(8.0, 2.0 * median)
    grid: dict[tuple[int, int], list[int]] = {}
    for i, (bx0, by0, bx1, by1) in enumerate(boxes):
        for gx in range(int((bx0) // cell), int((bx1) // cell) + 1):
            for gy in range(int((by0 - reach_y) // cell), int((by1 + reach_y) // cell) + 1):
                grid.setdefault((gx, gy), []).append(i)
    parent = list(range(n))

    def find(i: int) -> int:
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    seen: set[tuple[int, int]] = set()
    for members in grid.values():
        for a in range(len(members)):
            for b in range(a + 1, len(members)):
                i, j = members[a], members[b]
                if (i, j) in seen:
                    continue
                seen.add((i, j))
                if len(seen) > MAX_GLYPH_PAIRS:
                    return None
                ai, aj = boxes[i], boxes[j]
                overlap = min(ai[2], aj[2]) - max(ai[0], aj[0])
                narrow = min(ai[2] - ai[0], aj[2] - aj[0])
                if overlap < GLUE_X * narrow or overlap < 0:
                    continue
                gap = max(ai[1], aj[1]) - min(ai[3], aj[3])
                if gap <= reach_y:
                    parent[find(i)] = find(j)
    groups: dict[int, list[int]] = {}
    for i in range(n):
        groups.setdefault(find(i), []).append(i)
    out = []
    for idx in groups.values():
        bx = [boxes[i] for i in idx]
        out.append(
            Glyph(
                (
                    min(b[0] for b in bx),
                    min(b[1] for b in bx),
                    max(b[2] for b in bx),
                    max(b[3] for b in bx),
                ),
            )
        )
    return sorted(out, key=lambda g: (g.box[0], g.box[1]))


# ---------------------------------------------------------------------- leftover ink


def _gap(a: BBox, b: BBox) -> tuple[float, float]:
    """The empty space between two boxes, sideways and vertically (0 where they overlap)."""
    return (
        max(a[0] - b[2], b[0] - a[2], 0.0),
        max(a[1] - b[3], b[1] - a[3], 0.0),
    )


def leftover(page: VectorPage, boxes: Sequence[BBox]) -> list[omission.Region]:
    """Stretches of writing on `page` that no box of `boxes` (the blocks of the reading, in
    points) is near, as `image_page_omission` regions (thousandths of the page). A glyph is
    covered when the nearest box is within `COVER_PAD` glyph heights of its centre; what is
    left is grouped, and a stretch of fewer than `MIN_LEFTOVER_GLYPHS` glyphs, or a short
    line in the strip where headers and page numbers sit, is not reported. No boxes: none."""
    if not boxes:
        return []
    gs = glyphs(page.strokes)
    if not gs or len(gs) > 4000:
        return []
    sizes = sorted(max(g.h, g.w) for g in gs)
    unit = sizes[len(sizes) // 2]
    unit = statistics.median(s for s in sizes if s >= 0.35 * unit) if unit > 0 else 0.0
    if unit <= 0:
        return []
    pad = COVER_PAD * unit
    open_ = [
        g
        for g in gs
        if min(
            _gap((g.cx, g.cy, g.cx, g.cy), b)[0] ** 2 + _gap((g.cx, g.cy, g.cx, g.cy), b)[1] ** 2
            for b in boxes
        )
        > pad**2
    ]
    if len(open_) < MIN_LEFTOVER_GLYPHS or len(open_) > 1500:
        return []
    parent = list(range(len(open_)))

    def find(i: int) -> int:
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    for i in range(len(open_)):
        for j in range(i + 1, len(open_)):
            dx, dy = _gap(open_[i].box, open_[j].box)
            if dx <= JOIN_GAP_X * unit and dy <= JOIN_GAP_Y * unit:
                parent[find(i)] = find(j)
    groups: dict[int, list[Glyph]] = {}
    for i, g in enumerate(open_):
        groups.setdefault(find(i), []).append(g)
    fx0, fy0, fx1, fy1 = page.frame
    width, height = fx1 - fx0, fy1 - fy0
    pieces: list[tuple[BBox, int]] = []
    for members in groups.values():
        if len(members) < MIN_LEFTOVER_GLYPHS:
            continue
        box = (
            min(g.box[0] for g in members),
            min(g.box[1] for g in members),
            max(g.box[2] for g in members),
            max(g.box[3] for g in members),
        )
        in_band = box[3] <= fy0 + BAND * height or box[1] >= fy1 - BAND * height
        if in_band and box[3] - box[1] <= 2.5 * unit:
            continue  # a running header, a footer or a page number
        pieces.append((box, len(members)))
    merged: list[tuple[BBox, int]] = []
    for box, count in sorted(pieces, key=lambda p: p[0][1]):
        if merged and box[1] - merged[-1][0][3] <= MERGE_Y * height:
            last, n = merged[-1]
            merged[-1] = (
                (min(last[0], box[0]), last[1], max(last[2], box[2]), max(last[3], box[3])),
                n + count,
            )
        else:
            merged.append((box, count))
    total = len(gs)
    found = [
        omission.Region(
            x0=max(0, round(((b[0] - fx0) / width - REGION_MARGIN) * 1000)),
            y0=max(0, round(((b[1] - fy0) / height - REGION_MARGIN) * 1000)),
            x1=min(1000, round(((b[2] - fx0) / width + REGION_MARGIN) * 1000)),
            y1=min(1000, round(((b[3] - fy0) / height + REGION_MARGIN) * 1000)),
            cells=count,
            share=round(count / total, 4),
        )
        for b, count in merged
    ]
    found.sort(key=lambda r: -r.cells)
    return sorted(found[:MAX_REGIONS], key=lambda r: (r.y0, r.x0))


def block_boxes(page: VectorPage, units: Iterable[tuple[int, int, int, int]]) -> list[BBox]:
    """Boxes given in thousandths of the page, in points."""
    fx0, fy0, fx1, fy1 = page.frame
    width, height = fx1 - fx0, fy1 - fy0
    return [
        (
            fx0 + x0 / 1000 * width,
            fy0 + y0 / 1000 * height,
            fx0 + x1 / 1000 * width,
            fy0 + y1 / 1000 * height,
        )
        for x0, y0, x1, y1 in units
    ]

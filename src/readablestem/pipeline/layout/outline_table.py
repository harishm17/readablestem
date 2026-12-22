"""The table of font outlines that the outline decode (`outlines.py`) matches a page's drawn marks
against, and the geometry both the decode and the build script (`scripts/build_outline_table.py`)
use. Part of the layout package: pipeline/layout/__init__.py describes how a page is read.

The table is data: `pipeline/data/outline-glyphs/outline-glyphs.json.gz`, built from the glyph
outlines of the MathJax maths fonts by the script (its README says where it came from and under
which licence). Each glyph holds its contours in font units, y down, and the id of its class:
outlines that score within `TOL` of each other at the same height and bottom are one class, and
a class has one canonical character (`docs/layout.md`, "Formulas drawn as outlines: the decode and
the span").
"""

from __future__ import annotations

import gzip
import json
from bisect import bisect_left, bisect_right
from collections.abc import Collection, Iterable, Sequence
from dataclasses import dataclass
from functools import cache
from importlib import resources
from typing import NamedTuple

import numpy as np

# Two outlines are the same glyph when their points are this near, in glyph heights (measured
# on the OpenStax excerpts: a true match is at most 0.0007 off, another character's outline at
# least 0.011).
TOL = 0.002
TABLE_FILE = "outline-glyphs.json.gz"
MAX_SEEN = 20_000  # shapes whose answer `OutlineTable.within` keeps
SAME_UNITS = 1.0  # font units: two classes of one character count as one (height, bottom)

Points = list[tuple[float, float]]


def normed(pts: Points) -> tuple[np.ndarray, float]:
    """The points shifted to the corner of their box and scaled by its height, and the box's
    aspect (width over height)."""
    a = np.asarray(pts, dtype=float)
    lo, hi = a.min(0), a.max(0)
    h = hi[1] - lo[1]
    if h <= 0:
        h = max(hi[0] - lo[0], 1e-9)
    return (a - lo) / h, float((hi[0] - lo[0]) / h)


def dedup(pts: Points) -> Points:
    out: Points = []
    for p in pts:
        if not out or abs(out[-1][0] - p[0]) > 1e-6 or abs(out[-1][1] - p[1]) > 1e-6:
            out.append(p)
    return out


def dist(a: np.ndarray, b: np.ndarray) -> float:
    """The symmetric mean nearest-point distance between two normalised point sets."""
    d = np.sqrt(((a[:, None, :] - b[None, :, :]) ** 2).sum(-1))
    return float(max(d.min(1).mean(), d.min(0).mean()))


def aspect_ok(a: float, b: float) -> bool:
    return abs(a - b) <= aspect_band(a)


def points_ok(n_pdf: int, n_font: int) -> bool:
    return 0.8 * n_font <= n_pdf <= 1.3 * n_font + 3


def aspect_band(asp: float) -> float:
    return 0.05 * max(asp, 0.2) + 0.02


def radial_dev(pts: Points) -> float:
    """The largest relative deviation of a contour's points (on-curve and control) from their
    mean distance to the centre of the box: 0 for points on a circle, about 0.14 for a bezier
    circle's control points. A dot or a circle is a contour under `ROUND_DEV`."""
    a = np.asarray(pts, dtype=float)
    c = (a.min(0) + a.max(0)) / 2
    r = np.sqrt(((a - c) ** 2).sum(1))
    m = float(r.mean())
    return float(np.abs(r - m).max() / m) if m > 0 else 9.0


ROUND_DEV = 0.2


class Contour(NamedTuple):
    """One closed contour of a drawing: its points, whether every segment is straight, and the
    range of the drawing's items it was read from."""

    points: Points
    straight: bool
    first: int
    end: int


def contours_of(items: list) -> list[Contour]:
    """The contours of a drawing (`page.get_cdrawings()` items): a new contour starts where an
    item does not begin at the previous item's end; a rectangle or a quad is one contour."""
    out: list[Contour] = []
    cur: Points = []
    curved = False
    last: tuple[float, float] | None = None
    start = 0

    def flush(end: int) -> None:
        nonlocal cur, curved, start
        if cur:
            out.append(Contour(dedup(cur), not curved, start, end))
        cur, curved = [], False
        start = end

    for n, it in enumerate(items):
        kind = it[0]
        if kind == "re":
            flush(n)
            x0, y0, x1, y1 = it[1]
            out.append(Contour([(x0, y0), (x1, y0), (x1, y1), (x0, y1)], True, n, n + 1))
            start = n + 1
            last = None
            continue
        if kind == "qu":
            flush(n)
            ul, ur, ll, lr = it[1]
            out.append(Contour([tuple(ul), tuple(ur), tuple(lr), tuple(ll)], True, n, n + 1))
            start = n + 1
            last = None
            continue
        ps = [tuple(p) for p in it[1:] if isinstance(p, tuple) and len(p) == 2]
        if not ps:
            continue
        if last is not None and (abs(ps[0][0] - last[0]) > 1e-3 or abs(ps[0][1] - last[1]) > 1e-3):
            flush(n)
        if not cur:
            start = n
        cur.extend(ps)
        if kind == "c":
            curved = True
        last = ps[-1]
    flush(len(items))
    return out


@dataclass(frozen=True, slots=True)
class OutlineGlyph:
    """A glyph of the table: its class, contour count, point count, aspect and normalised
    points (all its contours together)."""

    id: int
    cls: int
    nc: int
    np: int
    asp: float
    norm: np.ndarray


@dataclass(frozen=True, slots=True)
class OutlineClass:
    """Outlines that are one glyph. `canon`: the character a mark of the class decodes to;
    `bases`: every character of its members after the fold of mathematical alphanumerics
    (private-use aliases left out); `style`: the style every member's face shares, "unknown"
    when they disagree; `rule`: which rule chose `canon` ("1" a fold, "2" Latin over Greek and
    Cyrillic, "3" the lowest code point, "-" one character); `h`, `bottom`: the height and the
    bottom edge in font units (y down, the baseline at 0); `axis`: MathJax sets every glyph of the
    class on the maths axis and not on the baseline (a size variant of a delimiter, a stretched
    piece, a large operator: `scripts/build_outline_table.py` says which), so the class gives
    a mark's size and not its baseline."""

    id: int
    canon: str
    style: str
    bases: str
    rule: str
    pua_only: bool
    h: float
    bottom: float
    axis: bool


def common_metrics(classes: Sequence[OutlineClass]) -> tuple[float, float] | None:
    """The height and bottom edge (font units) that every class of `classes` shares, within
    SAME_UNITS: a mark whose candidates all agree on them has an exact size and place on the
    page (its box over the height gives the scale, its bottom edge the baseline). None for no
    class, a class with no height, or candidates that differ (a size variant fixes a character,
    not a scale)."""
    if not classes or classes[0].h <= 0:
        return None
    if (
        max(c.h for c in classes) - min(c.h for c in classes) > SAME_UNITS
        or max(c.bottom for c in classes) - min(c.bottom for c in classes) > SAME_UNITS
    ):
        return None
    return classes[0].h, classes[0].bottom


class OutlineTable:
    """Every glyph and class, and the glyphs by contour count in order of aspect, for the search
    of `match`."""

    def __init__(self, glyphs: list[OutlineGlyph], classes: list[OutlineClass]) -> None:
        self.glyphs = glyphs
        self.classes = classes
        by_nc: dict[int, list[OutlineGlyph]] = {}
        for g in glyphs:
            by_nc.setdefault(g.nc, []).append(g)
        self.by_nc = {k: sorted(v, key=lambda g: g.asp) for k, v in by_nc.items()}
        self.aspects = {k: np.array([g.asp for g in v]) for k, v in self.by_nc.items()}
        # The same shape comes again and again on a page (every digit and sign of a book):
        # its answer, by contour count, aspect and points rounded to 0.001 glyph heights.
        self._seen: dict[tuple[int, float, bytes], list[tuple[float, int]]] = {}

    def within(self, contours: list[Points]) -> list[tuple[float, int]]:
        """The glyphs within `TOL` of the contours taken together, nearest first as (distance,
        glyph id)."""
        n, asp = normed([p for c in contours for p in c])
        key = (len(contours), round(asp, 3), np.round(n, 3).tobytes())
        found = self._seen.get(key)
        if found is None:
            found = self._search(n, asp, len(contours))
            if len(self._seen) >= MAX_SEEN:
                self._seen.clear()
            self._seen[key] = found
        return found

    def _search(self, n: np.ndarray, asp: float, k: int) -> list[tuple[float, int]]:
        lst = self.by_nc.get(k)
        found: list[tuple[float, int]] = []
        if lst:
            band = aspect_band(asp)
            asps = self.aspects[k]
            lo = bisect_left(asps, asp - band)
            hi = bisect_right(asps, asp + band)
            for g in lst[lo:hi]:
                if points_ok(len(n), g.np):
                    d = dist(n, g.norm)
                    if d <= TOL:
                        found.append((d, g.id))
            found.sort()
        return found


def _classes_from(data: dict) -> list[OutlineClass]:
    return [OutlineClass(i, *row) for i, row in enumerate(data["classes"])]


def _table_from(data: dict) -> OutlineTable:
    classes = _classes_from(data)
    glyphs = []
    for i, (cls, contours) in enumerate(data["glyphs"]):
        pts = [(x, y) for c in contours for x, y in c]
        norm, asp = normed(pts)
        glyphs.append(OutlineGlyph(i, cls, len(contours), len(pts), asp, norm))
    return OutlineTable(glyphs, classes)


def _read() -> dict:
    path = resources.files("readablestem.pipeline") / "data" / "outline-glyphs" / TABLE_FILE
    with resources.as_file(path) as p, gzip.open(p, "rt", encoding="utf-8") as fh:
        return json.load(fh)


@cache
def load() -> OutlineTable:
    """The shipped table, read once per process."""
    return _table_from(_read())


@cache
def classes() -> tuple[OutlineClass, ...]:
    """The table's classes alone, without the outlines the decode matches against (which take
    most of the table's memory): what a check of a reading needs to fold a decoded character
    to its class."""
    return tuple(_classes_from(_read()))


def class_fold(ids: Iterable[int], typed: Collection[str] = ()) -> tuple[tuple[str, str], ...]:
    """For the classes `ids`, each member character that is not the class's canonical one,
    paired with it: the characters a reading may use for a decoded mark (a divides sign or a
    vertical-line extension for a drawn vertical bar). A class of rule 2 (Latin over Greek and
    Cyrillic look-alikes) has none, so a drawn Latin letter accepts only the Latin reading. A
    class one of whose members the PDF also types (`typed`) has none either: a typed character
    is compared exactly, so the reading's member is not folded onto it."""
    table = classes()
    out: dict[str, str] = {}
    for i in ids:
        cls = table[i]
        if cls.rule == "2" or any(c in typed for c in (cls.canon, *cls.bases)):
            continue
        for member in cls.bases:
            if member != cls.canon and not member.isascii():
                out[member] = cls.canon
    return tuple(sorted(out.items()))

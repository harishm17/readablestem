"""What the readers of a page's text and drawings share: a line of characters (`_Row`), a drawn
path (`_Path`), the page's display frame (`_Display`) and small capitals read as the letters they
are (`mark_small_capitals`).
"""

from __future__ import annotations

import statistics
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass, replace
from functools import cached_property

import pymupdf

from readablestem.core.types import BBox
from readablestem.pipeline import (
    chem,
)
from readablestem.pipeline.pdf_pages.glyphs import (
    _Char,
    _clean,
)

SCRIPT_RATIO = 0.85  # characters smaller than this x the row size are sub/superscripts

# A glyph smaller than the row's text is a script when it sits this far (x the row size) off
# the baseline. Word and LibreOffice lower a subscript by 8 % of its size, TeX by 15 %, a raised
# mark by 33 % or more.
SCRIPT_OFFSET = 0.04
# A small capital sits on the baseline, to within this much (x the row size): Word and TeX
# set it at 0, the least a script is lowered is about 0.1 (`mark_small_capitals`).
SMALL_CAP_BASELINE = 0.05
SCRIPT_MIN_RATIO = 0.62  # the smallest a script is, beside the text it belongs to
SCRIPT_MAX_LIFT = 0.7  # the furthest off the baseline a script is (x the text size)


@dataclass(eq=False)
class _Row:
    """Characters on one visual line of one column, left to right."""

    chars: list[_Char]
    vertical: bool = False  # rotated text

    @cached_property
    def ink(self) -> list[_Char]:
        return [c for c in self.chars if not c.blank] or self.chars

    @cached_property
    def bbox(self) -> BBox:
        return (
            min(c.x0 for c in self.ink),
            min(c.y0 for c in self.ink),
            max(c.x1 for c in self.ink),
            max(c.y1 for c in self.ink),
        )

    @cached_property
    def plain(self) -> list[_Char]:
        """The ink without the labels set over an arrow: they set the row's size and baseline
        no more than a sub- or superscript does."""
        ink = self.ink
        if any(c.c in chem.ARROW_HEADS for c in ink):  # a label set over an arrow is no text
            ink = [c for c, label in zip(ink, _arrow_label_flags(ink), strict=True) if not label]
        return ink or self.ink

    @cached_property
    def size(self) -> float:
        """Font size covering most characters. A row whose small glyphs are all scripts of
        its larger ones (a nuclide's "92 U -> 234": five script glyphs, two full-size) is set
        in the larger size: the small glyphs are at least `SCRIPT_MIN_RATIO` of it, sit off
        its baseline by at least 4 % and at most `SCRIPT_MAX_LIFT` of it, and no more than
        60 % of it from a larger glyph; and the larger glyphs hold a letter and no word of three
        letters. The numbers of a fraction (beside an operator, or in a sentence) are not
        scripts of anything."""
        counts = Counter(round(c.size * 2) / 2 for c in self.plain)
        if not counts:  # a row with no characters has no size; the body default, as elsewhere
            return 10.0
        size = max(counts.items(), key=lambda kv: (kv[1], kv[0]))[0]
        larger = [s for s in counts if s > 0 and SCRIPT_MIN_RATIO <= size / s <= SCRIPT_RATIO]
        if not larger:
            return size
        big = max(larger, key=lambda s: (counts[s], s))
        large = [c for c in self.plain if round(c.size * 2) / 2 == big]
        if not any(c.c.isalpha() for c in large):
            return size  # nothing to hang scripts on: an operator and the numbers of a fraction
        letters = 0  # a word in the larger size: a sentence with small numbers in it (a fraction)
        for c in sorted(large, key=lambda g: g.x0):
            letters = letters + 1 if c.c.isalpha() else 0
            if letters >= 3:
                return size
        base = statistics.median(c.baseline for c in large)
        reach = 0.6 * big  # a script sits next to its base, with at most a space between
        run: list[_Char] = []  # small glyphs side by side: one script, the end glyphs touch
        for c in [*sorted(self.plain, key=lambda g: g.x0), None]:
            if c is not None and round(c.size * 2) / 2 == size:
                if not SCRIPT_OFFSET * big <= abs(c.baseline - base) <= SCRIPT_MAX_LIFT * big:
                    return size
                run.append(c)
                continue
            if run and not any(
                max(g.x0 - b.x1, b.x0 - g.x1) <= reach for g in (run[0], run[-1]) for b in large
            ):
                return size
            run = []
        return big

    @cached_property
    def baseline(self) -> float:
        main = [c.baseline for c in self.plain if abs(c.size - self.size) <= 0.5]
        every = main or [c.baseline for c in self.plain]
        return statistics.median(every) if every else 0.0  # no characters: nothing to sit on

    @cached_property
    def text(self) -> str:
        return "".join(c.c for c in self.chars)

    @cached_property
    def clean(self) -> str:
        return _clean(self.text)

    @property
    def x0(self) -> float:
        return self.bbox[0]

    @property
    def x1(self) -> float:
        return self.bbox[2]

    @property
    def y0(self) -> float:
        return self.bbox[1]

    @property
    def y1(self) -> float:
        return self.bbox[3]

    @property
    def height(self) -> float:
        return self.bbox[3] - self.bbox[1]


def mark_small_capitals(chars: list[_Char]) -> list[_Char]:
    """`chars` with `small_cap` set on the small capitals of a line, and, in a word that also
    has full-size capitals, lower-cased: "L" and "OTKA" (Word, LibreOffice and TeX with a
    scaled font print the lower-case letters of "Lotka" as capitals at 80 %) read "Lotka".

    The unit is a word of capital letters in one font, all on the line's baseline
    (`SMALL_CAP_BASELINE`: a script is off it), set off from what is round it by anything but a
    letter or digit. A letter of it smaller than the word's largest (`SCRIPT_RATIO`) is a small
    capital, and a small capital is a lower-case letter of the source: the word is lower-cased
    there ("Lotka", "LongMemEval" set as `L ONG M EM E VAL`), and none of it is a script. A word
    of small capitals only is lower-cased too when the line shows what it is: its font and size
    are those of a small capital found on the same line ("and" in `P OLICIES AND P ROCEDURES`).
    On a line with no such word it is left alone, as is a capital next to a lower-case letter or
    a digit: an all-small-caps "OTKA" by itself does not say whether it is a name, an acronym or
    the name of a function in a formula (`OPT(x)` in a set, measured: read as text it cut that
    formula in three), so it stays what the size rule made of it before."""
    sizes = {round(c.size * 2) / 2 for c in chars if not c.blank}
    if len(sizes) < 2:
        return chars
    row = _Row(chars)
    size, base = row.size, row.baseline
    reach = SMALL_CAP_BASELINE * size

    def capital(c: _Char) -> bool:
        return c.c.isalpha() and c.c.isupper() and not c.math and abs(c.baseline - base) <= reach

    def face(c: _Char) -> tuple[str, float]:
        return c.font, round(c.size * 2) / 2

    out = list(chars)
    words: list[tuple[int, int]] = []
    n, i = len(chars), 0
    while i < n:
        if not capital(chars[i]):
            i += 1
            continue
        j = i + 1
        while j < n and capital(chars[j]) and chars[j].font == chars[i].font:
            j += 1
        start, i = i, j
        if (start and chars[start - 1].c.isalnum()) or (j < n and chars[j].c.isalnum()):
            continue
        words.append((start, j))
        largest = max(c.size for c in chars[start:j])
        small = [k for k in range(start, j) if chars[k].size < SCRIPT_RATIO * largest]
        for k in small:
            out[k] = replace(chars[k], c=chars[k].c.lower(), small_cap=True)
    faces = {face(c) for c in out if c.small_cap}
    for start, j in words if faces else ():
        if all(face(chars[k]) in faces for k in range(start, j)):
            for k in range(start, j):
                out[k] = replace(chars[k], c=chars[k].c.lower(), small_cap=True)
    return out


@dataclass(frozen=True)
class _Display:
    """Unrotated page coordinates (what PyMuPDF extracts) -> display coordinates.

    Plain arithmetic instead of pymupdf.Rect/Point: a dense plot has thousands of paths,
    and building PyMuPDF objects for each point costs seconds per page.
    """

    a: float
    b: float
    c: float
    d: float
    e: float
    f: float
    rotated: bool

    @classmethod
    def of(cls, page: pymupdf.Page) -> _Display:
        m = page.rotation_matrix
        return cls(m.a, m.b, m.c, m.d, m.e, m.f, page.rotation % 360 != 0)

    def point(self, x: float, y: float) -> tuple[float, float]:
        if not self.rotated:
            return x, y
        return x * self.a + y * self.c + self.e, x * self.b + y * self.d + self.f

    def vector(self, dx: float, dy: float) -> tuple[float, float]:
        if not self.rotated:
            return dx, dy
        return dx * self.a + dy * self.c, dx * self.b + dy * self.d

    def box(self, rect: Sequence[float]) -> BBox:
        if not self.rotated:
            return rect[0], rect[1], rect[2], rect[3]
        (x0, y0), (x1, y1) = self.point(rect[0], rect[1]), self.point(rect[2], rect[3])
        return min(x0, x1), min(y0, y1), max(x0, x1), max(y0, y1)  # /Rotate is 90k degrees


def _arrow_spans(chars: Sequence[_Char]) -> list[tuple[int, int]]:
    """(index of the first glyph, index of the head) of each reaction arrow in `chars`: the
    head, and the dashes that are its shaft when the font sets a long arrow as a run of
    minus signs ending in the head (`−−−→`)."""
    spans = []
    for i, c in enumerate(chars):
        if c.c not in chem.ARROW_HEADS:
            continue
        first = i
        while (
            first > 0
            and chars[first - 1].c in _CHEM_DASHES
            and chars[first].x0 - chars[first - 1].x1 <= CHEM_WORD_GAP * c.size
        ):
            first -= 1
        spans.append((first, i))
    return spans


def _over_arrow(chars: Sequence[_Char], span: tuple[int, int], c: _Char) -> bool:
    """Is `c` a script-size glyph set over or under the arrow `span` of `chars`: its centre
    within the arrow's length and its baseline off the arrow's own? The arrow is the line's
    text size (`size`: a long label can outnumber the glyphs of the formulas)."""
    first, head = span
    size = chars[head].size
    if c.blank or c.size > SCRIPT_RATIO * size or c.c in chem.ARROW_HEADS:
        return False
    if abs(c.baseline - chars[head].baseline) < 0.25 * size:
        return False  # a script of the line, at the height of the arrow
    return chars[first].x0 <= (c.x0 + c.x1) / 2 <= chars[head].x1


def _arrow_label_flags(chars: Sequence[_Char]) -> list[bool]:
    """For each glyph of `chars`, is it part of a label set over or under an arrow?"""
    flags = [False] * len(chars)
    for span in _arrow_spans(chars):
        for k, c in enumerate(chars):
            if not flags[k] and _over_arrow(chars, span, c):
                flags[k] = True
    return flags


CHEM_WORD_GAP = 0.25  # x glyph size: a wider gap between two glyphs of a row ends a word
_CHEM_DASHES = frozenset("\u2212-\u2013")


@dataclass(eq=False, slots=True)
class _Path:
    bbox: BBox
    kind: str  # "hrule" | "vrule" | "radical" | "shape"
    curved: bool  # has curves or diagonal lines (charts, diagrams; not tables or boxes)
    filled: bool  # a visible filled area (bars in a bar chart, shapes)
    source: int = -1  # index in the page's get_cdrawings list (handwriting is left out)
    frame: bool = False  # an outline along the edges of its own box only (a frame's shape)
    rules: bool = False  # paper rules: long separate horizontal and vertical lines only
    colour: tuple[float, float, float] = (0.0, 0.0, 0.0)  # of its stroke, or its fill (sRGB)
    axis: bool = False  # holds one of two lines meeting at a corner: a plot's axes (`_mark_axes`)
    ruler: bool = False  # holds a line with tick marks across or on it, or one of the ticks


@dataclass(frozen=True, slots=True)
class _Straight:
    """A horizontal or vertical line of a path: at `c` (y for a horizontal line, x for a
    vertical one) from `lo` to `hi` along it, display space."""

    horizontal: bool
    c: float
    lo: float
    hi: float

    def ends(self) -> tuple[tuple[float, float], tuple[float, float]]:
        if self.horizontal:
            return (self.lo, self.c), (self.hi, self.c)
        return (self.c, self.lo), (self.c, self.hi)


def _area(box: BBox) -> float:
    return max(0.0, box[2] - box[0]) * max(0.0, box[3] - box[1])


# On a table: it goes on from the last table of the page before (`page_joins` says so).
REASON_CONTINUED = "continued from previous page"

# A display equation's crop shows half of a stacked fraction: the equation step lowers its trust.
REASON_HALF_FRACTION = "half a fraction"

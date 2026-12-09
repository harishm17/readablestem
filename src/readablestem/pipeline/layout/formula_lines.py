"""The text lines of a group of formulas drawn as outlines, read from the ink itself.

Outlined marks are grouped into formulas by distance alone (`figures._cluster` at
`FORMULA_GAP`, 12 pt in both directions), and two lines of text are about 6 pt apart: the
ink of formulas on different lines of text was one picture, and the reading took it for one
formula, the words around it in the wrong order. `lines_of` is the one place that says which
marks stand on which line, for every place that groups outlined marks (`figures._inline_formulas`
and `_formulas_in_a_box`, `page._leftover_drawings`, `inline_runs._row_pieces`).

A group's ink is merged into bands, one per run of marks whose paths overlap vertically. A
tall mark (a bracket, a brace, a radical) across two lines merges them into one band. Then:

- A *text band* is a band with an exact text scale (`_exact_em`): the outline decode matched
  one of its marks to glyphs that all agree on height and bottom edge, so the mark's box gives
  the size of the text it is set in and its baseline. A glyph that MathJax sets on the maths
  axis (`OutlineClass.axis`: a large operator, a size variant of a delimiter) gives the size
  and no baseline; a band whose only exact marks are such glyphs has none, and is a boundary
  to no line. Each band takes its largest exact scale,
  because scripts are smaller than the text they belong to; it is a text band when that is
  within SCALE_TOL of the largest scale in the group. A script is 70 % of its text or less (TeX
  sets scripts at 70 %, scriptscripts at 50 %), so the limit under a sum or an index is no text
  band, and a band with no exact mark at all (generic shapes, dots, nothing matched) says nothing
  about its size and is none either. The numerator and the denominator of a fraction (a thin
  bar next to the band) are text bands whatever their size: a fraction in text style is script
  size throughout. A band that is no text band never makes a line of its own: it goes with the
  text band nearest to it, but a band with no exact scale more than STRAY_EM from its text is a
  mark of its own (a heading's icon). A group none of whose bands has an exact scale is cut by
  the rows of text beside each band (`_lines_by_rows`).
- Two consecutive text bands are on different lines when their baselines are at least one em
  apart (the larger em of the two) and no thin rule joins them (`_ruled`). Two lines of one
  paragraph are a leading apart, 1.2 em and more, and the parts of one line (a subscript, a raised
  limit, an accent) sit less than an em from its baseline. A thin rule joins two bands when it
  lies between their baselines and ink of the band it is not in stands next to it, on the side
  that faces that band, within `RULE_REACH` (0.75) ems: ink above a thin horizontal rule is its
  numerator, ink below it its denominator, whether or not the rule shares a band with other ink
  (the bar of an inline fraction stands beside `x =`, in the band of the line's own text). The
  ink of the rule's own band says nothing (a line's own fraction has its numerator and
  denominator in its band), nor does the ink of a line a line away (the next exercise's
  fraction is not joined to the one above it), and a root's bar is no fraction bar (a radical
  sign at its left end): the line above may touch it, and a fraction has ink on both sides. A
  numerator one em or more above the line's baseline (a display-style fraction, a sum with its
  limit under it) and the line's words are then one formula, and a fraction alone on its line is
  the special case in which the rule is a band of its own.

Lines that are the same text stay together, and each boundary between two consecutive lines
is decided on its own (`_kept_together`): it is a cut when either line has words beside it (an
inline formula belongs to its own line, and is cut from the display lines above and below it)
or when the lower line starts a list item (an item tag at its left: `lists.is_item_tag`, the one
recogniser the list code reads, so "(a)", "c)" and "49. [T]" are told from a formula's own
characters) or when both lines have an equation number of their own beside them (a numbered
`align`: each line is its own equation, and keeps its own number as its label; one number for a
whole display, beside one line or centred between them, cuts nothing). Otherwise the two lines
are the same text and stay one formula: the steps of a worked derivation under a sentence, an
aligned display with one number, the second line of an exercise's formula that wraps with no
marker of its own.

A line of ink is cut once more where a word of the page's text stands between its marks
(`_split_at_words`, `Prose.words`: typed characters that are no part of a formula,
`apart.set_apart`): the ink of "f(x) for all x" with its words typed is two formulas, and the
picture of each holds only its own marks.
"""

from __future__ import annotations

import itertools
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Protocol

from readablestem.core.types import BBox
from readablestem.pipeline.layout import outline_table
from readablestem.pipeline.layout.drawings import RULE_THICKNESS, is_equation_number
from readablestem.pipeline.layout.glyphs import _Char
from readablestem.pipeline.layout.lists import is_item_tag
from readablestem.pipeline.layout.shared import _Path, _Row

# A band is text of the group's size when its scale is at least this share of the largest scale
# in the group. Scripts are 70 % or less, and the bands of one size measured on the labelled
# OpenStax pages agree to within 1 %.
SCALE_TOL = 0.15
# The baselines of two lines are at least this many ems apart (the larger em of the two).
LINE_EM = 1.0
# Ink is a fraction's numerator or denominator when it stands within this many ems of the bar:
# TeX clears 0.43 em between a display-style numerator and the bar (0.14 in text style); the ink
# of the line above a fraction's bar is a line away, 1.2 ems and more.
RULE_REACH = 0.75
# A band with no exact scale at all (an icon, a dot, a shape no glyph matched) is part of a
# line's formula when it is within this many ems of the line's text; a heading's icon 0.48 em
# above a line is not. Scripts and limits have an exact scale and always go with their text:
# the subscript of a limit stands 0.34 em under it.
STRAY_EM = 0.3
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


@dataclass(slots=True)
class _Band:
    """Paths whose vertical extents overlap."""

    y0: float
    y1: float
    paths: list[_Path]
    rule: bool = False  # nothing but thin bars
    bars: list[_Path] = field(default_factory=list)  # its thin bars with no exact scale
    em: float | None = None  # the largest exact scale of its marks (points per em)
    base: float | None = None  # the baseline of the mark that fixes `em`; None: it has none


def _exact_em(path: _Path) -> list[tuple[float, float | None]]:
    """The (em, baseline) of each mark of `path` whose candidate glyphs agree on height and
    bottom edge: em = 1000 x (box height / glyph height), baseline = box bottom - glyph bottom
    x scale, or None for a mark set on the maths axis (`OutlineClass.axis`: a large operator, a
    size variant of a delimiter), which gives the size of the text and not the baseline.
    Only an outline decode `Hit` (`outlines`) has candidate `classes`; a thin rule
    or a contour that matched nothing has none. (`outlines` imports `figures`, which imports
    this module, so the marks are told apart by that field and not by their class.)"""
    table = outline_table.load()
    found: list[tuple[float, float | None]] = []
    for mark in path.marks:
        classes = getattr(mark, "classes", None)
        if not classes:
            continue
        candidates = [table.classes[c] for c in classes]
        metrics = outline_table.common_metrics(candidates)
        if metrics is None:
            continue
        height, bottom = metrics
        scale = (mark.box[3] - mark.box[1]) / height
        centred = all(c.axis for c in candidates)
        found.append((1000 * scale, None if centred else mark.box[3] - bottom * scale))
    return found


def _bands(paths: Sequence[_Path]) -> list[_Band]:
    bands: list[_Band] = []
    for p in sorted(paths, key=lambda q: q.bbox[1]):
        if bands and p.bbox[1] <= bands[-1].y1:
            bands[-1].y1 = max(bands[-1].y1, p.bbox[3])
            bands[-1].paths.append(p)
        else:
            bands.append(_Band(p.bbox[1], p.bbox[3], [p]))
    for band in bands:
        exact = [(p, _exact_em(p)) for p in band.paths]
        scales = [m for _, found in exact for m in found]
        # A bar is a thin path no glyph matched exactly (a glyph's own thin stroke has a scale).
        band.bars = [
            p for p, found in exact if p.bbox[3] - p.bbox[1] <= RULE_THICKNESS and not found
        ]
        if scales:
            band.em = max(em for em, _ in scales)
            # The baseline comes from the marks that stand on it; a mark on the axis gives none.
            on_line = [(em, base) for em, base in scales if base is not None]
            band.base = max(on_line)[1] if on_line else None
        band.rule = not scales and len(band.bars) == len(band.paths)
    return bands


def _on_a_bar(bands: Sequence[_Band], i: int) -> bool:
    """Is band `i` the numerator or the denominator of a fraction (a thin bar next to it)? A
    fraction set in text style is script size throughout, so on a line of its own it has no
    band of the group's size, yet it is that line's text."""
    return any(0 <= k < len(bands) and bands[k].rule for k in (i - 1, i + 1))


def _ruled(above: _Band, below: _Band, bars: Sequence[_Path], paths: Sequence[_Path]) -> bool:
    """Does a thin rule join the two bands: it lies between their baselines, it is the bar of a
    fraction, and ink of the band it is not in is that fraction's numerator or denominator? A
    rule of `below` is joined to `above` by ink of `above` directly over it (its numerator), a
    rule of `above` to `below` by ink of `below` directly under it (its denominator), and a rule
    that is a band of its own to either. The ink is above or below the rule's own thickness,
    overlaps it sideways and is within `RULE_REACH` ems of it; a fraction has ink on both sides
    of its bar, and a root's bar (a radical sign at its left end) is not one. The ink of a
    rule's own band says nothing: the next line's own fraction has its numerator and
    denominator in its own band, and the line above is a line away from its bar. `paths` are the
    marks of the whole group: the other side of the bar may be in a band of its own."""
    if above.base is None or below.base is None:
        return False
    reach = RULE_REACH * max(above.em or 0.0, below.em or 0.0)
    ink = [p for p in paths if p.bbox[3] - p.bbox[1] > RULE_THICKNESS]
    for bar in bars:
        if not above.base < (bar.bbox[1] + bar.bbox[3]) / 2 < below.base:
            continue
        if _roots(bar, ink, reach):
            continue
        over = [p for p in above.paths if _next_to(p, bar, reach, up=True)]
        under = [p for p in below.paths if _next_to(p, bar, reach, up=False)]
        joined_by_over = (
            over and not _owns(above, bar) and any(_next_to(p, bar, reach, up=False) for p in ink)
        )
        joined_by_under = (
            under and not _owns(below, bar) and any(_next_to(p, bar, reach, up=True) for p in ink)
        )
        if joined_by_over or joined_by_under:
            return True
    return False


def _owns(band: _Band, bar: _Path) -> bool:
    return any(p is bar for p in band.paths)


def _next_to(path: _Path, bar: _Path, reach: float, *, up: bool) -> bool:
    """Is `path` over (`up`) or under the bar, overlapping it sideways, within `reach`?"""
    if path is bar or not _across(path, bar):
        return False
    if up:
        return path.bbox[3] <= bar.bbox[3] and bar.bbox[1] - path.bbox[3] <= reach
    return path.bbox[1] >= bar.bbox[1] and path.bbox[1] - bar.bbox[3] <= reach


def _roots(bar: _Path, ink: Sequence[_Path], reach: float) -> bool:
    """Is the bar a root's bar: a radical sign (a mark the outline table says is `√`) ends at its
    left end, standing across it?"""
    table = outline_table.load()
    return any(
        p.bbox[0] < bar.bbox[0] <= p.bbox[2] + reach / 3
        and p.bbox[1] <= bar.bbox[3]
        and p.bbox[3] >= bar.bbox[1]
        and any(
            table.classes[c].canon == "\u221a"
            for mark in p.marks
            for c in getattr(mark, "classes", None) or ()
        )
        for p in ink
    )


def _across(path: _Path, bar: _Path) -> bool:
    """Do the two paths overlap sideways?"""
    return min(path.bbox[2], bar.bbox[2]) > max(path.bbox[0], bar.bbox[0])


def _line_bands(bands: Sequence[_Band]) -> list[list[_Band]]:
    """`bands` as one list to a line of text (see the module's text); one list when they are
    one line."""
    ems = [b.em for b in bands if b.em is not None]
    if not ems:
        return [list(bands)]
    bars = [bar for b in bands for bar in b.bars]
    paths = [p for b in bands for p in b.paths]
    text = [
        i
        for i, b in enumerate(bands)
        if b.em is not None and (b.em >= (1 - SCALE_TOL) * max(ems) or _on_a_bar(bands, i))
    ]
    lines: list[list[_Band]] = [list(bands[: text[0] + 1])]
    for i, j in itertools.pairwise(text):
        above, below = bands[i], bands[j]
        between = bands[i + 1 : j]
        apart = (
            above.base is not None
            and below.base is not None
            and below.base - above.base >= LINE_EM * max(above.em or 0.0, below.em or 0.0)
        )
        if apart and not _ruled(above, below, bars, paths):
            # The bands between (a script, a dot) go with the text band nearer to them.
            up = [b for b in between if b.y0 - above.y1 <= below.y0 - b.y1]
            lines[-1].extend(up)
            lines.append([*between[len(up) :], below])
        else:
            lines[-1].extend([*between, below])
    lines[-1].extend(bands[text[-1] + 1 :])
    return _without_strays(lines, {id(bands[i]) for i in text})


def _without_strays(lines: list[list[_Band]], text: set[int]) -> list[list[_Band]]:
    """A band with no exact scale belongs to its line only when it is within STRAY_EM of the
    line's text (a dot sits against it); one farther off is a mark of its own, a line of its
    own (the icon of a heading, a bullet) and no part of the formula."""
    out: list[list[_Band]] = []
    for line in lines:
        anchors = [b for b in line if id(b) in text]
        kept: list[_Band] = []
        for band in line:
            gap = min(
                (max(0.0, band.y0 - a.y1, a.y0 - band.y1) for a in anchors if a is not band),
                default=0.0,
            )
            far = band.em is None and gap > STRAY_EM * max(a.em or 0.0 for a in anchors)
            if far:
                out.append([band])
            else:
                kept.append(band)
        out.append(kept)
    return sorted((line for line in out if line), key=lambda line: min(b.y0 for b in line))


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
    """Does `row` say that the ink in `box` is part of its own text: words beside it on its
    line, or a list marker or exercise number at its left?"""
    return _item_marker(box, row) or _words_beside(box, row, has_prose)


def _lines_by_rows(
    bands: Sequence[_Band], rows: Sequence[_Row], has_prose: Prose
) -> list[list[_Band]]:
    """`bands` grouped by the row of text each stands beside (`_beside`, the row it overlaps
    most); a band beside no row goes with the one before it."""
    lines: list[list[_Band]] = []
    owner: _Row | None = None
    for band in bands:
        box = (
            min(p.bbox[0] for p in band.paths),
            band.y0,
            max(p.bbox[2] for p in band.paths),
            band.y1,
        )
        beside = [r for r in rows if _beside(box, r, has_prose)]
        row = max(beside, key=lambda r: min(r.y1, band.y1) - max(r.y0, band.y0), default=None)
        if not lines or (row is not None and owner is not None and row is not owner):
            lines.append([band])
            owner = row
        else:
            lines[-1].append(band)
            owner = owner or row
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
    return [
        part
        for formula in _ink_lines(paths, rows, has_prose)
        for part in _split_at_words(formula, rows, has_prose)
    ]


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


def _ink_lines(paths: Sequence[_Path], rows: Sequence[_Row], has_prose: Prose) -> list[list[_Path]]:
    """The formulas of `paths` by line (`lines_of` without the cut at words)."""
    bands = _bands(paths)
    if len(bands) < 2:
        return [list(paths)]
    if all(b.em is None for b in bands):
        # Not one mark matched a glyph exactly (a font the table does not hold): the ink gives
        # no size, so the lines are the rows of text beside it, as for a raster picture.
        lines = _lines_by_rows(bands, rows, has_prose)
        if len(lines) < 2:
            return [list(paths)]
        return _kept_together(lines, rows, has_prose)
    lines = _line_bands(bands)
    if len(lines) < 2:
        return [list(paths)]
    return _kept_together(lines, rows, has_prose)


def _box_of(paths: Sequence[_Path]) -> BBox:
    return (
        min(p.bbox[0] for p in paths),
        min(p.bbox[1] for p in paths),
        max(p.bbox[2] for p in paths),
        max(p.bbox[3] for p in paths),
    )


def _kept_together(
    lines: Sequence[Sequence[_Band]], rows: Sequence[_Row], has_prose: Prose
) -> list[list[_Path]]:
    """The paths of `lines` as one list to a formula: two consecutive lines are cut when
    the rule above says they are different text, and are one list otherwise."""
    groups = [[p for band in line for p in band.paths] for line in lines]
    boxes = [_box_of(g) for g in groups]
    words = [any(_words_beside(box, r, has_prose) for r in rows) for box in boxes]
    items = [any(_item_marker(box, r) for r in rows) for box in boxes]
    numbers = [any(_numbered(box, r) for r in rows) for box in boxes]
    formulas = [groups[0]]
    for i in range(1, len(groups)):
        if words[i - 1] or words[i] or items[i] or (numbers[i - 1] and numbers[i]):
            formulas.append(groups[i])
        else:
            formulas[-1].extend(groups[i])
    return formulas

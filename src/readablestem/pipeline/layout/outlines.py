"""The outline decode: which characters a formula drawn as filled outlines is drawn with.

An outlined formula (OpenStax's MathJax prints) holds point-for-point copies of the glyph
outlines of the STIX maths fonts, scaled and moved (`outline_table.py`, which also says where
the table comes from). The decode names the character of each mark by an exact outline match,
and writes what it found into `Element.outline` (`core.types.OutlineDecode`) of each picture
equation made from those drawings. It reads what the page draws and nothing else. Layout's own
output (kind, order, reasons) does not depend on it; the one place it reaches the element's box
and the paragraph's text is `edge_marks`: the comma, full stop or bracket MathJax draws in an
inline formula's ink at its edge is the sentence's, so it goes to the paragraph's text.
Plan: wave 14, sections 3.1 and 3.2.

Two passes, both once per page:

1. `read_marks`, from `document._read_page`, after `too_complex` and `paint_visibility`: each
   visible, unclipped, fill-only outlined mark of the page (`figures._outline_glyphs`, or a
   bracket grown to the formula's height) is cut into contours and each contour group is
   matched against the table (`Hit`), is a thin rule (`Rule`) or matches nothing (`Left`).
   A hit is *generic* when its shape is one a figure can hold as well: every contour straight
   with at most 4 corners, a round dot or circle, a pictograph character, or a fill in a colour
   no text of the page has.
2. `resolve`, from `page._page_blocks`, once the pictures are made into elements: the
   decision rules R1-R4 give each hit its character or refuse it. The marks of a picture
   equation are taken by identity from `_Figure.members`, never by box, and the anchors that
   fix a generic mark's scale and place are the element's own glyphs first, then those on the
   mark's line of the page.

`decode_of` then reads an element's own drawings into its field.

R1: every candidate has one character: that character. R2: a generic mark needs an anchor (a
distinctive decoded glyph of its own scale on its line, whose baseline it fits). R3: different
characters are told apart by (a) the side an accent is on, (b) the place on the line, (c) the
size against the anchor. R4: colour never decides a character; it only makes a mark generic.
"""

from __future__ import annotations

import math
import unicodedata
from collections.abc import Collection, Iterable, Sequence
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from readablestem.core.types import (
    GLYPH_STYLE_CODES,
    BBox,
    Element,
    OutlineCause,
    OutlineDecode,
    OutlineMark,
)
from readablestem.pipeline.layout import outline_table as table_of
from readablestem.pipeline.layout.context import OutlineCounts
from readablestem.pipeline.layout.drawings import RULE_THICKNESS, _text_ink
from readablestem.pipeline.layout.figures import (
    _formula_picture_box,
    _grown_bracket,
    _outline_glyphs,
)
from readablestem.pipeline.layout.glyphs import _clean
from readablestem.pipeline.layout.outline_table import OutlineTable
from readablestem.pipeline.layout.shared import _Block, _Inline, _Path

if TYPE_CHECKING:
    from readablestem.pipeline.layout.glyphs import _Char
    from readablestem.pipeline.layout.shared import _Figure

Colour = tuple[float, float, float]

SCALE_TOL = 0.02  # a generic mark's implied scale against its anchor's, as a fraction
BASE_TOL_EM = 0.05  # R3b, R2: how far a baseline may be off the anchor's, in anchor ems
REL_TOL = 0.04  # R3c: how far a size may be off the anchor's, as a fraction
ANCHOR_REACH_EM = 4.0  # a page-line anchor is within this many of its own ems horizontally
HEIGHT_DIFF = 0.02  # candidates whose heights differ by more than this are letter/modifier copies
MIN_RULE_PT = 3.0  # a thin rule is at least this long
CORNERS = 4  # a flat mark has at most this many corners
ASPECT_ROUND = (0.9, 1.1)  # a round mark's aspect
CONTOUR_GROUP = 4  # the most contours one glyph has in the table (a mark is cut into 1 to 4)

# Characters a figure's marker or icon can be: category So, or these blocks.
_PICTOGRAPH_BLOCKS = (
    (0x25A0, 0x25FF),  # Geometric Shapes
    (0x2600, 0x26FF),  # Miscellaneous Symbols
    (0x2700, 0x27BF),  # Dingbats
    (0x2B00, 0x2BFF),  # Miscellaneous Symbols and Arrows
)
_ACCENT_BLOCKS = ((0x300, 0x36F), (0x20D0, 0x20FF), (0x2C6, 0x2DD))
_ACCENT_CHARS = frozenset((0x5E, 0x7E, 0xA8, 0xAF, 0xB4, 0xB8))

NO_STYLE = "-"


@dataclass(eq=False, slots=True)
class Hit:
    """A group of contours of one drawing that matches glyphs of the table (`classes`, the
    classes of those glyphs nearest first, `chars` their canonical characters), and what the
    rules made of it: `status` "decoded" (its `char` and the `kept` classes of that character)
    or "refused" (`why`)."""

    box: BBox
    classes: list[int]
    chars: list[str]
    generic: bool
    seq: int  # the drawing's place in the content stream (-1: it has none)
    order: int  # the group's place in its drawing
    contours: int  # how many contours of the drawing it holds
    status: str = "pending"
    char: str = ""
    kept: list[int] = field(default_factory=list)
    why: str = ""
    elem: int | None = None  # the picture equation of the page the drawing belongs to


@dataclass(eq=False, slots=True)
class Rule:
    """A thin horizontal rectangle that matches no glyph: a fraction bar, the bar of a root."""

    box: BBox


@dataclass(eq=False, slots=True)
class Left:
    """A contour that matches no glyph and is no thin rule."""

    box: BBox


Mark = Hit | Rule | Left


@dataclass(frozen=True, slots=True)
class _Anchor:
    """A distinctive decoded glyph: the scale (points per font unit), the baseline and the em
    it fixes, and its box. `centred`: its classes are set on the maths axis (`OutlineClass.axis`:
    a size variant of a delimiter, a stretched piece, a large operator), not on the line's
    baseline, so its scale counts and its baseline does not."""

    s: float
    base: float
    em: float
    x0: float
    x1: float
    y0: float
    y1: float
    hit: Hit
    centred: bool = False


# ---------------------------------------------------------------- pass 1: the marks of a page


def read_marks(
    paths: Iterable[_Path], drawings: Sequence[dict], colours: Collection[Colour]
) -> None:
    """Set `marks` on each outlined mark of the page (see the module's text). `drawings` is the
    list `_Path.source` indexes; `colours` the colours of the page's text (`_text_colours`), for
    the colour clause of R2. Not for a rotated page: its drawings are in the page's own
    frame."""
    table = table_of.load()
    for p in paths:
        if not p.fill_only or not (_outline_glyphs([p]) or _grown_bracket(p)):
            continue
        drawing = drawings[p.source]
        foreign = bool(colours) and not _text_ink(p, colours)
        p.marks = tuple(_marks_of(table, drawing.get("items") or [], foreign, drawing))


def _marks_of(table: OutlineTable, items: list, foreign: bool, drawing: dict) -> Iterable[Mark]:
    seq = int(drawing.get("seqno", -1))
    contours = table_of.contours_of(items)
    i = order = 0
    while i < len(contours):
        for k in range(min(CONTOUR_GROUP, len(contours) - i), 0, -1):
            group = contours[i : i + k]
            found = table.within([c.points for c in group])
            if found:
                yield _hit(table, group, found, foreign, seq, order)
                i += k
                order += 1
                break
        else:
            c = contours[i]
            box = _box(c.points)
            if (
                _is_rect(c.points)
                and box[3] - box[1] <= RULE_THICKNESS
                and box[2] - box[0] >= (MIN_RULE_PT)
            ):
                yield Rule(box)
            else:
                yield Left(box)
            i += 1


def _hit(
    table: OutlineTable,
    group: Sequence[table_of.Contour],
    found: list[tuple[float, int]],
    foreign: bool,
    seq: int,
    order: int,
) -> Hit:
    points = [p for c in group for p in c.points]
    classes: list[int] = []
    for _, gid in found:
        cid = table.glyphs[gid].cls
        if cid not in classes:
            classes.append(cid)
    chars: list[str] = []
    for cid in classes:
        ch = table.classes[cid].canon
        if ch not in chars:
            chars.append(ch)
    straight = all(c.straight for c in group)
    flat = straight and all(_corners(c.points) <= CORNERS for c in group)
    box = _box(points)
    _, asp = table_of.normed(points)
    round_ = (
        len(group) == 1
        and not straight
        and ASPECT_ROUND[0] <= asp <= ASPECT_ROUND[1]
        and table_of.radial_dev(group[0].points) <= table_of.ROUND_DEV
    )
    generic = flat or round_ or any(_pictograph(ch) for ch in chars) or foreign
    return Hit(box, classes, chars, generic, seq, order, len(group))


def _box(points: Sequence[tuple[float, float]]) -> BBox:
    xs, ys = [p[0] for p in points], [p[1] for p in points]
    return min(xs), min(ys), max(xs), max(ys)


def _is_rect(points: Sequence[tuple[float, float]]) -> bool:
    if len(points) not in (4, 5):
        return False
    return len({round(p[0], 3) for p in points}) <= 2 and len({round(p[1], 3) for p in points}) <= 2


def _corners(points: Sequence[tuple[float, float]]) -> int:
    """The corners of a closed polygon after merging collinear points (a turn whose sine is at
    most 0.01 is no corner)."""
    p = list(points)
    if len(p) > 1 and abs(p[0][0] - p[-1][0]) < 1e-6 and abs(p[0][1] - p[-1][1]) < 1e-6:
        p = p[:-1]
    n = len(p)
    if n < 3:
        return n
    corners = 0
    for i in range(n):
        a, b, c = p[i - 1], p[i], p[(i + 1) % n]
        v1, v2 = (b[0] - a[0], b[1] - a[1]), (c[0] - b[0], c[1] - b[1])
        l1, l2 = math.hypot(*v1), math.hypot(*v2)
        if l1 < 1e-9 or l2 < 1e-9:
            continue
        if abs(v1[0] * v2[1] - v1[1] * v2[0]) / (l1 * l2) > 0.01:
            corners += 1
    return corners


def _pictograph(ch: str) -> bool:
    o = ord(ch)
    return unicodedata.category(ch) == "So" or any(lo <= o <= hi for lo, hi in _PICTOGRAPH_BLOCKS)


def _is_accent(ch: str) -> bool:
    o = ord(ch)
    return o in _ACCENT_CHARS or any(lo <= o <= hi for lo, hi in _ACCENT_BLOCKS)


def _accent_side(ch: str) -> str:
    """ "below" when the Unicode name has the word BELOW or LOW, else "above"."""
    words = unicodedata.name(ch, "").split()
    return "below" if ("BELOW" in words or "LOW" in words) else "above"


# ---------------------------------------------------------------- pass 2: the decision rules


def pictures_of(blocks: Iterable[_Block]) -> list[tuple[_Figure, ...]]:
    """The pictures each picture equation of the blocks is made from: a display equation's, and
    those of each inline formula of a paragraph, a caption, a term or a table cell."""
    out: list[tuple[_Figure, ...]] = []
    for block in blocks:
        if block.pictures:
            out.append(block.pictures)
        pieces = [*block.pieces, *(block.caption_pieces or []), *block.cell_inlines.values()]
        out.extend(p.pictures for p in pieces if isinstance(p, _Inline) and p.pictures)
    return out


def resolve(paths: Iterable[_Path], pictures: Sequence[Sequence[_Figure]]) -> None:
    """Decide every hit of the page's `paths`. `pictures` holds, for each picture equation of
    the page, the pictures it is made from: the marks of their members are its own (a mark in
    two of them is the first's). Rounds: the anchors of a round are the distinctive glyphs
    decoded in the rounds before it, and the rounds go on until one decides nothing.

    A path with a mark that is no thin rule, inside the box of a picture equation (of its pictures)
    that no picture equation has among its members is counted on its pictures (`_Figure.stray`):
    layout grouped it with none (a short run between two wide gaps, the `11` of `(15−4) = 11 =`),
    so the crop shows it and the decode never saw it, and the decode is not complete."""
    paths = list(paths)
    owner: dict[int, int] = {}
    for n, element in enumerate(pictures):
        for figure in element:
            for p in figure.members:
                owner.setdefault(id(p), n)
    # A loose rule is no character (a complete decode may have rules): only glyph-like ink counts.
    loose = [
        p for p in paths if id(p) not in owner and any(not isinstance(m, Rule) for m in p.marks)
    ]
    for element in pictures:
        if not element:
            continue
        x0 = min(f.bbox[0] for f in element)
        y0 = min(f.bbox[1] for f in element)
        x1 = max(f.bbox[2] for f in element)
        y1 = max(f.bbox[3] for f in element)
        stray = 0
        for p in loose:
            cx, cy = (p.bbox[0] + p.bbox[2]) / 2, (p.bbox[1] + p.bbox[3]) / 2
            stray += x0 <= cx <= x1 and y0 <= cy <= y1
        for figure in element:
            figure.stray = stray
    hits: list[Hit] = []
    for p in paths:
        for m in p.marks:
            if isinstance(m, Hit):
                m.status, m.char, m.kept, m.why, m.elem = "pending", "", [], "", owner.get(id(p))
                hits.append(m)
    if not hits:
        return
    table = table_of.load()
    pending: list[Hit] = []
    for h in hits:
        if all(table.classes[c].pua_only for c in h.classes):
            h.status, h.why = "refused", "private-use code point"
        else:
            pending.append(h)
    while pending:
        pool = _anchors(table, hits)
        made: list[tuple[Hit, str, list[int]]] = []
        still: list[Hit] = []
        for h in pending:
            found = _decide_with_elements(table, h, pool, hits)
            if isinstance(found, str):
                h.why = found
                still.append(h)
            else:
                made.append((h, *found))
        for h, ch, kept in made:
            if table.classes[kept[0]].pua_only:
                h.status, h.why = "refused", "private-use code point"
            else:
                h.status, h.char, h.kept = "decoded", ch, kept
        pending = still
        if not made:
            break
    for h in pending:
        h.status = "refused"


def _size(box: BBox) -> tuple[float, float]:
    return box[2] - box[0], box[3] - box[1]


def _of_char(table: OutlineTable, h: Hit, ch: str) -> list[int]:
    return [c for c in h.classes if table.classes[c].canon == ch]


def _anchors(table: OutlineTable, hits: Iterable[Hit]) -> list[_Anchor]:
    """The distinctive decoded glyphs of the page that fix a scale: their character's classes
    agree on height and bottom (a size variant fixes a character, not a scale)."""
    out: list[_Anchor] = []
    for h in hits:
        if h.status != "decoded" or h.generic:
            continue
        classes = [table.classes[c] for c in _of_char(table, h, h.char)]
        metrics = table_of.common_metrics(classes)
        if metrics is None:
            continue
        height, bottom = metrics
        s = _size(h.box)[1] / height
        x0, y0, x1, y1 = h.box
        on_axis = all(c.axis for c in classes)
        out.append(_Anchor(s, y1 - bottom * s, 1000 * s, x0, x1, y0, y1, h, on_axis))
    return out


def _line_anchors(h: Hit, pool: Sequence[_Anchor], reach: float | None) -> list[_Anchor]:
    """The anchors on the mark's line (their vertical spans overlap its own, and within `reach`
    of their own em horizontally when given), nearest first."""
    x0, y0, x1, y1 = h.box
    found: list[tuple[float, _Anchor]] = []
    for a in pool:
        if a.hit is h or min(y1, a.y1) - max(y0, a.y0) <= 0:
            continue
        dx = max(x0 - a.x1, a.x0 - x1, 0.0)
        if reach is not None and dx > reach * a.em:
            continue
        found.append((dx, a))
    found.sort(key=lambda t: t[0])
    return [a for _, a in found]


def _decide_with_elements(
    table: OutlineTable, h: Hit, pool: Sequence[_Anchor], hits: Sequence[Hit]
) -> tuple[str, list[int]] | str:
    """The mark's anchors are its element's own distinctive glyphs first (any distance along the
    line); when the element has none, or they decide nothing, the page's within `ANCHOR_REACH_EM`.
    Returns (character, classes) or the reason it is not decided."""
    if h.elem is not None:
        own = [a for a in pool if a.hit.elem == h.elem]
        if own:
            found = _decide(table, h, own, hits, None)
            if not isinstance(found, str):
                return found
    return _decide(table, h, pool, hits, ANCHOR_REACH_EM)


def _decide(
    table: OutlineTable, h: Hit, pool: Sequence[_Anchor], hits: Sequence[Hit], reach: float | None
) -> tuple[str, list[int]] | str:
    chars = h.chars
    height = _size(h.box)[1]
    scales = [a.s for a in pool]

    def implied(cid: int) -> tuple[float, float] | None:
        c = table.classes[cid]
        if c.h <= 0:
            return None
        s = height / c.h
        return s, h.box[3] - c.bottom * s

    def scale_ok(s: float) -> bool:
        return any(abs(s / t - 1.0) <= SCALE_TOL for t in scales)

    def placed(s: float, base: float, anchors: Sequence[_Anchor]) -> bool:
        """The baseline fits the nearest anchor of the candidate's own scale."""
        near = [a for a in anchors if not a.centred and abs(s / a.s - 1.0) <= SCALE_TOL][:1]
        return any(abs(base - a.base) <= BASE_TOL_EM * a.em for a in near)

    if len(chars) == 1:  # R1
        ch = chars[0]
        if not h.generic:
            return ch, _of_char(table, h, ch)
        anchors = _line_anchors(h, pool, reach)
        if not anchors:
            return "generic: no anchor on its line"
        ok = []
        for cid in _of_char(table, h, ch):
            at = implied(cid)
            if at is not None and scale_ok(at[0]) and placed(at[0], at[1], anchors):
                ok.append(cid)
        if not ok:
            return "generic: scale or baseline fits no anchor"
        return ch, ok
    # R3: different characters
    if all(_is_accent(c) for c in chars):
        rule = "R3a"
        cx = (h.box[0] + h.box[2]) / 2
        near_by = max(2.0, _size(h.box)[0])  # an accent sits against its base
        base_hit, gap0 = None, None
        for d in hits:  # any mark of the page can be the base: its side is what counts
            if d is h or all(_is_accent(c) for c in d.chars):
                continue
            bx = d.box
            if not bx[0] <= cx <= bx[2]:
                continue
            gap = max(h.box[1] - bx[3], bx[1] - h.box[3], 0.0)
            if gap > near_by:
                continue
            if gap0 is None or gap < gap0:
                base_hit, gap0 = d, gap
        if base_hit is None:
            return "R3a: no base under its centre"
        if h.box[3] <= base_hit.box[1] + 1e-6:
            side = "above"
        elif h.box[1] >= base_hit.box[3] - 1e-6:
            side = "below"
        else:
            return "R3a: overlaps its base vertically"
        if h.generic and base_hit.generic:
            return "generic: base is not distinctive"
        fit = [c for c in chars if _accent_side(c) == side]
    else:
        anchors = _line_anchors(h, pool, reach)
        if not anchors:
            return "no anchor on its line"
        heights = [table.classes[c].h for c in h.classes if table.classes[c].h > 0]
        rule = "R3c" if heights and max(heights) / min(heights) - 1.0 > HEIGHT_DIFF else "R3b"
        fit = []
        for ch in chars:
            for cid in _of_char(table, h, ch):
                at = implied(cid)
                if at is None:
                    continue
                if rule == "R3b":
                    good = placed(at[0], at[1], anchors)
                else:  # R3c: the size against the nearest anchor of any scale
                    good = abs(at[0] / anchors[0].s - 1.0) <= REL_TOL
                if good:
                    fit.append(ch)
                    break
    if len(fit) != 1:
        return f"{rule}: " + ("no character fits" if not fit else "more than one fits")
    ch = fit[0]
    kept = _of_char(table, h, ch)
    if h.generic:
        kept = [c for c in kept if (at := implied(c)) is not None and scale_ok(at[0])]
        if not kept:
            return "generic: scale matches no distinctive glyph"
    return ch, kept


# ---------------------------------------------------------------- the element's field


@dataclass(slots=True)
class _Paint:
    """What the drawings of a picture equation hold, item by item (`_paint`)."""

    decoded: list[Hit] = field(default_factory=list)
    rules: list[BBox] = field(default_factory=list)
    refused: int = 0
    causes: set[OutlineCause] = field(default_factory=set)
    outlined: bool = False


def _paint(pictures: Sequence[_Figure]) -> _Paint:
    """The paint items of the pictures' members, each once: decoded marks, rules (their
    boxes), refused marks, and the causes of incompleteness: a raster image, a stroked path
    that is no rule, a mark in the box that layout grouped with no picture (`_Figure.stray`), a
    filled contour that matches nothing."""
    paint = _Paint()
    seen: set[int] = set()
    for figure in pictures:
        if figure.images:
            paint.causes.add("raster")
        if figure.stray:
            paint.causes.add("stray")
        for p in figure.members:
            if id(p) in seen:
                continue
            seen.add(id(p))
            if p.marks:
                for m in p.marks:
                    if isinstance(m, Hit):
                        paint.outlined = True
                        if m.status == "decoded":
                            paint.decoded.append(m)
                        else:
                            paint.refused += 1
                            paint.causes.add("refused")
                    elif isinstance(m, Rule):
                        paint.rules.append(m.box)
                    else:
                        paint.causes.add("unmatched")
            elif p.kind == "hrule":
                paint.rules.append(p.bbox)
            elif not p.fill_only:
                paint.causes.add("stroke")
            else:
                paint.causes.add("unmatched")
    return paint


def decode_of(pictures: Sequence[_Figure], taken: Collection[int] = ()) -> OutlineDecode | None:
    """What the decode made of the drawings of a picture equation (the pictures it is made
    from), or None when none of its marks matched the table: the element is then as it was
    before the decode existed. Every paint item is a decoded glyph, a refused mark, a thin
    rule, or a cause of incompleteness (`_paint`). Never a replacement character.
    `taken`: the `id`s of decoded marks that are not the formula's but the sentence's
    (`edge_marks`): they are left out, as the box of the element is."""
    table = table_of.load()
    paint = _paint(pictures)
    if not paint.outlined:
        return None
    decoded = sorted(
        (h for h in paint.decoded if id(h) not in taken),
        key=lambda h: (h.seq < 0, h.seq, h.order),
    )
    marks = [
        OutlineMark(
            char=h.char,
            cls=h.kept[0],
            style=GLYPH_STYLE_CODES.get(table.classes[h.kept[0]].style, NO_STYLE),
            seq=h.seq,
            box=tuple(round(v, 2) for v in h.box),
        )
        for h in decoded
    ]
    order: list[OutlineCause] = ["raster", "stroke", "unmatched", "stray", "refused"]
    return OutlineDecode(
        marks=marks,
        rules=len(paint.rules),
        refused=paint.refused,
        complete=bool(marks) and not paint.causes,
        causes=[c for c in order if c in paint.causes],
    )


# ---------------------------------------------------------------- the sentence's marks

SENTENCE_MARKS = frozenset(",.;:?")  # not "!": after maths it is a factorial
HYPHENS = frozenset("-\N{HYPHEN}\N{NON-BREAKING HYPHEN}\N{SOFT HYPHEN}")
OPENING, CLOSING = (
    "([{\N{MATHEMATICAL LEFT ANGLE BRACKET}",
    ")]}\N{MATHEMATICAL RIGHT ANGLE BRACKET}",
)
EDGE_OVERLAP_PT = 0.5  # a mark is at an edge when it overlaps the ink inside it by no more


@dataclass(frozen=True, slots=True)
class EdgeMarks:
    """The marks at the edges of an inline picture equation that are the sentence's: `lead` is
    written before the element's marker, `trail` after it (both in the order they are drawn),
    `taken` the ids of the decoded marks they are, `typed` the ids of the typed characters they
    are, `text` the element's typed text without those (None when none is taken), and `box` the
    element's box without them."""

    lead: str
    trail: str
    taken: frozenset[int]
    box: BBox
    typed: frozenset[int] = frozenset()
    text: str | None = None


@dataclass(frozen=True, slots=True)
class _Item:
    """A character of an inline formula for the edge test: a decoded mark or a typed glyph."""

    char: str
    box: BBox
    drawn: bool
    source: Hit | _Char


def _unpartnered(marks: Sequence[_Item]) -> set[int]:
    """The ids of the brackets of `marks` (in the order they stand, left to right) that have no
    partner inside the formula: a closing one with no opening one before it, an opening one with
    no closing one after it. Any opening bracket takes any closing one (`[0, 1)`)."""
    stack: list[_Item] = []
    alone: set[int] = set()
    for m in marks:
        if m.char in OPENING:
            stack.append(m)
        elif m.char in CLOSING:
            if stack:
                stack.pop()
            else:
                alone.add(id(m))
    alone.update(id(m) for m in stack)
    return alone


def _union(boxes: Iterable[BBox]) -> BBox:
    items = list(boxes)
    return (
        min(b[0] for b in items),
        min(b[1] for b in items),
        max(b[2] for b in items),
        max(b[3] for b in items),
    )


def edge_marks(inline: _Inline) -> EdgeMarks | None:
    """The marks at the edges of an inline picture equation that belong to the sentence, or None
    when there are none. MathJax draws the comma or full stop that follows a formula, and the
    bracket or hyphen that goes on into the words around it, in the formula's ink, so the
    picture holds them and the paragraph's text does not. For typed maths layout keeps them out
    of the formula's box (`blocks._clear_of_punctuation`); this does the same for a picture
    whose decode is complete:

    - at the right edge, one of `, . ; : ?` (never `!`: after maths it is a factorial), and
      beyond what is left of it a closing bracket with no partner inside the formula, an
      opening bracket with none (the sentence's goes on after the formula) or a hyphen;
    - at the left edge, an opening or a closing bracket with no partner inside, or a hyphen.

    The mark must be at the edge in the page's space (it overlaps the ink inside it by at most
    `EDGE_OVERLAP_PT`), two sentence marks together are left alone (a row of dots is an
    ellipsis), and not every mark is taken. A run that wraps across lines is the caller's to
    leave alone. A formula that holds typed characters as well (`_Inline.typed`) is tested with
    their boxes: a drawn mark is at the edge only beyond every typed glyph too, a bracket of the
    typed layer with no partner inside is the sentence's like a drawn one (a sentence mark or a
    hyphen of the typed layer is left where it is), and `EdgeMarks.text` is the typed text
    without what is taken. The box is the element's box less the ink of what is taken, at least
    `figures._formula_picture_box` across, and never holding a typed character that is taken."""
    if not inline.pictures:
        return None
    paint = _paint(inline.pictures)
    if not paint.outlined or paint.causes or not paint.decoded:
        return None
    items = [
        *(_Item(h.char, h.box, True, h) for h in paint.decoded),
        *(_Item(c.c, (c.x0, c.y0, c.x1, c.y1), False, c) for c in inline.typed if not c.blank),
    ]
    marks = sorted(items, key=lambda m: (m.box[0], m.box[2], not m.drawn))
    alone = _unpartnered(marks)
    left, right = 0, len(marks)
    trail: list[_Item] = []
    lead: list[_Item] = []

    def clear(mark: _Item, rest: Sequence[_Item], side: int) -> bool:
        """`mark` is at the edge `side` (1 right, 0 left) of `rest` and the rules."""
        boxes = [m.box for m in rest] + paint.rules
        if not boxes:
            return True
        if side:
            return mark.box[0] >= max(b[2] for b in boxes) - EDGE_OVERLAP_PT
        return mark.box[2] <= min(b[0] for b in boxes) + EDGE_OVERLAP_PT

    def rest_of(skip: int) -> list[_Item]:
        return [m for i, m in enumerate(marks) if left <= i < right and i != skip]

    def takes(mark: _Item, taken: Sequence[_Item], inside: _Item | None = None) -> bool:
        """Is `mark` the sentence's: a bracket with no partner, or (drawn) a hyphen, once?
        `inside` is the mark that follows it in the formula, at the left edge: a hyphen with a
        digit after it is a sign ("-3x"), not the end of the word before the formula."""
        if id(mark) in alone:
            return True
        if inside is not None and inside.char.isdigit():
            return False
        return mark.drawn and mark.char in HYPHENS and not any(t.char in HYPHENS for t in taken)

    while right - left > 1:
        i = right - 1
        mark = marks[i]
        if not clear(mark, rest_of(i), 1):
            break
        if mark.char in SENTENCE_MARKS:
            if (
                not mark.drawn
                or any(t.char in SENTENCE_MARKS for t in trail)
                or (i > left and marks[i - 1].char in SENTENCE_MARKS)
            ):
                break  # one mark: a row of dots is no sentence mark
        elif not takes(mark, trail):
            break
        trail.append(mark)
        right -= 1
    while right - left > 1:
        mark = marks[left]
        follower = marks[left + 1] if left + 1 < right else None
        if not clear(mark, rest_of(left), 0) or not takes(mark, lead, follower):
            break
        lead.append(mark)
        left += 1
    if not trail and not lead:
        return None
    taken = [*lead, *trail]
    kept = marks[left:right]
    everything = _union([*(m.box for m in marks), *paint.rules])
    inside = _union([*(m.box for m in kept), *paint.rules])
    old = inline.bbox
    lo_x, hi_x = _trimmed(old[0], old[2], everything[0], everything[2], inside[0], inside[2])
    lo_y, hi_y = _trimmed(old[1], old[3], everything[1], everything[3], inside[1], inside[3])
    if hi_x <= lo_x or hi_y <= lo_y:
        return None
    box = _within(_formula_picture_box((lo_x, lo_y, hi_x, hi_y)), old)
    typed_off = {id(m.source) for m in taken if not m.drawn}
    for m in taken:  # a taken typed glyph in the box would be in the element's span
        cx, cy = (m.box[0] + m.box[2]) / 2, (m.box[1] + m.box[3]) / 2
        if not m.drawn and (
            box[0] - 0.5 <= cx <= box[2] + 0.5 and box[1] - 0.5 <= cy <= box[3] + 0.5
        ):
            return None
    return EdgeMarks(
        lead="".join(m.char for m in lead),
        trail="".join(m.char for m in reversed(trail)),
        taken=frozenset(id(m.source) for m in taken if m.drawn),
        box=box,
        typed=frozenset(typed_off),
        text=_clean("".join(c.styled for c in inline.typed if id(c) not in typed_off))
        if typed_off
        else None,
    )


def _trimmed(
    old_lo: float, old_hi: float, all_lo: float, all_hi: float, lo: float, hi: float
) -> tuple[float, float]:
    """One axis of the box once marks are taken off: a side with no mark taken keeps the
    element's edge, and a side that had one sits as far from the ink that is left as the box
    stood from all of it, but never inside that ink (a box can end short of a mark's ink)."""
    new_lo = old_lo if lo - all_lo < 1e-6 else lo - max(all_lo - old_lo, 0.0)
    new_hi = old_hi if all_hi - hi < 1e-6 else hi + max(old_hi - all_hi, 0.0)
    return new_lo, new_hi


def _within(box: BBox, outer: BBox) -> BBox:
    """`box` moved, not resized, back inside `outer` where growing it to the least size of a
    picture pushed it out: it then holds the glyphs the element's box held, and no others."""
    dx = max(0.0, outer[0] - box[0]) or min(0.0, outer[2] - box[2])
    dy = max(0.0, outer[1] - box[1]) or min(0.0, outer[3] - box[3])
    if box[2] - box[0] > outer[2] - outer[0]:
        dx = 0.0
    if box[3] - box[1] > outer[3] - outer[1]:
        dy = 0.0
    return (box[0] + dx, box[1] + dy, box[2] + dx, box[3] + dy)


def count(elements: Iterable[Element]) -> OutlineCounts:
    """The trace of the decode: the elements that carry one, how many are complete, how many are
    not for each cause, the marks decoded and the marks refused."""
    counts = OutlineCounts()
    for e in elements:
        if e.outline is None:
            continue
        counts.outlined += 1
        counts.marks += len(e.outline.marks)
        counts.refused += e.outline.refused
        if e.outline.complete:
            counts.complete += 1
        for cause in e.outline.causes:
            counts.incomplete[cause] = counts.incomplete.get(cause, 0) + 1
    return counts

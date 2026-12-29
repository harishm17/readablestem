"""Does a thin horizontal rule strike text through (SW36)?

It does when it crosses most of the glyphs it spans, between `STRIKE_LOW` and `STRIKE_HIGH` of
their height, is no thicker than `STRIKE_MAX_SIZE_SHARE` of their size (a filled bar behind text,
a highlight, is not a line through it), and starts and ends where they do (a chart's frame behind
its title, a divider or a fraction's bar runs on). An underline, a blank to fill in and a table's
rule cross no glyph so.

Everything is in display points, the frame of `Element.bbox`.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

BBox = tuple[float, float, float, float]

STRIKE_LOW, STRIKE_HIGH = 0.25, 0.65  # of a glyph's height, measured up from its foot
STRIKE_MAX_SIZE_SHARE = 0.12  # of the text's size
STRIKE_MIN_CROSSED = 0.5  # of the glyphs the line touches
STRIKE_X_SLACK = 0.5  # pt: a glyph whose middle is this close to a line's end is under it
STRIKE_REACH_EM = 0.5  # a line ends this far (x the text's size) past what it strikes, or less
STRIKE_COVER = 0.8  # share of what it strikes that the line reaches over


@dataclass(frozen=True, slots=True)
class Ink:
    """A printed glyph. `size` is the font size (0: not known)."""

    bbox: BBox
    size: float

    @property
    def text_size(self) -> float:
        return self.size or (self.bbox[3] - self.bbox[1])


def _centre(ink: Ink) -> float:
    return (ink.bbox[0] + ink.bbox[2]) / 2


def _middle(ink: Ink) -> float:
    return (ink.bbox[1] + ink.bbox[3]) / 2


def _struck(rule: BBox, ink: Sequence[Ink], under: list[int]) -> tuple[int, ...]:
    y0, y1 = rule[1], rule[3]
    y, thickness = (y0 + y1) / 2, y1 - y0
    touched = [i for i in under if ink[i].bbox[1] <= y <= ink[i].bbox[3]]
    crossed = []
    for i in touched:
        top, foot = ink[i].bbox[1], ink[i].bbox[3]
        if foot - top <= 0 or thickness > STRIKE_MAX_SIZE_SHARE * ink[i].text_size:
            continue
        if STRIKE_LOW <= (foot - y) / (foot - top) <= STRIKE_HIGH:
            crossed.append(i)
    if not crossed or len(crossed) < STRIKE_MIN_CROSSED * len(touched):
        return ()
    top = min(ink[i].bbox[1] for i in crossed)
    foot = max(ink[i].bbox[3] for i in crossed)
    # Every glyph of that row under the line is struck, a comma or a full stop as much as
    # a letter.
    struck = tuple(i for i in under if top <= _middle(ink[i]) <= foot)
    start, end = min(ink[i].bbox[0] for i in struck), max(ink[i].bbox[2] for i in struck)
    reach = STRIKE_REACH_EM * max(ink[i].text_size for i in struck)
    over = min(end, rule[2]) - max(start, rule[0])
    ends = start - rule[0] <= reach and rule[2] - end <= reach
    return struck if ends and over >= STRIKE_COVER * (end - start) else ()


def struck(rule: BBox, ink: Sequence[Ink]) -> tuple[int, ...]:
    """Indexes of the glyphs that the horizontal `rule` strikes, given the glyphs `ink` on the
    page around it (the row's, or the whole page's: only those it touches count)."""
    x0, x1 = rule[0], rule[2]
    under = [
        i for i, g in enumerate(ink) if x0 - STRIKE_X_SLACK <= _centre(g) <= x1 + STRIKE_X_SLACK
    ]
    return _struck(rule, ink, under)

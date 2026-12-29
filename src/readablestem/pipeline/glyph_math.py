"""Where the unit of a number starts at the end of a formula, read from the glyphs on the page.

Authors set a unit outside the dollar signs (`h = 1.0 x 10^7 m`). The rule looks at what the page
shows, not at what the characters spell: an upright word after a digit, with its raised figures.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Protocol


class Glyph(Protocol):
    """What the rule reads of a character of a row (`pdf_pages._Char`)."""

    @property
    def c(self) -> str: ...

    @property
    def x0(self) -> float: ...

    @property
    def x1(self) -> float: ...

    @property
    def size(self) -> float: ...

    @property
    def blank(self) -> bool: ...


UNIT_LETTERS = 6  # most letters of the unit an author sets after a number ("mol", "kg m", "Hz")


def trailing_unit(
    chars: Sequence[Glyph],
    start: int,
    end: int,
    *,
    upright: Sequence[bool],
    script: Sequence[bool],
) -> int | None:
    """Where the formula `chars[start:end]` ends when its tail is the unit of a number, or None.

    A unit is upright letters of the text font, each factor with the raised or lowered figures of
    its exponent, after a digit: "24h", "5 m", "6.6 x 10^-11 m^3 kg^-1". Authors set it outside
    the dollar signs. `upright[k]` says glyph k is a letter in upright type (no italic, no maths
    font) and not a script; a letter after a variable ("x m") has no digit before it and is no
    unit. The index returned is just after the digit.
    """
    k = end
    letters = 0
    while True:
        while k > start and chars[k - 1].blank:
            k -= 1
        exponent = k
        while exponent > start and script[exponent - 1] and not chars[exponent - 1].c.isalpha():
            exponent -= 1
        base = exponent
        while base > start and upright[base - 1]:
            base -= 1
        letters += exponent - base
        if base == exponent or letters > UNIT_LETTERS:
            return None  # no unit letters here, or too many for a unit
        before = base
        while before > start and chars[before - 1].blank:
            before -= 1
        if before == start:
            return None
        if not chars[before - 1].c.isdigit():
            k = before  # another factor of the unit ("kg" before "m s^-1")
            continue
        # A digit: the number the unit follows, or the exponent of an earlier factor ("m3 kg").
        figures = before
        while figures > start and script[figures - 1] and not chars[figures - 1].c.isalpha():
            figures -= 1
        if figures < before and figures > start and upright[figures - 1]:
            k = before
            continue
        if figures < before and not (figures > start and chars[figures - 1].c.isdigit()):
            return None  # raised figures of no number ("15O", "226Ra": a nuclide) or an index
        return before

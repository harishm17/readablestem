"""Colour maths: contrast and lightness.

The text pass uses it to tell coloured text from body text (`text_pass.is_run_colour`), and
the page-type rules to tell light paint from dark. Lightness and chroma are OKLCH's (OKLab's
lightness, chroma and hue; Ottosson 2020).

Contrast is WCAG's: relative luminance from linearised sRGB, ratio (L1 + 0.05) / (L2 +
0.05). Pure functions; colours are (r, g, b) tuples of 0-255 integers.
"""

from __future__ import annotations

import math

RGB = tuple[int, int, int]

WHITE: RGB = (255, 255, 255)
# The output's backgrounds (`student_sheet.CORE`: body background #ffffff, and #121212 for a
# reader whose browser asks for dark colours).
OUTPUT_BACKGROUND: RGB = WHITE
DARK_BACKGROUND: RGB = (18, 18, 18)
MIN_TEXT_CONTRAST = 4.5  # WCAG 1.4.3 (AA), normal-size text


def _linear(channel: float) -> float:
    """sRGB channel in [0, 1] -> linear light."""
    if channel <= 0.04045:
        return channel / 12.92
    return ((channel + 0.055) / 1.055) ** 2.4


def relative_luminance(rgb: RGB) -> float:
    r, g, b = (_linear(c / 255) for c in rgb)
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def contrast_ratio(a: RGB, b: RGB) -> float:
    """WCAG contrast ratio of two colours, 1.0 to 21.0."""
    la, lb = relative_luminance(a), relative_luminance(b)
    return (max(la, lb) + 0.05) / (min(la, lb) + 0.05)


def oklch(rgb: RGB) -> tuple[float, float, float]:
    """(lightness 0-1, chroma, hue in degrees) of an sRGB colour."""
    r, g, b = (_linear(c / 255) for c in rgb)
    l_ = math.cbrt(0.4122214708 * r + 0.5363325363 * g + 0.0514459929 * b)
    m_ = math.cbrt(0.2119034982 * r + 0.6806995451 * g + 0.1073969566 * b)
    s_ = math.cbrt(0.0883024619 * r + 0.2817188376 * g + 0.6299787005 * b)
    lightness = 0.2104542553 * l_ + 0.7936177850 * m_ - 0.0040720468 * s_
    a = 1.9779984951 * l_ - 2.4285922050 * m_ + 0.4505937099 * s_
    bb = 0.0259040371 * l_ + 0.7827717662 * m_ - 0.8086757660 * s_
    return lightness, math.hypot(a, bb), math.degrees(math.atan2(bb, a)) % 360

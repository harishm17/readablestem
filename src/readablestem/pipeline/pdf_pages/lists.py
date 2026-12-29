"""The number of a list marker or a lettered part: decimal, letter or roman (`marker_readings`)."""

from __future__ import annotations

_ROMAN_STEPS = (
    (100, "c"), (90, "xc"), (50, "l"), (40, "xl"), (10, "x"), (9, "ix"), (5, "v"), (4, "iv"),
    (1, "i"),
)  # fmt: skip


def roman_value(text: str) -> int | None:
    """ "iv" -> 4, "XII" -> 12; None unless `text` is a canonical roman numeral below 400."""
    lower = text.lower()
    if not lower or any(c not in _ROMAN for c in lower):
        return None
    total = 0
    for i, c in enumerate(lower):
        value = _ROMAN[c]
        total += -value if i + 1 < len(lower) and _ROMAN[lower[i + 1]] > value else value
    canonical, rest = "", total
    for number, letters in _ROMAN_STEPS:
        while rest >= number:
            canonical, rest = canonical + letters, rest - number
    return total if 0 < total < 400 and canonical == lower else None


def marker_readings(body: str) -> tuple[tuple[str, int], ...]:
    """Possible (style, ordinal) readings of an ordered marker's body.

    "3" -> decimal 3; "b" -> lower-alpha 2; "iv" -> lower-roman 4; "i" is both lower-alpha
    9 and lower-roman 1 (its siblings decide); "C" is upper-alpha 3 and upper-roman 100.
    """
    if body.isdigit():
        return (("decimal", int(body)),)
    readings: list[tuple[str, int]] = []
    case = "lower" if body.islower() else "upper"
    if len(body) == 1 and body.isascii() and body.isalpha():
        readings.append((f"{case}-alpha", ord(body.lower()) - ord("a") + 1))
    roman = roman_value(body)
    if roman is not None and (body.islower() or body.isupper()):
        readings.append((f"{case}-roman", roman))
    return tuple(readings)


_ROMAN = {"i": 1, "v": 5, "x": 10}

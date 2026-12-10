r"""Formulas marked in text as `\( .. \)` (inline) or `\[ .. \]` (display), found in one pass.

Every reader of model or reviewer text that holds such marks finds them here. A lazy pattern
(`\\\((.+?)\\\)`) scans to the end of the text from every opener that has no closer, so a text
of unclosed openers costs time in the square of its length; this scan is linear."""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass

_INLINE = "\\("
_DISPLAY = "\\["
_CLOSER = {_INLINE: "\\)", _DISPLAY: "\\]"}


@dataclass(frozen=True, slots=True)
class Formula:
    """One marked formula: `text[start:end]` is the whole mark, `latex` what is between."""

    start: int
    end: int
    latex: str
    display: bool


def formulas(text: str, *, inline: bool = True, display: bool = True) -> Iterator[Formula]:
    r"""Every marked formula in `text`, left to right, as `\\\((.+?)\\\)|\\\[(.+?)\\\]` (with
    DOTALL) finds them: a formula holds at least one character and ends at the first closer of
    its kind. An opener with no closer after it is passed over, and so is every later opener of
    its kind (none of them has one either)."""
    kinds = [kind for kind, wanted in ((_INLINE, inline), (_DISPLAY, display)) if wanted]
    upcoming = {kind: text.find(kind) for kind in kinds}
    while True:
        open_at, kind = min(
            ((at, kind) for kind, at in upcoming.items() if at >= 0), default=(-1, "")
        )
        if open_at < 0:
            return
        close_at = text.find(_CLOSER[kind], open_at + 3)
        if close_at < 0:
            del upcoming[kind]
            continue
        end = close_at + 2
        yield Formula(open_at, end, text[open_at + 2 : close_at], kind == _DISPLAY)
        for other, at in upcoming.items():
            if 0 <= at < end:
                upcoming[other] = text.find(other, end)

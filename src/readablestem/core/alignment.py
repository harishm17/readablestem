"""Which parts of two sequences are the same: `difflib`'s answer, in time proportional to their
length."""

from __future__ import annotations

from collections import Counter
from collections.abc import Hashable, Sequence
from difflib import Match, SequenceMatcher
from itertools import accumulate
from typing import Literal

type Step = tuple[Literal["replace", "delete", "insert", "equal"], int, int, int, int]

# How many pairs of equal items `difflib` may look at for each item of the two sequences: for
# the symbols of a formula, and for the characters of a paragraph, where a letter has many equals
# (two different long paragraphs take about 1,800).
PAIRS_OF_SYMBOLS = 1_000
PAIRS_OF_CHARACTERS = 2_500
_MOST_ITEMS = 12_000  # longer sequences get no more pairs than two of this length together


class _TooMuch(Exception):
    pass


class _Counted[T: Hashable](SequenceMatcher[T]):
    """`SequenceMatcher` that stops when it has looked at more than its share of pairs."""

    def __init__(self, a: Sequence[T], b: Sequence[T], pairs: int) -> None:
        super().__init__(None, a, b, autojunk=False)
        # How many pairs the items of `a` before each place have with all of `b`.
        times = Counter(b)
        self._pairs = [0, *accumulate(times[item] + 1 for item in a)]
        self._left = pairs * min(len(a) + len(b), _MOST_ITEMS)

    def find_longest_match(
        self, alo: int = 0, ahi: int | None = None, blo: int = 0, bhi: int | None = None
    ) -> Match:
        end = len(self._pairs) - 1 if ahi is None else ahi
        self._left -= self._pairs[end] - self._pairs[alo]
        if self._left < 0:
            raise _TooMuch
        return super().find_longest_match(alo, ahi, blo, bhi)


def steps[T: Hashable](
    a: Sequence[T], b: Sequence[T], *, pairs: int = PAIRS_OF_SYMBOLS
) -> list[Step]:
    """The opcodes of `SequenceMatcher(None, a, b, autojunk=False)`. Two long sequences that
    would take too much work are the same only in their shared beginning and end."""
    try:
        return _Counted(a, b, pairs).get_opcodes()
    except _TooMuch:
        return _ends(a, b)


def _ends[T: Hashable](a: Sequence[T], b: Sequence[T]) -> list[Step]:
    shorter = min(len(a), len(b))
    head = next((i for i in range(shorter) if a[i] != b[i]), shorter)
    rest = shorter - head
    tail = next((i for i in range(rest) if a[-1 - i] != b[-1 - i]), rest)
    a_end, b_end = len(a) - tail, len(b) - tail
    out: list[Step] = []
    if head:
        out.append(("equal", 0, head, 0, head))
    if head < a_end and head < b_end:
        out.append(("replace", head, a_end, head, b_end))
    elif head < a_end:
        out.append(("delete", head, a_end, head, b_end))
    elif head < b_end:
        out.append(("insert", head, a_end, head, b_end))
    if tail:
        out.append(("equal", a_end, len(a), b_end, len(b)))
    return out

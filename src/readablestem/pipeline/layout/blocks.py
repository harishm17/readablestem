"""The number a section heading starts with (`section_number`), how two lines of a paragraph are
joined (`_line_break`), and the evidence codes a heading or a contents entry carries.
"""

from __future__ import annotations

import re

from readablestem.pipeline import hyphens
from readablestem.pipeline.layout.context import _Document

MAX_HEADING_CHARS = 200

# Evidence codes on heading elements (`Element.reasons`). Content-free; heading_step reads
# them to decide confidence and review status.
REASON_LARGER_FONT = "larger font"
REASON_NUMBERED = "numbered section"
# The word "Abstract" alone on a line, bold or centered: the heading of the abstract.
REASON_ABSTRACT = "abstract label"

# A capital letter alone on a line in the sequence of an index or a glossary:
# a heading one level under the section it is in (`heading_levels`).
REASON_LETTER = "letter heading"
# "A. Reinforcement Learning" set in bold or italic on a line of its own (IEEE's subsections):
# one level under the section it is in, like a letter of an index.
REASON_LETTERED = "lettered title"

# "2.3 Speed", "Chapter 2: Motion", "IV. Results", "A) Units". Letters and roman numerals
# need a separator or a prefix ("A ball rolls" is not numbered).
SECTION_NUMBER = re.compile(
    r"^(?P<prefix>(?:Chapter|CHAPTER|Section|SECTION|Unit|UNIT|Part|PART|Lecture|LECTURE"
    r"|Module|MODULE|Appendix|APPENDIX)\s+)?"
    r"(?P<num>\d{1,3}(?:\.\d{1,3}){0,4}|[IVX]{1,5}|[A-Z])(?P<sep>[.:)]?)(?:\s+|$)"
)


def section_number(text: str) -> tuple[int, bool] | None:
    """(depth, list_like) when `text` starts with a section number, else None.

    "2.3 Speed" -> (2, False); "Chapter 2" -> (1, False); "1. Measure" -> (1, True)
    because "1." also starts list items; "A) Units" -> (1, True).
    """
    match = SECTION_NUMBER.match(text.strip())
    if not match:
        return None
    num, sep, prefix = match["num"], match["sep"], match["prefix"]
    if num[0].isdigit():
        depth = num.count(".") + 1
        return depth, depth == 1 and sep in (".", ")") and not prefix
    if not prefix and not sep:
        return None
    return 1, len(num) == 1 and num not in "IVX" and not prefix


# `Element.reasons` of a table of contents' entry (a list item): the link step looks for
# the heading it names (`_contents_links`).
CONTENTS_ENTRY = "contents entry"


def _line_break(before: str, after: str, *, document: _Document) -> tuple[str, str]:
    """(`before` with any hyphen removed, separator) for joining two lines of a paragraph.

    "veloc-" + "ity" -> "velocity": a letter, a hyphen at the line end and a lowercase
    start make one word. "Newton-" + "Raphson" keeps its hyphen but gets no space, and
    so does "well-" + "known": a compound is told from a broken word by the word list
    (`hyphens.keeps_hyphen`: kept when both pieces are words and the joined word is not,
    or when the piece before the hyphen is a single letter, as in "x-" + "ray"); "pre-" +
    "and post-test" keeps it and gets a space (`hyphens.is_suspended`). A soft
    hyphen always disappears. A break inside one token (a date, an address, a compound
    joined by a non-breaking hyphen) keeps the token whole (`hyphens.joins_inside_token`).
    Two lines that end and start in a script written without spaces (Han, Kana, Thai, Lao,
    Khmer, and their full-width punctuation) join with no separator. Anything else is
    joined with a space.
    """
    if before.endswith("\u00ad"):
        return before[:-1], ""
    if hyphens.joins_inside_token(before, after, document.link_cuts):
        return before, ""
    if len(before) > 1 and before[-1] in hyphens.HYPHENS and before[-2].isalpha():
        if hyphens.is_suspended(before, after, document.whole_words):
            return before, " "
        if after[:1].islower() and not hyphens.keeps_hyphen(
            before, after, document.compounds, document.whole_words
        ):
            return before[:-1], ""
        return before, ""
    if before and after and _unspaced(before[-1]) and _unspaced(after[0]):
        return before, ""
    return before, " "


# Scripts written without spaces between words, and the punctuation set with them.
_UNSPACED = (
    (0x0E00, 0x0EFF),  # Thai, Lao
    (0x1780, 0x17FF),  # Khmer
    (0x19E0, 0x19FF),  # Khmer symbols
    (0x2E80, 0x2FDF),  # CJK radicals
    (0x3000, 0x30FF),  # CJK punctuation, Hiragana, Katakana
    (0x31F0, 0x31FF),  # Katakana extensions
    (0x3400, 0x4DBF),  # Han, extension A
    (0x4E00, 0x9FFF),  # Han
    (0xF900, 0xFAFF),  # Han compatibility
    (0xFF00, 0xFFEF),  # full-width and half-width forms
    (0x20000, 0x2FFFF),  # Han, extensions B onward
)


def _unspaced(c: str) -> bool:
    return any(lo <= ord(c) <= hi for lo, hi in _UNSPACED)


_SENTENCE_END = ".?!:…"

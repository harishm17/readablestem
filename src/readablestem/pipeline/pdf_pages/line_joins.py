"""How two lines of a paragraph are joined (`_line_break`), and whether a paragraph goes on over
a page break (`text_goes_on`, judged by the words alone).
"""

from __future__ import annotations

import re
from collections.abc import Sequence

from readablestem.core.captions import FIGURE_CAPTION, TABLE_CAPTION
from readablestem.core.types import INLINE_MARKER_RE
from readablestem.pipeline import hyphens
from readablestem.pipeline.pdf_pages.context import _Document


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

_CLOSING = "\"')]’”"  # noqa: RUF001


def _ends_sentence(pieces: Sequence[str | None]) -> bool:
    """Does the last piece of text end on a full stop, question or exclamation mark, colon or
    ellipsis (closing quotes and brackets aside)? A paragraph that ends on maths does not."""
    last = next((p for p in reversed(pieces) if not isinstance(p, str) or p.strip()), None)
    if not isinstance(last, str):
        return False
    end = last.rstrip().rstrip(_CLOSING)[-1:]
    return end != "" and end in _SENTENCE_END


def _ends_open(pieces: Sequence[str | None]) -> bool:
    """Does the last piece of text end on a comma or a semicolon? A paragraph does not end
    there, so the next page's first paragraph goes on from it, whatever letter it starts with
    (an acronym or a name)."""
    last = next((p for p in reversed(pieces) if not isinstance(p, str) or p.strip()), None)
    return isinstance(last, str) and last.rstrip()[-1:] in (",", ";")


# A page's first text that starts with a citation closed by punctuation ("[12].") is the end
# of a sentence: a paragraph does not start with one (a reference list's "[12]" has none).
_CITATION_THEN_PUNCTUATION = re.compile(r"\[\d+(?:\s*[,–-]\s*\d+)*\][.,;)]")  # noqa: RUF001


def _words_go_on(last: Sequence[str | None], first: Sequence[str | None]) -> bool:
    """Does `first` carry on the sentence of `last`? `last` does not end one, and `first` starts
    in the middle of one (a lower-case letter, a citation closed by punctuation, or anything after a
    comma) and is no caption. A formula at the start of `first` tells nothing: no."""
    start = next((p for p in first if not isinstance(p, str) or p.strip()), None)
    if not isinstance(start, str) or _ends_sentence(last):
        return False
    head = start.lstrip()
    if TABLE_CAPTION.match(head) or FIGURE_CAPTION.match(head):
        return False  # a caption set at the top of the page is not the end of a sentence
    return bool(head[:1].islower() or _CITATION_THEN_PUNCTUATION.match(head) or _ends_open(last))


def text_goes_on(last: str, first: str) -> bool:
    """`_words_go_on` for the texts of two elements, whose formulas are inline markers."""

    def pieces(text: str) -> list[str | None]:
        found: list[str | None] = []
        at = 0
        for marker in INLINE_MARKER_RE.finditer(text):
            found += [text[at : marker.start()], None]
            at = marker.end()
        return [*found, text[at:]]

    return _words_go_on(pieces(last), pieces(first))

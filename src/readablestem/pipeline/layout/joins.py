"""Does a paragraph go on over a page break (`text_goes_on`)? Judged by the words alone."""

from __future__ import annotations

import re
from collections.abc import Sequence

from readablestem.core.captions import FIGURE_CAPTION, TABLE_CAPTION
from readablestem.core.types import INLINE_MARKER_RE
from readablestem.pipeline.layout.blocks import (
    _SENTENCE_END,
)

# A bold body-size label that repeats ("Solution" under every example): bold text, not a
# heading (`heading_step.heading_fixes`).
REASON_RUN_IN_LABEL = "run-in label"
# A display equation's crop shows half of a stacked fraction: the equation step lowers its trust.
REASON_HALF_FRACTION = "half a fraction"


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

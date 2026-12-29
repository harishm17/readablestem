"""The notices a file gives by itself: ink that was not analyzed, hidden text left out, a page that
was turned, and replacement text (ActualText) that was not used.
"""

from __future__ import annotations

import pymupdf

from readablestem.core.page_checks import make
from readablestem.core.types import Notice
from readablestem.pipeline import page_type

NOT_ANALYSED = "drawings_not_analysed"


def _ink_notices(types: dict[int, page_type.PageTypeResult], kept: dict[int, str]) -> list[Notice]:
    """A page read for its text whose drawings were not analysed (`page_type.InkBudget`: a
    count of work ran out, or the clock guard fired) may hold handwriting nobody looked for:
    "Worth a look". A page kept whole as its image has a notice and a decision of its own."""
    return [
        make(NOT_ANALYSED, page=number)
        for number, kind in sorted(types.items())
        if not kind.ink.analysed and number not in kept
    ]


def _hidden_text_notices(
    types: dict[int, page_type.PageTypeResult], kept: dict[int, str]
) -> list[Notice]:
    """Hidden text left out, per page, as counts (docs/pdf-pages.md "Hidden text and page
    types"): on a page kept as an image, the tablet's or OCR program's guesses that were
    not used (`ocr_text_layer_ignored`, review "none"); on a typed page, invisible or
    covered words that were left out (`hidden_text_ignored`, "optional": if students need
    them, the instructor adds them; `hidden_text_check`, "required", from a paragraph on)."""
    notices = []
    for number, kind in sorted(types.items()):
        hidden = kind.text.left_out
        if hidden < page_type.HIDDEN_FEW:
            continue
        if number in kept:
            notices.append(make("ocr_text_layer_ignored", page=number, count=hidden))
        else:
            big = hidden >= page_type.HIDDEN_BLOCK
            code = "hidden_text_check" if big else "hidden_text_ignored"
            notices.append(make(code, page=number, count=hidden))
    return notices


def _turned_notices(types: dict[int, page_type.PageTypeResult]) -> list[Notice]:
    """A page saved sideways with no /Rotate was turned to be read (`page_type.turn_page`): what
    the pictures of the page show is the turned page. Information, counted per page."""
    return [make("page_turned", page=number) for number, kind in sorted(types.items()) if kind.turn]


def _actualtext_notices(
    doc: pymupdf.Document, types: dict[int, page_type.PageTypeResult], kept: dict[int, str]
) -> list[Notice]:
    """A typed page that carries ActualText and was read without it, because the two readings
    differ in more than spaces and hyphens and the plain one is not the worse
    (`page_type.actualtext_flag`): "Worth a look", per page. The words the file says it means
    are not in the text, and the printed ones are."""
    return [
        make("actualtext_ignored", page=number)
        for number in sorted(types)
        if number not in kept and page_type.actualtext_flag(doc[number])
    ]

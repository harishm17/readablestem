"""The reasons by which an older result says that a heading came from the PDF's own outline
(its bookmarks): the bookmark's level is in the reason (`pdf_pages.tagged_level`, `weak_level`). No
conversion reads the outline now: the page reader gives the headings and their levels.
"""

from __future__ import annotations

from readablestem.core.types import Element

REASON_OUTLINE = "outline heading h"
REASON_OUTLINE_WEAK = "outline candidate h"


def weak_level(element: Element) -> int | None:
    """The level of a weak outline promotion (`REASON_OUTLINE_WEAK`), else None."""
    for reason in element.reasons:
        if reason.startswith(REASON_OUTLINE_WEAK) and reason[len(REASON_OUTLINE_WEAK) :].isdigit():
            return int(reason[len(REASON_OUTLINE_WEAK) :])
    return None

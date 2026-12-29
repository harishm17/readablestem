"""The margins of a page: is a box in one (`box_zone`), is a line a page number
(`is_page_digits`), and does a picture cover the page (`page_is_picture`).
"""

from __future__ import annotations

import re
from typing import Any

import pymupdf

from readablestem.core.types import BBox
from readablestem.pipeline.pdf_pages.access import _cached_page
from readablestem.pipeline.pdf_pages.figures import (
    FULL_PAGE_FRACTION,
    _image_xrefs,
)
from readablestem.pipeline.pdf_pages.shared import (
    _area,
    _Display,
)

MARGIN_BAND = 0.07  # top/bottom share of the page that is its margin: no text begins there
MARGIN_PLACE_BAND = 0.14  # ... and where what repeats on other pages is searched for

_PAGE_DIGITS = re.compile(r"^(?:page\s+)?\d{1,4}(?:\s*(?:/|of)\s*\d{1,4})?$", re.IGNORECASE)


def box_zone(box: BBox, height: float, band: float = MARGIN_BAND) -> str | None:
    centre = (box[1] + box[3]) / 2
    if centre <= height * band:
        return "top"
    if centre >= height * (1 - band):
        return "bottom"
    return None


def is_page_digits(text: str) -> bool:
    """A page's number in digits, or "Page 3 of 9": not a roman numeral, which may be a word,
    and not a bare year, which is a date in a table or a foot."""
    text = text.strip(" -\u2013\u2014|")
    if text.isdecimal() and _is_year(int(text)):
        return False
    return bool(_PAGE_DIGITS.match(text))


def _is_year(number: int) -> bool:
    return 1900 <= number <= 2100


def _covering(page: pymupdf.Page, infos: list[dict[str, Any]]) -> list[int]:
    """Which of the page's pictures cover it (FULL_PAGE_FRACTION of it)."""
    display = _Display.of(page)
    rect = page.rect
    return [
        k
        for k, info in enumerate(infos)
        if _area(_clip_box(display.box(info["bbox"]), rect))
        >= FULL_PAGE_FRACTION * rect.width * rect.height
    ]


def _page_pictures(page: pymupdf.Page) -> dict[int, int]:
    """The xrefs of the pictures covering the page (0 for an inline image), by their place in
    `get_image_info`."""
    infos = page.get_image_info()
    big = _covering(page, infos)
    return _image_xrefs(page, infos, big) if big else {}


def page_is_picture(pdf_bytes: bytes, page: int) -> bool:
    """A picture covers the page, as a scan does: the letters over or under it are an OCR
    program's. Same document cache, turn and lock as `render_page`."""
    with _cached_page(pdf_bytes, page) as sheet:
        return sheet is not None and bool(_covering(sheet, sheet.get_image_info()))


def _clip_box(box: BBox, rect: pymupdf.Rect) -> BBox:
    return (max(box[0], 0.0), max(box[1], 0.0), min(box[2], rect.width), min(box[3], rect.height))

"""The links of a PDF page, read in time that grows with their number.

`Page.get_links` gives the same dictionaries, but PyMuPDF's `Link.next` lists the page's
annotations again at every step to find the next link's object number, so a page of 4,000 links
took 9 s and one of 20,000 would take the minutes an upload is allowed. MuPDF's own list of a
page's links is walked here instead, and each link read the way `get_links` reads it. Every
caller in the product reads links through `links_of`: none calls `Page.get_links`.
"""

from __future__ import annotations

from typing import Any

import pymupdf
from pymupdf import utils


def links_of(page: pymupdf.Page) -> list[dict[str, Any]]:
    """The page's links in the file's order, as `Page.get_links` gives them (`kind`, `from`,
    and by kind `uri`, `page`, `to`, `file`, `nameddest` and the rest) except that `xref` is 0
    and there is no `id`: no caller names an annotation by its object number. A link that
    cannot be read raises, as it does in `get_links`; the caller holds layout's lock and
    handles `RuntimeError` and `FzErrorBase`."""
    found: list[dict[str, Any]] = []
    first = page.first_link
    raw = first.this if first is not None else None
    while raw is not None and raw.m_internal:
        link = pymupdf.Link(raw)
        link.parent = page
        found.append(utils.getLinkDict(link, page.parent))
        raw = raw.next()
    return found

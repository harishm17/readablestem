"""Which pages the page reader takes, and why: one decision for every page.

Every page with something on it is read from its picture (`page_reader_pass`); a page it does not
build is its picture (`run`). The reasons are kept for the statistics, and tell the two kinds apart
that matter later:

- **R1, visible content with no trustworthy reading.** A page kept as its picture (a scan, a
  picture-only page, handwriting, vector ink, a page over the drawings cap, a page that could not
  be read, which is a typed page when it has typed text: `is_typed`), a scan with one typed line, a
  typed page with handwriting on it (`page_type.ink_regions`), strokes that may be handwriting and
  no text, and text turned into outlines under a recognition layer.
- **R3, every other page with something on it.**

A page with only typed text or drawings is always read. A page of R1 with no typed reason beside it
(`PageRoute.also`) holds what the job is asked about first, so it is read only with the job's
image-pages option (`takes`). A blank page is never read (`pdf_pages.page_facts`), nor is a page
that cannot be drawn.

Results stored before 2026-12-29 also have R2 (typed maths) and reasons for a figure, a table and a
gap in the text layer: the elements an analysis of the page made told those apart.
"""

from __future__ import annotations

from collections.abc import Mapping

from readablestem.core.types import PageRoute, ReaderReason, ReaderRoute
from readablestem.pipeline import page_type
from readablestem.pipeline.page_type import PageTypeResult

R1: ReaderRoute = "r1"
R2: ReaderRoute = "r2"
R3: ReaderRoute = "r3"
TYPED_ROUTES = frozenset({R2, R3})

# The closed list of reasons (`core.types.ReaderReason`, the `PageRoute.reason` codes), each with
# its route.
HANDWRITTEN: ReaderReason = "handwritten_page"  # R1: kept as handwriting (`kept_reason`)
SCANNED: ReaderReason = "scanned_page"  # R1: a scan or picture-only page
SCAN_TYPED_LINE: ReaderReason = "scan_with_typed_line"  # R1: a scan with a little typed text
VECTOR_INK: ReaderReason = "vector_ink_page"  # R1: vector ink under less than a line of type
OVER_CAP: ReaderReason = "over_cap_page"  # R1: more drawings than the cap reads
READ_FAILED: ReaderReason = "page_read_failed"  # R1: the page raised when it was read
MIXED_HANDWRITING: ReaderReason = "mixed_handwriting"  # R1: a typed page with handwriting regions
MIXED_UNEXPLAINED: ReaderReason = "mixed_unexplained"  # R1: painted content nothing was read from
OUTLINED_TEXT: ReaderReason = "outlined_text"  # R1: a recognition layer over text as outlines
TYPED_TEXT: ReaderReason = "typed_text"  # R3

# The pages that are a picture of a page (`page_type.SCAN_KINDS`): no text of their own says which
# way is up (`page_turn`).
SCANS = frozenset({SCANNED, SCAN_TYPED_LINE})

ROUTES: Mapping[ReaderReason, ReaderRoute] = {
    HANDWRITTEN: R1,
    SCANNED: R1,
    SCAN_TYPED_LINE: R1,
    VECTOR_INK: R1,
    OVER_CAP: R1,
    READ_FAILED: R1,
    MIXED_HANDWRITING: R1,
    MIXED_UNEXPLAINED: R1,
    OUTLINED_TEXT: R1,
    TYPED_TEXT: R3,
}


def is_typed(route: PageRoute) -> bool:
    """A page whose own text layer holds its words: an R2 or R3 page, and a typed page that could
    not be read."""
    return route.route in TYPED_ROUTES or (route.reason == READ_FAILED and bool(route.also))


def takes(route: PageRoute, *, image_pages: bool) -> bool:
    """Is the reader asked to read this page in this job? `image_pages`: the job's option."""
    return image_pages or route.route in TYPED_ROUTES or bool(route.also)


def reasons_for(
    result: PageTypeResult | None, kept: str | None, *, typed: bool, unexplained: bool = False
) -> list[ReaderReason]:
    """The reasons the reader takes this page, the first that holds first; none when it does not.
    `result`: the page's type (None for a page that failed); `kept`: the reason it is kept as its
    picture for. `typed`: typed text or a drawing is on it; `unexplained`: something is painted on
    it. A scan, a handwritten page or a page of vector ink has its R1 reason alone, whatever typed
    text it has: it is read only when the job asks for it."""
    also = [TYPED_TEXT] if typed else []
    if kept == page_type.PAGE_NOT_RENDERED:
        return []  # no picture of it can be drawn
    if kept == page_type.PAGE_READ_FAILED:
        return [READ_FAILED, *also]
    if result is None:
        return []
    if kept is not None:
        if result.kind in page_type.HANDWRITTEN_KINDS:
            return [HANDWRITTEN]
        if page_type.OVER_CAP_REASON in result.reasons:
            # (a typed page with one dense drawing is no page of ink)
            return [OVER_CAP] if page_type.reads_image(result) else [OVER_CAP, *also]
        if result.kind in ("scan_no_text", "scan_ocr"):
            return [SCAN_TYPED_LINE if page_type.keeps_text(result) else SCANNED]
        return [VECTOR_INK]
    if page_type.ink_regions(result):
        return [MIXED_HANDWRITING, *also]
    if typed and result.kind == "vector_no_text" and "invisible_without_image" in result.reasons:
        return [OUTLINED_TEXT, TYPED_TEXT]
    if typed:
        return [TYPED_TEXT]
    return [MIXED_UNEXPLAINED] if unexplained else []

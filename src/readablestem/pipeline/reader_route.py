"""Which pages the page reader takes, and why: one decision for every page (plan 2.1).

It replaces nothing the old code did for a page the reader does not take: `page_type.kept_reason`,
`image_kind` and `keeps_text`, the layout safety net and the handwriting regions of a typed page
(`page_type.HANDWRITING_REGION`) keep doing what they did for those pages. For a page this
decides on, the reader (`page_reader_pass`) reads the page, and what it builds replaces what
today's path made for it; with `feature_page_reader` off nothing is asked and nothing changes.

- **R1, visible content with no trustworthy reading.** A page kept as its image (a scan, a
  picture-only page, handwriting, vector ink, a page over the drawings cap, a page whose reading
  failed), a scan with one typed line, a typed page that has handwriting regions or something
  painted that nothing was read from (mixed pages), text turned into outlines under a recognition
  layer, and, once S3 sets its threshold, a typed page whose text layer is not trustworthy.
- **R2, typed maths:** a typed page on which layout found maths (an equation element, inline or
  display). Pseudocode alone is no reason (plan 2.1): layout reads it.

The decision is made from what layout found and is recorded on the result as `PageRoute` rows;
whether the reader is then asked depends on the setting (R2 and R1) and the job's image-pages
option (R1 and the mixed pages), in `run`. A page the probe could not draw has no picture to read
and is not routed.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, replace

from readablestem.core.types import Element, Kind, PageRoute
from readablestem.pipeline import page_type
from readablestem.pipeline.page_type import PageTypeResult

R1 = "r1"
R2 = "r2"

# The closed list of reasons (the `PageRoute.reason` codes), each with its route.
HANDWRITTEN = "handwritten_page"  # R1: kept as handwriting (`kept_reason`)
SCANNED = "scanned_page"  # R1: a scan or picture-only page
SCAN_TYPED_LINE = "scan_with_typed_line"  # R1: a scan with a little typed text over it
VECTOR_INK = "vector_ink_page"  # R1: vector ink under less than a line of type, ink not analysed
OVER_CAP = "over_cap_page"  # R1: more drawings than the cap reads
READ_FAILED = "page_read_failed"  # R1: layout raised on the page
MIXED_HANDWRITING = "mixed_handwriting"  # R1: a typed page with handwriting regions
MIXED_UNEXPLAINED = "mixed_unexplained"  # R1: typed, with painted content nothing was read from
OUTLINED_TEXT = "outlined_text"  # R1: a recognition layer over text drawn as outlines
LAYER_UNTRUSTED = "text_layer_untrusted"  # R1: threshold unset until S3, routes nothing yet
MATHS_FONT = "typed_maths_font"  # R2: an equation with a run in a maths font
MATHS_BODY_FONT = "typed_maths_body_font"  # R2: equations found with no maths font on the page

ROUTES: Mapping[str, str] = {
    HANDWRITTEN: R1,
    SCANNED: R1,
    SCAN_TYPED_LINE: R1,
    VECTOR_INK: R1,
    OVER_CAP: R1,
    READ_FAILED: R1,
    MIXED_HANDWRITING: R1,
    MIXED_UNEXPLAINED: R1,
    OUTLINED_TEXT: R1,
    LAYER_UNTRUSTED: R1,
    MATHS_FONT: R2,
    MATHS_BODY_FONT: R2,
}
READER_REASONS = tuple(ROUTES)
# The reasons of a typed page with something on it the text layer does not explain: they follow
# the job's image-pages option, as the image pages do (plan 2.1).
MIXED_REASONS = frozenset({MIXED_HANDWRITING, MIXED_UNEXPLAINED})

# The share of a page's text layer left as gap marks after `font_codes` and `glyph_names` above
# which the layer is not trusted. UNSET: S3 measures it. While it is None the rule routes
# nothing (`layer_untrusted`).
LAYER_GAP_SHARE: float | None = None


def layer_untrusted(gap_share: float | None) -> bool:
    """Is the page's text layer not trustworthy (R1)? Never, while `LAYER_GAP_SHARE` is unset."""
    return LAYER_GAP_SHARE is not None and gap_share is not None and gap_share >= LAYER_GAP_SHARE


@dataclass(frozen=True)
class PageFacts:
    """What the decision reads of a page beyond its type, from the elements layout made."""

    handwriting_regions: bool = False  # figure elements cut out of a typed page as handwriting
    equations: int = 0
    maths_font: bool = False  # one of them has a run in a maths font
    figures: int = 0  # figure elements that are not a region or a page image
    gap_share: float | None = None  # unmeasured until S3


def facts_of(elements: Iterable[Element]) -> dict[int, PageFacts]:
    """Each page's `PageFacts` from layout's elements (pages with none are absent)."""
    found: dict[int, PageFacts] = {}
    for e in elements:
        seen = found.get(e.page, PageFacts())
        if e.kind is Kind.FIGURE:
            if page_type.HANDWRITING_REGION in e.reasons:
                seen = replace(seen, handwriting_regions=True)
            else:
                seen = replace(seen, figures=seen.figures + 1)
        elif e.kind is Kind.EQUATION:
            font = seen.maths_font or any(r.startswith("math font") for r in e.reasons)
            seen = replace(seen, equations=seen.equations + 1, maths_font=font)
        found[e.page] = seen
    return found


def reason_for(
    result: PageTypeResult | None, kept: str | None, facts: PageFacts = PageFacts()
) -> str | None:
    """The one reason the reader takes this page, or None. `result`: the page's type (None
    for a page that failed, which has none); `kept`: the reason layout finally kept the page
    for, the safety net's and a failed page's included (`Layout.kept_pages`); `facts`: what its
    elements show. The first rule that holds wins."""
    if kept == page_type.PAGE_NOT_RENDERED:
        return None  # no picture of it can be drawn
    if kept == page_type.PAGE_READ_FAILED:
        return READ_FAILED
    if result is None:
        return None
    if kept is not None and kept == page_type.kept_reason(result):
        if result.kind in page_type.HANDWRITTEN_KINDS:
            return HANDWRITTEN
        if page_type.OVER_CAP_REASON in result.reasons:
            return OVER_CAP
        if result.kind in ("scan_no_text", "scan_ocr"):
            return SCAN_TYPED_LINE if page_type.keeps_text(result) else SCANNED
        return VECTOR_INK
    if facts.handwriting_regions:
        return MIXED_HANDWRITING
    if kept == page_type.UNREAD_PAGE:  # the safety net: painted, and nothing read from it
        return MIXED_UNEXPLAINED
    if kept is not None:
        return None
    if result.kind == "vector_no_text" and "invisible_without_image" in result.reasons:
        return OUTLINED_TEXT
    if layer_untrusted(facts.gap_share):
        return LAYER_UNTRUSTED
    if facts.equations:
        return MATHS_FONT if facts.maths_font else MATHS_BODY_FONT
    return None


def reader_routes(
    types: Mapping[int, PageTypeResult],
    kept: Mapping[int, str],
    elements: Iterable[Element],
    pages: Iterable[int] = (),
) -> list[PageRoute]:
    """The pages the reader takes, in page order, each with its route and reason. `pages`: pages
    to consider besides those with a type or a kept reason (none are needed in practice: a
    failed page is in `kept`)."""
    facts = facts_of(elements)
    routes: list[PageRoute] = []
    for page in sorted({*types, *kept, *pages}):
        seen = facts.get(page, PageFacts())
        reason = reason_for(types.get(page), kept.get(page), seen)
        if reason is not None:
            routes.append(
                PageRoute(page=page, route=ROUTES[reason], reason=reason, figures=seen.figures)
            )
    return routes

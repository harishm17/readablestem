"""Which pages the page reader takes, and why: one decision for every page (plan 2.1).

It replaces nothing the old code did for a page the reader does not take: `page_type.kept_reason`,
`image_kind` and `keeps_text`, the layout safety net and the handwriting regions of a typed page
(`page_type.HANDWRITING_REGION`) keep doing what they did for those pages. For a page this
decides on, the reader (`page_reader_pass`) reads the page, and what it builds replaces what
today's path made for it; with `feature_page_reader` off nothing is asked and nothing changes.

- **R1, visible content with no trustworthy reading.** A page kept as its image (a scan, a
  picture-only page, handwriting, vector ink, a page over the drawings cap, a page whose reading
  failed), a scan with one typed line (a title slide on a photo is one: `image_kind` does not
  read it, the reader does), a typed page that has handwriting regions or something painted that
  nothing was read from (mixed pages), text turned into outlines under a recognition layer, and,
  once S3 sets its threshold, a typed page whose text layer is not trustworthy.
- **R2, typed maths the equation step would read:** a typed page with an equation element that
  today's path sends to the equation model step (`equation_step.transcribe`: every equation
  element, inline or display, except a bold letter in running text, which `bold_letter_fix`
  settles from the text layer with no model). Pseudocode alone is no reason (plan 2.1): layout
  reads it.

The decision is made once, by layout, before it joins paragraphs over page breaks (a page the
reader takes must join with nothing on either side, `layout.joins._join_page_splits`), from the
page's type and the elements it would write, and is recorded on the result as `PageRoute` rows.
Whether the reader is then asked depends on the setting (R2 and R1) and the job's image-pages
option (R1 and the mixed pages): `Takes`. A page the probe could not draw has no picture to read
and is not routed.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, replace

from readablestem.core.types import Element, Kind, PageRoute, ReaderReason, ReaderRoute
from readablestem.pipeline import notation_memory, page_type
from readablestem.pipeline.page_type import PageTypeResult

R1: ReaderRoute = "r1"
R2: ReaderRoute = "r2"

# The closed list of reasons (`core.types.ReaderReason`, the `PageRoute.reason` codes), each with
# its route.
HANDWRITTEN: ReaderReason = "handwritten_page"  # R1: kept as handwriting (`kept_reason`)
SCANNED: ReaderReason = "scanned_page"  # R1: a scan or picture-only page
SCAN_TYPED_LINE: ReaderReason = "scan_with_typed_line"  # R1: a scan with a little typed text
VECTOR_INK: ReaderReason = "vector_ink_page"  # R1: vector ink under less than a line of type
OVER_CAP: ReaderReason = "over_cap_page"  # R1: more drawings than the cap reads
READ_FAILED: ReaderReason = "page_read_failed"  # R1: layout raised on the page
MIXED_HANDWRITING: ReaderReason = "mixed_handwriting"  # R1: a typed page with handwriting regions
MIXED_UNEXPLAINED: ReaderReason = "mixed_unexplained"  # R1: painted content nothing was read from
OUTLINED_TEXT: ReaderReason = "outlined_text"  # R1: a recognition layer over text as outlines
LAYER_UNTRUSTED: ReaderReason = "text_layer_untrusted"  # R1: threshold unset until S3
# R2: an equation the equation step would read, with a character of the maths class (a maths
# font's glyph or a maths symbol such as a times sign) in it.
MATHS_SYMBOLS: ReaderReason = "typed_maths_symbols"
# R2: such an equation with no character of the maths class: maths layout found from the shape of
# the text (an italic variable with an operator, a script, a chemical formula).
MATHS_EXPRESSION: ReaderReason = "typed_maths_expression"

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
    LAYER_UNTRUSTED: R1,
    MATHS_SYMBOLS: R2,
    MATHS_EXPRESSION: R2,
}
READER_REASONS: tuple[ReaderReason, ...] = tuple(ROUTES)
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
class Takes:
    """Which of the routed pages the reader is asked to read in this job (the setting is on):
    an R2 page always (a page with an R1 reason that also holds maths, `PageRoute.also`, is R2's
    whatever the options say); an R1 page and a mixed page only with `scans`
    (`Settings.page_reader_scans`) and the job's image-pages option, as the image pages do.
    With `scans` off every page that is not R2's is read by the image-page pass, as with the
    reader off. This is the one rule: layout and `run` (which hands the image-page pass its
    pages) both ask it."""

    image_pages: bool = False
    scans: bool = False

    def takes(self, route: PageRoute) -> bool:
        return (
            route.route == R2
            or any(ROUTES[reason] == R2 for reason in route.also)
            or (self.scans and self.image_pages)
        )

    def split(
        self, routes: Iterable[PageRoute], to_read: Sequence[int]
    ) -> tuple[list[int], list[int]]:
        """The pages the reader reads, from the routes and the pages the image-page pass reads
        (`image_page.kept_reads`, empty without the job's option): the image-page pass's pages
        that it takes (all of them with `scans`, as the reader took every one before the setting;
        with it off, only those holding maths) and the pages only it reads (not in `to_read`).
        Every other page of `to_read` is the image-page pass's alone."""
        taken = {r.page for r in routes if self.takes(r)}
        kept = [n for n in to_read if self.scans or n in taken]
        return kept, [n for n in sorted(taken) if n not in to_read]

    def scan_pages(self, routes: Iterable[PageRoute], to_read: Sequence[int]) -> list[int]:
        """The pages of `to_read` the reader takes only because `scans` is on: a scan or
        handwriting page that holds no maths the reader takes whatever the options say
        (`takes`). Empty with `scans` off. These are the pages `Settings.page_reader_split_scans`
        reads as two halves."""
        maths = {r.page for r in routes if r.route == R2 or any(ROUTES[x] == R2 for x in r.also)}
        return [n for n in to_read if self.scans and n not in maths]


@dataclass(frozen=True)
class PageFacts:
    """What the decision reads of a page beyond its type, from the elements layout made."""

    handwriting_regions: bool = False  # figure elements cut out of a typed page as handwriting
    equations: int = 0  # equation elements the equation step would read
    maths_characters: bool = False  # one of them holds a character of the maths class
    figures: int = 0  # figure elements that are not a region or a page image
    gap_share: float | None = None  # unmeasured until S3


def goes_to_equation_step(element: Element) -> bool:
    """Does today's path send this element to the equation model step? Every equation element
    does (`run._MODEL_KINDS`), except a bold letter in running text, which is settled from the
    text layer with no model (`equation_step.transcribe`, `notation_memory.bold_letter_fix`)."""
    return element.kind is Kind.EQUATION and notation_memory.bold_letter_fix(element) is None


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
        elif goes_to_equation_step(e):
            symbols = seen.maths_characters or notation_memory.EVIDENCE_MATHS_CHARACTER in e.reasons
            seen = replace(seen, equations=seen.equations + 1, maths_characters=symbols)
        found[e.page] = seen
    return found


def reasons_for(
    result: PageTypeResult | None, kept: str | None, facts: PageFacts | None = None
) -> list[ReaderReason]:
    """The reasons the reader takes this page, the first that holds first; none when it does
    not. `result`: the page's type (None for a page that failed, which has none); `kept`: the
    reason layout finally kept the page for, the safety net's and a failed page's included
    (`Layout.kept_pages`); `facts`: what its elements show. A typed page that is mixed or has its
    text drawn as outlines and also holds maths has the maths reason after the first."""
    if kept == page_type.PAGE_NOT_RENDERED:
        return []  # no picture of it can be drawn
    if kept == page_type.PAGE_READ_FAILED:
        return [READ_FAILED]
    if result is None:
        return []
    if kept is not None and kept == page_type.kept_reason(result):
        if result.kind in page_type.HANDWRITTEN_KINDS:
            return [HANDWRITTEN]
        if page_type.OVER_CAP_REASON in result.reasons:
            return [OVER_CAP]
        if result.kind in ("scan_no_text", "scan_ocr"):
            return [SCAN_TYPED_LINE if page_type.keeps_text(result) else SCANNED]
        return [VECTOR_INK]
    if facts is None:
        facts = PageFacts()
    maths: list[ReaderReason] = []
    if facts.equations:
        maths = [MATHS_SYMBOLS if facts.maths_characters else MATHS_EXPRESSION]
    if facts.handwriting_regions:
        return [MIXED_HANDWRITING, *maths]
    if kept == page_type.UNREAD_PAGE:  # the safety net: painted, and nothing read from it
        return [MIXED_UNEXPLAINED, *maths]
    if kept is not None:
        return []
    if result.kind == "vector_no_text" and "invisible_without_image" in result.reasons:
        return [OUTLINED_TEXT, *maths]
    if layer_untrusted(facts.gap_share):
        return [LAYER_UNTRUSTED, *maths]
    return maths


def reader_routes(
    types: Mapping[int, PageTypeResult],
    kept: Mapping[int, str],
    elements: Iterable[Element],
) -> list[PageRoute]:
    """The pages the reader takes, in page order, each with its route and reasons. A failed
    page is in `kept`."""
    facts = facts_of(elements)
    routes: list[PageRoute] = []
    for page in sorted({*types, *kept}):
        seen = facts.get(page, PageFacts())
        reasons = reasons_for(types.get(page), kept.get(page), seen)
        if reasons:
            first, *also = reasons
            routes.append(
                PageRoute(
                    page=page, route=ROUTES[first], reason=first, also=also, figures=seen.figures
                )
            )
    return routes

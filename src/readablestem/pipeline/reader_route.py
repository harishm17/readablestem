"""Which pages the page reader takes, and why: one decision for every page (plan 2.1).

It replaces nothing the old code did for a page the reader does not take: `page_type.kept_reason`,
`image_kind` and `keeps_text`, the layout safety net and the handwriting regions of a typed page
(`page_type.HANDWRITING_REGION`) keep doing what they did for those pages. For a page this decides
on, the reader (`page_reader_pass`) reads the page, and what it builds replaces what layout made
for it (a page it does not build is its picture: `run`); with `feature_page_reader` off nothing is
asked and nothing changes.

- **R1, visible content with no trustworthy reading.** A page kept as its image (a scan, a
  picture-only page, handwriting, vector ink, a page over the drawings cap, a page layout raised
  on, which is read like a typed page when it has typed text: `is_typed`), a scan with one typed
  line (a title slide on a photo is one: `image_kind` does not read it, the reader does), a typed
  page that has handwriting regions or something painted that nothing was read from (mixed pages),
  and text turned into outlines under a recognition layer.
- **R2, typed maths the equation step would read:** a typed page with an equation element that
  today's path sends to the equation model step (`equation_step.transcribe`: every equation
  element, inline or display, except a bold letter in running text, which `bold_letter_fix` settles
  from the text layer with no model). Pseudocode alone is no reason (plan 2.1): layout reads it.
- **R3, every other typed page.** The reason says what is on it: a figure, a table, a text layer
  with a glyph no Unicode value was found for (layout writes an unreadable-character mark there),
  or plain text alone (`typed_text`). Layout makes no table search when the reader takes every
  typed page, so `typed_table` is on older results only. Measured on real course pages, graded
  blind: layout's build of a page with a table or a figure had a serious error on 9 of 20, the
  reader's on 1 of 20; layout printed unreadable-character marks on 5 of 40 pages that the reader
  read cleanly; and on 40 other pages of plain text layout had a serious error on 9 and the reader
  on 1 (4 of the 9 lost only emphasis; one set of courses: docs/page-reader.md). A page layout
  found nothing on (blank, or only a running head or a page number) is never routed.

The decision is made once, by layout, before it joins paragraphs over page breaks (it leaves the
breaks beside a page the reader takes open; `page_joins` decides them once the page is read), from
the page's type and the elements it would write, and is recorded on the result as `PageRoute` rows.
A page with no maths is routed (R3) only with `page_reader_typed_pages`: off, no row is
written for it and nothing changes for it. Whether the reader is then asked depends on the
setting (R2 and R3) and the job's image-pages option (R1 and the mixed pages): `Takes`. A page
the probe could not draw has no picture to read and is not routed.
"""

from __future__ import annotations

from collections.abc import Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass, replace

from readablestem.core.types import Element, Kind, PageRoute, ReaderReason, ReaderRoute
from readablestem.pipeline import notation_memory, output_chars, page_type
from readablestem.pipeline.page_type import PageTypeResult

R1: ReaderRoute = "r1"
R2: ReaderRoute = "r2"
R3: ReaderRoute = "r3"
# The routes of a typed page the reader reads whenever the setting is on (a page is routed R3
# only with `Settings.page_reader_typed_pages`, `reader_routes`).
TYPED_ROUTES = frozenset({R2, R3})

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
# R2: an equation the equation step would read, with a character of the maths class (a maths
# font's glyph or a maths symbol such as a times sign) in it.
MATHS_SYMBOLS: ReaderReason = "typed_maths_symbols"
# R2: such an equation with no character of the maths class: maths layout found from the shape of
# the text (an italic variable with an operator, a script, a chemical formula).
MATHS_EXPRESSION: ReaderReason = "typed_maths_expression"
# R3: a typed page with no maths that has a figure (not a handwriting region or a page image),
# a table, or a mark for a glyph the text layer does not name; else one with typed text alone.
TYPED_FIGURE: ReaderReason = "typed_figure"
TYPED_TABLE: ReaderReason = "typed_table"
TEXT_LAYER_GAPS: ReaderReason = "text_layer_gaps"
TYPED_TEXT: ReaderReason = "typed_text"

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
    MATHS_SYMBOLS: R2,
    MATHS_EXPRESSION: R2,
    TYPED_FIGURE: R3,
    TYPED_TABLE: R3,
    TEXT_LAYER_GAPS: R3,
    TYPED_TEXT: R3,
}


def is_typed(route: PageRoute) -> bool:
    """A page whose own text layer holds its words: an R2 or R3 page, and a typed page layout
    failed on."""
    return route.route in TYPED_ROUTES or (route.reason == READ_FAILED and bool(route.also))


@dataclass(frozen=True)
class Takes:
    """Which pages are routed and which of them the reader is asked to read in this job (the
    setting is on). `typed_pages` (`Settings.page_reader_typed_pages`): whether a page with no
    maths is routed at all (R3, `reader_routes`); off, no row is written for one and it stays
    layout's. Of the routed pages the reader reads an R2 or R3 page always (a typed page with an
    R1 reason that also has a typed one, `PageRoute.also`, is the reader's whatever the options
    say); a scan, a handwritten page and a mixed page with no typed reason only with `scans`
    (`Settings.page_reader_scans`) and the job's image-pages option, as the image pages do. With
    `scans` off every page that is not R2's or R3's is read by the image-page pass, as with the
    reader off. This is the one rule: layout and `run` (which hands the image-page pass its
    pages) both ask it."""

    image_pages: bool = False
    scans: bool = False
    typed_pages: bool = False

    def takes(self, route: PageRoute) -> bool:
        return (
            route.route in TYPED_ROUTES
            or any(ROUTES[reason] in TYPED_ROUTES for reason in route.also)
            or (self.scans and self.image_pages)
        )

    def split(
        self, routes: Iterable[PageRoute], to_read: Sequence[int]
    ) -> tuple[list[int], list[int]]:
        """The pages the reader reads, from the routes and the pages the image-page pass reads
        (`image_page.kept_reads`, empty without the job's option): the image-page pass's pages
        that it takes (all of them with `scans`, as the reader took every one before the setting;
        with it off, only those with a typed reason) and the pages only it
        reads (not in `to_read`). Every other page of `to_read` is the image-page pass's alone."""
        taken = {r.page for r in routes if self.takes(r)}
        kept = [n for n in to_read if self.scans or n in taken]
        return kept, [n for n in sorted(taken) if n not in to_read]


@dataclass(frozen=True)
class PageFacts:
    """What the decision reads of a page beyond its type, from the elements layout made."""

    handwriting_regions: bool = False  # figure elements cut out of a typed page as handwriting
    equations: int = 0  # equation elements the equation step would read
    maths_characters: bool = False  # one of them holds a character of the maths class
    figures: int = 0  # figure elements that are not a region or a page image
    tables: int = 0  # table elements
    gaps: int = 0  # unreadable-character marks in the page's text (`output_chars.count`)
    typed: bool = False  # layout read something on it (running heads and page numbers are not)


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
        if page_type.HANDWRITING_REGION not in e.reasons:
            seen = replace(seen, typed=True)
        gaps = output_chars.count(e.text or "") + output_chars.count(e.caption or "")
        if gaps:
            seen = replace(seen, gaps=seen.gaps + gaps)
        if e.kind is Kind.TABLE:
            seen = replace(seen, tables=seen.tables + 1)
        elif e.kind is Kind.FIGURE:
            if page_type.HANDWRITING_REGION in e.reasons:
                seen = replace(seen, handwriting_regions=True)
            else:
                seen = replace(seen, figures=seen.figures + 1)
        elif goes_to_equation_step(e):
            symbols = seen.maths_characters or notation_memory.EVIDENCE_MATHS_CHARACTER in e.reasons
            seen = replace(seen, equations=seen.equations + 1, maths_characters=symbols)
        found[e.page] = seen
    return found


def _r3_reasons(facts: PageFacts) -> list[ReaderReason]:
    """The R3 reasons that hold for a page with no maths, in the table's order: what its text
    layer does not carry whole, else its text alone; none for a page layout found nothing on."""
    if facts.equations or not facts.typed:
        return []
    found: list[ReaderReason] = []
    if facts.figures:
        found.append(TYPED_FIGURE)
    if facts.tables:
        found.append(TYPED_TABLE)
    if facts.gaps:
        found.append(TEXT_LAYER_GAPS)
    return found or [TYPED_TEXT]


def reasons_for(
    result: PageTypeResult | None,
    kept: str | None,
    facts: PageFacts | None = None,
    *,
    typed_pages: bool = False,
) -> list[ReaderReason]:
    """The reasons the reader takes this page, the first that holds first; none when it does
    not. `result`: the page's type (None for a page that failed, which has none); `kept`: the
    reason layout finally kept the page for, the safety net's and a failed page's included
    (`Layout.kept_pages`); `facts`: what its elements show. A typed page with an R1 reason
    (handwriting on it, paint nothing was read from) has its maths reason, else its R3 reasons,
    after the first. A typed page with no R1 reason is R2's when it holds maths (R3's reasons
    are not added), else R3's. A scan, a handwritten page or a page of vector ink has its R1
    reason alone, whatever layout read on it: it is read only when the job asks for it.
    `typed_pages` off: no R3 reason is given, so a page with no maths and no R1 reason has
    none."""
    if kept == page_type.PAGE_NOT_RENDERED:
        return []  # no picture of it can be drawn
    if kept == page_type.PAGE_READ_FAILED:
        return [READ_FAILED, TYPED_TEXT] if facts and facts.typed else [READ_FAILED]
    if result is None:
        return []
    if facts is None:
        facts = PageFacts()
    maths: list[ReaderReason] = []
    if facts.equations:
        maths = [MATHS_SYMBOLS if facts.maths_characters else MATHS_EXPRESSION]
    r3 = _r3_reasons(facts) if typed_pages else []
    typed = maths or r3  # a page with maths is R2's, never also R3's
    if kept is not None and kept == page_type.kept_reason(result):
        first: ReaderReason
        if result.kind in page_type.HANDWRITTEN_KINDS:
            first = HANDWRITTEN
        elif page_type.OVER_CAP_REASON in result.reasons:
            first = OVER_CAP
        elif result.kind in ("scan_no_text", "scan_ocr"):
            first = SCAN_TYPED_LINE if page_type.keeps_text(result) else SCANNED
        else:
            first = VECTOR_INK
        if typed_pages and first == OVER_CAP and not page_type.reads_image(result):
            return [first, *typed]  # a typed page with one dense drawing, not a page of ink
        return [first]
    if facts.handwriting_regions:
        return [MIXED_HANDWRITING, *typed]
    if kept == page_type.UNREAD_PAGE:  # the safety net: painted, and nothing read from it
        return [MIXED_UNEXPLAINED, *typed]
    if kept is not None:
        return []
    if result.kind == "vector_no_text" and "invisible_without_image" in result.reasons:
        return [OUTLINED_TEXT, *typed]
    return typed


def reader_routes(
    types: Mapping[int, PageTypeResult],
    kept: Mapping[int, str],
    elements: Iterable[Element],
    *,
    typed_pages: bool = False,
    failed_typed: Collection[int] = (),
) -> list[PageRoute]:
    """The pages the reader takes, in page order, each with its route and reasons. A failed
    page is in `kept`, and in `failed_typed` when it holds typed text: it is then the reader's
    like any typed page. `typed_pages` (`Settings.page_reader_typed_pages`): pages with no maths
    are routed too (R3)."""
    facts = facts_of(elements)
    routes: list[PageRoute] = []
    for page in sorted({*types, *kept}):
        seen = facts.get(page, PageFacts(typed=page in failed_typed))
        reasons = reasons_for(types.get(page), kept.get(page), seen, typed_pages=typed_pages)
        if reasons:
            first, *also = reasons
            routes.append(
                PageRoute(
                    page=page, route=ROUTES[first], reason=first, also=also, figures=seen.figures
                )
            )
    return routes

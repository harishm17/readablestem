"""The document: `analyze` (the public entry), `_analyze_document` and the steps it takes in
order (read each page, tables, margins, order, blocks, joins, notices, elements), slide decks,
the page picture a failed page is kept as, and the heading levels read from the document.
"""

from __future__ import annotations

import contextlib
import hashlib
import math
import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import replace
from functools import partial
from itertools import pairwise
from typing import Any

import pymupdf

from readablestem.core import content_budget
from readablestem.core.types import BBox, Element, Kind, PageRoute
from readablestem.pipeline import (
    glyph_boxes,
    glyph_strokes,
    hyphens,
    named_links,
    outline,
    page_labels,
    page_links,
    page_type,
    reader_route,
    slides,
    tables,
)
from readablestem.pipeline.layout import ownership, regions
from readablestem.pipeline.layout.access import (
    _LOCK,
    _check_content,
    _digest,
    _document_lang,
    _open,
    _quiet_mupdf,
    _select_pages,
    hunt_failures,
    probe_failures,
    unreadable,
)
from readablestem.pipeline.layout.blocks import (
    MAX_HEADING_CHARS,
    REASON_ABSTRACT,
    REASON_LARGER_FONT,
    REASON_LETTER,
    REASON_LETTERED,
    _letter_rows,
    _line_break,
    section_number,
)
from readablestem.pipeline.layout.bold import _glossary_entries, _lead_entries, _settle_bold_letters
from readablestem.pipeline.layout.context import (
    _STOPS,
    Layout,
    LayoutError,
    PageBreak,
    _Document,
    _PageGuard,
    log,
)
from readablestem.pipeline.layout.drawings import _page_paths, _text_colours
from readablestem.pipeline.layout.elements import _contents_links, _footnote_links, _to_elements
from readablestem.pipeline.layout.figures import (
    _answer_fields,
    _image_infos,
    _mark_plots,
    _plain_image,
)
from readablestem.pipeline.layout.furniture import (
    MARGIN_PLACE_BAND,
    _margin_filter,
    _MarginFilter,
    _page_pictures,
    box_zone,
)
from readablestem.pipeline.layout.glyphs import _clean
from readablestem.pipeline.layout.joins import (
    _body_and_pitch,
    _join_page_splits,
    _mark_run_in_labels,
)
from readablestem.pipeline.layout.lists import _list_markers
from readablestem.pipeline.layout.notices import (
    _actualtext_notices,
    _FootnoteMark,
    _hidden_text_notices,
    _ink_notices,
    _layout_notices,
    _not_searched_notices,
    _turned_notices,
)
from readablestem.pipeline.layout.page import (
    _accepted,
    _covered_points,
    _label_keys,
    _loose_strokes,
    _page_blocks,
    _painted,
    _prepare_rows,
)
from readablestem.pipeline.layout.rows import (
    _field_rows,
    _page_rows,
    raw_glyphs,
    take_form_fields,
)
from readablestem.pipeline.layout.shared import _Context, _Display, _PageBlocks, _Path, _Row
from readablestem.pipeline.layout.tables import _claim_tables, _table_regions
from readablestem.pipeline.step_facts import PageTrace

HEADING_LEVEL_TOLERANCE = 0.05  # heading sizes within 5 % of each other share a level

# Page-type reasons for ink on a page: a page-filling drawing there is never a figure for
# the model (it may be a page of notes). When the ink was not confirmed (rejected or not
# analysed) the safety net keeps the page image instead; on a typed page with
# handwriting (mixed_ink) the handwriting is cut out already and the rest is left out.
INK_REASONS = frozenset({"ink_rejected", "ink_not_analysed", "ink_some", "ink_writing"})

# The PDF's own tags call this line a heading, "tagged heading h2" (`pipeline.tagged`).
REASON_TAGGED = "tagged heading h"

# A heading read from an image of a page (ADR 0007): the level the page reader gave it.
REASON_IMAGE_HEADING = "image heading h"

_JUNK_TITLE = re.compile(
    r"^(?:untitled|document\s*\d*$|microsoft\s+(?:word|powerpoint)|powerpoint presentation"
    r"|slide\s*\d+$|(?:my\s+)?title$|no title$|pubtex output|(?:[a-z]:)?[\\/])"
    r"|\.(?:pdf|docx?|pptx?|tex|dvi|e?ps|indd|odt|rtf|txt|html?|key)$"
    r"|\[\w+=[^\]]*\]",  # the options of a LaTeX command hyperref left in: "[scale=0.5]logo"
    re.IGNORECASE,
)


def analyze(
    pdf_bytes: bytes,
    *,
    pages: list[int] | None = None,
    max_pages: int | None = None,
    page_order: Any = None,
    image_pages: bool = False,
    reader_takes: reader_route.Takes | None = None,
    table_search_limited: bool = True,
    on_page: Callable[[int, int], None] | None = None,
) -> Layout:
    """Elements of the given 0-based pages (all by default), ids "p{page+1}-e{index}".

    `index` counts from 0 per page in reading order; an inline equation comes right after
    the paragraph that contains it. `Element.order` is the position in the whole document.
    Pages are analysed in ascending order (duplicates ignored). Raises `LayoutError`.

    The selected pages are first rendered once in a child process (see `_probe_pages`),
    and a second child reads each as the table detector will (`hunt_failures`): a page
    that kills it is not searched for tables by the detector at all;
    the document is opened for this call only and closed again, so analysis leaves no
    user content in this module (only `crop` caches documents).

    `page_order` (`pipeline.page_order.PageOrderHook`): an object with `on_rows(number,
    items)` and `applied(number, said)`. It is shown each page's lines, equations, figures and
    tables in the rules' order and may answer with its own blocks and order (`page._runs_by_
    answer`). None (the default) is layout's own rules alone.

    `image_pages` (the job's own choice, `ConversionOptions.image_pages`, not the deployment's
    `FEATURE_IMAGE_PAGES`, which only offers the box): the image page pass reads the pages kept
    with their typed text (`page_type.reads_image`) and what it reads replaces what layout read
    there, so a paragraph does not go on over a page break from or onto one of them
    (`_join_page_splits`): its words would be said by the element of the page next to it and
    again by the read page, or go with the replaced elements. Off, such a paragraph is joined,
    as the pass would not read it.
    A page the pass is asked to read and then leaves unread (its budget stopped it) keeps the
    paragraph cut at the break: whether the pass read a page is known only after layout.

    `reader_takes` (given when `FEATURE_PAGE_READER` is on): the page reader takes the pages
    `reader_route` decides on and `Takes` lets it read (R2 pages; R3 ones, routed only with
    `page_reader_typed_pages`; R1 ones only with `page_reader_scans`), and what it builds
    replaces what layout read there, so layout joins no paragraph from or onto one of them, as
    for an image page (`Layout.page_breaks`, for `pipeline.page_joins`). Which pages
    those are is decided here, before the join (`Layout.reader_routes`): the join runs on the
    page's own blocks, and the decision reads the elements the blocks make (which a paragraph's
    join does not change) and the safety net's reading of them. Off (None), nothing is decided
    here and the output is what it was before the rule existed.

    `table_search_limited` False (`TABLE_SEARCH_UNLIMITED`, evals and replays): the table
    search has no time limit (`tables.DetectorBudget`), and neither have the children that
    try the detector's reading (`access.hunt_failures`), so what it finds never depends on
    the machine.

    `on_page(done, total)`: told how many of the pages have had their table search, the pass
    that takes most of the time (`done` is below `total` throughout: the caller marks the
    layout finished). Called outside the page guard, so an exception from it (a cancelled
    job) stops the run.
    """
    with _LOCK:
        _quiet_mupdf()
        try:
            doc = _open(pdf_bytes)
            try:
                _check_content(lambda: content_budget.check_objects(doc))  # before the page tree
                selected = _select_pages(doc.page_count, pages, max_pages)
                _check_content(lambda: content_budget.check(doc, selected))
                unrendered = probe_failures(pdf_bytes, _digest(pdf_bytes), selected)
                for number, error in unrendered.items():  # the page and the code, no content
                    log.warning("layout could not draw page %d: %s", number + 1, error.code)
                document = _Document(
                    image_pages=image_pages,
                    reader_takes=reader_takes,
                    detector=tables.DetectorBudget(None if table_search_limited else math.inf),
                    trace=PageTrace(),
                )
                if _searches_tables(document):
                    document.detector_sources = hunt_failures(
                        pdf_bytes,
                        _digest(pdf_bytes),
                        [n for n in selected if n not in unrendered],
                        limited=table_search_limited,
                    )
                try:
                    return _analyze_document(
                        doc, selected, document, on_page, unrendered, page_order
                    )
                except _STOPS:
                    raise
                except Exception as exc:
                    # The page reader needs none of it: the pages it can read are still its pages.
                    bare = _bare_layout(doc, selected, unrendered, reader_takes)
                    if bare is None:
                        raise
                    log.warning("layout failed on the document: %s", type(exc).__name__)
                    return bare
            except (RuntimeError, pymupdf.mupdf.FzErrorBase) as exc:  # damaged content
                raise unreadable(exc, "the PDF could not be parsed") from exc
            finally:
                doc.close()
        finally:
            pymupdf.TOOLS.reset_mupdf_warnings()  # the warning store quotes PDF content


def _searches_tables(document: _Document) -> bool:
    """Are tables looked for? Not when the page reader reads every typed page
    (`Takes.typed_pages`): it reads the tables itself, and nothing layout finds is kept."""
    return document.reader_takes is None or not document.reader_takes.typed_pages


def _bare_layout(
    doc: pymupdf.Document,
    selected: list[int],
    unrendered: dict[int, LayoutError],
    takes: reader_route.Takes | None,
) -> Layout | None:
    """The layout of a document whose analysis raised: every page a failed page, those with typed
    text routed to the page reader. None when the reader would take no page of it."""
    if takes is None:
        return None
    kept = {
        n: page_type.PAGE_NOT_RENDERED if n in unrendered else page_type.PAGE_READ_FAILED
        for n in selected
    }
    routes = _routes_of(doc, {}, kept, [], takes)
    if not any(takes.takes(route) for route in routes):
        return None
    return Layout(
        elements=[],
        page_count=doc.page_count,
        pages=list(selected),
        page_sizes=[_kept_page(doc, n, unrendered).size for n in selected],
        title=_meaningful_title(doc.metadata.get("title") if doc.metadata else None),
        lang=_document_lang(doc),
        kept_pages=kept,
        reader_routes=routes,
    )


def _routes_of(
    doc: pymupdf.Document,
    types: Mapping[int, page_type.PageTypeResult],
    kept: Mapping[int, str],
    elements: Sequence[Element],
    takes: reader_route.Takes,
) -> list[PageRoute]:
    """`reader_route.reader_routes`, told which failed pages hold typed text that can be read."""
    failed = [n for n, reason in kept.items() if reason == page_type.PAGE_READ_FAILED]
    return reader_route.reader_routes(
        types,
        kept,
        elements,
        typed_pages=takes.typed_pages,
        failed_typed={n for n in failed if takes.typed_pages and _has_typed_text(doc[n])},
    )


def _has_typed_text(page: pymupdf.Page) -> bool:
    """At least about a line of visible typed text (`page_type.TEXT_MIN`), on a page nothing else
    is known of."""
    blocks = glyph_boxes.read_text(page, "dict")["blocks"]
    spans = [s for b in blocks for line in b.get("lines", ()) for s in line["spans"]]
    shown = "".join(s["text"] for s in spans if not page_type.span_hidden(s))
    return len("".join(shown.split())) >= page_type.TEXT_MIN


def tagged_level(element: Element) -> int | None:
    """The heading level the PDF's tags gave this element, else the level of its bookmark
    (`outline.REASON_OUTLINE`), else the level the page reader gave a heading read from an
    image of a page (`REASON_IMAGE_HEADING`), or None. A tag wins over a bookmark."""
    for prefix in (REASON_TAGGED, outline.REASON_OUTLINE, REASON_IMAGE_HEADING):
        for reason in element.reasons:
            if reason.startswith(prefix) and reason[len(prefix) :].isdigit():
                return int(reason[len(prefix) :])
    return None


def page_read_level(element: Element) -> int | None:
    """The level the page reader gave this heading, when nothing in the PDF gives one."""
    stated = (REASON_TAGGED, outline.REASON_OUTLINE)
    if any(reason.startswith(stated) for reason in element.reasons):
        return None
    return tagged_level(element)


def heading_levels(elements: Sequence[Element]) -> dict[str, int]:
    """Raw outline level (1-6) per heading element id, before outline repair.

    Sizes of size-based headings are clustered (within `HEADING_LEVEL_TOLERANCE`), the
    largest cluster is level 1. Bold body-size and plain numbered headings sit one level
    below the smallest size cluster; among them, deeper section numbers ("2.3.1" under
    "2.3") go one level deeper per extra number. A heading the PDF's tags gave a level
    (`REASON_TAGGED`) has that level. Used by heading_step and for the title.
    """
    headings = [e for e in elements if e.kind == Kind.HEADING]
    # Sizes are judged per slide deck (`slides.DECK_REASON`; every heading of a file with no
    # deck is in the one group None): a deck's title is level 1 and the rest of its headings
    # are under it, whatever sizes another deck uses.
    group_of = {e.id: slides.deck_number(e.reasons) for e in headings}
    level_of: dict[tuple[int | None, float], int] = {}
    below: dict[int | None, int] = {}
    titled_decks: set[int | None] = set()
    # In a deck each page's largest heading is its slide's title, and every slide title is one
    # level whatever its size: a slide may set its title in 80 points and the next in 48.
    slide_title: dict[str, int] = {}
    for group in set(group_of.values()):
        in_group = [e for e in headings if group_of[e.id] == group]
        titled = any(slides.DECK_TITLE_REASON in e.reasons for e in in_group)
        if titled:
            titled_decks.add(group)
        sized_in = [
            e
            for e in in_group
            if REASON_LARGER_FONT in e.reasons and slides.DECK_TITLE_REASON not in e.reasons
        ]
        if group is not None:
            # Two headings of the page's largest size ("Pros" and "Cons", alike within the
            # tolerance that makes one level of two sizes) are both titles: peers stay one level.
            largest: dict[int, float] = {}
            for e in sized_in:
                largest[e.page] = max(largest.get(e.page, 0.0), round(e.font_size or 0.0, 1))
            slide_title.update(
                (e.id, int(titled) + 1)
                for e in sized_in
                if round(e.font_size or 0.0, 1)
                >= largest[e.page] * (1 - HEADING_LEVEL_TOLERANCE) - 0.05
            )
            sized_in = [e for e in sized_in if e.id not in slide_title]
        sized = sorted({round(e.font_size or 0.0, 1) for e in sized_in}, reverse=True)
        # the deck's title is level 1: the rest start at 2, under the slide titles when there are
        level, top = int(titled) + int(any(group_of[k] == group for k in slide_title)), None
        for size in sized:
            if top is None or size < top * (1 - HEADING_LEVEL_TOLERANCE) - 0.05:
                level, top = level + 1, size
            level_of[group, size] = level
        below[group] = level + 1
    depth = {e.id: _section_depth(e) for e in headings if REASON_LARGER_FONT not in e.reasons}
    shallowest = min((d for d in depth.values() if d), default=1)
    levels: dict[str, int] = {}
    for e in headings:
        group = group_of[e.id]
        if slides.DECK_TITLE_REASON in e.reasons:
            raw = 1
        elif e.id in slide_title:
            raw = slide_title[e.id]
        elif REASON_LARGER_FONT in e.reasons:
            raw = level_of[group, round(e.font_size or 0.0, 1)]
        elif REASON_ABSTRACT in e.reasons:
            raw = min(2, below[group])  # one level under the title, when there is one
        else:
            raw = below[group] + max(0, (depth[e.id] or shallowest) - shallowest)
        level = tagged_level(e)
        if (
            level
            and group in titled_decks
            and any(r.startswith(REASON_IMAGE_HEADING) for r in e.reasons)
        ):
            # The page reader numbers a slide's headings from its own title (1); under the
            # deck's title that title is a slide title, as a typed slide's is.
            level += 1
        levels[e.id] = max(1, min(6, level or outline.weak_level(e) or raw))
    section = None  # the level of the last heading that is not a letter of an index
    for e in sorted(headings, key=lambda e: e.order):
        if REASON_LETTER not in e.reasons and REASON_LETTERED not in e.reasons:
            section = levels[e.id]
        elif section is not None:
            levels[e.id] = min(6, section + 1)  # one level under the section it heads
    return levels


def _section_depth(element: Element) -> int | None:
    """Depth of a real section number ("2.3.1" -> 3); list-style "1." does not count."""
    number = section_number(element.text or "")
    return number[0] if number and not number[1] else None


def _meaningful_title(raw: str | None) -> str | None:
    """Metadata title unless it is empty, a file name or path, a tool default ("Untitled")
    or a line of LaTeX."""
    title = _clean(raw or "")
    if sum(c.isalpha() for c in title) < 3 or _JUNK_TITLE.search(title):
        return None
    return title[:MAX_HEADING_CHARS]


def _link_cuts(doc: pymupdf.Document, rows: dict[int, list[_Row]]) -> hyphens.LinkCuts:
    """The line breaks inside a printed address that the file's own links run across: two
    link annotations of one address on neighbouring lines of a page (hyperref writes one
    per line), as `hyphens.link_cut` reads them from the words under each. Link rectangles
    are read the way the text pass reads them (`text_pass._pdf_links`)."""
    cuts: set[tuple[str, str]] = set()
    for number, page_rows in rows.items():
        try:
            links = [
                link
                for link in page_links.links_of(doc[number])
                if link.get("kind") == pymupdf.LINK_URI
            ]
        except (RuntimeError, pymupdf.mupdf.FzErrorBase):
            continue
        by_uri: dict[str, list[pymupdf.Rect]] = {}
        for link in links:
            if link.get("from") is not None and link.get("uri"):
                by_uri.setdefault(link["uri"], []).append(link["from"])
        for uri, rects in by_uri.items():
            rects.sort(key=lambda r: (r.y0, r.x0))
            for above, below in pairwise(rects):
                if 0.5 * above.height < below.y0 - above.y0 < 2.5 * above.height:
                    first, second = (_text_in(page_rows, r) for r in (above, below))
                    if cut := hyphens.link_cut(uri, first, second):
                        cuts.add(cut)
    return frozenset(cuts)


def _text_in(rows: list[_Row], rect: pymupdf.Rect) -> str:
    """The characters of `rows` whose centres are in `rect`, in reading order."""
    found = [
        c
        for row in rows
        for c in row.chars
        if not c.blank
        and rect.x0 <= (c.x0 + c.x1) / 2 <= rect.x1
        and rect.y0 <= (c.y0 + c.y1) / 2 <= rect.y1
    ]
    return "".join(c.c for c in sorted(found, key=lambda c: (round(c.baseline), c.x0)))


def _read_page(
    page: pymupdf.Page, document: _Document, producer: str
) -> tuple[list[_Row], list[_Path], page_type.PageTypeResult]:
    """The page's rows and paths, and its page type, from one text extraction and one
    drawings list (`pipeline.page_type` reads the same two). A page saved sideways with no
    /Rotate is turned first (`page_type.turn_page`): its rows are horizontal and every later
    step, here and in the readers that open the file again, sees the display frame."""
    turn = page_type.turn_page(page)
    fields = take_form_fields(page)  # before any read: what a field draws is not the page's
    raw, total = raw_glyphs(page)
    ledger = document.ledger(page.number or 0)
    ledger.total = total
    drawn = page_type.page_drawings(page)
    strokes = glyph_strokes.strokes(page, raw)
    # What a reviewer's annotations paint (an icon, a caret, a highlight) is not the page's art:
    # figures and handwriting are read without it. The hidden-text check is given the whole list
    # (`covers`): an annotation can be drawn over words to hide them.
    drawings = [*page_type.without_annotation_art(page, drawn), *strokes]
    covers = [*drawn, *strokes] if len(drawings) != len(drawn) + len(strokes) else None
    images = page_type.image_boxes(page)
    if page_type.too_complex(drawings):  # PAGE_MAX_PATHS: no path is read (`kept_reason`)
        kind = page_type.classify(
            page, raw, drawings, budget=document.ink, producer=producer, images=images,
            covers=covers,
        )  # fmt: skip
        kind.turn = turn
        rows = _page_rows(page, raw, kind.text.covered, ledger)
        return rows + _field_rows(fields, rows), [], kind
    seen = page_type.paint_visibility(drawings, images[0])  # once: the page type reads it too
    kind = page_type.classify(
        page, raw, drawings, budget=document.ink, producer=producer, images=images, seen=seen,
        covers=covers,
    )  # fmt: skip
    kind.turn = turn
    rows = _page_rows(page, raw, kind.text.covered, ledger)
    colours = _text_colours(rows)
    paths = _page_paths(page, drawings, seen, colours)
    return rows + _field_rows(fields, rows), paths, kind


def _analyze_document(
    doc: pymupdf.Document,
    selected: list[int],
    document: _Document,
    on_page: Callable[[int, int], None] | None = None,
    unrendered: dict[int, LayoutError] | None = None,
    page_order: Any = None,
) -> Layout:
    frags: dict[int, list[_Row]] = {}
    paths: dict[int, list[_Path]] = {}
    pen: dict[int, list[_Path]] = {}  # a mixed_ink page's pen drawings, held back from `paths`
    types: dict[int, page_type.PageTypeResult] = {}
    producer = page_type.producer_hint(doc)
    document.tex_made = producer == "tex"
    guard = _PageGuard()
    guard.pages = list(selected)
    # Pages the probe could not draw (`access.probe_failures`) are failed pages from the start:
    # no step reads them, and they are kept (`keep_failed`) with a reason of their own.
    unrendered = unrendered or {}
    guard.failed.update(unrendered)

    def forget() -> None:
        # A page that failed in a step is not in the later ones: whatever the steps before
        # stored for it goes (`prepared`, `found` and `types` are indexed by page, and the
        # document-wide steps after this one read every page in them).
        for number in guard.failed:
            for stored in (frags, paths, types, found, prepared):
                stored.pop(number, None)

    def keep_failed() -> None:
        for number in guard.failed:
            if number in selected:  # a failed reference page of the margin filter is not one
                kept[number] = (
                    page_type.PAGE_NOT_RENDERED
                    if number in unrendered
                    else page_type.PAGE_READ_FAILED
                )

    found: dict[int, list[tables.PageTable]] = {}
    prepared: dict[int, tuple[list[_Row], regions.RegionTree, list[_Row]]] = {}
    for number in guard.live(selected):
        with guard(number):
            lap = document.trace.lap(number)
            rows, drawn, kind = _read_page(doc[number], document, producer)
            lap("read")
            if _kept_whole(kind):
                # Nothing but the header and footer bands of its paths is read again (by the
                # margin filter, before this page is dropped): a page of tens of thousands of
                # strokes must not stay in memory as objects.
                height = doc[number].rect.height
                drawn = [p for p in drawn if box_zone(p.bbox, height, MARGIN_PLACE_BAND)]
            frags[number], paths[number], types[number] = rows, drawn, kind
    guard.settle()
    deck = _read_deck(doc, guard.live(selected), frags, types, paths, guard)
    forget()
    guard.settle()
    document.slide_deck = deck is not None
    if deck is not None and deck.dropped:
        # An earlier step of a frame has nothing the frame's last page lacks: it is not read
        # again, so it costs no crop, no model call and no line of the output.
        for number in deck.dropped:
            frags.pop(number), paths.pop(number), types.pop(number)
            if number in document.glyphs:  # on the page's record, as left out, not missing
                step = document.glyphs[number]
                step.drop("deck_step", range(step.total))  # hidden and covered keep theirs
        selected = [n for n in selected if n not in deck.dropped]
        guard.pages = list(selected)
    # Pages that failed are not neighbours either (`_reference_pages`): they would be read
    # again as a reference page.
    skip = {*(deck.dropped if deck else ()), *guard.failed}
    margins = _margin_filter(
        doc, guard.live(selected), frags, paths, skip, guard, document=document
    )
    forget()
    guard.settle()
    # Handwritten and scanned pages are kept as their page image: nothing on them is read
    # (there is no handwriting or scan conversion). On a typed page with handwriting on
    # it, the ink stays out of the figures; each region of it is cut out instead. A page kept
    # as an image that has some visible typed text and nothing hidden (a title slide on a
    # photo, a page of notes not analysed in time under its typed title, a watermark over a
    # photographed page) keeps that text; nothing drawn on it goes to the figure model. The
    # image page pass, when it reads such a page, replaces that text.
    kept: dict[int, str] = {}
    text_kept: set[int] = set()
    for number in guard.live(selected):
        with guard(number):
            # A thin text layer over a page-sized picture makes the picture the page's content
            # (`page_type.TEXT_NOT_COVERING`) unless the picture is the template's background
            # or one plain colour: a title slide on a repeated background is typed.
            result = types[number]
            if (
                page_type.TEXT_NOT_COVERING in result.reasons
                and result.kind in ("scan_no_text", "scan_ocr")
                and not _page_picture(doc[number], margins)
            ):
                result = types[number] = page_type.without_picture(result)
            if (reason := page_type.kept_reason(result)) is not None:
                kept[number] = reason
                if page_type.keeps_text(result):
                    text_kept.add(number)
    forget()
    for number in guard.failed:  # (`keep_failed` sets the reason for these, later)
        kept.pop(number, None)
        text_kept.discard(number)
    guard.on_purpose = {n for n in kept if n not in text_kept}
    guard.settle()
    not_searched: list[int] = []  # pages whose detector search was not made (a limit)
    not_made: list[int] = []  # pages whose detector search could not be made
    search = _searches_tables(document)
    searched = guard.live(selected)
    for done, number in enumerate(searched):
        if on_page is not None:
            on_page(done, len(searched))
        with guard(number):
            if number in kept and number not in text_kept:
                frags[number], paths[number], found[number] = [], [], []
                continue
            if number in text_kept:
                paths[number] = []
            if types[number].kind == "mixed_ink":
                ink = types[number].ink.ink_drawings
                pen[number] = [p for p in paths[number] if p.source in ink]
                paths[number] = [p for p in paths[number] if p.source not in ink]
            # A page kept as its image beside its text reads no drawings (no rules to judge a
            # grid by), and the detector is the slowest step on the pen-stroke pages these are.
            # `previous` is the page before's tables, unless that page failed: a page that is
            # now a picture takes no row the break split.
            unclaimed = frags[number]
            cut: dict[int, _Row] = {}  # a line a table took part of -> what it took
            refused_before = document.detector.refused
            not_made_before = document.detector.not_made
            lap = document.trace.lap(number)
            found[number] = (
                []
                if number in text_kept or not search
                else _claim_tables(
                    doc[number],
                    number,
                    frags,
                    paths,
                    found.get(number - 1) if guard.ok(number - 1) else None,
                    document=document,
                    taken=cut,
                    accept=partial(
                        _accepted,
                        doc[number],
                        frags=frags[number],
                        paths=paths[number],
                        margins=margins,
                        document=document,
                    ),
                )
            )
            lap("tables")
            if document.detector.refused > refused_before:
                not_searched.append(number)
            elif document.detector.not_made > not_made_before:
                not_made.append(number)
            taken_rows = [cut.get(id(f), f) for f in unclaimed]
            prepared[number] = _prepare_rows(
                doc[number],
                frags[number],
                margins,
                paths[number],
                tables=_table_regions(found[number], taken_rows),
                document=document,
            )
            # Axes with tick labels, an axis title or a curve from their corner are a plot's:
            # the rows the header and footer rules dropped count (tick labels in the bands).
            # Rulers with no labels whose ticks are an answer field's cells are not rulers.
            lap("rows")
            page_rows = [*prepared[number][0], *prepared[number][2]]
            _answer_fields(paths[number], page_rows)
            _mark_plots(paths[number], page_rows)
            lap("figures")
    forget()
    guard.settle()
    ctx = _body_and_pitch({n: rows for n, (rows, _, _) in prepared.items()})
    ctx.notes = named_links.read(doc, [n for n in selected if n not in unrendered]) or None
    # The rows left out as furniture spell the document's words too: the subject in the stamp
    # up the side of a paper ("physics.ed-ph") is how a reference of the paper writes it.
    document.compounds, document.whole_words = hyphens.document_spellings(
        row.text for rows, _, dropped in prepared.values() for row in (*rows, *dropped)
    )
    document.link_cuts = _link_cuts(
        doc, {n: [*rows, *dropped] for n, (rows, _, dropped) in prepared.items()}
    )
    _list_markers({n: rows for n, (rows, _, _) in prepared.items()}, paths, ctx, guard)
    _letter_rows({n: rows for n, (rows, _, _) in prepared.items()}, ctx)
    forget()
    guard.settle()
    label_keys = _label_keys(
        doc, list(prepared), prepared, paths, ctx, margins, guard, document=document
    )
    forget()
    guard.settle()
    pages: list[_PageBlocks] = []
    for n in selected:
        read: _PageBlocks | None = None
        if guard.ok(n) and (n not in kept or n in text_kept):
            with guard(n):
                read = _page_blocks(
                    doc[n],
                    n,
                    prepared[n][0],
                    prepared[n][1],
                    ctx,
                    paths[n],
                    margins,
                    found[n],
                    page_type.ink_regions(types[n]),
                    page_sized=not INK_REASONS & set(types[n].reasons),
                    little_text=types[n].text.visible_chars < page_type.TEXT_MIN,
                    strokes=_light_ink(types[n]),
                    dropped=prepared[n][2],
                    ink_sources=types[n].ink.ink_drawings,
                    pen_paths=pen.get(n, ()),
                    mixed_ink=types[n].kind == "mixed_ink",
                    label_keys=label_keys,
                    covers=_covered_points(doc[n], types[n]),
                    page_order=page_order,
                    document=document,
                )
        pages.append(read if read is not None else _kept_page(doc, n, unrendered))
    forget()
    keep_failed()
    guard.settle()
    _glossary_entries(pages, document=document)
    _lead_entries(pages, document=document)
    _settle_bold_letters(pages)
    _mark_run_in_labels(pages, ctx)
    # Pages whose content something else reads in place of what layout read there: layout joins no
    # paragraph onto them or from them (`pipeline.page_joins` does, once they are read). The image
    # page pass's (a page kept with its typed text), and the page reader's, decided here, now, from
    # the elements the pages would make
    # (the join does not change which equations, figures and handwriting a page has).
    apart = {n for n in text_kept if document.image_pages and page_type.reads_image(types[n])}
    reader_routes: list[PageRoute] | None = None
    if document.reader_takes is not None:
        # A fault in the decision never fails the conversion: with every typed page the reader's,
        # it still gets them (`_bare_layout`); without, every page is left to today's path (an
        # empty list, not None: None makes `run.py` decide again after the join).
        try:
            reader_routes = _reader_routes(
                doc, pages, ctx, document, kept, types, paths, margins, guard, set(selected)
            )
        except Exception as exc:
            if document.reader_takes.typed_pages:
                raise
            log.warning("page reader routing failed: %s", type(exc).__name__)
            reader_routes = []
        apart |= {r.page for r in reader_routes if document.reader_takes.takes(r)}
    left_open = _join_page_splits(pages, ctx, apart)
    block_ids: dict[int, str] = {}
    elements = outline.apply(
        _to_elements(pages, ctx, block_ids, guard, document=document), outline.read(doc), selected
    )
    keep_failed()
    guard.settle()
    # A page whose blocks could not be written as elements is its picture, as the others
    # that failed (the notices below read only the pages that stay).
    pages = [p if guard.ok(p.number) else _kept_page(doc, p.number, unrendered) for p in pages]
    footnote_marks: dict[str, _FootnoteMark] = {}
    notices = _layout_notices(pages, ctx, block_ids, footnote_marks)
    elements = _contents_links(_footnote_links(elements, footnote_marks))
    # The safety net (independent of the page types; docs/layout.md "The safety net"): a
    # page keeps its page image, with a decision, when something painted on it was read
    # into nothing. The elements read from it stay.
    _safety_net(doc, pages, elements, kept, types, paths, margins, guard)
    keep_failed()  # these keep the elements read from them, with the picture beside them
    guard.settle()
    if deck is not None:
        before = elements
        elements = slides.finish(
            elements, deck, {p.number: p.size for p in pages}, (REASON_LARGER_FONT,)
        )
        stays = {e.id for e in elements}
        for gone in before:  # the deck's own furniture, with its inline equations
            if gone.id not in stays:
                for page, first, stop in gone.owned_glyphs:
                    document.ledger(page).drop("deck_furniture", range(first, stop))
    # None leaves the title to the headings as they are written (`assemble.title_plan`).
    title = _meaningful_title(doc.metadata.get("title") if doc.metadata else None)
    # (a failed page is its picture, not a search stop)
    not_searched = guard.live(not_searched)
    not_made = guard.live(not_made)
    ownership.settle(document.glyphs, elements)
    with_elements = {e.page for e in elements}
    unread = {
        n: "page_failed" if n in guard.failed else "page_kept"
        for n in document.glyphs
        if n in guard.failed or (n in kept and n not in text_kept and n not in with_elements)
    }
    ownership.close(document.glyphs, elements, unread)
    return Layout(
        elements=elements,
        page_count=doc.page_count,
        pages=list(selected),
        page_sizes=[p.size for p in pages],
        title=title,
        lang=_document_lang(doc),
        notices=(
            notices
            + _hidden_text_notices(types, kept)
            + _ink_notices(types, kept)
            + _turned_notices(types)
            + _actualtext_notices(doc, types, kept)
            + _not_searched_notices(
                sorted(
                    {*not_searched, *not_made}
                    & {e.page for e in elements if e.kind is not Kind.FIGURE}
                )
            )
        ),
        page_types=types,
        kept_pages=dict(sorted(kept.items())),
        reader_routes=reader_routes,
        page_breaks={
            page: PageBreak(
                page=page,
                tail=_middle(last.rows[-1].bbox if last.rows else last.bbox),
                tail_id=block_ids.get(id(last), ""),
                head_id=block_ids.get(id(first), ""),
                goes_on=goes_on,
                unmarked=last.marker is not None and first.marker is None,
            )
            for page, last, first, goes_on in left_open
        },
        line_break=partial(
            _line_break,
            document=_Document(  # (only what the join of two lines reads)
                compounds=document.compounds,
                whole_words=document.whole_words,
                link_cuts=document.link_cuts,
            ),
        ),
        tables_not_searched=not_searched,
        page_steps=document.trace.facts(),
        deck_pages=dict(deck.numbers) if deck is not None else {},
        # (a page the margin filter read as a reference is no page read; a deck's earlier step
        # is no page read either, but its glyphs are on the record, as left out)
        glyphs={
            n: led
            for n, led in sorted(document.glyphs.items())
            if n in selected or (deck is not None and n in deck.dropped)
        },
    )


def _middle(box: BBox) -> tuple[float, float]:
    return (box[0] + box[2]) / 2, (box[1] + box[3]) / 2


def _safety_net(
    doc: pymupdf.Document,
    pages: Sequence[_PageBlocks],
    elements: Sequence[Element],
    kept: dict[int, str],
    types: dict[int, page_type.PageTypeResult],
    paths: dict[int, list[_Path]],
    margins: Any,
    guard: _PageGuard,
) -> None:
    """The safety net (docs/layout.md "The safety net"): a page not kept keeps its page image,
    with the reason `UNREAD_PAGE` added to `kept`, when something painted on it was read into
    nothing. `elements` are what the pages' blocks made (a later part of a paragraph joined over
    a page break counts at its own page, `_Block.joined`)."""
    boxes: dict[int, list[BBox]] = {}
    for e in elements:
        boxes.setdefault(e.page, []).append(e.bbox)
    for page in pages:  # the later part of a paragraph joined over a page break is read
        boxes.setdefault(page.number, []).extend(b.bbox for b in page.blocks if b.joined)
    for page in pages:
        n = page.number
        if n in kept:
            continue
        with guard(n):
            if n not in boxes:
                unread = _painted(doc[n], paths[n], margins=margins)
            else:
                left_out = bool(page.left_out) and types[n].kind != "mixed_ink"
                unread = left_out or page.unread or _unread_ink(types[n], boxes[n], page.size)
            # A picture covering the page under its typed text (a scan with a stamp, a slide
            # on a full-bleed photo, ink drawn on a transparent overlay): never a figure, and
            # not to be dropped as a background unless it is one.
            if unread or _page_picture(doc[n], margins):
                kept[n] = page_type.UNREAD_PAGE


def _reader_routes(
    doc: pymupdf.Document,
    pages: Sequence[_PageBlocks],
    ctx: _Context,
    document: _Document,
    kept: Mapping[int, str],
    types: dict[int, page_type.PageTypeResult],
    paths: dict[int, list[_Path]],
    margins: Any,
    guard: _PageGuard,
    selected: set[int],
) -> list[PageRoute]:
    """The pages the page reader takes (`reader_route.reader_routes`), decided before the
    paragraphs are joined over page breaks.

    The decision reads the page types, the reasons pages are kept for (the safety net's and a
    failed page's included) and the equations, figures and handwriting regions the page's
    elements show. Those do not depend on the join (an inline equation of a later part keeps its
    own page, `_whole_pieces`; the net counts a joined part's box), so they are read from the
    elements the blocks make with nothing joined yet, written once to be looked at and let go.
    A page whose elements cannot be written is a failed page, as in the real pass."""
    scratch = replace(document, trace=PageTrace(enabled=False))
    elements = _to_elements(list(pages), ctx, {}, guard, document=scratch)
    decided: dict[int, str] = dict(kept)
    for number in guard.failed:  # (`keep_failed`, which runs once the real elements are made)
        if number in selected:
            decided.setdefault(number, page_type.PAGE_READ_FAILED)
    # (a failed page's size is on it already: a page MuPDF cannot build is not built here)
    live = [p if guard.ok(p.number) else _PageBlocks(p.number, p.size, []) for p in pages]
    _safety_net(doc, live, elements, decided, types, paths, margins, guard)
    return _routes_of(
        doc,
        {n: t for n, t in types.items() if n in selected},
        decided,
        elements,
        document.reader_takes or reader_route.Takes(),
    )


def _read_deck(
    doc: pymupdf.Document,
    selected: list[int],
    frags: dict[int, list[_Row]],
    types: dict[int, page_type.PageTypeResult],
    paths: dict[int, list[_Path]],
    guard: _PageGuard,
) -> slides.Deck | None:
    """The slide deck the selected pages make up (`slides.detect`), or None. A page kept whole
    as its image is shown to it with no text, so it is never taken for an earlier step. A
    page whose view raises (`guard`) is left out of the deck, as a page that was not selected."""
    views: list[slides.PageView] = []
    for number in selected:
        with guard(number):
            page = doc[number]
            whole = _kept_whole(types[number])
            rows = (
                []
                if whole
                else [
                    slides.RowView(r.clean, r.bbox, r.size, r.vertical)
                    for r in frags[number]
                    if r.clean.strip()
                ]
            )
            rect = page.rect
            views.append(
                slides.PageView(
                    number,
                    rect.width,
                    rect.height,
                    page_labels.pdf_label(page),
                    rows,
                    slides.LazyMarks(partial(_marks_of, doc, number, paths.get(number, []), guard)),
                    kept_whole=whole,
                )
            )
    creator = doc.metadata.get("creator") if doc.metadata else None
    deck = slides.detect(creator, views)
    if any(not guard.ok(v.number) for v in views):
        # A page whose marks raised, when `detect` asked for them, is left out of the deck as a
        # page whose view raised (its marks were read with the view before).
        deck = slides.detect(creator, [v for v in views if guard.ok(v.number)])
    return deck


def _marks_of(
    doc: pymupdf.Document, number: int, paths: list[_Path], guard: _PageGuard
) -> list[slides.Mark]:
    """The page's slide marks, read when `detect` first needs them (`slides.LazyMarks`); none
    when they cannot be read (`guard` has the page then, and `_read_deck` runs `detect` again
    without it). The page is opened here, so a long file's pages are not all held open while
    its views wait."""
    marks: list[slides.Mark] = []
    with guard(number):
        page = doc[number]
        marks = _slide_marks(page, paths, page.rect.height)
    return marks


def _slide_marks(page: pymupdf.Page, paths: list[_Path], height: float) -> list[slides.Mark]:
    """Every raster image on the slide (by a digest of its pixels) and every vector drawing
    on the page (by its colours and the shape of its path, `_drawing_key`), for the test that
    a step's pictures are all on the frame's last page. Drawings near the top and bottom edges
    count too (a figure can sit there); only a theme's thin progress bar is left out, since it
    grows on every page and would make every step differ."""
    marks: list[slides.Mark] = []
    display = _Display.of(page)
    for info in _image_infos(page, hashes=True):
        if info["bbox"][2] - info["bbox"][0] <= 0 or info["bbox"][3] - info["bbox"][1] <= 0:
            continue  # an image with no area shows nothing (an overlay's hidden item)
        digest = info.get("digest")
        key = (
            digest.hex()
            if isinstance(digest, bytes)
            else f"{info.get('width')}x{info.get('height')}"
        )
        marks.append(slides.Mark("image", key, display.box(info["bbox"])))
    drawings = page_type.without_annotation_art(page, page.get_cdrawings()) if paths else []
    width = page.rect.width
    for path in paths:
        centre = (path.bbox[1] + path.bbox[3]) / 2
        in_body = 0.2 * height <= centre <= (1 - NUMBER_BODY_BAND) * height
        thin_bar = path.bbox[3] - path.bbox[1] <= PROGRESS_BAR_PT and (
            path.bbox[2] - path.bbox[0] >= 0.25 * width
        )
        if not in_body and thin_bar:
            continue  # a theme's progress bar grows on every page, steps included
        marks.append(slides.Mark("drawing", _drawing_key(path, drawings), path.bbox))
    return marks


NUMBER_BODY_BAND = 0.12  # the footline's share of a slide (bare slide numbers live there)
PROGRESS_BAR_PT = 4.0  # a headline or footline bar at most this tall is furniture


def _drawing_key(path: _Path, drawings: list[dict[str, Any]]) -> str:
    """What a drawing looks like, for "is this drawing also on the last page": its stroke and
    fill colours and the shape of its path (every point, to the point), so two different
    drawings in the same box never pass as one. Falls back to the path's summary when the
    raw drawing is not known (`source` -1)."""
    summary = f"{path.kind}{int(path.curved)}{int(path.filled)}"
    if not 0 <= path.source < len(drawings):
        return summary + "".join(f"{round(c, 2)}" for c in path.colour)
    raw = drawings[path.source]
    parts = [summary, repr(raw.get("fill")), repr(raw.get("color")), repr(raw.get("width"))]
    for item in raw.get("items", ()):
        parts.append(str(item[0]))
        for value in item[1:]:
            if isinstance(value, (tuple, list)):
                parts.append(",".join(f"{round(float(v))}" for v in _flat(value)))
    return hashlib.sha256("|".join(parts).encode()).hexdigest()[:16]


def _flat(value: Any) -> list[float]:
    """The numbers of a drawing item's point, rect or quad, in order."""
    if isinstance(value, (int, float)):
        return [float(value)]
    out: list[float] = []
    for part in value:
        out.extend(_flat(part))
    return out


def _kept_whole(kind: page_type.PageTypeResult) -> bool:
    """The page is kept as its page image and nothing on it is read (a kept page that has
    visible typed text keeps that text, `text_kept` in `_analyze_document`)."""
    return page_type.kept_reason(kind) is not None and not page_type.keeps_text(kind)


def _kept_page(
    doc: pymupdf.Document, number: int, unrendered: dict[int, LayoutError]
) -> _PageBlocks:
    """A page kept as its page image: no blocks. A page the probe could not draw is not
    loaded: its size comes from the page tree (`_unloaded_size`)."""
    if number in unrendered:
        return _PageBlocks(number, _unloaded_size(doc, number), [])
    page = doc[number]
    return _PageBlocks(number, (round(page.rect.width, 2), round(page.rect.height, 2)), [])


def _unloaded_size(doc: pymupdf.Document, number: int) -> tuple[float, float]:
    """(width, height) in points of a page, as `Page.rect` gives it, read from the page
    tree the way MuPDF reads it: the MediaBox cut to the CropBox, both and Rotate inherited
    from the pages above the page, scaled by the page's own UserUnit (not inherited; 0 or
    less is read as 1, where MuPDF makes the page empty) and turned by Rotate to the nearest
    quarter turn. US Letter where the MediaBox is missing
    (the CropBox is then not read) or empty, and where the cut leaves nothing. MuPDF does not
    build the page for this, so a page that kills or hangs it when it is built is not built.
    A page turned upright when read (`page_type.turn_page`) is not turned here. US Letter if
    the tree cannot be read."""
    with contextlib.suppress(Exception):  # a page tree MuPDF cannot read: not worth failing for
        xref = doc.page_xref(number)
        box = _tree_box(doc, xref, "MediaBox")
        crop = _tree_box(doc, xref, "CropBox")
        if box and crop:
            box = (
                max(box[0], crop[0]),
                max(box[1], crop[1]),
                min(box[2], crop[2]),
                min(box[3], crop[3]),
            )
        if not box or box[0] >= box[2] or box[1] >= box[3]:
            box = (0.0, 0.0, 612.0, 792.0)
        kind, unit = doc.xref_get_key(xref, "UserUnit")
        if kind == "xref":
            unit = doc.xref_object(int(unit.split()[0])).strip()
        scale = float(unit) if unit not in ("null", "") and float(unit) > 0 else 1.0
        width, height = (box[2] - box[0]) * scale, (box[3] - box[1]) * scale
        kind, turn = _tree_value(doc, xref, "Rotate")
        if kind == "int" and (int(turn) + 45) // 90 % 2:
            width, height = height, width
        if width > 0 and height > 0:
            return round(width, 2), round(height, 2)
    return 612.0, 792.0


def _tree_value(doc: pymupdf.Document, xref: int, key: str) -> tuple[str, str]:
    """A page's value for `key`, or the nearest one on the Pages nodes above it (the depth
    of any real page tree; a cycle stops there). An indirect value is read through."""
    for _ in range(32):
        kind, value = doc.xref_get_key(xref, key)
        if kind == "xref":
            value = " ".join(doc.xref_object(int(value.split()[0])).split())
            kind = "array" if value.startswith("[") else "int"
        if kind != "null":
            return kind, value
        kind, value = doc.xref_get_key(xref, "Parent")
        if kind != "xref":
            break
        xref = int(value.split()[0])
    return "null", ""


_INDIRECT = re.compile(r"(\d+) \d+ R")


def _tree_box(
    doc: pymupdf.Document, xref: int, key: str
) -> tuple[float, float, float, float] | None:
    """A box of the page tree as (x0, y0, x1, y1) with its corners in order (it may be
    empty); None if it is missing. An array that is not four numbers is an empty box; a number
    given as an object of its own ("12 0 R") is read through."""
    kind, value = _tree_value(doc, xref, key)
    if kind != "array":
        return None
    value = _INDIRECT.sub(lambda m: doc.xref_object(int(m[1])).strip(), value)
    try:
        x0, y0, x1, y1 = (float(n) for n in value.strip("[]").split())
    except ValueError:
        return 0.0, 0.0, 0.0, 0.0
    return min(x0, x1), min(y0, y1), max(x0, x1), max(y0, y1)


def _unread_ink(
    kind: page_type.PageTypeResult, boxes: list[BBox], size: tuple[float, float]
) -> bool:
    """INK_MIXED_STROKES or more of the page's handwriting-like strokes (the page type's
    ink analysis, clean or rejected) lie outside every element read from the page and
    outside the header and footer bands: writing layout made nothing of (a figure, a
    table and a cut-out handwriting region each hold their own)."""
    if len(kind.ink.stroke_boxes) < page_type.INK_MIXED_STROKES:
        return False
    return len(_loose_strokes(kind.ink.stroke_boxes, boxes, size, margins=False)) >= (
        page_type.INK_MIXED_STROKES
    )


def _light_ink(kind: page_type.PageTypeResult) -> list[BBox]:
    """The pen strokes of a typed page (a line of visible text or more) too light to make
    it mixed_ink, clean or not (two pen widths in one note fail the clean test): the
    strokes `_page_blocks` cuts out when no figure holds them. None for other pages
    (mixed_ink cuts out all its strokes; a page with less text has the safety net,
    `_painted`)."""
    if kind.kind == "mixed_ink" or kind.text.visible_chars < page_type.TEXT_MIN:
        return []
    if INK_REASONS & set(kind.reasons):
        return []  # rejected or not analysed: the safety net's (`_unread_ink`, `left_out`)
    return kind.ink.stroke_boxes


def _page_picture(page: pymupdf.Page, margins: _MarginFilter) -> bool:
    """A picture covers the page (FULL_PAGE_FRACTION of it) and shows something: it is not
    plain (`_plain_image`: one colour, a smooth gradient, nothing seen) and not the
    template's background repeated on the document's pages (`_MarginFilter.backgrounds`).
    Such a picture is never a figure (`_raster_figures`), so the page keeps its image:
    a scan with 40 or more visible characters (a stamp, a header) and no hidden layer, a
    slide on a full-bleed photo, a typed page under a transparent picture of hand marks."""
    for xref in _page_pictures(page):
        if xref and (xref in margins.backgrounds or _plain_image(page.parent, xref)):
            continue
        return True
    return False

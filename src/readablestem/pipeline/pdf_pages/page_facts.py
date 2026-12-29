"""What the converter needs to know of a PDF before its pages are read from their pictures: what
each page is, which pages stay pictures, their sizes, which pages the page reader takes, the file's
title and language, the notices the file itself gives, the steps of a slide left out and how its
lines are joined. No model is asked, and nothing here says what a page holds: the page reader does.

`read` opens the file once and takes each page's facts in one visit (`_read_page`).
"""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from functools import partial

import pymupdf

from readablestem.core import content_budget
from readablestem.core.types import BBox, Notice, PageRoute, PageStageFact
from readablestem.pipeline import glyph_boxes, hyphens, page_type, reader_route
from readablestem.pipeline.pdf_pages.access import (
    _LOCK,
    _check_content,
    _digest,
    _document_lang,
    _open,
    _quiet_mupdf,
    _select_pages,
    probe_failures,
    unreadable,
)
from readablestem.pipeline.pdf_pages.context import _STOPS, _Document, _PageGuard, log
from readablestem.pipeline.pdf_pages.drawings import MIN_IMAGE_PT
from readablestem.pipeline.pdf_pages.figures import _image_xrefs, _page_furniture
from readablestem.pipeline.pdf_pages.furniture import (
    MARGIN_PLACE_BAND,
    _page_pictures,
    box_zone,
    is_page_digits,
)
from readablestem.pipeline.pdf_pages.line_joins import _line_break
from readablestem.pipeline.pdf_pages.notices import (
    _actualtext_notices,
    _hidden_text_notices,
    _ink_notices,
    _turned_notices,
)
from readablestem.pipeline.pdf_pages.page_visit import (
    INK_REASONS,
    _kept_whole,
    _link_cuts,
    _meaningful_title,
    _page_picture,
    _read_deck,
    _read_page,
    _unloaded_size,
)
from readablestem.pipeline.pdf_pages.shared import _Display, _Path, _Row

_DIGITS = re.compile(r"\d+")


@dataclass
class DocumentFacts:
    page_count: int  # pages in the file
    pages: list[int]  # 0-based pages converted: those asked for, without the slide steps left out
    page_sizes: list[tuple[float, float]]  # one for each of `pages`, upright, in points
    title: str | None  # the file's own, when it says something
    lang: str
    page_types: dict[int, page_type.PageTypeResult]  # (none for a page that could not be read)
    # Pages that are their picture unless the page reader builds them, with the reason.
    kept_pages: dict[int, str]
    # The pages with something on them, and why the page reader takes each (`reader_route`).
    routes: list[PageRoute]
    notices: list[Notice]
    deck_pages: dict[int, int]  # page -> its deck's number (`slides.Deck.numbers`)
    # How two lines of this document are joined: a hyphen at the end of the first, a cut address.
    line_break: Callable[[str, str], tuple[str, str]]
    page_steps: list[PageStageFact] = field(default_factory=list)


def read(
    pdf_bytes: bytes,
    *,
    pages: list[int] | None = None,
    max_pages: int | None = None,
    on_page: Callable[[int, int], None] | None = None,
) -> DocumentFacts:
    """The facts of the given 0-based pages (all by default; duplicates ignored). Raises
    `PdfRefused` for a file that cannot be read or is over a limit.

    The pages are first drawn once in a child process (`access.probe_failures`): one that kills it
    is never opened here, and is a page not drawn (`page_type.PAGE_NOT_RENDERED`). A page that
    raises here is one that failed (`PAGE_READ_FAILED`), and the rest go on.

    `on_page(done, total)` is told before each page is read; an exception from it (a cancelled job)
    stops the run."""
    with _LOCK:
        _quiet_mupdf()
        try:
            doc = _open(pdf_bytes)
            try:
                _check_content(lambda: content_budget.check_objects(doc))  # before the page tree
                selected = _select_pages(doc.page_count, pages, max_pages)
                _check_content(lambda: content_budget.check(doc, selected))
                undrawn = probe_failures(pdf_bytes, _digest(pdf_bytes), selected)
                for number, error in undrawn.items():  # the page and the code, no content
                    log.warning("page %d could not be drawn: %s", number + 1, error.code)
                guard = _PageGuard()
                guard.failed.update(undrawn)
                return _read(doc, selected, guard, frozenset(undrawn), on_page)
            except (RuntimeError, pymupdf.mupdf.FzErrorBase) as exc:  # damaged content
                raise unreadable(exc, "the PDF could not be parsed") from exc
            finally:
                doc.close()
        finally:
            pymupdf.TOOLS.reset_mupdf_warnings()  # the warning store quotes PDF content


def _read(
    doc: pymupdf.Document,
    selected: list[int],
    guard: _PageGuard,
    undrawn: frozenset[int],
    on_page: Callable[[int, int], None] | None,
) -> DocumentFacts:
    document = _Document()
    producer = page_type.producer_hint(doc)
    rows: dict[int, list[_Row]] = {}
    paths: dict[int, list[_Path]] = {}
    types: dict[int, page_type.PageTypeResult] = {}
    for done, number in enumerate(selected):
        if on_page is not None:
            on_page(done, len(selected))
        if not guard.ok(number):
            continue
        with guard(number), document.trace.step(number, "read"):
            found, drawn, kind = _read_page(doc[number], document, producer)
            if _kept_whole(kind):
                # Only what may repeat at the head and foot is looked at again: tens of thousands
                # of pen strokes must not stay in memory.
                height = doc[number].rect.height
                drawn = [p for p in drawn if box_zone(p.bbox, height, MARGIN_PLACE_BAND)]
            rows[number], paths[number], types[number] = found, drawn, kind

    deck = _optional(
        "slides", lambda: _read_deck(doc, guard.live(selected), rows, types, paths, guard), None
    )
    if deck is not None:  # an earlier step of a slide has nothing that its last step lacks
        selected = [n for n in selected if n not in deck.dropped]
    guard.pages = list(selected)

    shown: dict[int, _Shown] = {}
    pictures: dict[int, set[int]] = {}
    for number in guard.live(selected):
        with guard(number):
            page = doc[number]
            pictures[number] = {xref for xref in _page_pictures(page) if xref}
            shown[number] = _shown(page, rows[number], paths[number])
    live = guard.live(selected)
    backgrounds = _repeated(pictures[n] for n in live)
    furniture = _repeated(shown[n].places() for n in live)

    kept: dict[int, str] = {}
    routes: list[PageRoute] = []
    for number in selected:
        typed = painted = False
        with guard(number):
            if guard.ok(number):
                result = types[number]
                # A thin text layer over a page-sized picture makes the picture the page's content,
                # unless it is the template's background or one plain color.
                if (
                    page_type.TEXT_NOT_COVERING in result.reasons
                    and result.kind in ("scan_no_text", "scan_ocr")
                    and not _page_picture(doc[number], backgrounds)
                ):
                    result = types[number] = page_type.without_picture(result)
                if (reason := page_type.kept_reason(result)) is not None:
                    kept[number] = reason
                typed = shown[number].typed(furniture)
                painted = shown[number].painted(furniture, backgrounds)
        if not guard.ok(number):
            types.pop(number, None)
            kept[number] = (
                page_type.PAGE_NOT_RENDERED if number in undrawn else page_type.PAGE_READ_FAILED
            )
            typed = number not in undrawn and _optional(
                "a failed page", partial(_typed_text_on, doc, number), False
            )
        reasons = reader_route.reasons_for(
            types.get(number),
            kept.get(number),
            typed=typed or (painted and not INK_REASONS & set(types[number].reasons)),
            unexplained=painted,
        )
        if reasons:
            first, *also = reasons
            routes.append(
                PageRoute(page=number, route=reader_route.ROUTES[first], reason=first, also=also)
            )
            if first == reader_route.MIXED_UNEXPLAINED:
                kept[number] = page_type.UNREAD_PAGE
    types = {n: types[n] for n in selected if n in types}
    guard.on_purpose = {n for n, kind in types.items() if _kept_whole(kind)}
    if not any(reader_route.is_typed(route) for route in routes):
        guard.settle()  # (a failed page with typed text is still the reader's)

    read = {n: rows[n] for n in types if n not in guard.on_purpose}
    return DocumentFacts(
        page_count=doc.page_count,
        pages=selected,
        page_sizes=[_size(doc, n, n in undrawn) for n in selected],
        title=_meaningful_title(doc.metadata.get("title") if doc.metadata else None),
        lang=_document_lang(doc),
        page_types=types,
        kept_pages=kept,
        routes=routes,
        notices=[
            *_hidden_text_notices(types, kept),
            *_ink_notices(types, kept),
            *_turned_notices(types),
            *_actualtext_notices(doc, types, kept),
        ],
        deck_pages=dict(deck.numbers) if deck is not None else {},
        line_break=partial(
            _line_break,
            document=_optional("line ends", lambda: _spellings(doc, read), _Document()),
        ),
        page_steps=document.trace.facts(),
    )


def _optional[T](what: str, step: Callable[[], T], default: T) -> T:
    """`step()`, or `default` when it raises: a fault in what only improves the result does not
    take the pages with it."""
    try:
        return step()
    except _STOPS:
        raise
    except Exception as exc:
        log.warning("%s could not be read: %s", what, type(exc).__name__)
        return default


def _spellings(doc: pymupdf.Document, rows: dict[int, list[_Row]]) -> _Document:
    """What `blocks._line_break` reads: how the document spells its compounds, and the addresses
    its links run through."""
    words = (row.text for page in rows.values() for row in page)
    compounds, whole_words = hyphens.document_spellings(words)
    return _Document(compounds=compounds, whole_words=whole_words, link_cuts=_link_cuts(doc, rows))


def _typed_text_on(doc: pymupdf.Document, number: int) -> bool:
    """At least about a line of visible typed text, on a page nothing else is known of."""
    blocks = glyph_boxes.read_text(doc[number], "dict")["blocks"]
    spans = [s for b in blocks for line in b.get("lines", ()) for s in line["spans"]]
    shown = "".join(s["text"] for s in spans if not page_type.span_hidden(s))
    return len("".join(shown.split())) >= page_type.TEXT_MIN


def _size(doc: pymupdf.Document, number: int, undrawn: bool) -> tuple[float, float]:
    """The page's size as it is read (a page saved sideways is turned by now). A page that could
    not be drawn is not opened."""
    if undrawn:
        return _unloaded_size(doc, number)
    rect = doc[number].rect
    return round(rect.width, 2), round(rect.height, 2)


# --------------------------------------------------------------------------- is a page blank?

# What stands near the top or the bottom of the page, and would be the same on another page.
_Place = tuple[str, object]


@dataclass(frozen=True)
class _Shown:
    """What a page shows: each line of text, each picture (by its number in the file) and each
    drawing, with its place where it is furniture if other pages show the same there (None: it is
    the page's own)."""

    lines: list[_Place | None]
    pictures: list[tuple[int, _Place | None]]
    drawings: list[_Place | None]
    marks: list[_Place | None]  # drawings too small to be one alone

    def places(self) -> set[_Place]:
        at = (*self.lines, *(place for _, place in self.pictures), *self.drawings, *self.marks)
        return {place for place in at if place is not None}

    def typed(self, furniture: set[_Place]) -> bool:
        return any(place not in furniture for place in self.lines)

    def painted(self, furniture: set[_Place], backgrounds: set[int]) -> bool:
        return (
            any(place not in furniture for place in self.drawings)
            or sum(place not in furniture for place in self.marks) >= page_type.VECTOR_MIN_PATHS
            or any(
                place not in furniture and xref not in backgrounds for xref, place in self.pictures
            )
        )


def _shown(page: pymupdf.Page, rows: list[_Row], paths: list[_Path]) -> _Shown:
    """A page number alone, a fill or a frame as large as the page, a band along its edge and ruled
    paper are not content: a blank page of a template is not sent to be read. Words are, wherever
    they stand: a page wrongly called blank is lost, one wrongly read costs a request. Only in the
    margin itself, where no text begins, may they be a running head."""
    rect = page.rect

    def spot(box: BBox) -> _Place | None:
        zone = box_zone(box, rect.height, MARGIN_PLACE_BAND)
        return None if zone is None else (zone, tuple(round(side) for side in box))

    lines: list[_Place | None] = []
    for row in rows:
        words = row.clean.strip()
        if not words or (
            is_page_digits(words) and box_zone(row.bbox, rect.height, MARGIN_PLACE_BAND)
        ):
            continue
        zone = box_zone(row.bbox, rect.height)
        lines.append(None if zone is None else (zone, _DIGITS.sub("0", words)))
    display = _Display.of(page)
    infos = page.get_image_info()
    pictures = [
        (xref, spot(box))
        for info, xref in zip(infos, _image_xrefs(page, len(infos)), strict=True)
        if min((box := display.box(info["bbox"]))[2] - box[0], box[3] - box[1]) >= MIN_IMAGE_PT
    ]
    inside = [
        path
        for path in paths
        if box_zone(path.bbox, rect.height) is None
        and not path.rules
        and not _page_furniture(path, rect)
    ]
    if len({path.kind for path in inside}) == 1 and inside[0].kind in ("hrule", "vrule"):
        inside = []  # ruled paper
    drawings: list[_Place | None] = []
    marks: list[_Place | None] = []
    for path in inside:
        x0, y0, x1, y1 = path.bbox
        (drawings if max(x1 - x0, y1 - y0) >= MIN_IMAGE_PT else marks).append(spot(path.bbox))
    return _Shown(lines, pictures, drawings, marks)


def _repeated[T](pages: Iterable[set[T]]) -> set[T]:
    """What is on half of the pages, and on two at least."""
    each = list(pages)
    counts = Counter(item for page in each for item in page)
    return {item for item, n in counts.items() if n >= max(2, -(-len(each) // 2))}

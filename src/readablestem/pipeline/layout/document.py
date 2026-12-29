"""One page read for its facts (`_read_page`), the slide deck the pages make up (`_read_deck`),
the size of a page that is not opened, and the levels of the document's headings
(`heading_levels`).
"""

from __future__ import annotations

import contextlib
import hashlib
import re
from collections.abc import Collection, Sequence
from functools import partial
from itertools import pairwise
from typing import Any

import pymupdf

from readablestem.core.types import Element, Kind
from readablestem.pipeline import (
    glyph_strokes,
    hyphens,
    outline,
    page_labels,
    page_links,
    page_type,
    slides,
)
from readablestem.pipeline.layout.blocks import (
    MAX_HEADING_CHARS,
    REASON_ABSTRACT,
    REASON_LARGER_FONT,
    REASON_LETTER,
    REASON_LETTERED,
    section_number,
)
from readablestem.pipeline.layout.context import (
    _Document,
    _PageGuard,
)
from readablestem.pipeline.layout.drawings import _page_paths
from readablestem.pipeline.layout.figures import (
    _image_infos,
    _plain_image,
)
from readablestem.pipeline.layout.furniture import (
    _page_pictures,
)
from readablestem.pipeline.layout.glyphs import _clean
from readablestem.pipeline.layout.rows import (
    _field_rows,
    _page_rows,
    _text_blocks,
    take_form_fields,
)
from readablestem.pipeline.layout.shared import (
    _Display,
    _Path,
    _Row,
)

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
    raw = _text_blocks(page)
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
        rows = _page_rows(page, raw, kind.text.covered)
        return rows + _field_rows(fields, rows), [], kind
    seen = page_type.paint_visibility(drawings, images[0])  # once: the page type reads it too
    kind = page_type.classify(
        page, raw, drawings, budget=document.ink, producer=producer, images=images, seen=seen,
        covers=covers,
    )  # fmt: skip
    kind.turn = turn
    rows = _page_rows(page, raw, kind.text.covered)
    paths = _page_paths(page, drawings, seen)
    return rows + _field_rows(fields, rows), paths, kind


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
    visible typed text keeps that text, `page_type.keeps_text`)."""
    return page_type.kept_reason(kind) is not None and not page_type.keeps_text(kind)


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


def _page_picture(page: pymupdf.Page, backgrounds: Collection[int]) -> bool:
    """A picture covers the page (FULL_PAGE_FRACTION of it) and shows something: it is not
    plain (`_plain_image`: one colour, a smooth gradient, nothing seen) and not the
    template's background repeated on the document's pages (`backgrounds`, by number).
    Such a page keeps its image:
    a scan with 40 or more visible characters (a stamp, a header) and no hidden layer, a
    slide on a full-bleed photo, a typed page under a transparent picture of hand marks."""
    for xref in _page_pictures(page):
        if xref and (xref in backgrounds or _plain_image(page.parent, xref)):
            continue
        return True
    return False

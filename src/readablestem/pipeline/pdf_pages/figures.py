"""The pictures of a page (their digests and numbers in the file, within the pixel budget), whether
one is plain (`_plain_image`), and the drawings that are the page's furniture (`_page_furniture`).
"""

from __future__ import annotations

import time
from typing import Any, cast

import pymupdf

from readablestem.core import images as pixel_budget
from readablestem.core.types import BBox
from readablestem.pipeline.pdf_pages.context import PdfRefused
from readablestem.pipeline.pdf_pages.shared import (
    _Path,
)

# Sizes are PDF points unless the name says otherwise. docs/layout.md explains each one.

FULL_PAGE_FRACTION = 0.85  # images covering this share of the page: background or scan
PAGE_SIZED_FRACTION = 0.85  # a drawing this wide and tall fills the page (or its frame)
FRAME_EDGE_BAND = 0.15  # a page-long rule within this share of an edge is a frame's side


def _images_in_budget(page: pymupdf.Page) -> bool:
    """Whether every image the page lists is within the pixel budget (`core.images`), by
    the sizes their PDF objects state: only then may anything hash or decode them."""
    doc, number = _where(page)
    try:
        return all(
            pixel_budget.within_budget(width, height)
            for _, _, width, height, *_ in doc.get_page_images(number, full=True)
        )
    except (RuntimeError, ValueError):
        return False


def _image_infos(page: pymupdf.Page, *, hashes: bool = False) -> list[dict[str, Any]]:
    """`page.get_image_info()`; with `hashes`, each image's `digest` too, but only on a page
    whose images are all within the pixel budget: hashing decodes them (twice a page's
    images, on every call, in PyMuPDF's own `xrefs=True`), so on a page with one over it the
    infos come without digests."""
    if not hashes or not _images_in_budget(page):
        return page.get_image_info()
    memo = _decode_memo(_where(page)[0])
    started = time.perf_counter()
    try:
        return page.get_image_info(hashes=True)
    finally:
        _charge(memo, started)


def _image_xrefs(page: pymupdf.Page, count: int) -> list[int]:
    """The xref of each of the page's images, in `get_image_info` order (0 for an inline
    image, or when the lists disagree). Images are told apart by a digest of their pixels
    (kept per image for the document, not made again for every page) when the page's images
    are all within the pixel budget; else by their stated size, an image whose size another
    listed image shares being 0."""
    doc, number = _where(page)
    infos = page.get_image_info()
    if len(infos) != count:
        return [0] * count
    listed = doc.get_page_images(number)
    if _images_in_budget(page):
        memo = _decode_memo(doc)
        started = time.perf_counter()
        try:
            hashed = page.get_image_info(hashes=True)
            by_digest: dict[bytes, int] = {}
            for item in listed:
                xref = item[0]
                if xref not in memo.digests:
                    memo.digests[xref] = pymupdf.Pixmap(doc, xref).digest
                by_digest[memo.digests[xref]] = xref
        finally:
            _charge(memo, started)
        xrefs = [by_digest.get(info.get("digest"), 0) for info in hashed]
    else:
        by_size: dict[tuple[int, int], list[int]] = {}
        for item in listed:
            by_size.setdefault((item[2], item[3]), []).append(item[0])
        xrefs = []
        for info in infos:
            same = by_size.get((info.get("width"), info.get("height")), [])
            xrefs.append(same[0] if len(same) == 1 else 0)
    return xrefs if len(xrefs) == count else [0] * count


# A plain image: looked at shrunk to at most PLAIN_SIDE pixels on its longer side, at most
# PLAIN_EDGES pairs of neighbouring pixels differ by more than PLAIN_STEP levels (JPEG
# noise on a flat colour; a gradient changes a level or two a pixel), and what is seen
# (alpha above ALPHA_SEEN) covers all of it or nothing.
PLAIN_SIDE = 128
PLAIN_STEP = 16
PLAIN_EDGES = 2
ALPHA_SEEN = 13
SEEN_WHOLE = 0.98


class _DecodeMemo:
    """What `_plain_image` has answered for one open document: the answer per image (a
    picture a template repeats on every page is decoded once) and the seconds all its
    decodes took, which `images.DECODE_BUDGET_S` bounds for the job."""

    def __init__(self) -> None:
        self.answers: dict[int, bool] = {}
        self.digests: dict[int, bytes] = {}  # a digest of each image's pixels, by xref
        self.spent_s = 0.0


def _charge(memo: _DecodeMemo, started: float) -> None:
    """Add the time since `started` to the document's decode time; past the job's budget
    the layout stops (`image_too_large`)."""
    memo.spent_s += time.perf_counter() - started
    if memo.spent_s > pixel_budget.DECODE_BUDGET_S:
        raise PdfRefused("image_too_large", "the pictures took too long to read")


def _decode_memo(doc: pymupdf.Document) -> _DecodeMemo:
    memo = getattr(doc, "_rs_decode_memo", None)
    if memo is None:
        memo = doc._rs_decode_memo = _DecodeMemo()  # ty: ignore[missing-attribute]
    return memo


def _where(page: pymupdf.Page) -> tuple[pymupdf.Document, int]:
    """The document `page` was read from and its number there. PyMuPDF types
    `Page.parent` and `Page.number` as optional; a page of an open document has both."""
    return cast(pymupdf.Document, page.parent), cast(int, page.number)


def _image_size(doc: pymupdf.Document, xref: int) -> tuple[int, int]:
    """Width and height in pixels as the image's PDF object states them, read without
    decoding it ((0, 0) when it does not say)."""
    try:
        width, height = (doc.xref_get_key(xref, key)[1] for key in ("Width", "Height"))
        return int(width), int(height)
    except (RuntimeError, ValueError, IndexError, TypeError):
        return 0, 0


def _plain_image(doc: pymupdf.Document | None, xref: int) -> bool:
    """The image shows no picture: nothing in it is seen (a transparent spacer), or it is
    seen whole in one colour or a smooth gradient (a wash, a template's background). A
    picture with transparent parts (ink on a transparent overlay, a stencil mask's
    shapes) is not plain, and neither is an image that cannot be read (an inline one) or
    that is over the pixel budget (`core.images`): that one is not decoded at all, so a
    small file holding a huge canvas costs nothing here. The answer is kept per image for
    the document; the decodes of one job together may take `DECODE_BUDGET_S` seconds, then
    the layout stops with `image_too_large`."""
    if doc is None or xref <= 0:
        return False
    memo = _decode_memo(doc)
    if xref not in memo.answers:
        started = time.perf_counter()
        try:
            memo.answers[xref] = _decide_plain(doc, xref)
        finally:
            _charge(memo, started)
    return memo.answers[xref]


def _decide_plain(doc: pymupdf.Document, xref: int) -> bool:
    """`_plain_image` for an image not seen before."""
    mask_xref = 0
    try:
        key = doc.xref_get_key(xref, "SMask")
        if key[0] == "xref":
            mask_xref = int(key[1].split()[0])
    except (RuntimeError, ValueError, IndexError):
        return False
    for wanted in (xref, mask_xref):
        if wanted and not pixel_budget.within_budget(*_image_size(doc, wanted)):
            return False  # not decoded: too many pixels, or a size the object does not give
    try:
        pix = pymupdf.Pixmap(doc, xref)
        mask = pymupdf.Pixmap(doc, mask_xref) if mask_xref else None
        if pix.colorspace is None:  # a stencil mask: its alpha is what is painted
            mask, pix = pix, None
        if pix is not None and (pix.alpha or pix.colorspace.n not in (1, 3)):
            pix = pymupdf.Pixmap(pymupdf.csRGB, pix) if pix.colorspace.n not in (1, 3) else pix
            pix = pymupdf.Pixmap(pix, 0) if pix.alpha else pix
    except (RuntimeError, ValueError, IndexError, AttributeError):
        return False
    if mask is not None:
        _shrink(mask)
        alpha = mask.samples[mask.n - 1 :: mask.n]
        seen = sum(1 for a in alpha if a > ALPHA_SEEN)
        if seen == 0:
            return True
        if seen < SEEN_WHOLE * len(alpha):
            return False
    if pix is None:
        return True  # a stencil painted whole: one colour
    _shrink(pix)
    return _edges(pix) <= PLAIN_EDGES


def _shrink(pix: pymupdf.Pixmap) -> None:
    factor = 0
    while max(pix.width, pix.height) >> factor > PLAIN_SIDE:
        factor += 1
    if factor:
        pix.shrink(factor)


def _edges(pix: pymupdf.Pixmap) -> int:
    """Pairs of neighbouring pixels (across and down) that differ by more than PLAIN_STEP
    in some channel."""
    w, h, n, stride, data = pix.width, pix.height, pix.n, pix.stride, pix.samples
    edges = 0
    for y in range(h):
        row = y * stride
        below = row + stride if y + 1 < h else None
        for x in range(w):
            i = row + x * n
            for c in range(n):
                v = data[i + c]
                if x + 1 < w and abs(v - data[i + n + c]) > PLAIN_STEP:
                    edges += 1
                    break
                if below is not None and abs(v - data[below + x * n + c]) > PLAIN_STEP:
                    edges += 1
                    break
            if edges > PLAIN_EDGES:
                return edges
    return edges


def _page_furniture(path: _Path, page_rect: pymupdf.Rect) -> bool:
    """A frame round the page (an outline along the edges of its own box, whose sides are
    each within FRAME_EDGE_BAND of the page's: any corners, single or double; or a
    page-long rule near an edge), a background fill (at least PAGE_SIZED_FRACTION of the
    page's area, or a straight-edged panel round the page with a margin) or a band of
    colour along an edge (a slide template's title bar): never part of a figure, and
    never content on its own. A page-long rule that is a plot's axis or a ruler's line
    (`_mark_axes`: a full-page plot's y-axis, a timeline across the top) is a drawing; an
    L round the page drawn as one path (a template's accent along two edges) is two sides of a
    frame."""
    x0, y0, x1, y1 = path.bbox
    w, h = page_rect.width, page_rect.height
    big = PAGE_SIZED_FRACTION
    if path.filled:
        return (
            (x1 - x0) * (y1 - y0) >= big * w * h
            or _edge_band(path, page_rect)
            or (not path.curved and _round_page(path.bbox, page_rect))
        )
    if path.frame:
        return _round_page(path.bbox, page_rect)
    if path.curved or path.ruler:
        return False
    if path.axis and path.kind == "shape":  # an L drawn as one path
        return _round_page(path.bbox, page_rect)
    edge = FRAME_EDGE_BAND
    if path.kind == "hrule":
        return x1 - x0 >= big * w and (y1 <= edge * h or y0 >= (1 - edge) * h)
    if path.kind == "vrule":
        return y1 - y0 >= big * h and (x1 <= edge * w or x0 >= (1 - edge) * w)
    return False


def _in_edge_band(box: BBox, page_rect: pymupdf.Rect) -> bool:
    """`box` lies within FRAME_EDGE_BAND of one edge of the page, all of it."""
    w, h = page_rect.width, page_rect.height
    band_x, band_y = FRAME_EDGE_BAND * w, FRAME_EDGE_BAND * h
    return box[3] <= band_y or box[1] >= h - band_y or box[2] <= band_x or box[0] >= w - band_x


def _round_page(box: BBox, page_rect: pymupdf.Rect) -> bool:
    """Each side of `box` lies within FRAME_EDGE_BAND of the same side of the page: a
    box round the page, with a margin of up to that share."""
    w, h = page_rect.width, page_rect.height
    edge = FRAME_EDGE_BAND
    return (
        box[0] <= edge * w
        and box[2] >= (1 - edge) * w
        and box[1] <= edge * h
        and box[3] >= (1 - edge) * h
    )


def _edge_band(path: _Path, page_rect: pymupdf.Rect) -> bool:
    """A filled, straight-edged band along an edge of the page (a slide template's title
    bar, footer bar or side strip): touching an edge, and at most FRAME_EDGE_BAND of the
    page deep; or running the length of the page (PAGE_SIZED_FRACTION of it) within
    FRAME_EDGE_BAND of an edge, a slide's footer bar set in from the edge by a margin: its
    footer text lies on it, and a line of the slide that stands close above it was taken
    as a label of the "figure" it made (the 6.0001 deck, 35 pages)."""
    if not path.filled or path.curved:
        return False
    x0, y0, x1, y1 = path.bbox
    w, h = page_rect.width, page_rect.height
    touches_x = x0 <= 1.0 or x1 >= w - 1.0
    touches_y = y0 <= 1.0 or y1 >= h - 1.0
    long_band = _in_edge_band(path.bbox, page_rect) and (
        x1 - x0 >= PAGE_SIZED_FRACTION * w or y1 - y0 >= PAGE_SIZED_FRACTION * h
    )
    return (
        (touches_y and y1 - y0 <= FRAME_EDGE_BAND * h)
        or (touches_x and x1 - x0 <= FRAME_EDGE_BAND * w)
        or long_band
    )

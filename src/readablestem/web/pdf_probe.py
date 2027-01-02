"""Open an uploaded PDF and count its pages, in a child process.

`python -m readablestem.web.pdf_probe MAX_PAGES` reads the PDF from stdin and prints one
JSON line: {"ok": true, "pages": N} or {"ok": false, "code": CATEGORY}. It runs on bytes MuPDF
may run (`core.structure_move`), which it makes first where the parent does not vouch for them.
An upload is checked in the mode `check` (below), which also gives those bytes back to be stored.

Why a separate process: MuPDF is C code parsing bytes from the internet. If a malformed
file crashes or hangs it, only this child dies (the caller kills it after a timeout,
and refuses the file as "too_slow"). It also keeps PyMuPDF, which is not thread-safe, off the
web server's request threads. Kept free of web-framework imports so it starts fast. The
child caps its own address space (`MEMORY_LIMIT_BYTES`), so a file that makes MuPDF
allocate without bound fails here as "too_large" instead of exhausting the instance.

Besides counting pages it refuses, before any quota is spent:

- pages larger than `MAX_PAGE_SIDE_PT` on a side ("page_too_large"). MuPDF accepts page
  boxes far beyond the PDF limit, and the conversion's crash probe renders whole pages:
  an 18000 pt page needs about 1 GB there, more than the instance has.
- a page, or a document, whose drawing instructions inflate past the content budget
  (`core.content_budget`, "content_too_large"): every step that reads a page parses all of
  them again, and a 260 KB file can inflate to 256 MB. They are counted before anything
  parses a page, through decoders that stop at the budget; the object streams are counted
  the same way before the page count is read, since reading it loads them.
- pages that list more annotations than a course file does ("too_many_links",
  `core.structure_bound`): MuPDF reads a page's `/Annots` when it loads the page, and an array
  shared by many pages is read for each of them. They are counted from the page objects, before
  any page is loaded: 5,000 on a page, 50,000 over the 100 largest pages.
- PDFs with nothing to convert (`pipeline.page_type.probe_pages`): every page
  handwritten ("handwritten", or "handwritten_no_text" without a hidden recognition
  layer), a scanned image ("scanned", or "scanned_ocr" with a hidden OCR layer), or
  blank ("no_content"). Text nobody sees never counts as text. The text of every page
  is read first and the check stops at the first typed page, so only such documents
  pay for the drawings and the handwriting analysis, which has a budget counted in work
  (`page_type.PROBE_MAX_ITEMS` path items for the document) and a clock only as a guard
  (`page_type.PROBE_GUARD_S`): a page not analysed never refuses the upload.
  With `image_pages` after the page limit (`python -m readablestem.web.pdf_probe MAX_PAGES
  image_pages`, `FEATURE_IMAGE_PAGES` on) a document of scanned or handwritten pages is
  accepted: the conversion reads them from an image of the page (ADR 0007), and they are
  counted. In a file over `COUNT_TO` pages they are not: it is kept for its pages to be chosen,
  and each part is checked and counted when it is cut.

The review screen uses the same child, with the same memory cap, for more things
(`web.page_images` is the caller):

- `python -m readablestem.web.pdf_probe render PAGE ZOOM MAX_SIDE [--clip X0,Y0,X1,Y1]
  [--mark X0,Y0,X1,Y1 --chars HEX,...] [--box X0,Y0,X1,Y1] [--snap 1] [--trim 1]`
  writes one PNG of a page (or of a region of it) to stdout, its long side at most
  `MAX_SIDE` (never more than `RENDER_MAX_SIDE_PX`). `--mark` outlines the glyphs of the
  listed characters (Unicode code points in hex) inside that region, so a flagged symbol
  is outlined in the PDF's own image; `--box` outlines a whole region (a heading among
  the lines around it); `--snap 1` moves the region's top and bottom to whole lines and
  paints over the words its right edge would cut (`snap_band`, from the page's text here
  in the child), so no slice of a line or a word shows; `--trim 1` paints over the words
  its left and right edges cut, leaving the region as asked (an equation's compare
  crop). On any failure it writes nothing and exits with status 2.
- `python -m readablestem.web.pdf_probe looks ZOOM MAX_SIDE REGION...` draws each region as
  `render` does (`PAGE`, or `PAGE:X0,Y0,X1,Y1`) and prints, as soon as it is drawn, a line with
  the SHA-256 of its PNG, or `-` where the file has no such region
  (`web.page_images.region_looks`). A drawing that fails in any other way ends the child with
  status 2: the caller starts another for the regions after the last line.
- `python -m readablestem.web.pdf_probe extract PAGES SHRINK` writes a new PDF of the listed
  0-based pages (comma-separated, in that order) to stdout, for converting a large file in
  parts (`web.routes.parts`); with SHRINK the size limit in bytes, not `0`, its large pictures
  are made smaller first (`web.shrink_pictures`), which is what makes a part of a heavy file
  small enough to convert. A page's own label ("iv", "12") is kept on its
  page of the part, so the output's page markers can say it. Unused objects of the pages
  left out are dropped, so the part is smaller than the file in proportion. A tagged file's
  structure tree is cut to the part's pages (`tagged_cut`); a part whose tree cannot be cut
  right has none and does not say it is tagged. The bookmarks and named destinations that
  land on the part's pages are kept, and the links to pages it does not hold are removed. On
  any failure it writes nothing and exits with status 2.
- `python -m readablestem.web.pdf_probe check MAX_PAGES SIZE LIMIT [image_pages [COUNT_TO]]` is
  one upload, start to end (`web.uploads.inspect_upload`), in two steps:
  1. It reads the SIZE bytes of the upload from stdin, does the checks that load no page (the
     file opens, no password, `content_budget.check_objects`, the page count and limit, the
     annotations per page) and moves the file (`structure_move.move`: the catalog's structure
     tree moved to a private key; LIMIT is the most bytes a stored file may be, `-` for none).
     The checks come first, since moving writes every object. It prints {"ok": true, "pages": N,
     "bytes": M}, a newline and the M moved bytes, or the refusal and nothing more. Its
     address-space cap grows with the file here (`move_limit`).
  2. It waits until the parent, which now holds the M bytes, ends stdin. Only then does it load
     a page, under the probe's own cap (what the move freed is given back first; address space
     it took over the cap stays): the probe above on the moved bytes, and its line. So
     code running through a page cannot reach the bytes that are stored, only the last line.
- `python -m readablestem.web.pdf_probe outline` prints {"ok": true, "starts": [P, ...]}: the
  0-based pages where the PDF's top-level bookmarks point (chapter starts), for suggesting
  where to cut a large file in parts.
- `python -m readablestem.web.pdf_probe sizes` prints {"ok": true, "sizes": [[W, H], ...]}:
  every page's size in points (for results stored before they recorded it).
- `python -m readablestem.web.pdf_probe text PAGE X0,Y0,X1,Y1` prints {"ok": true, "text": "..."}:
  the words whose middle is inside the region, line by line (for a region the reviewer
  marked as an equation: its text layer is evidence for the checks, T3-5).
- `python -m readablestem.web.pdf_probe wait` loads what the other modes need and waits. The first
  line on stdin is its question, {"args": [...], "moved": true|false}: the arguments of one of the
  modes above, and whether the server vouches that the PDF is moved (`childenv.MOVED_ENV`). It
  writes one newline (`TAKEN`) and is then that child: the PDF follows on stdin, the memory cap
  is set and the answer written as if it had been started with those arguments
  (`web.probe_child` is the caller).

Nothing is written to disk and nothing is kept: the PDF arrives on stdin and the child
exits after one answer.
"""

from __future__ import annotations

import hashlib
import heapq
import json
import logging
import os
import sys
import unicodedata
from typing import TYPE_CHECKING, Any

from readablestem.core import content_budget, structure_bound, structure_move
from readablestem.core.childenv import MOVED_ENV, give_back_memory, limit_memory
from readablestem.core.images import MAX_UPLOAD_IMAGE_PIXELS
from readablestem.web import tagged_cut

log = logging.getLogger(__name__)

if TYPE_CHECKING:
    from collections.abc import Iterable

    import pymupdf

    from readablestem.pipeline.page_type import ImagePageCount

PDF_MAGIC = b"%PDF-"
PNG_MAGIC = b"\x89PNG\r\n\x1a\n"
TAKEN = b"\n"  # what a child that waited (`wait`) says once it has its question
# Largest page side accepted, in points (5000 pt is about 1.76 m; an A0 poster is 3370 pt).
# The conversion renders whole pages at 72 dpi in its crash probe: 5000 x 5000 px of RGB is
# 75 MB, while the 14400 pt PDF maximum would be 620 MB and MuPDF accepts even larger.
MAX_PAGE_SIDE_PT = 5000.0
# Address-space cap for the probe child. Python plus PyMuPDF needs well under this; a
# normal probe peaks around 60 MB resident.
MEMORY_LIMIT_BYTES = 768 * 1024 * 1024
# Acrobat accepts the header anywhere in the first 1024 bytes (some generators prepend a
# few bytes), so we do too. Anything else is not a PDF, whatever its name or media type.
MAGIC_WINDOW = 1024


class ProbeRejected(Exception):
    """`code` is a category; `pages` the page count when it is the reason."""

    def __init__(self, code: str, pages: int | None = None) -> None:
        super().__init__(code)
        self.code = code
        self.pages = pages


def looks_like_pdf(data: bytes) -> bool:
    return PDF_MAGIC in data[:MAGIC_WINDOW]


# What `probe_pages` says of a document whose every page is a scan or handwriting: with
# `FEATURE_IMAGE_PAGES` on, the conversion reads such pages from an image of the page
# (ADR 0007), so these are let through. A blank document is still refused.
IMAGE_PAGE_REFUSALS = frozenset({"scanned", "scanned_ocr", "handwritten", "handwritten_no_text"})


def inspect(
    data: bytes, *, max_pages: int, allow_image_pages: bool = False, count_to: int | None = None
) -> tuple[int, ImagePageCount]:
    """`(pages, image_pages)` or raise ProbeRejected. `image_pages` is how many pages the
    image page pass reads, by kind (`page_type.count_image_pages`, "at least" when some page's
    drawings were not analysed). It is counted with `allow_image_pages` (the deployment reads
    them: a document of such pages is not refused) in a file of up to `count_to` pages (None:
    any); none otherwise. The checks that load no page run on `data` as it is; the pages are
    loaded from `structure_move.for_pages(data)`."""
    if not data:
        raise ProbeRejected("empty")
    if not looks_like_pdf(data):
        raise ProbeRejected("not_pdf")
    pages = check_file(data, max_pages=max_pages)
    try:
        movable = structure_move.for_pages(data)
    except structure_move.NotMoved as exc:
        raise _refusal(exc) from None
    import pymupdf

    try:
        doc = pymupdf.open(stream=movable, filetype="pdf")
    except Exception as exc:
        raise _unreadable(exc) from None
    try:
        count = allow_image_pages and (count_to is None or pages <= count_to)
        image_pages = _check_pages(doc, allow_image_pages=allow_image_pages, count=count)
    finally:
        doc.close()
    return pages, image_pages


def _refusal(exc: structure_move.NotMoved) -> ProbeRejected:
    """What a file `structure_move` gives no bytes for is refused as."""
    if isinstance(exc, structure_move.Encrypted):
        return ProbeRejected("encrypted")
    if isinstance(exc, structure_move.NoPages):
        return ProbeRejected("damaged" if exc.repaired else "no_pages")
    if isinstance(exc, structure_move.MovedTooLarge | structure_move.OutOfMemory):
        return ProbeRejected("too_large")
    return ProbeRejected("damaged" if exc.repaired else "unreadable")


def _unreadable(exc: BaseException) -> ProbeRejected:
    """What a failure of MuPDF on the file is refused as: too large where the address space the
    child has ran out (the file needs more than a child may use), else unreadable."""
    return ProbeRejected("too_large" if structure_move.out_of_memory(exc) else "unreadable")


def check_file(data: bytes, *, max_pages: int) -> int:
    """The page count of `data`, or raise ProbeRejected, from the checks that load no page of it
    (nothing here runs a content stream or the structure tree): it opens, needs no password, its
    objects inflate within the content budget, it has pages and not more than `max_pages`, and
    no page lists more annotations than a course file does."""
    import pymupdf

    pymupdf.TOOLS.mupdf_display_errors(False)
    pymupdf.TOOLS.mupdf_display_warnings(False)
    try:
        doc = pymupdf.open(stream=data, filetype="pdf")
    except Exception as exc:  # PyMuPDF raises several types for damaged files
        raise _unreadable(exc) from None
    try:
        # needs_pass: a user password is required to read it. Files with only an owner
        # password (permissions) open fine and are accepted.
        if doc.needs_pass:
            raise ProbeRejected("encrypted")
        try:  # before the page count: counting the pages loads the object streams
            content_budget.check_objects(doc)
        except content_budget.ContentTooLarge:
            raise ProbeRejected("content_too_large") from None
        except Exception as exc:  # a cross-reference table MuPDF cannot read
            raise _unreadable(exc) from None
        pages = doc.page_count
        if pages == 0:
            # A file cut short (a download that did not finish) opens only after MuPDF
            # repairs it, and its page tree is often lost: damaged, not empty.
            raise ProbeRejected("damaged" if doc.is_repaired else "no_pages")
        if pages > max_pages:
            raise ProbeRejected("too_many_pages", pages=pages)
        _check_links(doc)  # before any page is loaded: loading one reads its /Annots
    finally:
        doc.close()
    return pages


def _check_links(doc: pymupdf.Document) -> None:
    """Refuse a file whose pages list more annotations than a course file does
    (`structure_bound`), counted from the page objects without loading a page. An `/Annots` that
    is an object of its own and shared by many pages is counted for each page that names it:
    MuPDF reads it again with each page it loads."""
    import pymupdf

    m = pymupdf.mupdf
    try:
        pdf = pymupdf._as_pdf_document(doc)
        counts: list[int] = []
        for number in range(doc.page_count):
            annots = m.pdf_dict_get(m.pdf_lookup_page_obj(pdf, number), m.PDF_ENUM_NAME_Annots)
            counts.append(int(m.pdf_array_len(annots)) if m.pdf_is_array(annots) else 0)
    except Exception:  # a page tree MuPDF cannot read fails the checks after this one
        return
    if (
        max(counts, default=0) > structure_bound.MAX_ANNOTS_PAGE
        or sum(heapq.nlargest(structure_bound.WINDOW_PAGES, counts))
        > structure_bound.MAX_ANNOTS_JOB
    ):
        raise ProbeRejected("too_many_links")


def _largest_image_pixels(doc: pymupdf.Document, number: int) -> int:
    """Pixels of the biggest image on a page, from the image objects' stated sizes: nothing
    is decoded. Rendering or reading a page decodes its images, and a few hundred bytes can
    state 20,000 x 20,000 pixels (`core.images`)."""
    try:
        return max((w * h for _, _, w, h, *_ in doc.get_page_images(number)), default=0)
    except (RuntimeError, ValueError):
        return 0  # unreadable page objects fail the checks after this one


def _check_pages(
    doc: pymupdf.Document, *, allow_image_pages: bool = False, count: bool = False
) -> ImagePageCount:
    """Refuse oversized pages, too much content and documents with nothing to convert
    (module docstring); with `count`, the pages the image page pass reads, from the same
    analysis (`page_type.probe_pages`). A page MuPDF cannot read only costs the count: the
    document is checked as it would be without it."""
    from readablestem.pipeline.page_type import ImagePageCount, probe_pages

    try:
        for number in range(doc.page_count):
            page = doc[number]
            if max(page.rect.width, page.rect.height) > MAX_PAGE_SIDE_PT:
                raise ProbeRejected("page_too_large")
            if _largest_image_pixels(doc, number) > MAX_UPLOAD_IMAGE_PIXELS:
                raise ProbeRejected("image_too_large")
        try:  # before the text is read: reading it parses every content stream
            content_budget.check(doc)
        except content_budget.ContentTooLarge:
            raise ProbeRejected("content_too_large") from None
        found = ImagePageCount()
        try:
            reason, found = probe_pages(
                doc, count=count, only_blank=allow_image_pages and not count
            )
        except Exception:
            if not count:
                raise
            reason = probe_pages(doc)[0]
    except ProbeRejected:
        raise
    except Exception as exc:  # a page MuPDF cannot read would fail the conversion as well
        raise _unreadable(exc) from None
    if reason is not None and not (allow_image_pages and reason in IMAGE_PAGE_REFUSALS):
        raise ProbeRejected(reason)
    return found


MOVE_MEMORY_PER_BYTE = 8  # moving writes the file three times and holds it as objects


def move_limit(size: int) -> int:
    """The address-space cap of a child while it moves a file of `size` bytes: the probe's, and
    what holding the file as objects and as the written copies takes (the moved bytes are at
    most `structure_move.moved_cap` of the upload)."""
    return MEMORY_LIMIT_BYTES + MOVE_MEMORY_PER_BYTE * size


# --------------------------------------------------------------------------- review images

# Longest side of any image this child renders, whatever it is asked for: a 2400 px RGB
# pixmap is 17 MB, well inside `MEMORY_LIMIT_BYTES` next to a large PDF.
RENDER_MAX_SIDE_PX = 2400
RENDER_MAX_ZOOM = 12.0  # 864 dpi: only reached for a small region (an inline equation)
MARK_COLOR = (0.102, 0.310, 0.627)  # the app's --pmark-current, #1a4fa0, as on the page
MARK_WIDTH_PX = 2.5  # outline width in the rendered image, whatever the zoom
GLYPH_MARK_WIDTH_PX = 4.0  # the same for one glyph: its picture is shown at half its size
MARK_GAP_PT = 0.8  # space between a glyph and its outline
MARK_SLACK_PT = 2.0  # glyphs this far outside the marked region still count (scripts)
RENDER_FAILED = 2  # exit status when nothing was rendered
# exit status of a child whose allocation failed where no handler of its own was: the parent
# says "too_large", as for an answer that says so (`web.uploads`)
EXIT_OUT_OF_MEMORY = 71


def _fold(ch: str) -> str:
    """A character as the review screen names it: math bold "𝛚" and plain "ω" alike."""
    return unicodedata.normalize("NFKC", ch).casefold()


def turn_page(page: pymupdf.Page) -> int:
    """`page_type.turn_page`: the page upright, as layout read it (WS14.3)."""
    from readablestem.pipeline.page_type import turn_page as turn

    return turn(page)


def _open(data: bytes) -> pymupdf.Document:
    import pymupdf

    pymupdf.TOOLS.mupdf_display_errors(False)
    pymupdf.TOOLS.mupdf_display_warnings(False)
    if not looks_like_pdf(data):
        raise ProbeRejected("not_pdf")
    try:
        doc = pymupdf.open(stream=structure_move.for_pages(data), filetype="pdf")
    except structure_move.NotMoved as exc:
        raise _refusal(exc) from None
    except Exception as exc:  # a file PyMuPDF cannot open (or has no room to)
        raise _unreadable(exc) from None
    if doc.needs_pass:
        doc.close()
        raise ProbeRejected("encrypted")
    return doc


def page_sizes(data: bytes) -> list[tuple[float, float]]:
    """Every page's (width, height) in points, as `page.rect` gives them (after rotation,
    and after the turn of a page saved sideways: the frame layout's boxes are in)."""
    doc = _open(data)
    try:
        sizes = []
        for p in doc:
            turn_page(p)
            sizes.append((round(p.rect.width, 2), round(p.rect.height, 2)))
        return sizes
    finally:
        doc.close()


def outline_starts(data: bytes) -> list[int]:
    """The 0-based pages where a top-level outline (bookmark) entry of the PDF points, ascending,
    without the first page and without repeats: where a chapter starts, for cutting a large
    file in parts at chapter boundaries. Empty when the file has no outline."""
    doc = _open(data)
    try:
        total = doc.page_count
        entries = [e for e in doc.get_toc(simple=True) if len(e) >= 3 and e[0] == 1]
        return sorted({int(e[2]) - 1 for e in entries if 1 < int(e[2]) <= total})
    finally:
        doc.close()


def _outline_glyphs(
    page: pymupdf.Page, region: pymupdf.Rect, chars: set[str], width_pt: float
) -> None:
    """Draw a box around every glyph of `chars` inside `region` (in this child's copy of
    the document only: it is never saved)."""
    import pymupdf

    from readablestem.pipeline import glyph_boxes
    from readablestem.pipeline.page_type import actualtext_flag

    flags = pymupdf.TEXT_ACCURATE_BBOXES | pymupdf.TEXT_MEDIABOX_CLIP | actualtext_flag(page)
    slack = MARK_SLACK_PT
    area = pymupdf.Rect(region.x0 - slack, region.y0 - slack, region.x1 + slack, region.y1 + slack)
    found = []
    for block in glyph_boxes.raw_blocks(page, clip=area, flags=flags):
        for line in block.get("lines", []):
            for span in line.get("spans", []):
                for char in span.get("chars", []):
                    box = pymupdf.Rect(char["bbox"])
                    if _fold(char.get("c", "")) in chars and not box.is_empty:
                        found.append(box)
    gap = MARK_GAP_PT
    outlines = [pymupdf.Rect(b.x0 - gap, b.y0 - gap, b.x1 + gap, b.y1 + gap) for b in found]
    _draw_rects(page, outlines, color=MARK_COLOR, width=width_pt)


def _draw_rects(page: pymupdf.Page, rects: Iterable[pymupdf.Rect], **style: Any) -> None:
    """`page.draw_rect` of each, written to the page once: each call of it adds a content stream
    to the page and reads the page again."""
    shape = page.new_shape()
    for rect in rects:
        shape.draw_rect(rect)
        shape.finish(**style)
    shape.commit()


SNAP_PAD_PT = 1.5  # room left round the text when a band is snapped to whole lines
SNAP_MAX_GROW_PT = 40.0  # a band edge never moves further than this to take a line in
SNAP_ABOVE_PT = 5.0  # room above a heading with no line above it in its band
INK_ABOVE, INK_BELOW = 0.8, 0.25  # of the font size, from the baseline
HIDE_COLOR = (1.0, 1.0, 1.0)  # a word cut by the band's right edge is painted over


def _ink_lines(page: pymupdf.Page) -> list[pymupdf.Rect]:
    """Each text line's box from its baselines: cap height above, descenders below. The
    boxes MuPDF reports use the fonts' full ascent and descent, so lines one above the
    other overlap there, and no edge between them would cut neither."""
    import pymupdf

    from readablestem.pipeline import glyph_boxes
    from readablestem.pipeline.page_type import drawn_size

    out = []
    for block in glyph_boxes.dict_blocks(page, flags=pymupdf.TEXT_MEDIABOX_CLIP):
        for line in block.get("lines", []):
            spans = [s for s in line.get("spans", []) if s.get("text", "").strip()]
            if not spans:
                continue
            x0, _, x1, _ = line["bbox"]
            y0 = min(s["origin"][1] - INK_ABOVE * drawn_size(s) for s in spans)
            y1 = max(s["origin"][1] + INK_BELOW * drawn_size(s) for s in spans)
            out.append(pymupdf.Rect(x0, y0, x1, y1))
    return out


def snap_band(
    page: pymupdf.Page, area: pymupdf.Rect, keep: pymupdf.Rect | None = None
) -> tuple[pymupdf.Rect, list[pymupdf.Rect]]:
    """`area` with its top and bottom moved so it cuts no line of text, and the words its
    right edge would cut (to be painted over, so each line ends on a whole word, as
    ragged as left-aligned text). A line across the top edge comes in whole (the line
    just above a heading is context worth seeing), and with no line above `keep` (the
    heading) the band starts just above it; a line across the bottom edge is left out,
    unless it is the first line below the heading. A word across the left edge moves
    that edge out to take it in. Only lines that share some width with the area count,
    so the next column is not pulled in. No edge moves more than `SNAP_MAX_GROW_PT`."""
    import pymupdf

    from readablestem.pipeline import glyph_boxes

    pad = SNAP_PAD_PT
    top, bottom, left, right = area.y0, area.y1, area.x0, area.x1
    beside = sorted(
        (r for r in _ink_lines(page) if r.x1 > left and r.x0 < right), key=lambda r: r.y0
    )
    head_top = keep.y0 if keep is not None else top
    head_bottom = keep.y1 if keep is not None else top
    above = [r for r in beside if r.y1 <= head_top + 0.5]
    under = [r for r in beside if r.y0 >= head_bottom - 0.5]
    across_top = [r for r in above if r.y0 < top < r.y1]
    if across_top:
        top = max(min(r.y0 for r in across_top) - pad, area.y0 - SNAP_MAX_GROW_PT)
    elif keep is not None and not [r for r in above if r.y0 >= top]:
        # No line above the heading in the band: only space, or a rule from a box
        # above. Start just above the heading instead.
        top = max(top, keep.y0 - SNAP_ABOVE_PT)
    across_bottom = [r for r in under if r.y0 < bottom < r.y1]
    if across_bottom:
        # The first line under the heading comes in whole; any later one is left out.
        cut = across_bottom[0]
        first = cut is under[0]
        bottom = min(cut.y1 + pad, area.y1 + SNAP_MAX_GROW_PT) if first else cut.y0 - pad
    words = [
        pymupdf.Rect(w[:4])
        for w in glyph_boxes.words(page, flags=pymupdf.TEXT_MEDIABOX_CLIP)
        if w[3] > top + 0.5 and w[1] < bottom - 0.5
    ]
    across_left = [w.x0 for w in words if w.x0 < left < w.x1]
    if across_left:
        left = max(min(across_left) - pad, area.x0 - SNAP_MAX_GROW_PT)
    hide = [_cover(w) for w in words if w.x0 < right < w.x1]
    return pymupdf.Rect(left, top, right, bottom) & page.rect, hide


def _cover(word: pymupdf.Rect) -> pymupdf.Rect:
    """What to paint over to hide a word. Descenders can reach below a word's box (a "p"
    in Times), so a little more than the box."""
    import pymupdf

    return pymupdf.Rect(word.x0 - 0.6, word.y0 - 1.0, word.x1 + 0.6, word.y1 + 0.3 * word.height)


def cut_words(page: pymupdf.Page, area: pymupdf.Rect) -> list[pymupdf.Rect]:
    """What to paint over so no word shows cut at the left or right edge of `area` (an
    equation's compare crop: its edges stay where they are, so the proposal drawn under
    it keeps its scale)."""
    import pymupdf

    from readablestem.pipeline import glyph_boxes

    out = []
    for w in glyph_boxes.words(page, flags=pymupdf.TEXT_MEDIABOX_CLIP):
        word = pymupdf.Rect(w[:4])
        if not area.y0 < (word.y0 + word.y1) / 2 < area.y1:
            continue  # the line above or below: its cover would take a "q" of this line with it
        if word.x0 < area.x0 < word.x1 or word.x0 < area.x1 < word.x1:
            out.append(_cover(word))
    return out


def render(
    data: bytes,
    *,
    page: int,
    zoom: float,
    max_side: int,
    clip: tuple[float, float, float, float] | None = None,
    mark: tuple[float, float, float, float] | None = None,
    chars: str = "",
    box: tuple[float, float, float, float] | None = None,
    snap: bool = False,
    trim: bool = False,
) -> bytes:
    """PNG of one page (0-based), or of `clip` on it, at `zoom` pixels per point, its long
    side capped at `max_side` (and `RENDER_MAX_SIDE_PX`). `box` is outlined as a whole
    (a heading among the lines around it); with `snap` the clip is first moved to whole
    lines and words round it (`snap_band`); with `trim` the words its side edges cut are
    painted over (`cut_words`). Raises ProbeRejected."""
    import pymupdf

    doc = _open(data)
    try:
        if not 0 <= page < doc.page_count:
            raise ProbeRejected("no_such_page")
        current = doc[page]
        turn_page(current)  # the page as layout read it (a page saved sideways is turned)
        if max(current.rect.width, current.rect.height) > MAX_PAGE_SIDE_PT:
            raise ProbeRejected("page_too_large")
        area = current.rect if clip is None else pymupdf.Rect(clip) & current.rect
        if snap and clip is not None:
            keep = pymupdf.Rect(box) if box is not None else None
            area, hide = snap_band(current, area, keep)
            # in this child's copy only: it is never saved
            _draw_rects(current, hide, color=None, fill=HIDE_COLOR, width=0)
        elif trim and clip is not None:
            _draw_rects(current, cut_words(current, area), color=None, fill=HIDE_COLOR, width=0)
        if area.is_empty or area.width < 0.5 or area.height < 0.5:
            raise ProbeRejected("empty_region")
        side = min(max_side, RENDER_MAX_SIDE_PX)
        # MuPDF rounds the clip outwards to whole pixels: one pixel of headroom.
        scale = min(zoom, RENDER_MAX_ZOOM, (side - 1) / max(area.width, area.height))
        if mark is not None and chars:
            wanted = {_fold(c) for c in chars}
            _outline_glyphs(current, pymupdf.Rect(mark), wanted, GLYPH_MARK_WIDTH_PX / scale)
        if box is not None:
            gap = 2 * MARK_GAP_PT
            x0, y0, x1, y1 = box
            outline = pymupdf.Rect(x0 - gap, y0 - gap, x1 + gap, y1 + gap)
            current.draw_rect(outline, color=MARK_COLOR, width=MARK_WIDTH_PX / scale)
        pixmap = current.get_pixmap(matrix=pymupdf.Matrix(scale, scale), clip=area, alpha=False)
        return pixmap.tobytes("png")
    finally:
        doc.close()


def _catalog_keys(doc: pymupdf.Document) -> dict[str, str]:
    """The catalog keys of the source that the part keeps (`Document.select` drops them):
    `/Lang`, a fact about the document that the conversion reads (the language of the text, of
    a short text it cannot detect, and what the job page tells an instructor), `/MarkInfo`
    (without its `/Marked true` the part's structure tree is not read, `pipeline.tagged.read`),
    the key that says the file's tree was dropped for its cost (`structure_bound.IGNORED_KEY`, of
    a file stored before the tree was moved) and the key that says MuPDF repaired the file it was
    cut from (`core.structure_move`). The private key holding the tree is put back by
    `tagged_cut` (`TreeCut.attach`).
    The rest of what `select` drops is read from no part: `/ViewerPreferences`, `/Metadata`,
    `/OutputIntents`, `/PageMode`, `/OpenAction` and `/AcroForm` (a form's fields are the
    widgets on the page, which `select` leaves). `/Outlines` and the named destinations are cut
    to the part's pages and written back (`_kept_outline`, `_kept_names`), `/PageLabels` are set
    again (`extract`); `/OCProperties` and the document information (the title) `select` keeps."""
    import pymupdf

    catalog = doc.pdf_catalog()
    keys: dict[str, str] = {}
    try:
        kind, value = doc.xref_get_key(catalog, "MarkInfo/Marked")
        if kind == "bool" and value.strip() == "true":
            keys["MarkInfo"] = "<< /Marked true >>"
        kind, value = doc.xref_get_key(catalog, structure_bound.IGNORED_KEY)
        if kind == "name" and value.lstrip("/") in structure_bound.REASONS:  # its tree was dropped
            keys[structure_bound.IGNORED_KEY] = "/" + value.lstrip("/")
        kind, value = doc.xref_get_key(catalog, structure_move.REPAIRED_KEY)
        if kind == "bool" and value.strip() == "true":
            keys[structure_move.REPAIRED_KEY] = "true"
        kind, value = doc.xref_get_key(catalog, "Lang")
        if kind == "string":
            keys["Lang"] = pymupdf.get_pdf_str(value)
        elif kind == "name":
            keys["Lang"] = value
    except Exception:  # a malformed catalog is one without these keys
        return {}
    return keys


def _restore_catalog_keys(doc: pymupdf.Document, keys: dict[str, str], *, tagged: bool) -> None:
    """Put the kept keys back. `/MarkInfo` says the part is tagged, so it goes back only when the
    part's own structure tree resolves (`tagged`); `/Lang` is the document's whatever the tags."""
    catalog = doc.pdf_catalog()
    for key, value in keys.items():
        if tagged or key != "MarkInfo":
            doc.xref_set_key(catalog, key, value)


MAX_KEPT_NAMES = 100_000  # named destinations written to a part


def _kept_outline(doc: pymupdf.Document, pages: list[int]) -> list[list[Any]]:
    """The outline entries that land on `pages`, with their pages as numbers in the part (1-based),
    and the entries above them, which lead nowhere (page -1) when their own page is not in the part:
    without "1" the outline of a part that begins at 1.1 would not say how deep 1.1 is. The
    conversion reads the levels of the headings from it (`pipeline.outline`)."""
    index = {p: i for i, p in enumerate(pages)}
    kept: list[list[Any]] = []
    above: list[list[Any]] = []  # the entries this one stands under that are not kept yet
    try:
        for entry in doc.get_toc(simple=True):
            level, title, target = int(entry[0]), str(entry[1]), int(entry[2]) - 1
            above = [e for e in above if e[0] < level]
            if target in index:
                kept += [*above, [level, title, index[target] + 1]]
                above = []
            else:
                above.append([level, title, -1])
    except Exception as exc:  # a broken outline is one the part does not have
        log.warning("pdf_probe: the outline could not be read: %s", type(exc).__name__)
        return []
    return kept


def _kept_names(doc: pymupdf.Document, pages: list[int]) -> list[tuple[str, int, float, float]]:
    """The named destinations (name, page of the part, x, y) that land on `pages`: the footnote
    anchors `pipeline.named_links` reads. Only plain ASCII names are kept (a name tree is sorted
    by the bytes of its keys)."""
    index = {p: i for i, p in enumerate(pages)}
    found: list[tuple[str, int, float, float]] = []
    try:
        for name, dest in doc.resolve_names().items():
            page, to = dest.get("page"), dest.get("to")
            if page in index and to is not None and name.isascii():
                found.append((name, index[page], float(to[0]), float(to[1])))
    except Exception as exc:  # a broken name tree: no names
        log.warning("pdf_probe: the named destinations could not be read: %s", type(exc).__name__)
        return []
    return sorted(found)[:MAX_KEPT_NAMES]


def _write_names(doc: pymupdf.Document, names: list[tuple[str, int, float, float]]) -> None:
    import pymupdf

    if not names:
        return
    entries = " ".join(
        f"{pymupdf.get_pdf_str(name)} [{doc.page_xref(page)} 0 R /XYZ {x:.3f} {y:.3f} 0]"
        for name, page, x, y in names
    )
    doc.xref_set_key(doc.pdf_catalog(), "Names", f"<< /Dests << /Names [{entries}] >> >>")


def _drop_outside_links(doc: pymupdf.Document, pages: list[int]) -> None:
    """Delete, on the pages kept, the links whose destination page the part does not hold: they
    would keep that page, and what it holds, in the part. The links of a page are read from its
    `/Annots` and taken out of it in one pass: `Page.get_links` finds each link's object number
    by listing the page's annotations again, and `Page.delete_link` moves the rest of the array
    and reads the links again, so a page of 2,000 links took 5 s and one of 8,000 would take
    the whole time an upload's cut may have. An `/Annots` that is an object of its own may be
    the array of many pages: it is read and rewritten once, in place (`tagged_cut.put_array`),
    and each annotation's destination is looked at once however many times it is listed, so
    the work is that of the distinct entries (about 3 us each), not of the pages times the
    entries (50 pages of one array of 100,000 entries took 44 s)."""
    import pymupdf

    m = pymupdf.mupdf
    pdf = pymupdf._as_pdf_document(doc)
    keep = {doc.page_xref(n) for n in pages}
    index = {doc.page_xref(n): n for n in range(doc.page_count)}
    names: dict[str, dict] | None = None  # the named destinations, read where a link names one
    done: set[int] = set()  # the `/Annots` objects already cut
    outside: dict[int, bool] = {}  # annotation number -> its destination is a page not kept
    for number in pages:
        page = m.pdf_lookup_page_obj(pdf, number)
        annots = m.pdf_dict_get(page, m.PDF_ENUM_NAME_Annots)
        if not m.pdf_is_array(annots):
            continue
        shared = int(m.pdf_to_num(annots))  # 0 where the array is written into the page
        if shared in done:
            continue
        if shared:
            done.add(shared)
        entries = [m.pdf_array_get(annots, i) for i in range(m.pdf_array_len(annots))]
        gone: set[int] = set()
        for annot in entries:
            if not m.pdf_is_dict(annot) or int(m.pdf_to_num(annot)) == 0:
                continue
            numbered = int(m.pdf_to_num(annot))
            if numbered not in outside:
                dest = _goto_dest(m, annot)
                target = -1
                if m.pdf_is_array(dest):
                    target = int(m.pdf_to_num(m.pdf_array_get(dest, 0)))
                elif m.pdf_is_name(dest) or m.pdf_is_string(dest):
                    if names is None:
                        names = _named_destinations(doc)
                    found = names.get(m.pdf_to_text_string(dest))
                    target = doc.page_xref(found["page"]) if found and found["page"] >= 0 else -1
                outside[numbered] = target in index and target not in keep
            if outside[numbered]:
                gone.add(numbered)
        if gone:
            kept = [a for a in entries if int(m.pdf_to_num(a)) not in gone]
            tagged_cut.put_array(m, pdf, page, m.PDF_ENUM_NAME_Annots, kept)
            for xref in gone:
                m.pdf_delete_object(pdf, xref)


def _goto_dest(m: Any, annot: Any) -> Any:
    """The destination of a link annotation that goes to a place in the file: its `/Dest`, or the
    `/D` of a `GoTo` action; null for any other annotation."""
    if m.pdf_to_name(m.pdf_dict_get(annot, m.PDF_ENUM_NAME_Subtype)) != "Link":
        return m.PdfObj()
    dest = m.pdf_dict_get(annot, m.PDF_ENUM_NAME_Dest)
    if dest.m_internal:
        return dest
    action = m.pdf_dict_get(annot, m.PDF_ENUM_NAME_A)
    if m.pdf_is_dict(action) and m.pdf_to_name(m.pdf_dict_get(action, m.PDF_ENUM_NAME_S)) == "GoTo":
        return m.pdf_dict_get(action, m.PDF_ENUM_NAME_D)
    return m.PdfObj()


def _named_destinations(doc: pymupdf.Document) -> dict[str, dict]:
    try:
        return dict(doc.resolve_names())
    except Exception as exc:  # a broken name tree: no names
        log.warning("pdf_probe: the named destinations could not be read: %s", type(exc).__name__)
        return {}


def extract(
    data: bytes, pages: list[int], *, shrink: bool = False, max_bytes: int = sys.maxsize
) -> bytes:
    """A PDF of just `pages` (0-based, no repeats, in this order). Raises ProbeRejected.
    The part is a small PDF of its pages: its structure tree is cut to them (`tagged_cut`) or,
    when that cannot be done right, left out and the part not marked as tagged; its outline and
    named destinations are the source's that land on them; the links to other pages are gone.
    With `shrink`, a part still over `max_bytes` has its pictures made smaller once more."""
    doc = _open(data)
    try:
        if not pages or len(set(pages)) != len(pages):
            raise ProbeRejected("no_such_page")
        if any(p < 0 or p >= doc.page_count for p in pages):
            raise ProbeRejected("no_such_page")
        labels = [doc[p].get_label() for p in pages]  # `select` drops them
        kept = _catalog_keys(doc)  # so does it drop the catalog keys the conversion reads
        outline = _kept_outline(doc, pages)
        names = _kept_names(doc, pages)
        _drop_outside_links(doc, pages)
        cut = tagged_cut.prune(doc, pages)  # before `select`: it would work on the whole tree
        doc.select(pages)
        _restore_catalog_keys(doc, kept, tagged=cut is not None and cut.attach(doc))
        if outline and doc.get_toc(simple=True) != outline:  # only where `select` dropped it
            doc.set_toc(outline)
        _write_names(doc, names)
        if any(labels):  # keep the printed page numbers: the part is read as pages of the file
            doc.set_page_labels(
                [
                    {"startpage": i, "prefix": label, "style": "", "firstpagenum": 1}
                    for i, label in enumerate(labels)
                ]
            )
        if shrink:
            from readablestem.web import shrink_pictures

            shrink_pictures.shrink(doc)
        # garbage=2 drops the objects nothing reaches; 3 also merges equal objects, which
        # took 3 s for 8,000 links on a page and 24 s for 20,000, to save 0.02% of a part's
        # size (the median of 100 course parts)
        part = doc.tobytes(garbage=2, deflate=True)
        if shrink and len(part) > max_bytes:
            shrink_pictures.shrink(doc, shrink_pictures.DPI_TO_FIT)
            part = doc.tobytes(garbage=2, deflate=True)
        return part
    finally:
        doc.close()


REGION_TEXT_MAX_CHARS = 2000


def region_text(data: bytes, *, page: int, clip: tuple[float, float, float, float]) -> str:
    """The words of page `page` (0-based) whose middle lies inside `clip`, in reading order,
    one space between words and between lines; at most `REGION_TEXT_MAX_CHARS` characters.
    Raises ProbeRejected."""
    import pymupdf

    from readablestem.pipeline import glyph_boxes
    from readablestem.pipeline.page_type import actualtext_flag

    doc = _open(data)
    try:
        if not 0 <= page < doc.page_count:
            raise ProbeRejected("no_such_page")
        current = doc[page]
        turn_page(current)  # the page as layout read it (a page saved sideways is turned)
        if max(current.rect.width, current.rect.height) > MAX_PAGE_SIDE_PT:
            raise ProbeRejected("page_too_large")
        area = pymupdf.Rect(clip) & current.rect
        found = []
        # the words' boxes as layout has them (`glyph_boxes`): a raw box of a word set in a flipped
        # font reaches 20 em from its line, and its middle then falls outside the box drawn round it
        for x0, y0, x1, y1, word, block, line, number in glyph_boxes.words(
            current, flags=pymupdf.TEXT_MEDIABOX_CLIP | actualtext_flag(current)
        ):
            if area.x0 <= (x0 + x1) / 2 <= area.x1 and area.y0 <= (y0 + y1) / 2 <= area.y1:
                found.append((block, line, number, word))
        found.sort(key=lambda w: w[:3])
        return " ".join(w[3] for w in found)[:REGION_TEXT_MAX_CHARS]
    finally:
        doc.close()


def _rect(value: str) -> tuple[float, float, float, float]:
    x0, y0, x1, y1 = (float(v) for v in value.split(","))
    return x0, y0, x1, y1


def _page_answer(data: bytes, words: list[str], *, max_pages: int) -> dict[str, object]:
    """What `inspect` says of `data`, as the answer the parent reads. `words`: `image_pages`
    (scanned and handwritten pages are accepted, and counted), then the most pages of a file they
    are counted in."""
    images = "image_pages" in words
    count_to = int(words[1]) if len(words) > 1 else None
    try:
        pages, image_pages = inspect(
            data, max_pages=max_pages, allow_image_pages=images, count_to=count_to
        )
    except ProbeRejected as exc:
        return _refused(exc)
    except Exception as exc:
        return _refused(_unreadable(exc))
    answer: dict[str, object] = {"ok": True, "pages": pages}
    if images:
        answer["image_pages"] = {
            "scanned": image_pages.scanned,
            "handwritten": image_pages.handwritten,
            "unread": image_pages.unread,
            "unanalysed": image_pages.unanalysed,
        }
    return answer


def _refused(exc: ProbeRejected) -> dict[str, object]:
    answer: dict[str, object] = {"ok": False, "code": exc.code}
    if exc.pages is not None:
        answer["pages"] = exc.pages
    return answer


def _check_main(args: list[str]) -> int:
    """The `check` mode (module text): the checks that load no page, the moved bytes, and, once
    the parent has them all, the page checks. The arguments are the page limit, the upload's
    size, the most bytes a stored file may be ("-": no limit; moved bytes over
    `structure_move.moved_cap` are "too_large") and the words of `_page_answer`."""
    import pymupdf

    pymupdf.set_messages(stream=sys.stderr)  # stdout holds the answers and the bytes, no more
    out = sys.stdout.buffer
    max_pages, size, limit = int(args[0]), int(args[1]), args[2]
    data = sys.stdin.buffer.read(size)
    limit_memory(move_limit(len(data)))
    moved = b""
    try:
        if not data:
            raise ProbeRejected("empty")
        if not looks_like_pdf(data):
            raise ProbeRejected("not_pdf")
        pages = check_file(data, max_pages=max_pages)
        moved = structure_move.move(data, limit=None if limit == "-" else int(limit))
        answer: dict[str, object] = {"ok": True, "pages": pages, "bytes": len(moved)}
    except ProbeRejected as exc:
        answer = _refused(exc)
    except structure_move.NotMoved as exc:
        answer = _refused(_refusal(exc))
    except Exception as exc:  # anything MuPDF raises; one that ran out of memory: too much
        answer = _refused(_unreadable(exc))
    # the answer line and the bytes are written one after the other: no copy of the whole output
    out.write(json.dumps(answer).encode() + b"\n")
    out.write(moved)
    out.flush()
    if not moved:
        return 0
    del data
    # The parent ends stdin when it holds every byte. Until then no page is loaded: what a page
    # could make this process do to its own output would reach bytes still in the pipe.
    sys.stdin.buffer.read(1)
    give_back_memory()  # the file as objects: hundreds of MB for one with many of them
    # The page checks' own cap, whatever the file's size. Where the move took more, that address
    # space is still this process's: it can be used again, and none can be added.
    limit_memory(MEMORY_LIMIT_BYTES)
    answer = _page_answer(moved, args[3:], max_pages=max_pages)
    out.write(json.dumps(answer).encode() + b"\n")
    return 0


def _render_main(args: list[str], data: bytes) -> int:
    page, zoom, max_side = int(args[0]), float(args[1]), int(args[2])
    options = dict(zip(args[3::2], args[4::2], strict=False))
    chars = "".join(chr(int(h, 16)) for h in options.get("--chars", "").split(",") if h)
    png = render(
        data,
        page=page,
        zoom=zoom,
        max_side=max_side,
        clip=_rect(options["--clip"]) if "--clip" in options else None,
        mark=_rect(options["--mark"]) if "--mark" in options else None,
        chars=chars,
        box=_rect(options["--box"]) if "--box" in options else None,
        snap=options.get("--snap") == "1",
        trim=options.get("--trim") == "1",
    )
    sys.stdout.buffer.write(png)
    return 0


def _looks_main(args: list[str], data: bytes) -> int:
    """The `looks` mode (module text). The file is opened again for each region, as a child for
    each did: a page that was turned to be read is not turned twice."""
    for region in args[2:]:
        page, _, box = region.partition(":")
        try:
            png = render(
                data,
                page=int(page),
                zoom=float(args[0]),
                max_side=int(args[1]),
                clip=_rect(box) if box else None,
            )
            said = hashlib.sha256(png).hexdigest()
        except ProbeRejected as exc:
            if exc.code == "too_large":  # no room left, which a new child may have
                raise
            said = "-"
        sys.stdout.write(said + "\n")
        sys.stdout.flush()  # the parent gives each region its own time
    return 0


def _read_pdf(cap: bool) -> bytes:
    """The PDF on stdin. Where the parent says the server vouches it is moved, `for_pages` takes
    it as it is; every other bytes are moved by this child, so with `cap` (this process is the
    child) it has the address space of a move (`move_limit`), the probe's where it does not
    move."""
    data = sys.stdin.buffer.read()
    told = structure_move.told_moved()
    if told:
        structure_move.trust(data)
    if cap:
        limit_memory(MEMORY_LIMIT_BYTES if told else move_limit(len(data)))
    return data


def _wait_main(cap: bool) -> int:
    """The `wait` mode (module text)."""
    # what the questions load, so that none of them waits for it
    import pymupdf  # noqa: F401

    from readablestem.pipeline import glyph_boxes, page_type  # noqa: F401

    line = sys.stdin.buffer.readline()
    if not line.endswith(b"\n"):  # the server ended first
        return 0
    question = json.loads(line)
    if question["moved"]:
        os.environ[MOVED_ENV] = "1"
    sys.stdout.buffer.write(TAKEN)
    sys.stdout.buffer.flush()
    return main(question["args"], cap=cap)


def main(argv: list[str] | None = None, *, cap: bool = False) -> int:
    args = sys.argv[1:] if argv is None else argv
    if args == ["wait"]:
        return _wait_main(cap)
    if args and args[0] == "extract":
        data = _read_pdf(cap)
        try:
            wanted = [int(p) for p in args[1].split(",")]
            most = int(args[2])  # 0: the pictures stay as they are
            part = extract(data, wanted, shrink=most > 0, max_bytes=most)
        except Exception:  # ProbeRejected, bad arguments, anything MuPDF raises
            return RENDER_FAILED
        sys.stdout.buffer.write(part)
        return 0
    if args and args[0] == "check":
        return _check_main(args[1:])
    if args and args[0] in {"render", "looks", "sizes", "text", "outline"}:
        data = _read_pdf(cap)
        try:
            if args[0] == "render":
                return _render_main(args[1:], data)
            if args[0] == "looks":
                return _looks_main(args[1:], data)
            if args[0] == "text":
                said = region_text(data, page=int(args[1]), clip=_rect(args[2]))
                sys.stdout.write(json.dumps({"ok": True, "text": said}) + "\n")
                return 0
            if args[0] == "outline":
                sys.stdout.write(json.dumps({"ok": True, "starts": outline_starts(data)}) + "\n")
                return 0
            sizes = page_sizes(data)
        except Exception:  # ProbeRejected, bad arguments, anything MuPDF raises
            return RENDER_FAILED
        sys.stdout.write(json.dumps({"ok": True, "sizes": sizes}) + "\n")
        return 0
    data = _read_pdf(cap)
    answer = _page_answer(data, args[1:], max_pages=int(args[0]) if args else 1)
    sys.stdout.write(json.dumps(answer) + "\n")
    return 0


if __name__ == "__main__":
    # here, not in main(): never cap a process that imports this module. The `check` child caps
    # itself once it knows how large the file is (`move_limit`), and so does every child that has
    # to move what it is given (`_read_pdf`)
    try:
        status = main(cap=True)
    except MemoryError:  # the address-space cap ended an allocation outside any handler of main's
        status = EXIT_OUT_OF_MEMORY
    raise SystemExit(status)

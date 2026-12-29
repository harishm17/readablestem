"""Reading the PDF: opening it under the one lock PyMuPDF needs, the small cache of opened
documents, the child-process probe that runs before a page is parsed in this process, the
content budget, page selection, and the public readers that cut a region or a line out of a
page (`crop`, `crop_line`, `line_across`, `render_page`, `page_ink`, `release`).
"""

from __future__ import annotations

import hashlib
import math
import re
import signal
import subprocess
import sys
import threading
import time
from collections import OrderedDict
from collections.abc import Callable, Generator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Any

import pymupdf
from PIL import Image

from readablestem.core import content_budget, structure_move
from readablestem.core.childenv import child_env
from readablestem.core.types import BBox, Element
from readablestem.pipeline import glyph_boxes, page_type
from readablestem.pipeline.layout.context import LayoutError

DOCUMENT_CACHE_SIZE = 4
DOCUMENT_CACHE_TTL_S = 120.0  # a cached document unused for this long is closed
# The most characters and boxes kept with a cached document (`page_type.Unseen`), about 30 MB.
MAX_UNSEEN_KEPT = 100_000
PROBE_TIMEOUT_S = 60.0  # longest a child process may take to open and render the pages ...

# ... plus this for each page after the first: a page of 86,000 strokes takes about a second
# (30 of them 30 s on a fast core), a page of text a few hundredths. Over the limit the
# error is "too_complex", not "unreadable": the file is fine, it asks for too much.
PROBE_PER_PAGE_S = 2.0

# When the probe of all the pages fails, the search for the failing pages (`probe_failures`)
# starts at most this many more probes and runs at most this many seconds, whichever ends
# first; past either the whole file fails, as it did before the search existed. 40 probes
# find one bad page of a file of any size up to 1,000,000 pages (2 per halving, so 2 *
# ceil(log2 n)), two bad pages in 100, and every bad page of a file of up to 20 pages; a
# page that hangs costs its whole time limit each time it is in a probe, so the clock is
# the bound that matters there. A probe's own time limit is cut to what is left of the
# seconds, so the search never runs past them (the probe of all the pages before it has
# its own limit).
PROBE_SEARCH_MAX = 40
PROBE_SEARCH_S = 300.0
PROBE_ZOOM = 1.0  # trial render at 72 dpi: the crash is in building the page display list

# ... but never more than this many pixels on the long side (crop's own cap), so a huge
# page box (MuPDF accepts 18000 pt) does not need a gigabyte of pixels: the display list,
# where the crash is, is built whatever the zoom.
PROBE_MAX_SIDE_PX = 2048

# Address space the probe child may use (768 MB, like the upload probe in
# web/pdf_probe.py), plus room for the PDF itself, which it holds twice.
PROBE_MEMORY_BYTES = 768 * 1024 * 1024

CROP_PAD = 2.0  # crop's padding around an element box (pt)
CROP_MAX_SIDE_PX = 2048  # the long side of a crop, and of the line crop, at most
TEXT_FLAGS = page_type.TEXT_FLAGS  # whitespace kept, clipped to the CropBox, glyph boxes
_LANG = re.compile(r"^[A-Za-z]{2,3}(?:-[A-Za-z0-9]{1,8})*$")
_LOCK = threading.RLock()  # PyMuPDF is not thread-safe: one PyMuPDF call at a time
# Held from the draw of a page reader picture over `LARGE_PIXELS` until it is shrunk. Taken
# before `_LOCK`, never by a thread that holds `_LOCK`.
_LARGE = threading.Lock()


def _zoom(zoom: float, turn: int) -> pymupdf.Matrix:
    """The scale of a crop, and the turn clockwise (0, 90 or 270 degrees) that reads it."""
    matrix = pymupdf.Matrix(zoom, zoom)
    return matrix.prerotate(turn) if turn else matrix


def padded(element: Element) -> pymupdf.Rect:
    x0, y0, x1, y1 = element.bbox
    return pymupdf.Rect(x0 - CROP_PAD, y0 - CROP_PAD, x1 + CROP_PAD, y1 + CROP_PAD)


def crop(
    pdf_bytes: bytes,
    element: Element,
    *,
    dpi: int = 200,
    tag_dpi: bool = False,
    region: BBox | None = None,
) -> bytes:
    """PNG of the element's region (padded), long side capped at `CROP_MAX_SIDE_PX`.

    The region is `region` when given (`edges.clear_region`), else `element.bbox` grown by
    `CROP_PAD` points on every side; it is clipped to the page, rendered at `dpi` on a white
    background, then scaled down if its long side would exceed `CROP_MAX_SIDE_PX`. Opened documents
    are cached (see `release`), so cropping every element of one PDF parses it once. A page
    is only rendered here after it rendered in a child process (`analyze` already did that for
    the pages it analysed). Safe to call from
    several threads, but calls are serialised by the module lock, so there is nothing to
    gain from a thread pool here. `tag_dpi`: write the resolution it was cut at into the PNG
    header (pHYs), so whoever shows it can size it (`pipeline.equation_scale.png_dpi`); the
    default leaves the header as MuPDF writes it.
    """
    if dpi <= 0:
        raise ValueError("crop needs dpi > 0")
    with _cached_page(pdf_bytes, element.page) as page:
        if page is None:
            raise ValueError(f"element page {element.page} is not in the PDF")
        clip = pymupdf.Rect(region) if region is not None else padded(element)
        clip &= page.rect
        if clip.is_empty or clip.width < 0.5 or clip.height < 0.5:
            raise ValueError("element region is empty or outside the page")
        # MuPDF rounds the clip outwards to whole pixels, so leave one pixel of headroom.
        zoom = min(dpi / 72.0, (CROP_MAX_SIDE_PX - 1) / max(clip.width, clip.height))
        # A table set sideways on an upright page is cut turned, so it reads upright.
        turn = element.table.turned if element.table is not None else 0
        pixmap = glyph_boxes.draw(page, matrix=_zoom(zoom, turn), clip=clip, alpha=False)
        if max(pixmap.width, pixmap.height) > CROP_MAX_SIDE_PX:  # defensive; rounding only
            zoom *= (CROP_MAX_SIDE_PX - 1) / max(pixmap.width, pixmap.height)
            pixmap = glyph_boxes.draw(page, matrix=_zoom(zoom, turn), clip=clip, alpha=False)
        if tag_dpi:
            pixmap.set_dpi(round(zoom * 72), round(zoom * 72))
        return pixmap.tobytes("png")


# The most pixels `render_page_at` draws: a poster-sized page at 200 dpi is tens of megapixels
# held under the lock, and PIL refuses a picture over about 179 million.
MAX_RENDER_PIXELS = 100_000_000


# A picture over this many pixels is alive alone, among those of all the threads that read pages: a
# photograph saved at one point a pixel is drawn at 100 million, 300 MB in MuPDF and 400 MB more
# in PIL, and a few at once are more than a conversion may have. A letter page is 3.7 million at
# 200 dpi and 15 million at 400, so the pages of an ordinary document never wait for it.
LARGE_PIXELS = 25_000_000


def render_page_at(
    pdf_bytes: bytes, page: int, *, dpi: int, shrink: Callable[[Image.Image], Image.Image]
) -> Image.Image:
    """The whole page on white at `dpi`, in RGB, lowered only when the page would be more than
    `MAX_RENDER_PIXELS` pixels at it, after `shrink` (the caller sizes the picture it sends:
    `page_reader.fit_picture`), which takes no lock: at most one picture over `LARGE_PIXELS` is
    alive until then. Same document cache, turn and lock as `render_page`."""
    if dpi <= 0:
        raise ValueError("render_page_at needs dpi > 0")
    with _cached_page(pdf_bytes, page) as sheet:
        if sheet is None:
            raise ValueError(f"page {page} is not in the PDF")
        matrix, large = _scale(sheet.rect, dpi)
        image = None if large else _image(_draw_fresh(sheet, matrix))
    if image is None:
        return _shrunk_alone(pdf_bytes, page, matrix, None, shrink)
    return shrink(image)


def _scale(area: pymupdf.Rect, dpi: int) -> tuple[pymupdf.Matrix, bool]:
    """The scale that draws `area` at `dpi`, within `MAX_RENDER_PIXELS`, and whether the picture
    is over `LARGE_PIXELS`."""
    zoom = dpi / 72.0
    pixels = area.width * area.height * zoom * zoom
    if pixels > MAX_RENDER_PIXELS:
        zoom *= (MAX_RENDER_PIXELS / pixels) ** 0.5
    return pymupdf.Matrix(zoom, zoom), pixels > LARGE_PIXELS


def _shrunk_alone(
    pdf_bytes: bytes,
    page: int,
    matrix: pymupdf.Matrix,
    clip: pymupdf.Rect | None,
    shrink: Callable[[Image.Image], Image.Image],
) -> Image.Image:
    """A large picture drawn and shrunk while no other is alive. Nothing here keeps a name for the
    full one: it is gone before the next is drawn. Do not call with `_LOCK` held."""

    def drawn() -> Image.Image:
        with _cached_page(pdf_bytes, page) as sheet:
            if sheet is None:
                raise ValueError(f"page {page} is not in the PDF")
            return _image(_draw_fresh(sheet, matrix, clip))

    with _LARGE:
        return shrink(drawn())


def _image(pixmap: pymupdf.Pixmap) -> Image.Image:
    """The picture `_draw_fresh` drew, for a caller that shrinks it: as a PNG it would be encoded
    here only to be decoded there."""
    return Image.frombytes("RGB", (pixmap.width, pixmap.height), pixmap.samples_mv)


def _draw_fresh(
    sheet: pymupdf.Page, matrix: pymupdf.Matrix, clip: pymupdf.Rect | None = None
) -> pymupdf.Pixmap:
    """Draw with MuPDF's caches emptied first (hold `_LOCK`). What MuPDF drew before (another
    page, a box, a crop) stays in its caches and can leave a few edge pixels one level
    different, so without this the same page or box gives different bytes depending on what was
    drawn before it (9 of 17 recorded pages, review 154 I4), and a recorded answer keyed by the
    picture would miss. Every page reader picture is drawn here. Today's `crop`, `crop_line`
    and `render_page` are not: emptying first moves their bytes on 13 of 17 pages, and their
    recorded answers replay as they are; they join this at the next full re-record.
    Text a person cannot see (almost white on white, or a point high) is washed out: a model
    can read it."""
    unseen = _CACHE.unseen(sheet)
    glyph_boxes.empty_store()
    pymupdf.TOOLS.glyph_cache_empty()
    pixmap = sheet.get_pixmap(matrix=matrix, clip=clip, alpha=False)
    turned = sheet.rotation_matrix * matrix
    faint, tiny = (
        [pymupdf.Rect(box) * turned for box in boxes] for boxes in (unseen.faint, unseen.tiny)
    )
    page_type.wash_out(pixmap, faint, tiny)
    return pixmap


def render_box_at(
    pdf_bytes: bytes,
    page: int,
    whole: tuple[int, int],
    box: tuple[float, float, float, float],
    *,
    pad: float,
    margin_px: float,
    dpi: int,
    shrink: Callable[[Image.Image], Image.Image],
) -> tuple[Image.Image, float] | None:
    """The part of the page a box names, on white at `dpi`, in RGB, after `shrink` (as in
    `render_page_at`), and the part's width in points. `box` is in the pixels of a picture of the
    whole page `whole` pixels across and down (the reader's `box:` coordinates); the part is the
    box widened on each side by `pad` of its own size plus `margin_px` picture pixels, cut to the
    page. Lowered only when the part would be more than `MAX_RENDER_PIXELS` pixels at `dpi`. None
    when nothing of the page is inside the box. Same document cache, turn and lock as
    `render_page`."""
    if dpi <= 0 or whole[0] <= 0 or whole[1] <= 0:
        raise ValueError("render_box_at needs dpi > 0 and a picture with a size")
    with _cached_page(pdf_bytes, page) as sheet:
        if sheet is None:
            raise ValueError(f"page {page} is not in the PDF")
        sx = sheet.rect.width / whole[0]
        sy = sheet.rect.height / whole[1]
        x0, y0, x1, y1 = box
        mx, my = (x1 - x0) * pad + margin_px, (y1 - y0) * pad + margin_px
        area = pymupdf.Rect((x0 - mx) * sx, (y0 - my) * sy, (x1 + mx) * sx, (y1 + my) * sy)
        area &= sheet.rect
        if area.is_empty:
            return None
        matrix, large = _scale(area, dpi)
        image = None if large else _image(_draw_fresh(sheet, matrix, area))
    if image is None:
        return _shrunk_alone(pdf_bytes, page, matrix, area, shrink), float(area.width)
    return shrink(image), float(area.width)


def without_covered(blocks: list[dict[str, Any]], sheet: pymupdf.Page) -> list[dict[str, Any]]:
    """A raw text dictionary's blocks, changed in place: without the characters nobody sees
    although their span looks visible (`page_type.Unseen`), each span with its `text`."""
    covered = page_type.unseen(sheet).covered
    for block in blocks:
        for line in block.get("lines", ()):
            for span in line["spans"]:
                span["chars"] = [c for c in span["chars"] if not page_type.is_covered(c, covered)]
                span["text"] = "".join(c["c"] for c in span["chars"])
            line["spans"] = [span for span in line["spans"] if span["chars"]]
    return blocks


def page_blocks(pdf_bytes: bytes, page: int) -> list[dict[str, Any]]:
    """The text blocks of the page's own text layer as PyMuPDF's "dict" extraction gives them
    (lines, spans, fonts, sizes, origins), default flags, without the characters nobody sees
    although their span looks visible: under a picture or a fill painted later, or in the
    colour of what is behind them (`page_type.Unseen`, what layout leaves out too).
    Where a font states a size nobody could read, the sizes and boxes are the drawn ones
    (`glyph_boxes.fit`). The codes of symbol fonts are as they are stored (the model has the
    picture); `rows.shown_blocks` has them read, for words that are shown to a person.
    Same document cache, turn and lock as `render_page`; [] for a page the file does not
    have."""
    with _cached_page(pdf_bytes, page) as sheet:
        if sheet is None:
            return []
        covered = page_type.unseen(sheet).covered
        plain = glyph_boxes.read_text(sheet, "dict")["blocks"]
        lines = (line for block in plain for line in block.get("lines", ()))
        small = any(span["size"] < page_type.TINY_PT for line in lines for span in line["spans"])
        if not covered and not small:
            return list(plain)
        raw = glyph_boxes.read_text(sheet, "rawdict")["blocks"]
        if small:
            glyph_boxes.fit(raw)
        return without_covered(raw, sheet)


def page_rotation(pdf_bytes: bytes, page: int) -> int:
    """The page's /Rotate in degrees (0 for a page the file does not have). The boxes of
    `page_blocks` are in unrotated page coordinates (`displayed` turns them)."""
    with _cached_page(pdf_bytes, page) as sheet:
        if sheet is None:
            return 0
        return int(sheet.rotation) % 360


def displayed(pdf_bytes: bytes, page: int, boxes: Sequence[BBox]) -> list[BBox]:
    """Boxes of `page_blocks` in display coordinates (`layout.check_page`'s): as the page is
    shown, after its /Rotate."""
    with _cached_page(pdf_bytes, page) as sheet:
        if sheet is None or not sheet.rotation % 360:
            return list(boxes)
        turned = [pymupdf.Rect(box) * sheet.rotation_matrix for box in boxes]
        return [(box.x0, box.y0, box.x1, box.y1) for box in turned]


def release(pdf_bytes: bytes | None = None) -> None:
    """Drop a cached document (or all of them with no argument).

    The cache holds the PDF bytes and the parsed document of recent `crop` calls. Entries
    also expire on their own after `DOCUMENT_CACHE_TTL_S` without use, but the pipeline
    should release a document as soon as its job finishes (in a `finally`), so user
    content does not linger in process memory.
    """
    with _LOCK:
        _CACHE.release(pdf_bytes)


def _quiet_mupdf() -> None:
    """Stop MuPDF printing parser errors and warnings to stdout. Hold `_LOCK`.

    They quote content-stream tokens and resource names from the PDF ("unknown keyword:
    'Jane...'"), and stdout goes to the service logs (privacy rule 1). The switch is
    process-wide, so it is set again on every call in case other code turned it back on.
    """
    pymupdf.TOOLS.mupdf_display_errors(False)
    pymupdf.TOOLS.mupdf_display_warnings(False)


@contextmanager
def _cached_page(pdf_bytes: bytes, number: int) -> Generator[pymupdf.Page | None]:
    """The page `number` of the cached document, upright, under the module lock with MuPDF's
    messages off, and its warnings reset on the way out; None when the file has no such page.
    The page is probed in a child process first (`_ensure_probed`), so no reader can extract
    from a page that was not: every reader of a cached page opens it here."""
    with _LOCK:
        _quiet_mupdf()
        try:
            key, doc = _CACHE.document(pdf_bytes)
            if not 0 <= number < doc.page_count:
                yield None
                return
            _ensure_probed(pdf_bytes, key, [number])
            yield _CACHE.page(key, number)
        finally:
            pymupdf.TOOLS.reset_mupdf_warnings()


@dataclass
class _Cached:
    data: bytes
    doc: pymupdf.Document
    used: float  # time.monotonic() of the last use
    turned: set[int] = field(default_factory=set)  # pages `page_type.turn_page` has seen
    unseen: dict[int, page_type.Unseen] = field(default_factory=dict)  # by page
    unseen_size: int = 0  # the characters and boxes in it


class _DocumentCache:
    """Opened documents for `crop`, at most `DOCUMENT_CACHE_SIZE`, each closed after
    `DOCUMENT_CACHE_TTL_S` without use. Every method expects the caller to hold `_LOCK`.

    The expiry runs on a daemon timer, so a long-lived worker that goes idle after a job
    does not keep that job's PDF in memory until the next request comes along.
    """

    def __init__(self) -> None:
        self.entries: OrderedDict[str, _Cached] = OrderedDict()
        self.timer: threading.Timer | None = None
        self.due = 0.0  # time.monotonic() at which the pending timer fires

    def __len__(self) -> int:
        return len(self.entries)

    def document(self, pdf_bytes: bytes) -> tuple[str, pymupdf.Document]:
        """(SHA-256 key, opened document) for these bytes, opening them if needed.

        Identity is checked first (the pipeline passes the same bytes object to every
        crop, so no hashing is needed); equal bytes from another object are found by hash.
        """
        now = time.monotonic()
        self.expire(now)
        key = next((k for k, e in self.entries.items() if e.data is pdf_bytes), None)
        if key is None:
            key = _digest(pdf_bytes)
        entry = self.entries.get(key)
        if entry is None:
            entry = _Cached(pdf_bytes, _open(pdf_bytes), now)
            self.entries[key] = entry
            while len(self.entries) > DOCUMENT_CACHE_SIZE:
                glyph_boxes.close(self.entries.popitem(last=False)[1].doc)
        entry.used = now
        self.entries.move_to_end(key)
        self.schedule()
        return key, entry.doc

    def page(self, key: str, number: int) -> pymupdf.Page:
        """A page of the cached document `key`, set upright if it was saved sideways
        (`page_type.turn_page`: the turn `analyze` read it with)."""
        entry = self.entries[key]
        page = entry.doc[number]
        if number not in entry.turned:
            entry.turned.add(number)
            page_type.turn_page(page)
        return page

    def unseen(self, page: pymupdf.Page) -> page_type.Unseen:
        """`page_type.unseen` of a page `page` gave, found once: nothing changes such a page after
        it was turned upright. For `_draw_fresh` only, which empties MuPDF's caches next: finding
        it reads the page and may draw it, and a crop cut later can depend on that."""
        doc, number = page.parent, page.number
        assert doc is not None and number is not None
        entry = next(e for e in self.entries.values() if e.doc._graft_id == doc._graft_id)
        found = entry.unseen.get(number)
        if found is None:
            found = page_type.unseen(page)
            size = len(found.covered) + len(found.faint) + len(found.tiny)
            if entry.unseen_size + size <= MAX_UNSEEN_KEPT:
                entry.unseen[number] = found
                entry.unseen_size += size
        return found

    def release(self, pdf_bytes: bytes | None) -> None:
        if pdf_bytes is None:
            keys = list(self.entries)
        else:
            keys = [k for k, e in self.entries.items() if e.data is pdf_bytes]
            keys = keys or [k for k in [_digest(pdf_bytes)] if k in self.entries]
        for key in keys:
            glyph_boxes.close(self.entries.pop(key).doc)

    def expire(self, now: float) -> None:
        for key in [k for k, e in self.entries.items() if now - e.used >= DOCUMENT_CACHE_TTL_S]:
            glyph_boxes.close(self.entries.pop(key).doc)

    def schedule(self) -> None:
        """Make sure a timer fires when the least recently used entry expires."""
        if not self.entries:
            return
        due = min(e.used for e in self.entries.values()) + DOCUMENT_CACHE_TTL_S + 0.05
        if self.timer is not None:
            if self.due <= due:
                return  # it fires in time; anything not yet expired is rescheduled then
            self.timer.cancel()
        self.due = due
        self.timer = threading.Timer(max(0.0, due - time.monotonic()), self._on_timer)
        self.timer.daemon = True
        self.timer.start()

    def _on_timer(self) -> None:
        with _LOCK:
            if self.timer is threading.current_thread():  # not a timer cancelled too late
                self.timer = None
            self.expire(time.monotonic())
            self.schedule()


_CACHE = _DocumentCache()


def _digest(pdf_bytes: bytes) -> str:
    return hashlib.sha256(pdf_bytes).hexdigest()


# Pages that rendered in a child process, by document hash (hashes only, no content).
_PROBED: OrderedDict[str, set[int]] = OrderedDict()
PROBED_MEMORY = 64  # documents remembered

# In the children's scripts: did this error come from the memory cap the child set on itself?
_STARVED = """
def out_of_memory(exc):
    text = str(exc).lower()
    return isinstance(exc, MemoryError | SystemError) or "alloc" in text or "out of memory" in text
"""

# Runs in a fresh interpreter: open the PDF from stdin, then extract and render each page
# the way analyze and crop will. Python errors are fine (the parent handles them); only a
# crash (MuPDF aborting the process) or a hang matters, so they are swallowed per page.
_PROBE_SCRIPT = (
    _STARVED
    + """
import sys
try:  # cap this process's address space first (Linux, macOS; best effort elsewhere)
    import resource
    limit = int(sys.argv[5])
    soft, hard = resource.getrlimit(resource.RLIMIT_AS)
    if hard != resource.RLIM_INFINITY:
        limit = min(limit, hard)
    if soft == resource.RLIM_INFINITY or soft > limit:
        resource.setrlimit(resource.RLIMIT_AS, (limit, hard))
except (ImportError, ValueError, OSError):
    pass
import pymupdf
pymupdf.TOOLS.mupdf_display_errors(False)
pymupdf.TOOLS.mupdf_display_warnings(False)
doc = pymupdf.open(stream=sys.stdin.buffer.read(), filetype="pdf")
zoom, max_side = float(sys.argv[2]), float(sys.argv[4])
starved = False  # a page that ran out of the memory cap above: reported, not swallowed
for number in map(int, sys.argv[1].split(",")):
    try:
        page = doc[number]
        page.get_text("rawdict", flags=int(sys.argv[3]))
        page.get_cdrawings()
        page.get_image_info()
        side = max(page.rect.width, page.rect.height, 1.0)
        scale = min(zoom, max_side / side)
        page.get_pixmap(matrix=pymupdf.Matrix(scale, scale), alpha=False)
    except Exception as exc:
        starved = starved or out_of_memory(exc)
sys.stdout.write("memory" if starved else "ok")
"""
)


def _ensure_probed(pdf_bytes: bytes, key: str, pages: list[int]) -> None:
    """Probe the pages of this document that have not passed a probe yet. Hold `_LOCK`."""
    done = _PROBED.get(key, set())
    todo = [page for page in pages if page not in done]
    if todo:
        _probe_pages(pdf_bytes, todo)
        _PROBED[key] = done | set(todo)
    if key in _PROBED:
        _PROBED.move_to_end(key)
    while len(_PROBED) > PROBED_MEMORY:
        _PROBED.popitem(last=False)


def probe_failures(pdf_bytes: bytes, key: str, pages: list[int]) -> dict[int, LayoutError]:
    """Probe the pages of this document that have not passed a probe yet, and find the
    pages that fail it: page -> the error of its own probe. Hold `_LOCK`.

    All the pages go to one child first. Only when that fails are they probed again in
    halves, each half that fails split again, until single pages are left: a page that
    cannot be drawn is that page's problem, and the others are read (docs/layout.md "A page
    that cannot be drawn"). Both halves are probed, so a failure that comes and goes (a
    time limit on a busy machine) is not pinned on a page it is not the fault of. Raises the
    first error, as a probe of the whole document always did, when every page fails, when
    the halves pass although the whole did not, or when the search used `PROBE_SEARCH_MAX`
    probes or `PROBE_SEARCH_S` seconds without finishing."""
    done = _PROBED.get(key, set())
    todo = [page for page in pages if page not in done]
    failed: dict[int, LayoutError] = {}
    if todo:
        try:
            _probe_pages(pdf_bytes, todo)
        except LayoutError as first:
            failed = _halve(pdf_bytes, todo, first)
        _PROBED[key] = done | (set(todo) - set(failed))
    if key in _PROBED:
        _PROBED.move_to_end(key)
    while len(_PROBED) > PROBED_MEMORY:
        _PROBED.popitem(last=False)
    return failed


def _halve(pdf_bytes: bytes, pages: list[int], first: LayoutError) -> dict[int, LayoutError]:
    """The failing pages of `pages`, which are known to fail together with the error `first`."""
    failed: dict[int, LayoutError] = {}
    probes = 0
    started = time.monotonic()

    def probe(group: list[int]) -> LayoutError | None:
        nonlocal probes
        left = PROBE_SEARCH_S - (time.monotonic() - started)
        if probes >= PROBE_SEARCH_MAX or left <= 0:
            raise first  # a search that cannot finish is the failure of the whole file
        probes += 1
        try:
            _probe_pages(pdf_bytes, group, left)
        except LayoutError as exc:
            if time.monotonic() - started >= PROBE_SEARCH_S:
                raise first from None  # the clock ended it: not the fault of these pages
            return exc
        return None

    def split(group: list[int], error: LayoutError) -> None:
        if len(group) == 1:
            failed[group[0]] = error
            return
        middle = len(group) // 2
        for half in (group[:middle], group[middle:]):
            if (found := probe(half)) is not None:
                split(half, found)

    split(pages, first)
    if not failed or len(failed) == len(pages):  # nothing found, or nothing to read
        raise first
    return failed


def _probe_pages(pdf_bytes: bytes, pages: list[int], at_most_s: float | None = None) -> None:
    """Extract and render `pages` in a child process; LayoutError("unreadable") if it crashes,
    "too_complex" if it takes too long or runs out of memory (killed from outside included).
    `at_most_s` cuts the child's time limit to that many seconds.

    Some damaged PDFs make MuPDF abort the whole process (a glibc double free while
    building a page's display list) although they open and parse without an error. In the
    worker, that would take the web server down with it, and again on every retry of the
    job. A page that rendered in a child renders here too: MuPDF is deterministic. The
    child's output is discarded (its error messages may quote the PDF). The child caps
    its own memory and renders at most `PROBE_MAX_SIDE_PX` on a page's long side, so a
    huge page box costs megabytes, not a gigabyte.
    """
    pdf_bytes = runnable(pdf_bytes)  # the child opens these, never a file with a tree
    command = [
        sys.executable,
        "-I",  # isolated: no PYTHON* variables, user site or current directory on the path
        "-c",
        _PROBE_SCRIPT,
        ",".join(map(str, pages)),
        str(PROBE_ZOOM),
        str(TEXT_FLAGS),
        str(PROBE_MAX_SIDE_PX),
        str(PROBE_MEMORY_BYTES + 2 * len(pdf_bytes)),
    ]
    try:
        result = subprocess.run(
            command,
            input=pdf_bytes,
            capture_output=True,
            timeout=min(
                PROBE_TIMEOUT_S + PROBE_PER_PAGE_S * max(0, len(pages) - 1),
                math.inf if at_most_s is None else at_most_s,
            ),
            check=False,
            env=child_env(),  # no keys or secrets for the process that reads the PDF
        )
    except subprocess.TimeoutExpired:
        raise LayoutError("too_complex", "the PDF took too long to render") from None
    # (the child's own memory cap answers "memory"; a SIGKILL that is not this process's, whose
    # timeout is caught above, is the kernel's memory killer)
    if (
        result.returncode == 0 and result.stdout == b"memory"
    ) or result.returncode == -signal.SIGKILL:
        raise LayoutError("too_complex", "the PDF needs more memory than a page may use")
    if result.returncode != 0 or result.stdout != b"ok":
        raise LayoutError("unreadable", "the PDF could not be rendered")


def runnable(pdf_bytes: bytes) -> bytes:
    """`pdf_bytes` as bytes MuPDF may run (`structure_move.for_pages`: the structure tree moved
    off the catalog; only bytes `move` made in this process pass through). Every open of a PDF
    here, and every child that reads one, is given these, so no page is run with a tree for MuPDF
    to walk. Raises `LayoutError` where the file cannot be read."""
    if not pdf_bytes:
        raise LayoutError("unreadable", "the file is empty")
    try:
        return structure_move.for_pages(pdf_bytes)
    except content_budget.ContentTooLarge as exc:
        raise LayoutError("content_too_large", str(exc)) from None
    except structure_move.MovedTooLarge:
        raise LayoutError(
            "content_too_large", "the file holds far more than its size says"
        ) from None
    except structure_move.Encrypted:
        raise LayoutError("encrypted", "the PDF needs a password to open") from None
    except structure_move.NoPages:
        raise LayoutError("no_pages", "the PDF has no pages") from None
    except structure_move.NotMoved as exc:
        raise unreadable(exc, "the file could not be opened as a PDF") from exc


def unreadable(exc: BaseException, message: str) -> Exception:
    """What a failure of MuPDF on the file is raised as: `MemoryError` where an allocation failed
    (the conversion child ends "conversion_oom", `web.conversion_child._classify`: the file needs
    more than a conversion may use), else `LayoutError("unreadable")`."""
    if isinstance(exc, structure_move.OutOfMemory) or structure_move.out_of_memory(exc):
        return MemoryError("the file needs more memory than a conversion may use")
    return LayoutError("unreadable", message)


def _open(pdf_bytes: bytes) -> pymupdf.Document:
    pdf_bytes = runnable(pdf_bytes)
    try:
        doc = pymupdf.open(stream=pdf_bytes, filetype="pdf")
    except Exception as exc:  # MuPDF raises several types for damaged or non-PDF input
        raise unreadable(exc, "the file could not be opened as a PDF") from exc
    if not doc.is_pdf:  # MuPDF sniffs content and happily opens a PNG as a 1-page document
        doc.close()
        raise LayoutError("unreadable", "the file is not a PDF")
    if doc.needs_pass:
        doc.close()
        raise LayoutError("encrypted", "the PDF needs a password to open")
    return doc


def _check_content(check: Callable[[], None]) -> None:
    """Run a check of the content budget (`core.content_budget`) and refuse the document
    when it is over: the object streams before the page tree is read, the selected pages
    before any step parses them (each step parses all of their content again). Every PDF
    converted comes here (the worker, `readablestem convert`, the evals), whether or not it
    passed the upload probe."""
    try:
        check()
    except content_budget.ContentTooLarge as exc:
        raise LayoutError("content_too_large", str(exc)) from None


def _select_pages(page_count: int, pages: list[int] | None, max_pages: int | None) -> list[int]:
    if page_count == 0:
        raise LayoutError("no_pages", "the PDF has no pages")
    if pages is None:
        selected = list(range(page_count))
    else:
        selected = sorted(set(pages))
        if not selected:
            raise LayoutError("no_pages", "no pages were requested")
        if selected[0] < 0 or selected[-1] >= page_count:
            raise LayoutError(
                "page_out_of_range", f"page index out of range; the PDF has {page_count} pages"
            )
    if max_pages is not None and len(selected) > max_pages:
        raise LayoutError(
            "too_many_pages", f"{len(selected)} pages requested; the limit is {max_pages}"
        )
    return selected


def _document_lang(doc: pymupdf.Document) -> str:
    try:
        kind, value = doc.xref_get_key(doc.pdf_catalog(), "Lang")
    except Exception:  # malformed catalog: fall back like a missing key
        return "en"
    value = value.strip().lstrip("/")
    return value if kind in ("string", "name") and _LANG.match(value) else "en"

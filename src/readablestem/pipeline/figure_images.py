"""Figure images in the student file, re-encoded so the file stays small (UX review MF23).

The crops are PNGs rendered at about 200 dpi (`pdf_pages.crop`), which suits the review
screen and the models but makes a heavy file for students: the seven figures of the
public demo (OpenStax Physics 2.3) were 1.7 MB of the 2.3 MB file, about 17 s to load
on slow 4G. Only the image written into the student file changes here; the stored crops,
and the review screen that shows them, keep the PNGs as they are.

For each figure image (`assemble._Renderer.figure`: described, decorative and flagged
figures, scanned pages included):

- at most `MAX_SIDE_PX` on the long side, never upscaled (1600 px is a 42rem column at
  about 2.4x zoom; the image is displayed at its printed size either way);
- photos and illustrations as JPEG (quality `JPEG_QUALITY`), unless the PNG is smaller;
- charts, diagrams and anything else as PNG, unless the JPEG is at most half its size:
  line art and text stay sharp, while a chart that is itself a photograph or a JPEG
  scan (where PNG is several times larger and JPEG loses nothing visible) becomes JPEG;
- an image with transparency, or one MuPDF cannot read, is kept as it is.

MuPDF does the work (no new dependency). Its own PNG is the "optimised" PNG: on the demo
figures it was smaller than Pillow's `optimize=True`, so an image that keeps its size
keeps its PNG bytes. A scaled image's PNG size is estimated from the original's
(bytes x area ratio) to choose the format, so a JPEG-bound scan is never encoded twice.
The result depends only on the crop and the figure type, so rendering a stored result
gives the same file every time. That also makes it
cacheable: the web app makes the file again after review writes, and decoding, scaling and
encoding every figure each time was most of a re-render's work, so the finished image is
kept per (crop, figure type) in a small memory cache (`CACHE_BYTES`; a crop is looked up by
its SHA-256 and the cache holds no document text, only these images). An image is dropped
`CACHE_TTL_S` after it was last used, and all of them by `clear_cache`, which deleting a
job calls (`ops.retention.delete_jobs`): a deleted document's figures do not stay in a
long-lived worker's memory.

A memory cache is empty after a restart, after somebody else's deletion and for a file
another process made (`web.finished_page`), but the finished images are not gone: the
document's stored file holds every one of them, as `data:` addresses. What cannot be read off
that file is which crop each was made from. `recorded` keeps that for a render: per image,
its key (the crop's SHA-256 and the figure type) and the SHA-256 of its `data:` address,
stored beside the file (`Job.pictures`, about 150 bytes an image, no document text).
`take_back` puts the images of a stored file back in the cache before the next render. It
takes only an image whose own hash is the recorded one, and a crop that was replaced has
another key, so what it cannot vouch for is encoded again.

The page the web's conversion child makes is only read by the pipeline's own checks of its words;
the worker makes the page people get from the checked result (`web.finished_page`). So that
page only names its pictures (`by_name`): encoding them took 15 to 18 percent of a scanned
document's conversion, and the crops they are made from travel and are stored beside it anyway
(a photographed page's crop is some 7 MB, its encoded picture 0.2). If that page is ever shown,
because no other could be made, `filled` puts the crops in as they are.
"""

from __future__ import annotations

import base64
import contextlib
import hashlib
import logging
import re
import threading
import time
from collections import OrderedDict
from collections.abc import Callable, Generator, Iterable, Mapping
from contextvars import ContextVar

from readablestem.core.images import within_budget
from readablestem.models.pricing import png_size as png_header_size
from readablestem.pipeline.safe_html import escape_text

log = logging.getLogger(__name__)

MAX_SIDE_PX = 1600
JPEG_QUALITY = 82
PHOTO_TYPES = frozenset({"photo", "illustration"})
# Line art keeps PNG unless JPEG is at most this share of its size.
JPEG_SHARE_FOR_LINE_ART = 0.5
_PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
# The finished images kept between renders: at most this many bytes of them (the least
# recently used go first). A document's figures are a few MB at the most (the student file
# is built from them), so this holds several documents under review at once.
CACHE_BYTES = 64 * 1024 * 1024
CACHE_TTL_S = 15 * 60  # a review session's clicks come close together

Key = tuple[str, str | None]  # a crop's SHA-256 and the figure type
_cache: OrderedDict[Key, tuple[float, tuple[str, bytes]]] = OrderedDict()
_cache_bytes = 0
_cache_lock = threading.Lock()
_timer: threading.Timer | None = None  # drops the images whose time has come
# The images of the render in progress, by key (`recorded`); None outside one.
_record: ContextVar[dict[str, str] | None] = ContextVar("figure_images_record", default=None)
# Is the page in progress to name its pictures only (`by_name`)?
_by_name: ContextVar[bool] = ContextVar("figure_images_by_name", default=False)
_NAMED = re.compile(r'src="data:image/png;crop=([0-9a-f]{64}),"')
_DATA_URI = re.compile(r'src="data:(image/(?:png|jpeg));base64,([A-Za-z0-9+/=]+)"')


def _lock() -> contextlib.AbstractContextManager[object]:
    """PyMuPDF is not thread-safe: hold layout's lock, like every other PyMuPDF call (the
    web app re-renders on request threads while its worker may be cropping)."""
    from readablestem.pipeline import pdf_pages

    return pdf_pages._LOCK


def clear_cache() -> None:
    """Forget every kept image."""
    global _cache_bytes, _timer
    with _cache_lock:
        _cache.clear()
        _cache_bytes = 0
        if _timer is not None:
            _timer.cancel()
            _timer = None


def _key(png: bytes, figure_type: str | None) -> Key:
    return hashlib.sha256(png).hexdigest(), figure_type


def student_image(png: bytes, figure_type: str | None, key: Key | None = None) -> tuple[str, bytes]:
    """(MIME type, bytes) of the image to embed for a figure crop (see the module
    docstring), from the cache when this crop was seen before with this figure type.
    `key`: the `_key` of the two, from a caller that made it already."""
    key = key or _key(png, figure_type)
    now = time.monotonic()
    with _cache_lock:
        _expire(now)
        found = _cache.get(key)
        if found is not None:
            _cache[key] = (now, found[1])
            _cache.move_to_end(key)
            return found[1]
    made = _student_image(png, figure_type)
    _keep(key, made)
    return made


def _keep(key: Key, made: tuple[str, bytes]) -> None:
    global _cache_bytes
    now = time.monotonic()
    with _cache_lock:
        if key not in _cache and len(made[1]) <= CACHE_BYTES:
            _cache[key] = (now, made)
            _cache_bytes += len(made[1])
            while _cache_bytes > CACHE_BYTES:
                _, (_, (_, dropped)) = _cache.popitem(last=False)
                _cache_bytes -= len(dropped)
            _wake(now)


def _name(key: Key) -> str:
    return f"{key[0]}:{key[1] or ''}"


def _encoder() -> str:
    """What makes the images: another MuPDF may write other bytes for the same crop, and a file
    must not depend on which of its images were there before. A change to `_student_image` that
    writes other bytes must change this too: a new `RENDER_VERSION` alone takes the images of the
    stored file as they are."""
    import pymupdf

    return f"{pymupdf.VersionBind}/{MAX_SIDE_PX}/{JPEG_QUALITY}/{JPEG_SHARE_FOR_LINE_ART}"


@contextlib.contextmanager
def recorded() -> Generator[dict[str, str]]:
    """The images of the file rendered inside, for `take_back` (`Job.pictures`)."""
    record = {"encoder": _encoder()}
    token = _record.set(record)
    try:
        yield record
    finally:
        _record.reset(token)


def take_back(
    record: Mapping[str, str], html: Callable[[], str | None], crops: Iterable[bytes]
) -> None:
    """Put the images of `crops` that a stored file still holds back in the cache. `record` is
    what `recorded` gave when the file was made; `html` reads the file, asked only when an
    image is missing. An image the record does not name, or whose bytes are not the recorded
    ones, is left out: the render encodes it again."""
    if record.get("encoder") != _encoder():
        return
    missing: list[tuple[Key, str]] = []
    with _cache_lock:
        for name, digest in record.items():
            sha, _, figure_type = name.partition(":")
            key = (sha, figure_type or None)
            if name != "encoder" and key not in _cache:
                missing.append((key, digest))
    if not missing:
        return  # as after most changes: the crops need not be hashed to say so
    shas = {hashlib.sha256(png).hexdigest() for png in crops}
    wanted: dict[str, list[Key]] = {}
    for key, digest in missing:
        if key[0] in shas:
            wanted.setdefault(digest, []).append(key)
    if not wanted:
        return
    for found in _DATA_URI.finditer(html() or ""):
        mime, encoded = found.groups()
        for key in wanted.pop(_digest(mime, encoded), ()):
            _keep(key, (mime, base64.b64decode(encoded)))
        if not wanted:
            return


@contextlib.contextmanager
def by_name() -> Generator[None]:
    """A page rendered inside holds each picture as the SHA-256 of its crop, for `filled`."""
    token = _by_name.set(True)
    try:
        yield
    finally:
        _by_name.reset(token)


def filled(html: str, crops: Callable[[], Iterable[bytes]]) -> str:
    """A page made under `by_name`, complete: its pictures are the crops themselves, as cut.
    Any other page is given back as it is, and its `crops` are not asked for."""
    if _NAMED.search(html) is None:
        return html
    named = {hashlib.sha256(png).hexdigest(): png for png in crops()}

    def picture(found: re.Match[str]) -> str:
        png = named.get(found.group(1), b"")
        return f'src="data:image/png;base64,{base64.b64encode(png).decode("ascii")}"'

    return _NAMED.sub(picture, html)


def _digest(mime: str, encoded: str) -> str:
    return hashlib.sha256(f"{mime},{encoded}".encode("ascii")).hexdigest()


def _expire(now: float) -> None:
    """Drop the images not used for `CACHE_TTL_S` (oldest first). Hold `_cache_lock`."""
    global _cache_bytes
    while _cache:
        key, (used, (_, data)) = next(iter(_cache.items()))
        if now - used < CACHE_TTL_S:
            return
        del _cache[key]
        _cache_bytes -= len(data)


def _wake(now: float) -> None:
    """Have the oldest image dropped at its time, also when no other is asked for: a document
    can be deleted by another process, which cannot reach this memory. Hold `_cache_lock`."""
    global _timer
    if _cache and _timer is None:
        used, _ = next(iter(_cache.values()))
        timer = threading.Timer(max(0.0, used + CACHE_TTL_S - now), _on_time)
        timer.daemon = True
        with contextlib.suppress(RuntimeError):  # no thread can start: the next image tries
            timer.start()
            _timer = timer


def _on_time() -> None:
    global _timer
    with _cache_lock:
        now = time.monotonic()
        _expire(now)
        _timer = None
        _wake(now)


def _student_image(png: bytes, figure_type: str | None) -> tuple[str, bytes]:
    """`student_image` without the cache. Falls back to the PNG as it is when anything
    goes wrong."""
    try:
        import pymupdf
    except ImportError:  # pragma: no cover - a core dependency
        return "image/png", png
    size = png_header_size(png)  # the header only: an image over the pixel budget is not decoded
    if size is not None and not within_budget(*size):
        return "image/png", png
    with _lock():
        try:
            pixmap = pymupdf.Pixmap(png)
            if pixmap.alpha:
                return "image/png", png
            if pixmap.n not in (1, 3):  # CMYK or a palette: JPEG wants grey or RGB
                pixmap = pymupdf.Pixmap(pymupdf.csRGB, pixmap)
            longest = max(pixmap.width, pixmap.height)
            scale = min(1.0, MAX_SIDE_PX / longest) if longest else 1.0
            if scale < 1.0:
                width = max(1, round(pixmap.width * scale))
                height = max(1, round(pixmap.height * scale))
                pixmap = pymupdf.Pixmap(pixmap, width, height, None)
            png_size = round(len(png) * scale * scale)  # exact when not scaled
            jpeg = pixmap.tobytes("jpg", jpg_quality=JPEG_QUALITY)
            if figure_type in PHOTO_TYPES:
                use_jpeg = len(jpeg) < png_size
            else:
                use_jpeg = len(jpeg) <= JPEG_SHARE_FOR_LINE_ART * png_size
            if use_jpeg:
                return "image/jpeg", jpeg
            if scale == 1.0:
                return "image/png", png
            return "image/png", pixmap.tobytes("png")
        except Exception as exc:  # a bad image never fails the document: keep the crop
            log.warning("figure image kept as it is: %s", type(exc).__name__)
            return "image/png", png


def img_html(png: bytes | None, alt: str, attrs: str, figure_type: str | None) -> str | None:
    """`<img>` with the student-file image of a PNG crop, its alt text escaped and
    `attrs` (width and height) appended; None when there is no PNG crop."""
    if png is None or not png.startswith(_PNG_SIGNATURE):
        return None
    if _by_name.get():
        src = f"data:image/png;crop={hashlib.sha256(png).hexdigest()},"
    else:
        key = _key(png, figure_type)
        mime, data = student_image(png, figure_type, key)
        encoded = base64.b64encode(data).decode("ascii")
        if (record := _record.get()) is not None:
            record[_name(key)] = _digest(mime, encoded)
        src = f"data:{mime};base64,{encoded}"
    return f'<img src="{src}" alt="{escape_text(alt)}"{attrs}>'

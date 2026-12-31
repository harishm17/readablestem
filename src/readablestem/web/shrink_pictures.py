"""“Shrink large pictures first”: the pictures of a part that are drawn sharper than `DPI` are
replaced by smaller ones of that sharpness (`web.pdf_probe.extract`). It is what the page reader
draws a page at. At 150 a scan is a third smaller still, but print of 4 points, a subscript's
subscript, can no longer be read: tesseract finds half of such words, at 200 as many as before.
So 150 (`DPI_TO_FIT`) is only for a part that at 200 is still over the size limit, as 100 pages
of grainy paper can be: it would be refused.

Only the picture objects change: no content stream, form or font. `Document.rewrite_images`, which
did this before, writes every one of them anew: plot markers that take their colour from the page
turned black, a line of text disappeared, a picture used in several places was shrunk once for
each, and one file never came to an end.

A picture is as sharp as where it is drawn largest, anywhere in the part: MuPDF runs the pages and
says how large (`_large`), whatever turns, forms, patterns or `UserUnit` it goes through. MuPDF
also reads its numbers, so they are the ones it draws, whatever a JPEG says of its colours. They
are averaged as the file has them, so what else the picture's dictionary says of them
(`ColorSpace`, `Decode`, `Mask`, `SMask`) stays true. Left as they are: a picture whose numbers
cannot be averaged or written as JPEG (1-bit scans, stencils, 16 bits, `Indexed`, `Lab`,
`Separation`, a colour key, a `Matte`), JPEG 2000, a picture written into a content stream, one
that is never drawn, one whose size in some place is not known (`_pictures`), a damaged one, a
JPEG of another size than the file says, one over the pixel budget (`core.images`), and one that
would not get smaller.

A picture stored without loss that is not too sharp keeps its size in pixels, and becomes a better
JPEG where that takes less than half the bytes: a photograph does, text and line drawings do not.

One picture after another, on one processor: with three threads 100 scanned pages take a third of
the time, but when three people did it at once, others waited longer for their pages.
"""

from __future__ import annotations

import io
import math
from typing import Any

import pymupdf
from PIL import Image
from pymupdf import mupdf

from readablestem.core.images import within_budget

DPI = 200
DPI_TO_FIT = 150  # where the part would still be over the size limit
QUALITY = 80  # of the JPEG
QUALITY_UNSCALED = 90  # of one that keeps its size in pixels

_MODES = {
    "L": mupdf.fz_colorspace_is_gray,
    "RGB": mupdf.fz_colorspace_is_rgb,
    "CMYK": mupdf.fz_colorspace_is_cmyk,
}


def shrink(doc: pymupdf.Document, dpi: int = DPI) -> None:
    for obj, image, size in _large(doc, dpi):
        try:
            data = _smaller(image, size)
        except (mupdf.FzErrorBase, OSError):  # damaged, or too long for a JPEG
            continue
        most = mupdf.pdf_dict_get_int(obj, mupdf.PDF_ENUM_NAME_Length)
        if size == (image.w(), image.h()):
            most //= 2
        if data is None or len(data) >= most:
            continue
        number = mupdf.pdf_to_num(obj)
        doc.update_stream(number, data, compress=False)
        for key in ("DecodeParms", "DP"):  # of the old data
            mupdf.pdf_dict_dels(obj, key)
        for key, value in {
            "Filter": "/DCTDecode",
            "BitsPerComponent": "8",
            "Width": str(size[0]),
            "Height": str(size[1]),
        }.items():
            doc.xref_set_key(number, key, value)


class _Drawn(mupdf.FzDevice2):  # type: ignore[misc]
    """Runs pages: each picture they draw, with the most points it is drawn across and down."""

    def __init__(self, sizes: Any) -> None:
        super().__init__()
        self.use_virtual_fill_image()
        self.sizes = sizes  # in pixels, of the pictures that are looked for
        self.seen: dict[int, tuple[Any, float, float]] = {}

    def fill_image(self, _ctx: Any, image: Any, ctm: Any, *_a: Any) -> None:
        if (image.w, image.h) not in self.sizes or not mupdf.ll_fz_compressed_image_buffer(image):
            return  # the second: JPEG 2000, held as all its pixels
        key = int(image.this)
        # held: MuPDF then gives the same one for the same object, which is how `_large` knows it
        held, w, h = self.seen.get(key) or (mupdf.FzImage(mupdf.ll_fz_keep_image(image)), 0.0, 0.0)
        self.seen[key] = held, max(w, math.hypot(ctm.a, ctm.b)), max(h, math.hypot(ctm.c, ctm.d))


def _large(doc: pymupdf.Document, most: int) -> list[tuple[Any, Any, tuple[int, int]]]:
    """Each picture that is drawn sharper than `most` or stored without loss: its object,
    MuPDF's picture of it and the size in pixels to give it."""
    pdf = pymupdf._as_pdf_document(doc)
    listed = _pictures(pdf)
    if not listed:
        return []
    device = _Drawn(listed)
    for index in range(doc.page_count):
        page = mupdf.pdf_load_page(pdf, index)
        mupdf.fz_run_page(page.super(), device, mupdf.FzMatrix(), mupdf.FzCookie())
    large = []
    for width, height in {(image.w(), image.h()) for image, _, _ in device.seen.values()}:
        for obj in listed[width, height]:
            try:
                key = int(mupdf.pdf_load_image(pdf, obj).m_internal.this)
            except mupdf.FzErrorBase:  # damaged: it was not drawn either
                continue
            image, across, down = device.seen.get(key, (None, 0.0, 0.0))
            if not (across and down):
                continue
            dpi = 72 * min(width / across, height / down)
            if dpi > most:
                size = max(1, int(width * most / dpi)), max(1, int(height * most / dpi))
                large.append((obj, image, size))
            elif not _is_jpeg(image):
                large.append((obj, image, (width, height)))
    return large


def _pictures(pdf: Any) -> dict[tuple[int, int], list[Any]]:
    """The picture objects the pages can draw, by their size in pixels. Not those that are another
    picture's mask too, or in a glyph of a Type 3 font: MuPDF does not say how large it draws
    them there."""
    pages = [mupdf.pdf_lookup_page_obj(pdf, i) for i in range(mupdf.pdf_count_pages(pdf))]
    todo = [mupdf.pdf_dict_get_inheritable(p, mupdf.PDF_ENUM_NAME_Resources) for p in pages]
    for page in pages:
        annots = mupdf.pdf_dict_get(page, mupdf.PDF_ENUM_NAME_Annots)
        for i in range(mupdf.pdf_array_len(annots)):
            todo.append(mupdf.pdf_dict_get(mupdf.pdf_array_get(annots, i), mupdf.PDF_ENUM_NAME_AP))
    pictures, fonts = _reached(todo)
    in_fonts, _ = _reached(
        [
            mupdf.pdf_dict_get(mupdf.pdf_dict_get_val(font, i), mupdf.PDF_ENUM_NAME_Resources)
            for font in fonts
            for i in range(mupdf.pdf_dict_len(font))
        ]
    )
    left = {mupdf.pdf_to_num(picture) for picture in in_fonts}
    for picture in pictures:
        for key in (mupdf.PDF_ENUM_NAME_SMask, mupdf.PDF_ENUM_NAME_Mask):
            left.add(mupdf.pdf_to_num(mupdf.pdf_dict_get(picture, key)))
        if mupdf.pdf_dict_getp(picture, "SMask/Matte").m_internal:
            left.add(mupdf.pdf_to_num(picture))
    found: dict[tuple[int, int], list[Any]] = {}
    for picture in pictures:
        size = (
            mupdf.pdf_dict_get_int(picture, mupdf.PDF_ENUM_NAME_Width),
            mupdf.pdf_dict_get_int(picture, mupdf.PDF_ENUM_NAME_Height),
        )
        if mupdf.pdf_to_num(picture) not in left and within_budget(*size):
            found.setdefault(size, []).append(picture)
    return found


def _reached(todo: list[Any]) -> tuple[list[Any], list[Any]]:
    """The picture objects and the lists of fonts that these resources lead to, each once."""
    pictures, fonts = [], []
    seen: set[int] = set()
    while todo:
        obj = todo.pop()
        number = mupdf.pdf_to_num(obj)  # 0: written where it is used
        if number in seen:
            continue
        if number:
            seen.add(number)
        if mupdf.pdf_is_array(obj):
            todo += [mupdf.pdf_array_get(obj, i) for i in range(mupdf.pdf_array_len(obj))]
        elif mupdf.pdf_name_eq(
            mupdf.pdf_dict_get(obj, mupdf.PDF_ENUM_NAME_Subtype), mupdf.PDF_ENUM_NAME_Image
        ):
            pictures.append(obj)
        elif mupdf.pdf_is_dict(obj):
            for i in range(mupdf.pdf_dict_len(obj)):
                key = mupdf.pdf_to_name(mupdf.pdf_dict_get_key(obj, i))
                if key != "Parent":  # the way back up
                    to = fonts if key == "Font" else todo
                    to.append(mupdf.pdf_dict_get_val(obj, i))
    return pictures, fonts


def _is_jpeg(image: Any) -> bool:
    kept = mupdf.ll_fz_compressed_image_buffer(image.m_internal)
    return kept.params.type == mupdf.FZ_IMAGE_JPEG


def _smaller(image: Any, size: tuple[int, int]) -> bytes | None:
    """The picture as a JPEG file of `size`; None: leave it."""
    if image.bpc() != 8 or image.imagemask() or image.use_colorkey():
        return None
    space = image.colorspace()
    mode = next((mode for mode, matches in _MODES.items() if matches(space)), None)
    if mode is None:
        return None
    kept = mupdf.ll_fz_compressed_image_buffer(image.m_internal)
    # a JPEG is decoded at a half, a quarter or an eighth where that is still large enough
    asked = mupdf.ll_fz_open_image_decomp_stream_from_buffer_outparams()
    asked.l2factor = halved = max(0, min(3, int(math.log2(image.w() / size[0]))))
    stream = mupdf.FzStream(
        mupdf.ll_fz_open_image_decomp_stream_from_buffer_outparams_fn(kept, asked)
    )
    scale = 2 ** (halved - asked.l2factor)  # what it did not do is left there
    box = image.w() / scale, image.h() / scale
    whole = math.ceil(box[0]), math.ceil(box[1])
    need = math.prod(whole) * len(mode)  # one more is read, whatever the stream inflates to
    data = pymupdf.JM_BinFromBuffer(
        mupdf.fz_read_all(mupdf.fz_open_null_filter(stream, need + 1, 0), need + 1)
    )
    if len(data) < need or (len(data) > need and _is_jpeg(image)):
        return None  # damaged, or a JPEG of another size than the file says
    # Pillow writes the numbers of a CMYK JPEG turned round: so are these
    raw = "CMYK;I" if mode == "CMYK" else mode
    small = Image.frombytes(mode, whole, data[:need], "raw", raw)
    # HAMMING takes half the time of LANCZOS, and small print stays as readable
    small = small.resize(size, Image.Resampling.HAMMING, box=(0, 0, *box))
    out = io.BytesIO()
    small.save(
        out,
        "JPEG",
        quality=QUALITY_UNSCALED if size == (image.w(), image.h()) else QUALITY,
        # a drawing or a screenshot keeps the edges of its colours
        subsampling="4:2:0" if _is_jpeg(image) else "4:4:4",
    )
    return out.getvalue()

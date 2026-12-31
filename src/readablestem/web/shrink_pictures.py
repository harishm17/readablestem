"""“Shrink large pictures first”: the pictures of a part that are drawn sharper than `ABOVE_DPI`
are replaced by smaller ones at `TO_DPI` (`web.pdf_probe.extract`).

Only the picture objects change: no content stream, form or font. `Document.rewrite_images`, which
did this before, writes every one of them anew: plot markers that take their colour from the page
turned black, a line of text disappeared, a picture used in several places was shrunk once for
each, and one file never came to an end.

A picture is as sharp as where it is drawn largest, anywhere in the part: MuPDF runs the pages and
says how large (`_large`), whatever turns, forms, patterns or `UserUnit` it goes through. Its
numbers are averaged as the file has them, so what else its dictionary says of them (`ColorSpace`,
`Decode`, `Mask`, `SMask`) stays true. Left as they are: a picture whose numbers cannot be averaged
or written as JPEG (1-bit scans, stencils, 16 bits, `Indexed`, `Lab`, `Separation`, a colour key, a
`Matte`), JPEG 2000, a picture written into a content stream, one that is never drawn, a damaged
one, one over the pixel budget (`core.images`), and one that would not get smaller.

One picture after another, on one processor: 100 scanned pages take 9 s. With three threads they
take 3, but when three people did it at once, others waited longer for their pages.
"""

from __future__ import annotations

import io
import math
from typing import Any

import pymupdf
from PIL import Image
from pymupdf import mupdf

from readablestem.core.images import within_budget

ABOVE_DPI = 200
TO_DPI = 150
QUALITY = 80  # of the JPEG

_MODES = {
    "L": mupdf.fz_colorspace_is_gray,
    "RGB": mupdf.fz_colorspace_is_rgb,
    "CMYK": mupdf.fz_colorspace_is_cmyk,
}


def shrink(doc: pymupdf.Document) -> None:
    pdf = pymupdf._as_pdf_document(doc)
    for number, size in _large(doc).items():
        try:
            image = _read(pdf, number)
        except mupdf.FzErrorBase:  # damaged
            continue
        data = _smaller(image, size) if image is not None else None
        obj = mupdf.pdf_new_indirect(pdf, number, 0)
        if data is None or len(data) >= mupdf.pdf_dict_get_int(obj, mupdf.PDF_ENUM_NAME_Length):
            continue
        doc.update_stream(number, data, compress=False)
        for key, value in {
            "Filter": "/DCTDecode",
            "DecodeParms": "null",
            "BitsPerComponent": "8",
            "Width": str(size[0]),
            "Height": str(size[1]),
        }.items():
            doc.xref_set_key(number, key, value)


class _Drawn(mupdf.FzDevice2):  # type: ignore[misc]
    """Runs a page: each picture it draws, with the most points it is drawn across and down."""

    def __init__(self) -> None:
        super().__init__()
        self.use_virtual_fill_image()
        self.seen: dict[int, tuple[Any, float, float]] = {}

    def fill_image(self, _ctx: Any, image: Any, ctm: Any, *_a: Any) -> None:
        key = int(image.this)
        # held: MuPDF then gives the same one for the same object, which is how `_large` knows it
        held, w, h = self.seen.get(key) or (mupdf.FzImage(mupdf.ll_fz_keep_image(image)), 0.0, 0.0)
        self.seen[key] = held, max(w, math.hypot(ctm.a, ctm.b)), max(h, math.hypot(ctm.c, ctm.d))


def _large(doc: pymupdf.Document) -> dict[int, tuple[int, int]]:
    """The size in pixels to give each picture (object number) that is drawn too sharp."""
    pdf = pymupdf._as_pdf_document(doc)
    drawn: dict[int, tuple[tuple[int, int], float, float]] = {}
    for index in range(doc.page_count):
        page = mupdf.pdf_load_page(pdf, index)
        listed = _pictures(page.obj())
        if not listed:
            continue
        device = _Drawn()
        mupdf.fz_run_page(page.super(), device, mupdf.FzMatrix(), mupdf.FzCookie())
        sizes = {
            (image.w(), image.h())
            for image, _, _ in device.seen.values()
            if _mode(image) is not None and within_budget(image.w(), image.h())
        }
        for size in sizes:
            for obj in listed.get(size, []):
                try:
                    key = int(mupdf.pdf_load_image(pdf, obj).m_internal.this)
                except mupdf.FzErrorBase:  # damaged: it was not drawn either
                    continue
                if key in device.seen:
                    number = mupdf.pdf_to_num(obj)
                    _, across, down = device.seen[key]
                    _, w, h = drawn.get(number, (size, 0.0, 0.0))
                    drawn[number] = size, max(w, across), max(h, down)
    large = {}
    for number, ((width, height), across, down) in drawn.items():
        dpi = 72 * min(width / across, height / down) if across and down else 0
        if dpi > ABOVE_DPI:
            large[number] = (
                max(1, int(width * TO_DPI / dpi)),
                max(1, int(height * TO_DPI / dpi)),
            )
    return large


def _pictures(page: Any) -> dict[tuple[int, int], list[Any]]:
    """The picture objects a page can draw, by their size in pixels: all that its resources and
    its annotations' appearances lead to."""
    todo = [mupdf.pdf_dict_get_inheritable(page, mupdf.PDF_ENUM_NAME_Resources)]
    annots = mupdf.pdf_dict_get(page, mupdf.PDF_ENUM_NAME_Annots)
    for i in range(mupdf.pdf_array_len(annots)):
        todo.append(mupdf.pdf_dict_get(mupdf.pdf_array_get(annots, i), mupdf.PDF_ENUM_NAME_AP))
    found: dict[tuple[int, int], list[Any]] = {}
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
            size = (
                mupdf.pdf_dict_get_int(obj, mupdf.PDF_ENUM_NAME_Width),
                mupdf.pdf_dict_get_int(obj, mupdf.PDF_ENUM_NAME_Height),
            )
            found.setdefault(size, []).append(obj)
        elif mupdf.pdf_is_dict(obj):
            for i in range(mupdf.pdf_dict_len(obj)):
                key = mupdf.pdf_to_name(mupdf.pdf_dict_get_key(obj, i))
                if key not in ("Font", "Parent"):  # no pictures there, or the way back up
                    todo.append(mupdf.pdf_dict_get_val(obj, i))
    return found


def _mode(image: Any) -> str | None:
    """Pillow's name for numbers like this picture's; None where they are not to be averaged."""
    if image.bpc() != 8 or image.imagemask() or image.use_colorkey():
        return None
    space = image.colorspace()
    return next((mode for mode, matches in _MODES.items() if matches(space)), None)


def _read(pdf: Any, number: int) -> Image.Image | None:
    """The picture with its numbers, or a JPEG file still to be decoded; None: leave it."""
    obj = mupdf.pdf_new_indirect(pdf, number, 0)
    known = mupdf.pdf_load_image(pdf, obj)
    mode, size = _mode(known), (known.w(), known.h())
    kept = mupdf.ll_fz_compressed_image_buffer(known.m_internal)
    if (
        mode is None
        or kept is None  # JPEG 2000
        or mupdf.pdf_dict_getp(obj, "SMask/Matte").m_internal
        or mupdf.pdf_dict_getp(obj, "DecodeParms/ColorTransform").m_internal
    ):
        return None
    if kept.params.type == mupdf.FZ_IMAGE_JPEG:
        data = pymupdf.JM_BinFromBuffer(mupdf.FzBuffer(mupdf.ll_fz_keep_buffer(kept.buffer)))
        try:
            image = Image.open(io.BytesIO(data), formats=["JPEG"])
        except (OSError, Image.DecompressionBombError):
            return None
        return image if (image.mode, image.size) == (mode, size) else None
    need = math.prod(size) * len(mode)  # no more is read, whatever the stream inflates to
    stream = mupdf.fz_open_null_filter(mupdf.pdf_open_stream_number(pdf, number), need, 0)
    data = pymupdf.JM_BinFromBuffer(mupdf.fz_read_all(stream, need))
    # Pillow reads and writes the numbers of a CMYK JPEG turned round: so are these
    raw = "CMYK;I" if mode == "CMYK" else mode
    return Image.frombytes(mode, size, data, "raw", raw) if len(data) == need else None


def _smaller(image: Image.Image, size: tuple[int, int]) -> bytes | None:
    """The picture as a JPEG file of `size`; None where it is damaged."""
    jpeg = image.format == "JPEG"
    try:
        image.draft(None, size)  # a JPEG is decoded at a half, a quarter or an eighth where it can
        small = image.resize(size, Image.Resampling.LANCZOS)
    except OSError:
        return None
    out = io.BytesIO()
    # a drawing or a screenshot keeps the edges of its colours
    small.save(out, "JPEG", quality=QUALITY, subsampling="4:2:0" if jpeg else "4:4:4")
    return out.getvalue()

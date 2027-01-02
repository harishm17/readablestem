"""The boxes MuPDF gives a glyph, kept to the glyph.

A glyph's box is built by MuPDF from the font's own numbers: its ascender and descender, or for
a Type 3 font its `/FontBBox` read through its `/FontMatrix`. A file whose font states them
the wrong way round puts every glyph of the font far from the line it stands in. Chromium's
printer writes a macron (the overbar of MathML) as a one-glyph Type 3 font whose matrix flips y
and whose `/FontBBox` lists its top below its bottom; MuPDF then reports the glyph 20 em above
its origin while the origin, which comes from the text matrix, is right. Every box built from
that one (the span's, the line's, the block's, an element's) swells to cover the lines between,
and each reader that takes characters by box (a table's cells, an equation's, a paragraph's)
takes the neighbours' too.

The origin is the glyph's own place, so a box that is not near its origin is not the glyph's.
This module is the one place such a box is put back: every read of characters, spans or lines
from the PDF's text layer (`raw_blocks`, `dict_blocks`) and of its text trace (`trace`) goes
through it, so layout, the page type, the source facts and the web probe all see the same
boxes. A box within `LIMIT` x the glyph's size of its origin is left as MuPDF gave it, so a
font with large metrics, a tall bracket or an accent keeps its box.

A box that is far from its origin is replaced across the line only: along the line it keeps
MuPDF's extent (the glyph's advance comes from the font's widths, which this fault does not
touch), across it it gets the em box MuPDF itself uses for a font with no metrics,
`ASCENT` above the baseline and `DESCENT` below it. The spans', lines' and blocks' boxes
that held a changed box are made again from the boxes under them.

MuPDF also leaves a glyph out on its own, unfitted box, and with a flipped font that is the
wrong glyph: it never gives a glyph whose box does not meet the page (or the `clip=` rectangle),
and with `TEXT_MEDIABOX_CLIP` it drops each whose box has its middle off the page or is clipped
away by the page's own clip paths. A flipped glyph's box lands 20 em from its line, so a macron
on a line in the top part of a page was lost before it could be put back ("x" heard for
"x bar"). Every read here is therefore made twice: as asked (MuPDF's own choice of what to
leave out) and again for every glyph: with the caller's `flags` (a glyph a clip path hides
stays out, as in the first read) and a `clip=` wider than any page (which alone lifts the
page-edge cull). A glyph the second read fits that the first one lost is given back where its
fitted box is on the page and meets the caller's `clip=` area by the rule of MuPDF's first
read (`_Clip`: the box overlaps the area, touching does not count; with `TEXT_MEDIABOX_CLIP`
MuPDF judges the glyph's outline, which no box tells, so the fitted box, which holds the
outline, stands in and a glyph whose box meets the area but whose outline does not is given
back); a glyph MuPDF left out for another reason (a clip path, a box that was never wrong)
stays out. A page where no glyph is given back is the first read, as it was.

A size is put right too (`_true_sizes`). A Type 3 font is set at the size its glyphs' units need,
so one drawn in printer dots states 0.12 pt for 12 pt text. Its height tells the real size
(`page_type.drawn_size`), but a font may state no `/FontBBox`; the widths of its letters, which
the page is spaced by, still tell it. Text that really is a point high has widths under a point.
"""

from __future__ import annotations

from collections import Counter, OrderedDict
from collections.abc import Callable, Generator, Iterable, Sequence
from contextlib import contextmanager, suppress
from dataclasses import dataclass
from statistics import median
from typing import Any

import pymupdf

LIMIT = 3.0  # x the size: a glyph box this far from its glyph's origin is not the glyph's
ASCENT = 0.8  # x the size, above the baseline: MuPDF's default ascender for a font with none
DESCENT = 0.2  # x the size, below it: its default descender (stored as -0.2)
TINY_PT = 2.0  # text under this many points is not text a person reads
_ADVANCE = 0.5  # x the size: how wide a letter is, taken over a font's letters

Box = tuple[float, float, float, float]


# A rectangle no glyph's unfitted box can lie outside of: MuPDF takes `clip=` as the area to read.
EVERYWHERE = (-1e4, -1e4, 1e4, 1e4)


def read_text(page: pymupdf.Page, option: str = "text", **kwargs: Any) -> Any:
    """`page.get_text(option, **kwargs)`, a "dict" or "rawdict" without its picture blocks (and
    each block's `number` counted without them).

    Such a dictionary holds the file of each picture on the page, and MuPDF decodes a picture that
    is not stored as a JPEG and encodes it again for that: 0.25 s for 1,500 x 1,500 pixels, on each
    of the 13 to 19 reads of a page. Nobody here reads those files, but a crop drawn later needs
    the pictures decoded (`draw`).
    `TEXT_PRESERVE_IMAGES` stays as the caller has it too: without the pictures in the text page
    MuPDF joins the text on both sides of one, and the page has other lines and blocks."""
    flags = _flags(kwargs, pymupdf.TEXTFLAGS_DICT)
    textpage = kwargs.get("textpage")
    pictures = textpage is not None or flags & pymupdf.TEXT_PRESERVE_IMAGES
    if option not in ("dict", "rawdict") or not pictures:
        return pymupdf.Page.get_text(page, option, **kwargs)
    if textpage is None:
        textpage = page.get_textpage(clip=kwargs.get("clip"), flags=flags)
    with _pictures_aside(textpage, page.parent):
        return pymupdf.Page.get_text(page, option, **{**kwargs, "textpage": textpage})


@contextmanager
def _pictures_aside(textpage: pymupdf.TextPage, document: Any) -> Generator[None]:
    """The boxes of the text page's picture blocks, moved off the page during the block: PyMuPDF
    leaves a picture that is not on the page out of its dictionaries, before it encodes it. They
    are put back, since the layout add-on goes on reading its text page."""
    mupdf, stored = pymupdf.mupdf, textpage.this.m_internal
    x, y = stored.mediabox.x1 + 1, stored.mediabox.y1 + 1
    boxes, images = [], []
    at = mupdf.ll_fz_stext_page_block_iterator_begin_dfs(stored)
    while at.block:
        if at.block.type == mupdf.FZ_STEXT_BLOCK_IMAGE:
            box = at.block.bbox
            boxes.append((box, (box.x0, box.y0, box.x1, box.y1)))
            if mupdf.ll_fz_contains_rect(stored.mediabox, box):
                images.append(mupdf.FzStextBlock(at.block).i_image())
        at = mupdf.ll_fz_stext_page_block_iterator_next_dfs(at)
    if images:
        _note_left_out(images, document)
    try:
        for box, _ in boxes:
            box.x0, box.y0, box.x1, box.y1 = x, y, x + 1, y + 1
        yield
    finally:
        for box, place in boxes:
            box.x0, box.y0, box.x1, box.y1 = place


# The pictures `read_text` left out since the last drawing, by address, the latest read last: each
# with the number of its document.
_LEFT_OUT: OrderedDict[int, tuple[Any, int]] = OrderedDict()


def _note_left_out(images: Iterable[Any], document: Any) -> None:
    """Keep hold of the pictures PyMuPDF would have decoded to encode them, and of the masks: a
    read that carries them leaves them whole in MuPDF's store, for `draw`. The store drops the
    oldest over its size, and so does this."""
    for image in images:
        for part in (image if _encoded(image) else None, image.mask()):
            if part is not None and part.m_internal:
                key = part.m_internal_value()
                _LEFT_OUT[key] = part, document._graft_id
                _LEFT_OUT.move_to_end(key)
    size = sum(_decoded_size(part) for part, _ in _LEFT_OUT.values())
    while size > pymupdf.mupdf.FZ_STORE_DEFAULT and len(_LEFT_OUT) > 1:
        size -= _decoded_size(_LEFT_OUT.popitem(last=False)[1][0])


def _decoded_size(image: Any) -> int:
    return image.w() * image.h() * max(image.n(), 1)


def draw(page: pymupdf.Page, **kwargs: Any) -> pymupdf.Pixmap:
    """`page.get_pixmap(**kwargs)`, for a page whose text was read with `read_text`. The pictures
    left out of the reads are decoded whole first, once, as PyMuPDF's own reads leave them: MuPDF
    then draws a part of the page from the whole picture. Without that it decodes only the part it
    draws, and sets it down up to half a pixel off."""
    _decode_left_out()
    return pymupdf.Page.get_pixmap(page, **kwargs)


def drawn_once(page: pymupdf.Page) -> pymupdf.DisplayList:
    """The page to draw many parts of: its `get_pixmap` gives what `draw` does, and the page is
    read here once, not again for each part."""
    _decode_left_out()
    return page.get_displaylist()


def _decode_left_out() -> None:
    mupdf = pymupdf.mupdf
    for image, _ in _LEFT_OUT.values():
        with suppress(RuntimeError, mupdf.FzErrorBase):  # a broken picture has no pixels
            mupdf.fz_get_unscaled_pixmap_from_image(image)
    _LEFT_OUT.clear()


def close(document: pymupdf.Document) -> None:
    """Close the document, and let go of its pictures the reads left out. Those of another open
    document stay: its next drawing needs them."""
    for key in [k for k, (_, number) in _LEFT_OUT.items() if number == document._graft_id]:
        del _LEFT_OUT[key]
    document.close()


def empty_store() -> None:
    """Empty MuPDF's store, and what the reads would have left in it."""
    _LEFT_OUT.clear()
    pymupdf.TOOLS.store_shrink(100)


def _encoded(image: Any) -> bool:
    """Whether PyMuPDF encodes this picture. The rest it hands on as the file stores them: a JPEG
    (not one in CMYK, whose colors it turns round) and its like."""
    mupdf = pymupdf.mupdf
    stored = mupdf.ll_fz_compressed_image_buffer(image.m_internal)
    kind = stored.params.type if stored else mupdf.FZ_IMAGE_UNKNOWN
    if kind < mupdf.FZ_IMAGE_BMP or kind == mupdf.FZ_IMAGE_JBIG2:
        return True
    return kind == mupdf.FZ_IMAGE_JPEG and image.n() == 4


@dataclass(frozen=True)
class _Clip:
    """Where a glyph MuPDF lost to its wrong box may be given back, judged on the fitted box: it
    overlaps `area` (the caller's `clip=`, else the page: MuPDF reads in the page's own,
    unturned frame) as MuPDF's own read has it, and, with `TEXT_MEDIABOX_CLIP` (`middle`), its
    middle is on the page."""

    page: pymupdf.Rect
    area: pymupdf.Rect
    middle: bool

    def keeps(self, box: Sequence[float]) -> bool:
        a = self.area
        across = min(box[2], a.x1) - max(box[0], a.x0)
        down = min(box[3], a.y1) - max(box[1], a.y0)
        # MuPDF keeps a glyph whose box overlaps the area; one that only touches it is out. A box
        # with no width or height (a space MuPDF adds, a ligature's later characters) can only
        # touch, so it is kept where it lies in or on the area.
        flat = box[2] <= box[0] or box[3] <= box[1]
        if not (across >= 0 and down >= 0 if flat else across > 0 and down > 0):
            return False
        if self.middle:
            x, y = (box[0] + box[2]) / 2, (box[1] + box[3]) / 2
            return self.page.x0 <= x < self.page.x1 and self.page.y0 <= y < self.page.y1
        return True


def _glyphs(blocks: Iterable[dict[str, Any]]) -> Iterable[dict[str, Any]]:
    for block in blocks:
        if block.get("type", 0) == 0:
            for line in block.get("lines", ()):
                for span in line.get("spans", ()):
                    yield from span.get("chars", ())


def _key(char: dict[str, Any]) -> tuple[str, float, float]:
    """A glyph's identity across two reads of the page: its character and where it is drawn
    (the origin comes from the text matrix, which a wrong font box does not touch)."""
    return char["c"], round(char["origin"][0], 1), round(char["origin"][1], 1)


def _lost(page: pymupdf.Page, blocks: list[dict[str, Any]], flags: int, kwargs: dict[str, Any]):
    """The page read again for every glyph, its boxes fitted, with only the glyphs `blocks` (the
    read as asked, fitted) has, and those it lost to a wrong box that the page holds once fitted
    (`_Clip`). None where no glyph is given back, so `blocks` stands as it is."""
    if "textpage" in kwargs:  # a read of its own: nothing to ask again
        return None
    wide = read_text(page, "rawdict", **{**kwargs, "flags": flags, "clip": EVERYWHERE})["blocks"]
    moved: list[dict[str, Any]] = []
    fit(wide, moved)
    if not moved:
        return None
    unturned = pymupdf.Rect(page.rect * page.derotation_matrix)
    area = kwargs.get("clip")
    clip = _Clip(
        unturned,
        pymupdf.Rect(area) if area else unturned,
        bool(flags & pymupdf.TEXT_MEDIABOX_CLIP),
    )
    given = {id(c) for c in moved if clip.keeps(c["bbox"])}
    if not given:
        return None
    have = Counter(_key(c) for c in _glyphs(blocks))
    keep = set()
    for char in _glyphs(wide):
        if have[_key(char)] > 0:
            have[_key(char)] -= 1
            keep.add(id(char))
        elif id(char) in given:
            keep.add(id(char))
    if len(keep) == sum(1 for _ in _glyphs(blocks)):  # nothing was lost after all
        return None
    _leave_out(wide, lambda char: id(char) in keep)
    return wide


def _leave_out(blocks: list[dict[str, Any]], keep: Callable[[dict[str, Any]], bool]) -> None:
    """Drop, in place, the glyphs of text `blocks` (a raw dictionary's) that `keep` says no to,
    then the spans, lines and blocks left with none, and make again the boxes above a dropped
    glyph."""
    for block in list(blocks):
        if block.get("type", 0) != 0:
            continue
        block_changed = False
        for line in list(block.get("lines", ())):
            line_changed = False
            for span in list(line.get("spans", ())):
                chars = span.get("chars", ())
                kept = [c for c in chars if keep(c)]
                if len(kept) == len(chars):
                    continue
                line_changed = True
                span["chars"] = kept
                if kept:
                    span["bbox"] = _union(c["bbox"] for c in kept)
                else:
                    line["spans"].remove(span)
            if not line["spans"]:
                block["lines"].remove(line)
            elif line_changed:
                line["bbox"] = _union(s["bbox"] for s in line["spans"])
            block_changed = block_changed or line_changed
        if not block["lines"]:
            blocks.remove(block)
        elif block_changed:
            block["bbox"] = _union(line["bbox"] for line in block["lines"])


# Pages found to hold no character, by the hash of the file's bytes, their length and the page.
_TEXTLESS: OrderedDict[tuple[int, int, int], None] = OrderedDict()
TEXTLESS_KEPT = 4096  # pages


def textless(page: pymupdf.Page) -> bool:
    """Whether an earlier read found that the page holds no character at all, on it or beside it: a
    page of pen strokes, or a scan. A conversion opens the file in several steps and reads the text
    of each page some 30 times, and MuPDF runs all the drawing of the page each time: 45 ms and
    more for a page of handwriting. So one full look is kept for every document opened from the
    same bytes. Nothing here writes text on a page of an opened file, or reads one after its pages
    were moved: such a file is opened again from its new bytes."""
    return _page_key(page) in _TEXTLESS


def _page_key(page: pymupdf.Page) -> tuple[int, int, int] | None:
    data = getattr(page.parent, "stream", None)
    if not isinstance(data, bytes) or not data:  # a document made here, not opened
        return None
    return hash(data), len(data), page.number or 0


def look_for_text(page: pymupdf.Page) -> bool:
    """Whether the page holds any character, for a page whose plain read has none. The answer "none"
    is kept (`textless`). Read both ways, since ActualText can put characters in and take them
    away."""
    plain = pymupdf.TEXT_PRESERVE_WHITESPACE | pymupdf.TEXT_IGNORE_ACTUALTEXT
    for flags in (0, plain):
        if read_text(page, "dict", flags=flags, clip=EVERYWHERE)["blocks"]:
            return True
    key = _page_key(page)
    if key is not None:
        _TEXTLESS[key] = None
        if len(_TEXTLESS) > TEXTLESS_KEPT:
            _TEXTLESS.popitem(last=False)
    return False


def _flags(kwargs: dict[str, Any], default: int) -> int:
    flags = kwargs.get("flags")
    return default if flags is None else int(flags)


def raw_blocks(page: pymupdf.Page, **kwargs: Any) -> list[dict[str, Any]]:
    """`page.get_text("rawdict", **kwargs)["blocks"]` without the pictures (`read_text`), its
    boxes fitted, and the glyphs MuPDF lost to a wrong box given back where the fitted box is on
    the page (module text)."""
    if textless(page):
        return []
    blocks = read_text(page, "rawdict", **kwargs)["blocks"]
    fit(blocks)
    return _lost(page, blocks, _flags(kwargs, pymupdf.TEXTFLAGS_RAWDICT), kwargs) or blocks


def dict_blocks(page: pymupdf.Page, **kwargs: Any) -> list[dict[str, Any]]:
    """`page.get_text("dict", **kwargs)["blocks"]`, its boxes fitted: the page is read glyph by
    glyph (`raw_blocks`, so a glyph lost to a wrong box is given back) and each span's text made
    from its glyphs."""
    blocks = raw_blocks(page, **kwargs)
    for block in blocks:
        if block.get("type", 0) == 0:
            for line in block.get("lines", ()):
                for span in line.get("spans", ()):
                    span["text"] = "".join(char["c"] for char in span.pop("chars", ()))
    return blocks


def words(
    page: pymupdf.Page, **kwargs: Any
) -> list[tuple[float, float, float, float, str, int, int, int]]:
    """`page.get_text("words", **kwargs)` with each word's box the union of its glyphs' fitted
    boxes: (x0, y0, x1, y1, text, block, line, word), numbered as PyMuPDF numbers them.

    PyMuPDF builds a word's box from the glyph boxes before they can be put back, so one glyph
    of a flipped font swells the box of its whole word, and the readers that paint over or widen
    a crop by word boxes (`pdf_probe`) take in the lines between. A word is the run of one
    line's glyphs between delimiters (a space or any other character at or below 0x20, a no-break
    space, a bidirectional control), also split where a right-to-left script starts or ends,
    exactly as PyMuPDF splits it; a joiner cannot start one. The glyphs read are those of
    `raw_blocks(page, **kwargs)`, so `flags=` (`TEXT_MEDIABOX_CLIP`) and `clip=` leave out the
    glyphs whose fitted box is off the page or the area."""
    out: list[tuple[float, float, float, float, str, int, int, int]] = []
    for block_no, block in enumerate(raw_blocks(page, **kwargs)):
        if block.get("type", 0) != 0:
            continue
        for line_no, line in enumerate(block.get("lines", ())):
            for number, (text, boxes) in enumerate(_line_words(line)):
                out.append((*_union(boxes), text, block_no, line_no, number))
    return out


def _line_words(line: dict[str, Any]) -> list[tuple[str, list[Sequence[float]]]]:
    """A line's words as (text, the boxes of its glyphs), split as `words` says."""
    found: list[tuple[str, list[Sequence[float]]]] = []
    text: list[str] = []
    boxes: list[Sequence[float]] = []
    rtl = False
    for span in line.get("spans", ()):
        for char in span.get("chars", ()):
            code = ord(char["c"][:1] or " ")
            if not text and code == 0x200D:  # a joiner cannot start a word
                continue
            delimiter = code <= 32 or code == 160 or 0x202A <= code <= 0x202E
            script = 0x590 <= code <= 0x900
            if delimiter or script != rtl:
                if boxes:
                    found.append(("".join(text), boxes))
                text, boxes = [], []
                if delimiter:
                    continue
            text.append(char["c"])
            rtl = script
            boxes.append(char["bbox"])
    if boxes:
        found.append(("".join(text), boxes))
    return found


def trace(page: pymupdf.Page) -> list[dict[str, Any]]:
    """`page.get_texttrace()`, each span's and glyph's box fitted (a glyph is a tuple of
    character code, glyph id, origin and box)."""
    spans = page.get_texttrace()
    sizes = _true_sizes(
        (span, char[3], span.get("dir", (1.0, 0.0)))
        for span in spans
        for char in span.get("chars", ())
        if chr(char[0]).isalnum()
    )
    for span in spans:
        true_size = sizes.get(_font_key(span))
        if true_size:
            span.update(size=true_size, ascender=ASCENT, descender=-DESCENT)
        fit_box = _em_box if true_size else _fitted
        size = float(span.get("size", 0.0))
        direction = span.get("dir", (1.0, 0.0))
        glyphs = list(span.get("chars", ()))
        changed = False
        for index, (code, gid, origin, box) in enumerate(glyphs):
            fitted = fit_box(box, origin, size, direction)
            if fitted is not None:
                glyphs[index] = (code, gid, origin, fitted)
                changed = True
        if changed:
            span["chars"] = tuple(glyphs)
            span["bbox"] = _union(g[3] for g in glyphs)
    return spans


def fit(blocks: Sequence[dict[str, Any]], moved: list[dict[str, Any]] | None = None) -> int:
    """Put back, in place, every box of text `blocks` (a raw or plain text dictionary's) that is
    far from its glyph's origin, and make again the boxes above it. Returns how many glyphs,
    or spans with no glyphs listed, were changed; `moved` collects the glyphs."""
    changed = 0
    sizes = _true_sizes(
        (span, char["bbox"], line.get("dir", (1.0, 0.0)))
        for block in blocks
        for line in block.get("lines", ())
        for span in line.get("spans", ())
        for char in span.get("chars") or ()
        if char["c"].isalnum()
    )
    for block in blocks:
        if block.get("type", 0) != 0:
            continue
        block_changed = False
        for line in block.get("lines", ()):
            direction = line.get("dir", (1.0, 0.0))
            line_changed = False
            for span in line.get("spans", ()):
                size = sizes.get(_font_key(span))
                if size:
                    span.update(size=size, ascender=ASCENT, descender=-DESCENT)
                done = _fit_span(span, direction, moved, again=bool(size))
                if done:
                    changed += done
                    line_changed = True
            if line_changed:
                line["bbox"] = _union(s["bbox"] for s in line["spans"])
                block_changed = True
        if block_changed:
            block["bbox"] = _union(line["bbox"] for line in block["lines"])
    return changed


def _font_key(span: dict[str, Any]) -> tuple[str, float]:
    return span.get("font", ""), float(span.get("size", TINY_PT))


def _true_sizes(
    letters: Iterable[tuple[dict[str, Any], Sequence[float], Sequence[float]]],
) -> dict[tuple[str, float], float]:
    """(font, stated size) to the size its glyphs are drawn at, for a font that states one under
    TINY_PT while neither its height nor the widths of its letters (each a span, the letter's
    box and the line's direction) are that small."""
    widths: dict[tuple[str, float], list[float]] = {}
    for span, box, direction in letters:
        key = _font_key(span)
        height = float(span.get("ascender", 1.0)) - float(span.get("descender", 0.0))
        if key[1] < TINY_PT and key[1] * height < TINY_PT:
            along = (box[2] - box[0]) * abs(direction[0]) + (box[3] - box[1]) * abs(direction[1])
            widths.setdefault(key, []).append(along)
    sizes = {key: round(median(found) / _ADVANCE, 1) for key, found in widths.items()}
    return {key: size for key, size in sizes.items() if size >= TINY_PT}


def _fit_span(
    span: dict[str, Any],
    direction: Sequence[float],
    moved: list[dict[str, Any]] | None = None,
    *,
    again: bool = False,
) -> int:
    """`again`: every box, not only one far from its origin (the span's size was put right)."""
    size = float(span.get("size", 0.0))
    chars = span.get("chars")
    if chars is None:  # a plain dictionary has no glyphs: the span's own box
        fitted = _fitted(span["bbox"], span["origin"], size, direction)
        if fitted is None:
            return 0
        span["bbox"] = fitted
        return 1
    changed = 0
    fit_box = _em_box if again else _fitted
    for char in chars:
        fitted = fit_box(char["bbox"], char["origin"], size, direction)
        if fitted is not None:
            char["bbox"] = fitted
            changed += 1
            if moved is not None:
                moved.append(char)
    if changed:
        span["bbox"] = _union(c["bbox"] for c in chars)
    return changed


def _fitted(
    box: Sequence[float], origin: Sequence[float], size: float, direction: Sequence[float]
) -> Box | None:
    """`box` put back where its glyph is, or None where it already is: within `LIMIT` x `size`
    of `origin`."""
    x0, y0, x1, y1 = box
    ox, oy = origin
    reach = LIMIT * max(size, 1.0)
    away = max(x0 - ox, 0.0, ox - x1) ** 2 + max(y0 - oy, 0.0, oy - y1) ** 2
    if away <= reach * reach:
        return None
    return _em_box(box, origin, size, direction)


def _em_box(
    box: Sequence[float], origin: Sequence[float], size: float, direction: Sequence[float]
) -> Box:
    """`box` as long as it is along the line, and one em of `size` across it."""
    x0, y0, x1, y1 = box
    ox, oy = origin
    dx, dy = direction[0], direction[1]
    # the glyph's up, a quarter turn from the line's direction (page y runs down)
    ux, uy = dy, -dx
    top = (ox + ux * ASCENT * size, oy + uy * ASCENT * size)
    low = (ox - ux * DESCENT * size, oy - uy * DESCENT * size)
    if abs(dy) < 1e-3:  # a horizontal line: the glyph's own extent along it
        return (x0, min(top[1], low[1]), x1, max(top[1], low[1]))
    if abs(dx) < 1e-3:  # a vertical one
        return (min(top[0], low[0]), y0, max(top[0], low[0]), y1)
    # a slanted line: the quad of the advance (the box's extent along the line) and the em
    advance = (x1 - x0) * abs(dx) + (y1 - y0) * abs(dy)
    corners = [
        (px + dx * along, py + dy * along) for px, py in (top, low) for along in (0.0, advance)
    ]
    return (
        min(c[0] for c in corners),
        min(c[1] for c in corners),
        max(c[0] for c in corners),
        max(c[1] for c in corners),
    )


def _union(boxes: Iterable[Sequence[float]]) -> Box:
    items = list(boxes)
    return (
        min(b[0] for b in items),
        min(b[1] for b in items),
        max(b[2] for b in items),
        max(b[3] for b in items),
    )

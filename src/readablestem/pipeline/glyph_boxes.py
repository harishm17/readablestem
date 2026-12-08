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
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from typing import Any

import pymupdf

LIMIT = 3.0  # x the size: a glyph box this far from its glyph's origin is not the glyph's
ASCENT = 0.8  # x the size, above the baseline: MuPDF's default ascender for a font with none
DESCENT = 0.2  # x the size, below it: its default descender (stored as -0.2)

Box = tuple[float, float, float, float]


def raw_blocks(page: pymupdf.Page, **kwargs: Any) -> list[dict[str, Any]]:
    """`page.get_text("rawdict", **kwargs)["blocks"]`, its boxes fitted."""
    blocks = page.get_text("rawdict", **kwargs)["blocks"]
    fit(blocks)
    return blocks


def dict_blocks(page: pymupdf.Page, **kwargs: Any) -> list[dict[str, Any]]:
    """`page.get_text("dict", **kwargs)["blocks"]`, its boxes fitted."""
    blocks = page.get_text("dict", **kwargs)["blocks"]
    fit(blocks)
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
    `page.get_text("rawdict", **kwargs)`, so `flags=` (`TEXT_MEDIABOX_CLIP`) clips the same way."""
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
    for span in spans:
        size = float(span.get("size", 0.0))
        direction = span.get("dir", (1.0, 0.0))
        glyphs = list(span.get("chars", ()))
        changed = False
        for index, (code, gid, origin, box) in enumerate(glyphs):
            fitted = _fitted(box, origin, size, direction)
            if fitted is not None:
                glyphs[index] = (code, gid, origin, fitted)
                changed = True
        if changed:
            span["chars"] = tuple(glyphs)
            span["bbox"] = _union(g[3] for g in glyphs)
    return spans


def fit(blocks: Sequence[dict[str, Any]]) -> int:
    """Put back, in place, every box of text `blocks` (a raw or plain text dictionary's) that is
    far from its glyph's origin, and make again the boxes above it. Returns how many glyphs,
    or spans with no glyphs listed, were changed."""
    changed = 0
    for block in blocks:
        if block.get("type", 0) != 0:
            continue
        block_changed = False
        for line in block.get("lines", ()):
            direction = line.get("dir", (1.0, 0.0))
            line_changed = False
            for span in line.get("spans", ()):
                done = _fit_span(span, direction)
                if done:
                    changed += done
                    line_changed = True
            if line_changed:
                line["bbox"] = _union(s["bbox"] for s in line["spans"])
                block_changed = True
        if block_changed:
            block["bbox"] = _union(line["bbox"] for line in block["lines"])
    return changed


def _fit_span(span: dict[str, Any], direction: Sequence[float]) -> int:
    size = float(span.get("size", 0.0))
    chars = span.get("chars")
    if chars is None:  # a plain dictionary has no glyphs: the span's own box
        fitted = _fitted(span["bbox"], span["origin"], size, direction)
        if fitted is None:
            return 0
        span["bbox"] = fitted
        return 1
    changed = 0
    for char in chars:
        fitted = _fitted(char["bbox"], char["origin"], size, direction)
        if fitted is not None:
            char["bbox"] = fitted
            changed += 1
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

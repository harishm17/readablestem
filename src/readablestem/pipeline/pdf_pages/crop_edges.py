"""The edges of a picture cut from a page: a figure's box is close, not exact, so its picture
can hold half of the line of text above it or a slice of its caption. That text is in the file
as text.

`clear_region` moves such an edge just clear of the line, cut or whole. Two things must hold.
The line belongs to another block (or is the figure's own caption): its words are that block's
words and it stands in that block's box, so a label of the drawing never moves an edge. And the
strip that goes holds nothing but such lines on a flat ground, so nothing of the drawing is
lost. Otherwise the edge stays. A scanned page has no text lines and stays as it is.
"""

from __future__ import annotations

from collections.abc import Iterable
from difflib import SequenceMatcher

import pymupdf

from readablestem.core.types import BBox, Element
from readablestem.pipeline import glyph_boxes
from readablestem.pipeline.pdf_pages.access import TEXT_FLAGS, _cached_page, padded

SHARE = 0.6  # of a line's letters, in one run, must be the block's: a formula is written otherwise
START = 10  # letters a caption's first line shares with the caption: more than "Figure 2.11"
LEADING = 0.8  # of a line's height: the most white between two lines of one caption
GAP = 1.0  # pt around a line's letters that count as the line's (their soft edges)
ZOOM = 4.0  # the page is drawn at this scale to see what a strip holds
FLAT = 24  # levels between the lightest and the darkest pixel of a flat ground


def _letters(text: str | None) -> str:
    return "".join(c for c in (text or "").casefold() if c.isalnum())


def _found(line: str, words: str) -> range | None:
    """Where the block's words have the line, or a run of `SHARE` of it or more."""
    at = words.find(line)
    if at >= 0:
        return range(at, at + len(line))
    match = SequenceMatcher(None, line, words, autojunk=False).find_longest_match()
    return range(match.b, match.b + match.size) if match.size >= SHARE * len(line) else None


def _begins(line: str, caption: str) -> int:
    """How many letters of the caption the line begins with: all of its own ("Fig. 7."), or
    `START` and more (what follows may be written otherwise, with a formula), else none."""
    same = next((i for i, (a, b) in enumerate(zip(line, caption, strict=False)) if a != b), None)
    if same is None:
        same = min(len(line), len(caption))
    return same if same >= min(START, len(caption)) or 4 <= same == len(line) else 0


def _caption_lines(lines: list[tuple[pymupdf.Rect, str]], caption: str) -> list[pymupdf.Rect]:
    """The lines the caption is printed in: the one that begins as the caption does, then those
    close below that carry it on. Only that one block, because a graph's axis has a name the
    caption has too ("time (s)"), and it stands elsewhere. Pictures side by side can have the
    same caption: each place it begins is one."""
    begins = [_begins(letters, caption) for _, letters in lines]
    best = max(begins, default=0)
    ordered = sorted(lines, key=lambda line: (line[0].y0, line[0].x0))
    out: list[pymupdf.Rect] = []
    for (first, _), same in zip(lines, begins, strict=True):
        if not best or same != best:
            continue
        out.append(first)
        last, reached = first, same  # (what the caption has up to here is printed)
        for box, letters in ordered:
            level = min(box.y1, last.y1) - max(box.y0, last.y0) > last.height / 2
            beside = level and 0 <= box.x0 - last.x1 + GAP < 2 * last.height
            below = -last.height / 2 <= box.y0 - last.y1 < last.height * LEADING
            if box == first or not (beside or (below and box.x0 < last.x1 and box.x1 > last.x0)):
                continue
            if box.y0 < first.y0 - first.height / 2:
                continue
            at = _found(letters, caption)
            if at and at.start >= reached:
                out.append(box)
                reached = at.stop
            elif beside:  # the caption of the picture beside
                continue
            last = box  # (a line written otherwise, with a formula, is stepped over)
    return out


def _placed_lines(
    page: pymupdf.Page, region: pymupdf.Rect, element: Element, others: Iterable[Element]
) -> list[pymupdf.Rect]:
    """The text lines in `region` that are in the file as another block's words or as the
    element's own caption."""
    lines = [
        (pymupdf.Rect(line["bbox"]), letters)
        for block in page.get_text("dict", flags=TEXT_FLAGS)["blocks"]
        for line in block.get("lines", [])
        if (letters := _letters("".join(span["text"] for span in line["spans"])))
    ]
    blocks = [(pymupdf.Rect(o.bbox), _letters(o.text)) for o in others if o.text]
    out = [
        box
        for box, letters in lines
        if any((box.tl + box.br) / 2 in owner and _found(letters, words) for owner, words in blocks)
    ]
    out += _caption_lines(lines, _letters(element.caption)) if element.caption else []
    return [box for box in out if box.intersects(region)]


def _flat(page: pymupdf.Page, strip: pymupdf.Rect, lines: list[pymupdf.Rect]) -> bool:
    """Is there nothing in the strip but the lines, on a ground of one color?"""
    pixmap = glyph_boxes.draw(
        page, matrix=pymupdf.Matrix(ZOOM, ZOOM), clip=strip, colorspace=pymupdf.csGRAY, alpha=False
    )
    seen: set[int] = set()
    boxes = [
        pymupdf.Rect(*(v * ZOOM for v in (b.x0 - GAP, b.y0 - GAP, b.x1 + GAP, b.y1 + GAP))).round()
        for b in lines
    ]
    for row in range(pixmap.height):
        y = pixmap.y + row
        across = [(b.x0 - pixmap.x, b.x1 - pixmap.x) for b in boxes if b.y0 <= y < b.y1]
        pixels = pixmap.samples[row * pixmap.stride : row * pixmap.stride + pixmap.width]
        start = 0
        for x0, x1 in sorted(across):
            seen.update(pixels[start : max(start, x0)])
            start = max(start, x1)
        seen.update(pixels[start:])
    return not seen or max(seen) - min(seen) <= FLAT


def clear_region(pdf_bytes: bytes, element: Element, others: Iterable[Element]) -> BBox | None:
    """The region to cut the element's picture from where an edge of the usual one
    (`access.crop`) runs through a line of text that is not the picture's; None where none does
    or no edge can move. `others`: the other blocks of its page."""
    with _cached_page(pdf_bytes, element.page) as page:
        if page is None:
            return None
        region = padded(element) & page.rect
        if region.is_empty:
            return None
        lines = _placed_lines(page, region, element, others)
        moved = False
        while True:
            for line in lines:
                near = line.height / 2  # a whole line that stands at the edge goes too
                cuts = {
                    "y0": (line.y0 - near < region.y0 < line.y1, line.y1 + GAP),
                    "y1": (line.y0 < region.y1 < line.y1 + near, line.y0 - GAP),
                    "x0": (line.x0 < region.x0 < line.x1, line.x1 + GAP),
                    "x1": (line.x0 < region.x1 < line.x1, line.x0 - GAP),
                }
                if not line.intersects(region):
                    continue
                # (the side that gives up least first)
                sides = sorted(
                    (abs(to - getattr(region, side)), side, to)
                    for side, (cut, to) in cuts.items()
                    if cut
                )
                for _, side, to in sides:
                    smaller = pymupdf.Rect(region)
                    setattr(smaller, side, to)
                    strip = pymupdf.Rect(region)
                    setattr(strip, side[0] + ("1" if side[1] == "0" else "0"), to)
                    # A drawing that runs on through the line is seen where it leaves the line.
                    edge = pymupdf.Rect(strip)
                    inward = GAP / 2 if side[1] == "0" else -GAP / 2
                    setattr(edge, side, to - inward)
                    rest = [other for other in lines if other is not line]
                    if (
                        smaller.is_empty
                        or not _flat(page, strip, lines)
                        or not _flat(page, edge, rest)
                    ):
                        continue
                    region, moved = smaller, True
                    break
                else:
                    continue
                break
            else:
                break
        return (region.x0, region.y0, region.x1, region.y1) if moved else None

"""Is each formula the gold puts on a page in the student page? (`eval order`, gold-backed)

The reading-order scorer (`eval.order`) cannot see a formula missing from a sentence: the gold's
text is the text layer, and a formula drawn as outlines (a textbook printed from MathJax) is not
in it. The gold does hold where each block stands (`boxes`, one per line) and the PDF holds the
marks, so the formulas of a gold block are counted from the two together, with nothing of the
layout step in it:

- `drawn`: the groups of outlined marks (a filled path with no stroke, small, one of the group
  with a curve) that stand on the rows of the block's lines, where the block's own text leaves
  a gap: between two of its boxes, or after the last. Marks within `JOIN_PT` of each other on
  one row are one formula. A group before the first word of the block's first line
  is a marker (a bullet, a check mark, a warning sign), not a formula.
- `masked`: the runs of `zqzq` in the block's masked text, a list marker apart. Reported, not
  judged: a mask marks any token that is no word of the source (an index entry's page
  number, a web address), and most of the masks of a textbook are those.

The student page's block is the elements of the page (else of a page next to it) that hold
`MATCH` of the block's words, and its formulas are the maths they hold in the line:
inline MathML, an inline equation that was not converted (`flagged-inline`, picture and
"equation not converted" note), and any other inline picture that says an equation. A block
is `all` present when the element holds as many as the gold's `drawn`, `some` when it holds
fewer but not none, `none` when it holds none. Counts only: no text leaves this module.
"""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Iterable, Sequence
from typing import Any

JOIN_PT = 12.0  # marks closer than this on a row are one formula (about a word space)
REACH_PT = 14.0  # a formula stands this near a box of its block or it is no part of the block
MAX_SIDE_PT = 30.0  # a filled path longer than this on a side is a drawing, not a mark
MATCH = 0.25  # the share of a block's distinct words an element holds to be a place of it
LEAD_MASK = re.compile(r"^\s*(?:zqzq)+")
MASK_RUN = re.compile(r"(?:zqzq)+")

Box = tuple[float, float, float, float]


def _marks(page: Any) -> list[tuple[Box, bool]]:
    """The outlined marks of a page: the box of each filled path with no stroke that is small,
    and whether it has a curve."""
    marks = []
    for drawing in page.get_drawings():
        if drawing.get("fill") is None or drawing.get("color") is not None:
            continue
        rect = drawing["rect"]
        if max(rect.width, rect.height) > MAX_SIDE_PT or (rect.width < 0.3 and rect.height < 0.3):
            continue
        curved = any(item[0] == "c" for item in drawing.get("items", ()))
        marks.append(((rect.x0, rect.y0, rect.x1, rect.y1), curved))
    return marks


def _groups(marks: Sequence[tuple[Box, bool]]) -> list[tuple[Box, bool, int]]:
    """Marks standing within JOIN_PT of each other on one row, as groups: the box, whether any
    mark has a curve, and how many marks."""
    ordered = sorted(marks, key=lambda m: (m[0][0], m[0][1]))
    groups: list[list[Any]] = []
    for box, curved in ordered:
        for group in groups:
            gx0, gy0, gx1, gy1 = group[0]
            across = min(gy1, box[3]) - max(gy0, box[1])
            if across > 0 and box[0] - gx1 <= JOIN_PT and gx0 - box[2] <= JOIN_PT:
                group[0] = (min(gx0, box[0]), min(gy0, box[1]), max(gx1, box[2]), max(gy1, box[3]))
                group[1] = group[1] or curved
                group[2] += 1
                break
        else:
            groups.append([box, curved, 1])
    return [(g[0], g[1], g[2]) for g in groups if g[1]]


def _owner(box: Box, blocks: Sequence[dict]) -> int | None:
    """The gold block whose line boxes stand on `box`'s row and nearest it, within REACH_PT."""
    mid = (box[1] + box[3]) / 2
    best: tuple[float, int] | None = None
    for index, block in enumerate(blocks):
        for line in block.get("boxes") or ():
            if not line[1] <= mid <= line[3]:
                continue
            gap = max(line[0] - box[2], box[0] - line[2], 0.0)
            if gap <= REACH_PT and (best is None or gap < best[0]):
                best = (gap, index)
    return None if best is None else best[1]


def _marker(box: Box, block: dict) -> bool:
    """Whether a group stands before the first word of its block's first line: a list bullet,
    a check mark, a warning sign. (A paragraph that begins with a formula is left out with
    them: the gold's line boxes cannot tell the two apart.)"""
    lines = block.get("boxes") or ()
    if not lines:
        return False
    first = min(lines, key=lambda line: line[1])
    mid = (box[1] + box[3]) / 2
    return first[1] <= mid <= first[3] and box[2] <= first[0] + 1.0


def drawn_by_block(page: Any, blocks: Sequence[dict]) -> Counter[int]:
    """How many formulas drawn as outlines stand in each gold block (by index) of a PDF page."""
    found: Counter[int] = Counter()
    for box, *_ in _groups(_marks(page)):
        owner = _owner(box, blocks)
        if owner is not None and not _marker(box, blocks[owner]):
            found[owner] += 1
    return found


def masked_runs(block: dict) -> int:
    """The masks of a block's masked text, a leading one (a list marker, a section number) apart."""
    text = block.get("mtext") or ""
    return len(MASK_RUN.findall(LEAD_MASK.sub("", text, count=1)))


# --- the student page's block of a gold block ---------------------------------------------

MATHS = ("mathml", "flagged", "picture")


def maths_of(element: dict) -> int:
    """The inline maths an element of the student page holds (`order.elements_from_html`)."""
    return sum((element.get("maths") or {}).get(kind, 0) for kind in MATHS)


def _holders(tokens: Sequence[str], heard: Iterable[Sequence[dict]]) -> list[dict]:
    """The elements of the student page that hold the block whose words are `tokens`: those of
    the page that hold MATCH of its distinct words (a paragraph cut in two is two), else those
    of a page next to it. None: the block's words are on no page."""
    wanted = set(tokens)
    for elements in heard:
        holders = [
            element
            for element in elements
            if element.get("kind") not in ("figure", "table")
            and len(wanted & set(element["tk"])) >= MATCH * len(wanted)
        ]
        if holders:
            return holders
    return []


def page_rows(
    blocks: Sequence[dict],
    drawn: Counter[int],
    elements: Sequence[dict],
    around: Sequence[Sequence[dict]] = (),
    *,
    words: Any,
) -> dict[str, Any]:
    """The counts of one gold page: its formulas, and how many of them the student page's
    block holds. `elements` are the page's (prepared, each with its `tk` words), `around` those
    of the pages next to it, `words` the scorer's tokenizer (`order._matched_words`)."""
    row: Counter[str] = Counter()
    listed: list[list[int]] = []
    for index, block in enumerate(blocks):
        masked = masked_runs(block)
        row["masked"] += masked
        want = drawn.get(index, 0)
        if not want:
            continue
        tokens = [t for t in words(block) if t != "zqzq"]
        holders = _holders(tokens, [elements, *around]) if tokens else []
        held = sum(maths_of(element) for element in holders)
        row["formulas"] += want
        row["fblocks"] += 1
        row["maths_found"] += min(held, want)
        if not holders:
            row["fblocks_none"] += 1  # its words are on no page: every formula of it is missing
            row["fblocks_unplaced"] += 1
        elif held >= want:
            row["fblocks_all"] += 1
        elif held:
            row["fblocks_some"] += 1
        else:
            row["fblocks_none"] += 1
        listed.append([index, masked, want, held])
    return {**row, "formula_blocks": listed}


def score_document(
    gold: dict, pdf: bytes, pages: dict[int, list[dict]], document: str, *, scorer: int
) -> dict[int, dict[str, Any]]:
    """The formula counts of each gold page of a document against its student page (`document`:
    the HTML, and `pages` the elements `order.elements_from_html` made of it), by page number,
    with the page's `out_hole` (a sentence with a gap: where a formula was lost)."""
    import pymupdf

    from readablestem.eval import order
    from readablestem.pipeline import output_audit

    heard = {number: order._prepared(elements, scorer) for number, elements in pages.items()}
    holes = output_audit.holes_by_page(document)
    rows: dict[int, dict[str, Any]] = {}
    with pymupdf.open(stream=pdf, filetype="pdf") as opened:
        for page in gold["pages"]:
            number = page["page"]
            blocks = page["blocks"]
            drawn = drawn_by_block(opened[number - 1], blocks)
            around = [heard.get(number - 1, []), heard.get(number + 1, [])]
            rows[number] = page_rows(
                blocks, drawn, heard.get(number, []), around, words=order._matched_words
            ) | {"out_hole": holes.get(number, 0)}
    return rows

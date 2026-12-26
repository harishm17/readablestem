"""Joins across columns and pages and the passes over the whole document: run-in labels,
paragraphs that go on over a page break and half fractions.
"""

from __future__ import annotations

import bisect
import re
import statistics
from collections import Counter
from collections.abc import Collection, Mapping, Sequence
from itertools import pairwise

from readablestem.core.captions import FIGURE_CAPTION, TABLE_CAPTION
from readablestem.core.types import INLINE_MARKER_RE, Kind
from readablestem.pipeline.layout.blocks import (
    _SENTENCE_END,
    _TEXT_BLOCKS,
    REASON_BOLD_BODY,
    REASON_LARGER_FONT,
)
from readablestem.pipeline.layout.furniture import _page_value
from readablestem.pipeline.layout.page import FOOTNOTE_SIZE
from readablestem.pipeline.layout.regions import in_text_box
from readablestem.pipeline.layout.shared import _Block, _Context, _Inline, _PageBlocks, _Row

# A bold body-size label that repeats ("Solution" under every example): bold text, not a
# heading (`_mark_run_in_labels`, `heading_step.heading_fixes`).
REASON_RUN_IN_LABEL = "run-in label"


# Read across the whole document, after every page has its blocks: what a page cannot tell on
# its own (a numbered line is a heading only if its neighbours are numbered too; a label is
# a label only if it repeats; a paragraph goes on over a page break).


def _text_of(pieces: Sequence[str | _Inline]) -> str | None:
    """The text of a paragraph's pieces, or None when it holds inline maths."""
    if any(isinstance(piece, _Inline) for piece in pieces):
        return None
    return "".join(piece for piece in pieces if isinstance(piece, str))


_CLOSING = "\"')]’”"  # noqa: RUF001


def _ends_sentence(pieces: Sequence[str | _Inline | None]) -> bool:
    """Does the last piece of text end on a full stop, question or exclamation mark, colon or
    ellipsis (closing quotes and brackets aside)? A paragraph that ends on maths does not."""
    last = next((p for p in reversed(pieces) if not isinstance(p, str) or p.strip()), None)
    if not isinstance(last, str):
        return False
    end = last.rstrip().rstrip(_CLOSING)[-1:]
    return end != "" and end in _SENTENCE_END


def _ends_open(pieces: Sequence[str | _Inline | None]) -> bool:
    """Does the last piece of text end on a comma or a semicolon? A paragraph does not end
    there, so the next page's first paragraph goes on from it, whatever letter it starts with
    (an acronym or a name)."""
    last = next((p for p in reversed(pieces) if not isinstance(p, str) or p.strip()), None)
    return isinstance(last, str) and last.rstrip()[-1:] in (",", ";")


# A page's first text that starts with a citation closed by punctuation ("[12].") is the end
# of a sentence: a paragraph does not start with one (a reference list's "[12]" has none).
_CITATION_THEN_PUNCTUATION = re.compile(r"\[\d+(?:\s*[,–-]\s*\d+)*\][.,;)]")  # noqa: RUF001


def _words_go_on(
    last: Sequence[str | _Inline | None], first: Sequence[str | _Inline | None]
) -> bool:
    """The words' part of `_goes_on`: `last` does not end a sentence, and `first` starts in the
    middle of one (a lower-case letter, a citation closed by punctuation, or anything after a
    comma) and is no caption. A formula at the start of `first` tells nothing: no."""
    start = next((p for p in first if not isinstance(p, str) or p.strip()), None)
    if not isinstance(start, str) or _ends_sentence(last):
        return False
    head = start.lstrip()
    if TABLE_CAPTION.match(head) or FIGURE_CAPTION.match(head):
        return False  # a caption set at the top of the page is not the end of a sentence
    return bool(head[:1].islower() or _CITATION_THEN_PUNCTUATION.match(head) or _ends_open(last))


def text_goes_on(last: str, first: str) -> bool:
    """`_words_go_on` for the texts of two elements, whose formulas are inline markers."""

    def pieces(text: str) -> list[str | None]:
        found: list[str | None] = []
        at = 0
        for marker in INLINE_MARKER_RE.finditer(text):
            found += [text[at : marker.start()], None]
            at = marker.end()
        return [*found, text[at:]]

    return _words_go_on(pieces(last), pieces(first))


RUN_IN_LABELS = frozenset({"solution", "answer", "discussion", "procedure", "proof", "hint"})
MIN_LABEL_COPIES = 2  # a label word that repeats this often is a label
LABEL_SIZE_TOLERANCE = 0.05  # of the body size: "exactly body size"
LABEL_INSET = 3.0  # pt a label sits in from its column's text edge: inside a box, not a section
MIN_EDGE_LINES = 3  # lines that start at one x before it is a column's text edge (`_line_edges`)


def _text_edges(page: _PageBlocks) -> dict[str, float]:
    """Left edge of the body text of each column of a page: the leftmost x where at least
    three paragraphs of two lines or more start (within 2.5 pt), else the leftmost such
    paragraph's (a column with none has no entry)."""
    starts: dict[str, list[float]] = {}
    for block in page.blocks:
        if block.kind == Kind.PARAGRAPH and len(block.rows) >= 2:
            starts.setdefault(block.rows[0].column, []).append(block.bbox[0])
    edges: dict[str, float] = {}
    for column, xs in starts.items():
        xs.sort()
        edges[column] = next(
            (x for i, x in enumerate(xs) if bisect.bisect_right(xs, x + 2.5) - i >= 3), xs[0]
        )
    return edges


def _line_edges(page: _PageBlocks) -> dict[str, float]:
    """Left edge of the body text of each column of a page, read from its lines: the x where
    most of the column's paragraph lines start (within 2.5 pt; the leftmost on a tie), if at
    least `MIN_EDGE_LINES` start there (a page number, a caption or a lone line is no edge).

    `_text_edges` takes the leftmost x that three paragraphs start at, which is right for a
    page of boxes (the text at the margin is the body's) and wrong for a page whose first
    paragraphs are set in (an abstract, a quotation) while the body is not. The page join
    reads both (`_join_page_splits`)."""
    lines: dict[str, list[float]] = {}
    for block in page.blocks:
        if block.kind == Kind.PARAGRAPH and block.rows:
            column = block.rows[0].column
            lines.setdefault(column, []).extend(r.x0 for r in block.rows if r.column == column)
    edges: dict[str, float] = {}
    for column, xs in lines.items():
        xs.sort()
        count, x = max((bisect.bisect_right(xs, x + 2.5) - i, -x) for i, x in enumerate(xs))
        if count >= MIN_EDGE_LINES:
            edges[column] = -x
    return edges


def _mark_run_in_labels(pages: Sequence[_PageBlocks], ctx: _Context) -> None:
    """Mark the bold run-in labels that repeat (`REASON_RUN_IN_LABEL`).

    "Solution" or "Procedure" under every example is a label, not a heading: OpenStax's
    own outline does not count them, and a screen-reader user who navigates by headings
    would stop at each. The rule is narrow on purpose (docs/layout.md "Run-in labels"): a
    heading found only by the bold body-size rule (no larger font, no number, no tag), one
    line, at body size, whose text is one of `RUN_IN_LABELS` (a trailing full stop or colon
    aside), inside a box (a rectangle drawn round text, which the region tree makes a column of
    its own: `in_text_box`; where no box is drawn, set in from its column's text edge by
    `LABEL_INSET`, since an author sets labels inside a box and a section heading sits at the
    margin, as LaTeX's `\\subsubsection*{Solution}` and a Word heading style do), and the same
    label at least `MIN_LABEL_COPIES` times in the document."""
    found: dict[str, list[_Block]] = {}
    for page in pages:
        edges = _text_edges(page)
        for block in page.blocks:
            column = block.rows[0].column if block.rows else None
            edge = edges.get(column) if column is not None else None
            if (
                column is not None
                and block.kind == Kind.HEADING
                and block.reasons[:1] == [REASON_BOLD_BODY]
                and REASON_LARGER_FONT not in block.reasons
                and len(block.rows) == 1
                and block.font_size is not None
                and abs(block.font_size / ctx.body - 1) <= LABEL_SIZE_TOLERANCE
                and (
                    in_text_box(column) or (edge is not None and block.bbox[0] - edge > LABEL_INSET)
                )
            ):
                label = (block.text or "").strip().rstrip(".:").strip().casefold()
                if label in RUN_IN_LABELS:
                    found.setdefault(label, []).append(block)
    for blocks in found.values():
        if len(blocks) >= MIN_LABEL_COPIES:
            for block in blocks:
                block.reasons.append(REASON_RUN_IN_LABEL)


def _body_sized(block: _Block, ctx: _Context) -> bool:
    return block.font_size is not None and block.font_size >= FOOTNOTE_SIZE * ctx.body


# What may stand above the first text of a page, or below the last of it, without being part of
# the text's flow: a picture, a table or a caption floats to the top or the foot of a page.
_FLOATS = (Kind.FIGURE, Kind.TABLE, "caption")
EDGE_TOLERANCE = 3.0  # pt: two left edges that are one
MAX_INDENT = 3.0  # x font size: how far a one-line tail's first line may stand in
FAR_COLUMN = 12.0  # x font size: a text edge this far in is the other column's, not an indent
LOW_PAGE_NUMBER = 0.8  # of the page height: a number below this is a page's own number


def _page_number(block: _Block, page: _PageBlocks) -> bool:
    """A lone page number in the foot of a page that the margin filter left in the body (a
    footer set low on a tall page is outside its band)."""
    return (
        block.kind == Kind.PARAGRAPH
        and len(block.rows) == 1
        and block.bbox[1] > LOW_PAGE_NUMBER * page.size[1]
        and _page_value(_text_of(block.pieces) or "") is not None
    )


def _flow_tail(page: _PageBlocks, ctx: _Context) -> _Block | None:
    """The last block of the body flow of a page: below it may be pictures and tables that
    float to the foot, footnotes (smaller type) and the page's number, none of which a
    paragraph goes on after. A display equation or a heading is the tail itself (small or
    not), so nothing joins across it."""

    def below_the_flow(b: _Block) -> bool:
        if b.kind in _FLOATS or _page_number(b, page):
            return True
        return b.kind in _TEXT_BLOCKS and not _body_sized(b, ctx)

    return next((b for b in reversed(page.blocks) if not below_the_flow(b)), None)


def _flow_head(page: _PageBlocks) -> _Block | None:
    """The first block of the body flow of a page: a picture or a table on top is not it."""
    return next((b for b in page.blocks if b.kind not in _FLOATS), None)


def _goes_on(
    last: _Block,
    first: _Block,
    tail_edges: Mapping[str, float],
    head_edges: Mapping[str, float],
) -> bool:
    """Is `first`, the first text of a page, the rest of the paragraph (or list item) that
    `last` ends on the page before? The first part must not end a sentence, the second must
    start in the middle of one (a lower-case letter, no list marker), and the two must look
    alike: the same size, typeface and weight, and no first-line indent on the second.

    The two stand at one edge: the lines of the first at the same x as the second's, or, in
    its own column, each at its column's text edge (`tail_edges` for the page before,
    `head_edges` for this page: odd and even pages have other margins, and a two-column page
    ends in its right column and goes on in the left one) or, for a list item, the second
    at the item's text. A first part of one line may stand in by a first-line indent. A
    one-line tail across columns is too often a license or copyright line."""
    if (
        last.kind not in _TEXT_BLOCKS
        or last.code
        or last.lines
        or first.kind != Kind.PARAGRAPH
        or first.code
        or first.lines
        or first.marker is not None
        or first.joined
        or not last.rows
        or not first.rows
        or last.font_size is None
        or first.font_size is None
        or abs(last.font_size - first.font_size) > 0.5
    ):
        return False
    tail, head = last.rows[-1], first.rows[0]
    if head.x0 - first.bbox[0] > EDGE_TOLERANCE:
        return False
    if tail.family != head.family or tail.bold != head.bold:
        return False
    return _words_go_on(last.pieces, first.pieces) and _same_edge(
        last, first, tail_edges, head_edges
    )


def _same_edge(
    last: _Block,
    first: _Block,
    tail_edges: Mapping[str, float],
    head_edges: Mapping[str, float],
) -> bool:
    """The place test of `_goes_on`."""
    tail, head = last.rows[-1], first.rows[0]
    item = last.marker is not None
    size = last.font_size or 0.0
    x = last.marker.x if last.marker is not None else tail.x0
    xs = [x]
    if not item and len(last.rows) >= 2:
        before = last.rows[-2]
        if before.column == tail.column and 0 < tail.x0 - before.x0 <= MAX_INDENT * size:
            xs.append(before.x0)  # the last line may be the first of a paragraph, in by its indent
    if any(abs(c - head.x0) <= EDGE_TOLERANCE for c in xs):
        return True
    tail_edge = last.origin if item else tail_edges.get(tail.column)
    if tail_edge is None and not item and len(last.rows) >= 2:
        # A block that begins in the other column has no edge of its column's: its last two
        # lines standing at one x are the column's body text.
        before = last.rows[-2]
        if before.column == tail.column and abs(before.x0 - tail.x0) <= EDGE_TOLERANCE:
            tail_edge = tail.x0
    head_edge = head_edges.get(head.column)
    if tail_edge is None or head_edge is None:
        return False
    across = tail.column != head.column
    if across and len(last.rows) < 2:
        return False
    lefts = [r.x0 for r in last.rows]
    one_column = max(lefts) - min(lefts) <= MAX_INDENT * size  # not an index's columns of entries
    for c in xs:
        inset = c - tail_edge  # a paragraph's lines stand at its edge; an item's text stands in
        if len(last.rows) == 1 and not item and not across and 0 < inset <= MAX_INDENT * size:
            inset = 0.0  # the one line is the first of its paragraph, in by the first-line indent
        if one_column and not item and len(last.rows) >= 2 and inset > FAR_COLUMN * size:
            inset = 0.0  # in so far that it is another column, on a page with unlabeled columns
        if abs(head.x0 - head_edge - inset) <= EDGE_TOLERANCE:
            return True
    return False


def _join_page_splits(
    pages: Sequence[_PageBlocks], ctx: _Context, apart: Collection[int] = ()
) -> list[tuple[int, _Block, _Block, bool]]:
    """A paragraph that goes on over a page break is one block again.

    The first text of a page continues the last block of the body flow of the page before
    (`_flow_tail`, `_flow_head`: running heads, page numbers and footnotes, pictures and
    tables on top or at the foot are not in the way) when `_goes_on`. The first part
    keeps its page and box (an element has one page and one box); the later part stays in
    its page's blocks, marked `joined`, so the notices and the safety net still see it, and
    `_to_elements` writes both parts as one element. A paragraph that runs over a second
    break joins again. A page in `apart` (one the page reader or the image page pass reads in
    place of what layout read there) takes no part of a paragraph and gives none here: its breaks
    are left open and returned, each as the page before it, the two blocks that meet there and
    whether `_goes_on` holds, for the join made once those pages are read
    (`pipeline.page_joins`)."""
    left_open: list[tuple[int, _Block, _Block, bool]] = []
    owner: dict[int, _Block] = {}
    edges: dict[int, tuple[Mapping[str, float], Mapping[str, float]]] = {}
    for before, page in pairwise(pages):
        if page.number != before.number + 1 or not page.blocks:
            continue
        last, part = _flow_tail(before, ctx), _flow_head(page)
        if last is None or part is None:
            continue
        for p in (before, page):
            edges.setdefault(p.number, (_text_edges(p), _line_edges(p)))
        # The page's edge is read two ways (the page whose first paragraphs are set in has
        # one of each): the paragraph goes on when it does under either.
        goes_on = any(
            _goes_on(last, part, edges[before.number][i], edges[page.number][i]) for i in (0, 1)
        )
        if page.number in apart or before.number in apart:
            left_open.append((before.number, last, part, goes_on))
            continue
        if not goes_on:
            continue
        host = owner.get(id(last), last)
        host.parts.append((page.number, part))
        part.joined = True
        owner[id(part)] = host
    return left_open


def _body_and_pitch(rows_by_page: dict[int, list[_Row]]) -> _Context:
    counts: Counter[float] = Counter()
    for rows in rows_by_page.values():
        for row in rows:
            for c in row.ink:
                counts[round(c.size * 2) / 2] += 1
    body = max(counts.items(), key=lambda kv: (kv[1], -kv[0]))[0] if counts else 10.0
    pitches = []
    for rows in rows_by_page.values():
        by_column: dict[str, list[_Row]] = {}
        for row in rows:
            if abs(row.size - body) <= 0.5 and not row.vertical:
                by_column.setdefault(row.column, []).append(row)
        for column_rows in by_column.values():
            column_rows.sort(key=lambda r: r.baseline)
            for a, b in pairwise(column_rows):
                step = b.baseline - a.baseline
                if 0.8 * body <= step <= 2.2 * body:
                    pitches.append(step)
    pitch = statistics.median(pitches) if pitches else 1.2 * body
    return _Context(body=max(body, 1.0), pitch=pitch)

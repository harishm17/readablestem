"""Page margins: the filter that drops running heads, page numbers and margin notes that repeat
from page to page, and the figures and marks found in a margin band.
"""

from __future__ import annotations

import itertools
import re
from collections import Counter
from collections.abc import Collection, Sequence
from dataclasses import dataclass, field, replace

import pymupdf

from readablestem.core.types import BBox
from readablestem.pipeline import page_type
from readablestem.pipeline.layout.context import _Document, _PageGuard
from readablestem.pipeline.layout.drawings import _page_paths
from readablestem.pipeline.layout.figures import (
    FULL_PAGE_FRACTION,
    HEADING_SIZE_RATIO,
    _centre_inside,
    _image_xrefs,
    _merge_figures,
    _raster_figures,
    _vector_figures,
)
from readablestem.pipeline.layout.rows import _page_rows, take_form_fields
from readablestem.pipeline.layout.shared import _area, _box_key, _Display, _Path, _Row

MARGIN_BAND = 0.07  # top/bottom share of the page searched for running headers/footers
MARGIN_PLACE_BAND = 0.14  # ... and for a head found by its place (`_MarginFilter.places`)
MARGIN_PLACE_CORE = 0.10  # the band a place took rows in before it reached out to the band above
MARGIN_LABEL_GAP = 3.0  # x row height: a row this near inward of a row, in its column, is a label's
MARGIN_PLACE_PT = 2.0  # rows of the same side's pages this near in height are in one place
MARGIN_SIZE_PT = 0.5  # ... and this near in font size are of one size
NOTE_MARK_RATIO = 0.85  # x row size: a first character this small is a note's mark
MARGIN_REFERENCE_PAGES = 24  # pages sampled to decide what repeats
MARGIN_SHAPE_BAND = 0.12  # top/bottom share of the page where a head or foot is found by shape
SHAPE_CLEAR = 1.0  # x line height: a head or foot stands this far clear of the text block
SHAPE_PAGES = 1  # heads with words are found by shape on files of at most this many pages
SHAPE_LINES = 4  # a head or foot found by shape is at most this many lines
NOTE_WORDS = 8  # a row of this many words that opens in lower case continues a sentence
BLANK_THICKNESS = 1.0  # a drawn blank is a line at most this thick (pt) ...
BLANK_WIDTH = 0.5  # ... and at most this share of the page's width
PLACE_SUPPORT = 2  # a place's words are a head's when they stand there on this many pages of a side
WATERMARK_RATIO = 2.0  # diagonal text this many times the body size is a watermark

PAGE_NUMBER = re.compile(
    r"^(?:page\s+)?(?:\d{1,4}|[ivxlcdm]{1,7})(?:\s*(?:/|of)\s*\d{1,4})?$", re.IGNORECASE
)


_FILL_IN = re.compile(r"_{3,}|\.{5,}")  # a blank to fill in: "Name ____", a form field's blank
_PAGE_DIGITS = re.compile(r"^(?:page\s+)?\d{1,4}(?:\s*(?:/|of)\s*\d{1,4})?$", re.IGNORECASE)
# A number that says it is a page's: "Page 3", "Page 3 of 9", "3 of 9". "25" and "17/20" do not
# (points, a score), so lines with words are never taken on their strength (`by_shape`).
_PAGE_WORDS = re.compile(
    r"^(?:page\s+\d{1,4}(?:\s*(?:/|of)\s*\d{1,4})?|\d{1,4}\s+of\s+\d{1,4})$", re.IGNORECASE
)


def _norm_margin(text: str) -> str:
    return re.sub(r"\d+", "#", " ".join(text.lower().split()))


def _box_zone(box: BBox, height: float, band: float = MARGIN_BAND) -> str | None:
    centre = (box[1] + box[3]) / 2
    if centre <= height * band:
        return "top"
    if centre >= height * (1 - band):
        return "bottom"
    return None


def _margin_zone(row: _Row, height: float) -> str | None:
    return _box_zone(row.bbox, height)


def _is_page_number(text: str) -> bool:
    return bool(PAGE_NUMBER.match(text.strip(" -\u2013\u2014|")))


def _is_page_digits(text: str) -> bool:
    """A page's number in digits, or "Page 3 of 9": not a roman numeral, which may be a word,
    and not a bare year, which is a date in a table or a foot."""
    text = text.strip(" -\u2013\u2014|")
    if text.isdecimal() and 1900 <= int(text) <= 2100:
        return False
    return bool(_PAGE_DIGITS.match(text))


def _page_value(text: str) -> int:
    """The number a page-number row says: its first, "3" in "3 of 9". Only for a row that
    `_is_page_digits` accepted."""
    return int(re.findall(r"\d+", text)[0])


def _counts_up(values: dict[int, set[int]]) -> bool:
    """Do the numbers at one place go up by the pages between, from one page to the next, on
    half of those steps (an excerpt put together from parts of a book jumps at each join, so
    one offset for the whole file is too much to ask)? `values`: page index -> the numbers
    that stand at the place on that page. The page-number series of a numbered place, of a
    lone number at an edge and of the number beside a head."""
    steps = list(itertools.pairwise(sorted(values)))
    counting = sum(any(v + m - n in values[m] for v in values[n]) for n, m in steps)
    return counting >= max(1, -(-len(steps) // 2))


def _offsets(values: dict[int, set[int]]) -> frozenset[int]:
    """The offsets (number minus page index) of the series `_counts_up` found, from `values`
    (page index -> numbers at a place): the offsets that stand on at least two pages, and those
    of a number that is no lower than the one before it by the pages between and no higher than
    the one after it by the pages between (an excerpt joined from parts of a book jumps at each
    join, so the page after a join stands alone with its offset; a score that stays or falls
    from page to page is not on the way up)."""
    pages = sorted(values)
    offsets = {
        o for o, n in Counter(v - p for p, found in values.items() for v in found).items() if n >= 2
    }
    for i, page in enumerate(pages):
        before = pages[i - 1] if i else None
        after = pages[i + 1] if i + 1 < len(pages) else None
        for v in values[page]:
            if (before is None or any(v - u >= page - before for u in values[before])) and (
                after is None or any(w - v >= after - page for w in values[after])
            ):
                offsets.add(v - page)
    return frozenset(offsets)


def _blanks(paths: Sequence[_Path], rect: pymupdf.Rect) -> list[BBox]:
    """The drawn blanks in the head or foot band of a page: thin horizontal lines (the
    rules of `drawings._page_paths`, at most `BLANK_THICKNESS` thick) shorter than half the
    page's width, so that a rule across the page that sets a head or foot off is none."""
    return [
        p.bbox
        for p in paths
        if p.kind == "hrule"
        and p.bbox[3] - p.bbox[1] <= BLANK_THICKNESS
        and p.bbox[2] - p.bbox[0] <= BLANK_WIDTH * rect.width
        and _box_zone(p.bbox, rect.height, MARGIN_PLACE_BAND) is not None
    ]


def _is_fill_in(row: _Row, blanks: Sequence[BBox] = ()) -> bool:
    """A line with a blank to fill in ("Name ____", a form field), written or drawn (`blanks`,
    a line within a line's height of the row and over it): an instruction to the student,
    whatever the page it repeats on."""
    if _FILL_IN.search(row.clean):
        return True
    return any(
        row.x0 < b[2]
        and b[0] < row.x1
        and row.y0 - row.height <= (b[1] + b[3]) / 2 <= row.y1 + row.height
        for b in blanks
    )


def _heads_column(row: _Row, rows: Sequence[_Row], top: bool) -> bool:
    """Is a row inward of this one (towards the middle of the page) within `MARGIN_LABEL_GAP`
    lines, and in its column: starting where it starts and no wider? A running head stands
    over the page's text, which is wider than it; the label of a column of short cells (an
    answer sheet's) stands over cells as narrow as itself."""
    for other in rows:
        gap = other.y0 - row.y1 if top else row.y0 - other.y1
        if (
            other is not row
            and not other.vertical
            and -0.5 * row.height <= gap <= MARGIN_LABEL_GAP * row.height
            and abs(other.x0 - row.x0) <= 1.0
            and other.x1 <= row.x1 + 1.0
        ):
            return True
    return False


def _alone_rows(rows: Sequence[_Row]) -> set[int]:
    """The ids of the rows that are the one row of words on their line (`_alone_on_line`)
    and no blank to fill in."""
    return {
        id(row)
        for line in _lines_of(rows)
        if _alone_on_line(line)
        for row in line
        if not _is_fill_in(row)
    }


def _alone_on_line(line: Sequence[_Row]) -> bool:
    """Is the line one row of words (a page number beside it is allowed)? A head or foot is
    one row on its line: a line of body text broken into rows is not."""
    return sum(1 for row in line if not _is_page_digits(row.clean)) <= 1


def _lines_of(rows: Sequence[_Row]) -> list[list[_Row]]:
    """The rows grouped by the line they stand on (a vertical overlap of half the smaller
    height), each line left to right."""
    lines: list[list[_Row]] = []
    for row in sorted(rows, key=lambda r: r.y0):
        for line in lines:
            first = line[0]
            if min(first.y1, row.y1) - max(first.y0, row.y0) >= 0.5 * min(first.height, row.height):
                line.append(row)
                break
        else:
            lines.append([row])
    return [sorted(line, key=lambda r: r.x0) for line in lines]


def _ends_in_number(line: Sequence[_Row], *, worded: bool = False) -> bool:
    """Does the line hold one page number, at its start or its end? `worded`: one that says
    it is a page's ("Page 3 of 9"), which a bare number does not."""
    numbers = [r for r in line if _is_page_digits(r.clean)]
    if len(numbers) != 1 or not (numbers[0] is line[0] or numbers[0] is line[-1]):
        return False
    return not worded or bool(_PAGE_WORDS.match(numbers[0].clean.strip(" -\u2013\u2014|")))


def _is_note_text(row: _Row) -> bool:
    """A row of a sentence's length that opens in lower case: the rest of a sentence from the
    page before (a footnote's lines), never the words of a head or foot."""
    text = row.clean.lstrip()
    return text[:1].islower() and len(text.split()) >= NOTE_WORDS


def _line_box(line: Sequence[_Row]) -> BBox:
    return (
        min(r.x0 for r in line),
        min(r.y0 for r in line),
        max(r.x1 for r in line),
        max(r.y1 for r in line),
    )


def _row_italic(row: _Row) -> bool:
    letters = [c for c in row.ink if c.c.isalnum()]
    return bool(letters) and all(c.italic for c in letters)


def _rotated_key(row: _Row) -> tuple[str, int, int]:
    """Same text near the same place: a watermark or a stamp repeated on every page."""
    return _norm_margin(row.clean), round((row.x0 + row.x1) / 40), round((row.y0 + row.y1) / 40)


# The line arXiv prints up the left margin of a paper (on its first page, or the first of a
# supplement bound in after it): "arXiv:2403.06391v1 [quant-ph]
# 10 Mar 2024", or with an identifier of the old form and no subject,
# "arXiv:hep-th/9711200v3 22 Jan 1998".
_ARXIV_STAMP = re.compile(r"^arXiv:\S+(?:\s+\[[\w.-]+\])?\s+\d{1,2}\s+[A-Z][a-z]{2}\s+\d{4}$")


def _is_side_stamp(row: _Row) -> bool:
    """Is this turned row arXiv's stamp? It stands on one page of a paper (the first; the
    first of a supplement bound in after it), so nothing repeats to say that it is no content
    (`_MarginFilter.rotated`), and its place in the height of the page put it between two
    paragraphs of the text. It is known by its words alone, whole, and only when turned: a
    turned line at the edge of a page may also be the title of a chart's axis, and no place
    on the page tells the two apart. No other repository's stamp is known here, and a stamp
    that runs off the page, so that its date is cut, is not either."""
    return row.vertical and not row.diagonal and bool(_ARXIV_STAMP.match(row.clean.strip()))


@dataclass
class _MarginFilter:
    """What repeats on the pages and is not content: running headers and footers, page
    numbers, logos in the header/footer band, watermarks; and the one line that is no
    content without repeating, arXiv's stamp up the side of a page (`_is_side_stamp`).

    Margin text is dropped when its digit-normalised text repeats in the same band, unless
    it stands out (larger than body text, or bold at body size or more) and its digits change
    from page to page: "Problem 3 (15 points)" in 14 pt at the top of each page is a heading,
    "Notes - page 3" in 9 pt is a running header.

    A book's heads change by chapter, carry a page number, and differ between left and right
    pages, so the same words rarely repeat on half of all the pages. A running head or foot
    is a line that stands apart from the body text and repeats, and the band (`MARGIN_PLACE_BAND`)
    only bounds the search. It stands apart when it is not set as body text (smaller than it,
    italic, or in another typeface) and the text below does not go on from it
    (`page._attached`). It repeats when a row of the same size stands at the same height on
    half of the pages on its side of the book (odd or even; heads differ left and right) or,
    where that fails (an excerpt of chosen pages has no sides: a place for every page), on
    half of all of them, and two, and the line is a head's or a foot's by more than its place:
    it carries the running page number, or its words stand there on another page (`places`). The
    place alone is not enough: the last line of a footnote, a short footnote, the source line
    of a slide all stand at one height in small type on page after page. Such a row is dropped
    for good, not given back as a figure's label.

    A page number alone at an edge of the page is not set apart from the text by its type
    (A4 papers set it in the body's size), so it is known by its series: a bare number alone
    on the outermost line of an edge that counts up with the pages (`number_places`); and the
    number at the start or end of the line of a head taken by place counts up too (`mates`).
    """

    repeated: set[tuple[str, str]]  # (zone, normalised text)
    fixed: set[tuple[str, str]]  # ... of those, the ones whose text never changes
    rotated: set[tuple[str, int, int]]  # rotated text repeated at the same place
    figures: set[tuple[str, tuple[int, int, int, int]]]  # (zone, box) of band figures
    body: float
    body_family: str = ""
    # Where rows repeat at one place on the pages of one side (`_repeated_places`).
    places: list[_Place] = field(default_factory=list)
    # Where a bare number stands alone on the outermost line of an edge and counts up with the
    # pages (`by_shape`), and the zones where the number beside a head does (`mate_numbers`).
    number_places: list[_Place] = field(default_factory=list)
    mates: dict[str, frozenset[int]] = field(default_factory=dict)  # zone -> offsets
    # (zone, box) of every drawing and image in the band that repeats: a logo however
    # small, a decorative line. Anything else in the band (a note in the margin) counts.
    marks: set[tuple[str, tuple[int, int, int, int]]] = field(default_factory=set)
    # Pictures covering the page that repeat (by xref): a template's background.
    backgrounds: set[int] = field(default_factory=set)
    # How many pages were looked at: on one page nothing repeats (`by_shape`).
    pages: int = 0

    def drops(self, row: _Row, height: float) -> bool:
        if row.vertical:
            if row.diagonal and row.size >= WATERMARK_RATIO * self.body:
                return True  # a large diagonal "DRAFT" across the page
            if _rotated_key(row) in self.rotated or _is_side_stamp(row):
                return True
        zone = _margin_zone(row, height)
        if zone is None:
            return False
        text = row.clean
        if _is_page_number(text) and row.size < HEADING_SIZE_RATIO * self.body:
            return True  # (a number set large at the top is a chapter number)
        key = (zone, _norm_margin(text))
        return key in self.repeated and (key in self.fixed or not self.prominent(row))

    def prominent(self, row: _Row) -> bool:
        """A heading's look: larger than body text, or bold and not smaller than it (a bold
        head in small type, as books set theirs, is no heading)."""
        return row.size >= HEADING_SIZE_RATIO * self.body or (
            row.bold and row.size > self.body - MARGIN_SIZE_PT
        )

    def apart(self, row: _Row) -> bool:
        """Not set as body text: smaller than it, italic, or in another typeface."""
        return (
            row.size <= self.body - MARGIN_SIZE_PT
            or _row_italic(row)
            or bool(self.body_family and row.family and row.family != self.body_family)
        )

    def at_places(
        self,
        rows: Sequence[_Row],
        gone: Collection[int],
        height: float,
        number: int,
        blanks: Sequence[BBox] = (),
    ) -> set[int]:
        """The ids of the rows of page `number` (0-based) that are a head or foot by their
        place (`places`): at a place where rows repeat, on a line that carries the page number
        or with words that stand there on another page. Rows that look like headings, body
        text or the start of a note never are. A place that tries every page (no side) takes
        only a row that is the one row of words on its line. What these places newly reach (a
        row of a no-side place, or in the band beyond `MARGIN_PLACE_CORE`) is never a line with
        a blank to fill in, written or drawn (`blanks`: `_blanks`), nor the label of a column
        (`_heads_column`). The refusal is keyed on the place and not only on the row, by design:
        what the rules before it took (a side's place in the core band) is not changed."""
        if not self.places:
            return set()
        found: dict[int, tuple[_Row, _Place]] = {}
        for row in rows:
            if id(row) not in gone and self.furniture_look(row):
                zone = _box_zone(row.bbox, height, MARGIN_PLACE_BAND)
                for place in self.places:
                    if (
                        zone is not None
                        and place.holds(zone, number, row)
                        and (place.numbered or _norm_margin(row.clean) in place.texts)
                    ):
                        found[id(row)] = (row, place)
                        break
        if any(place.parity is None for _, place in found.values()):
            alone = _alone_rows([r for r in rows if not r.vertical])
        else:
            alone = set()
        return {
            i
            for i, (row, place) in found.items()
            if (place.parity is not None or i in alone)
            and not (
                (place.parity is None or _box_zone(row.bbox, height, MARGIN_PLACE_CORE) is None)
                and (_is_fill_in(row, blanks) or _heads_column(row, rows, row.y1 < height / 2))
            )
        }

    def mate_numbers(
        self, rows: Sequence[_Row], placed: Collection[int], height: float, number: int
    ) -> set[int]:
        """The ids of the page numbers at the start or end of the line of a row taken by place
        (`at_places`), in a zone where the numbers beside heads count up (`mates`) and with a
        value that is the page's there (the page index plus one of the zone's offsets): the
        number of a head that does not carry its own place (one that does is among the ids
        too). A number that does not count up is a score or a cell, not the page's."""
        if not placed or not self.mates:
            return set()
        return {
            id(row)
            for row, zone in self.mate_rows(rows, placed, height)
            if _page_value(row.clean) - number in self.mates.get(zone, ())
        }

    def mate_rows(
        self, rows: Sequence[_Row], placed: Collection[int], height: float
    ) -> list[tuple[_Row, str]]:
        """The page numbers at the start or end of the line of a row taken by place, in the
        band, not set as a heading, with their zone. Only rows in the band are looked at."""
        edge = [
            r
            for r in rows
            if not r.vertical and _box_zone(r.bbox, height, MARGIN_PLACE_BAND) is not None
        ]
        found: list[tuple[_Row, str]] = []
        for line in _lines_of(edge):
            if any(id(r) in placed and not _is_page_digits(r.clean) for r in line):
                for row in (line[0], line[-1]):
                    zone = _box_zone(row.bbox, height, MARGIN_PLACE_BAND)
                    if _is_page_digits(row.clean) and not self.prominent(row) and zone:
                        found.append((row, zone))
        return found

    def by_shape(
        self, frags: Sequence[_Row], height: float, out: Collection[int], number: int
    ) -> set[int]:
        """The ids of the rows of a head or foot found by its shape, where no repeat from page
        to page can say so. At each edge of the page, the lines that stand together in the
        outer `MARGIN_SHAPE_BAND` (at most `SHAPE_LINES`, each less than a line from the one
        before) and then `SHAPE_CLEAR` lines clear of the rest of the page, with none set as a
        heading, and one of them ending in a page number (digits, or "Page 3 of 9"), are the
        head or foot of the page. A line of a table, a list or a note has a neighbor a line
        away, so it never stands clear; a page of nothing but the lines has no text block to
        be clear of. A page number alone on its line counts on every file (a number set low
        on a tall page is outside the band of `drops`); lines with words, on files of at most
        `SHAPE_PAGES` pages (on longer ones the words repeat and `drops` has them), and only
        with a number that says it is a page's ("Page 3", "3 of 9") or with every word set
        smaller than the body text, as a running head is: the name line and the points of a
        one-page quiz end in a bare number too, but are set as the body is, and nothing
        repeats to tell them from a running head."""
        # A row already taken (a page number the place rule has) is evidence, not a row to take.
        lines = _lines_of([f for f in frags if not f.vertical])
        taken: set[int] = set()
        for top in (True, False):
            edge = sorted(lines, key=lambda ln: _line_box(ln)[1], reverse=not top)
            stack = self._stack(edge, height, top)
            if stack and self._is_furniture_stack(stack):
                taken.update(id(r) for ln in stack for r in ln if id(r) not in out)
            elif (row := _edge_number(edge, height, top)) is not None and id(row) not in out:
                zone = "top" if top else "bottom"
                if not self.prominent(row) and any(
                    place.holds(zone, 0, row) and _page_value(row.clean) - number in place.offsets
                    for place in self.number_places
                ):
                    taken.add(id(row))  # not clear of the text, but counting up with the pages
        return taken

    def _stack(self, edge: list[list[_Row]], height: float, top: bool) -> list[list[_Row]]:
        """The lines at one edge of the page, outermost first, that stand together and clear
        of the text block (`by_shape`); none when the text runs on into the page."""
        stack: list[list[_Row]] = []
        for line in edge:
            _, y0, _, y1 = _line_box(line)
            if stack:
                _, last0, _, last1 = _line_box(stack[-1])
                gap = y0 - last1 if top else last0 - y1
                if gap >= SHAPE_CLEAR * max(y1 - y0, last1 - last0):
                    return stack  # this line is the start of the text block
                if len(stack) == SHAPE_LINES:
                    return []
            if (
                (y1 > MARGIN_SHAPE_BAND * height)
                if top
                else (y0 < (1 - MARGIN_SHAPE_BAND) * height)
            ):
                return []  # the text goes on into the page
            stack.append(line)
        return []  # nothing follows: no text block to be clear of

    def _is_furniture_stack(self, stack: list[list[_Row]]) -> bool:
        """Does one line of the stack end in a page number, and is nothing in it a heading?
        Lines with words go only with a number that says it is a page's, or with words all set
        smaller than the body text: "Points ... 25" at the head of a quiz and "Total marks ...
        50" at its foot end in a number too, in the type of the body."""
        if not any(_ends_in_number(line) for line in stack):
            return False
        words = [r for line in stack for r in line if not _is_page_digits(r.clean)]
        if words and (
            self.pages > SHAPE_PAGES
            or not (
                any(_ends_in_number(line, worded=True) for line in stack)
                or (
                    all(r.size <= self.body - MARGIN_SIZE_PT for r in words)
                    and not any(_is_note_text(r) for r in words)
                )
            )
        ):
            return False
        return not any(self.prominent(r) for r in words) and all(
            r.size < HEADING_SIZE_RATIO * self.body for line in stack for r in line
        )

    def furniture_look(self, row: _Row) -> bool:
        """Could the row be a running head or foot: level, not set as a heading or as body
        text, and not opening with a raised mark (a footnote)?"""
        return (
            not row.vertical
            and not self.prominent(row)
            and self.apart(row)
            and not _opens_with_mark(row)
        )

    def numbering(self, row: _Row, height: float) -> bool:
        """The row's band text repeats on the reference pages and changes from page to
        page: a page-number series ("24", "25", ...), not a figure's label."""
        key = (_margin_zone(row, height), _norm_margin(row.clean))
        return key in self.repeated and key not in self.fixed

    def drops_figure(self, box: BBox, height: float) -> bool:
        zone = _box_zone(box, height)
        return zone is not None and (zone, _box_key(box)) in self.figures

    def drops_mark(self, box: BBox, height: float) -> bool:
        """A drawing or image in the header or footer band that repeats there (part of a
        logo or of the template), or that a repeated band figure holds."""
        zone = _box_zone(box, height)
        if zone is None:
            return False
        if (zone, _box_key(box)) in self.marks:
            return True
        return any(
            z == zone and _centre_inside(box, (k[0] - 1, k[1] - 1, k[2] + 1, k[3] + 1))
            for z, k in self.figures
        )


def _reference_pages(page_count: int, selected: list[int], skip: Collection[int] = ()) -> list[int]:
    """The analysed pages plus their neighbours, up to MARGIN_REFERENCE_PAGES pages. `skip`:
    pages that are not neighbours (a slide deck's earlier overlay steps repeat the frame
    title, which would make it a running header)."""
    chosen = set(selected[:MARGIN_REFERENCE_PAGES])
    distance = 1
    room = min(page_count - len(skip), MARGIN_REFERENCE_PAGES)
    while len(chosen) < room and distance < page_count:
        for page in selected:
            for candidate in (page - distance, page + distance):
                if (
                    0 <= candidate < page_count
                    and candidate not in skip
                    and len(chosen) < MARGIN_REFERENCE_PAGES
                ):
                    chosen.add(candidate)
        distance += 1
    return sorted(chosen)


def _band_figures(
    page: pymupdf.Page, paths: list[_Path], *, document: _Document
) -> set[tuple[str, tuple]]:
    """(zone, rounded box) of the figures a page has in its header/footer band."""
    rect, height = page.rect, page.rect.height
    band_paths = [p for p in paths if _box_zone(p.bbox, height) is not None]
    figures = _merge_figures(
        _raster_figures(page, rect) + _vector_figures(band_paths, [], rect, document=document)
    )
    keys = set()
    for figure in figures:
        zone = _box_zone(figure.bbox, height)
        if zone is not None:
            keys.add((zone, _box_key(figure.bbox)))
    return keys


def _band_marks(page: pymupdf.Page, paths: list[_Path]) -> set[tuple[str, tuple]]:
    """(zone, rounded box) of every drawing and image in the header/footer band."""
    height = page.rect.height
    display = _Display.of(page)
    boxes = [p.bbox for p in paths] + [display.box(i["bbox"]) for i in page.get_image_info()]
    return {(zone, _box_key(b)) for b in boxes if (zone := _box_zone(b, height)) is not None}


def _page_pictures(page: pymupdf.Page) -> list[int]:
    """The xrefs of the pictures covering the page (FULL_PAGE_FRACTION of it; 0 for an
    inline image)."""
    display = _Display.of(page)
    rect = page.rect
    infos = page.get_image_info()
    big = [
        k
        for k, info in enumerate(infos)
        if _area(_clip_box(display.box(info["bbox"]), rect))
        >= FULL_PAGE_FRACTION * rect.width * rect.height
    ]
    if not big:
        return []
    xrefs = _image_xrefs(page, len(infos))
    return [xrefs[k] for k in big]


def _clip_box(box: BBox, rect: pymupdf.Rect) -> BBox:
    return (max(box[0], 0.0), max(box[1], 0.0), min(box[2], rect.width), min(box[3], rect.height))


def _margin_filter(
    doc: pymupdf.Document,
    selected: list[int],
    frags: dict[int, list[_Row]],
    paths: dict[int, list[_Path]],
    skip: Collection[int],
    guard: _PageGuard,
    *,
    document: _Document,
) -> _MarginFilter:
    """What repeats on the pages. A page that raises (`guard`) is left out of the count, as
    if it was not a reference page: the statistic is the others'."""
    reference = _reference_pages(doc.page_count, selected, skip)
    counts: Counter[tuple] = Counter()
    texts: dict[tuple[str, str], set[str]] = {}
    sizes: Counter[float] = Counter()
    families: Counter[str] = Counter()
    # Every row in a band, with its page, zone, height and size.
    band_rows: list[tuple[int, str, float, float, _Row]] = []
    on_side: Counter[int] = Counter()  # counted pages of each parity
    counted = 0
    counted_pages: list[int] = []
    for number in reference:
        with guard(number):
            page = doc[number]
            if number not in frags:
                page_type.turn_page(page)  # a reference page is read upright too
                take_form_fields(page)  # what a field draws is not a margin's text
                frags[number] = _page_rows(page)
            if number not in paths:
                paths[number] = _page_paths(page)
            height = page.rect.height
            seen: set[tuple] = set()
            for row in frags[number]:
                if row.vertical:
                    seen.add(("rotated", _rotated_key(row)))
                    continue
                place_zone = _box_zone(row.bbox, height, MARGIN_PLACE_BAND)
                if place_zone:
                    band_rows.append((number, place_zone, (row.y0 + row.y1) / 2, row.size, row))
                zone = _margin_zone(row, height)
                if zone is None:
                    for c in row.ink:
                        sizes[round(c.size * 2) / 2] += 1
                    families[row.family] += len(row.ink)
                    continue
                key = (zone, _norm_margin(row.clean))
                seen.add(("text", key))
                texts.setdefault(key, set()).add(row.clean)
            seen.update(
                ("figure", key) for key in _band_figures(page, paths[number], document=document)
            )
            seen.update(("mark", key) for key in _band_marks(page, paths[number]))
            seen.update(("picture", xref) for xref in _page_pictures(page) if xref)
            counts.update(seen)
            counted += 1
            on_side[number % 2] += 1
            counted_pages.append(number)
    needed = max(2, -(-counted // 2))  # at least half of the pages, and two
    repeated: dict[str, set] = {
        "text": set(),
        "rotated": set(),
        "figure": set(),
        "mark": set(),
        "picture": set(),
    }
    for (kind, key), n in counts.items():
        if n >= needed:
            repeated[kind].add(key)
    body = max(sizes.items(), key=lambda kv: (kv[1], -kv[0]))[0] if sizes else 10.0
    body_family = max(families.items(), key=lambda kv: (kv[1], kv[0]))[0] if families else ""
    result = _MarginFilter(
        repeated=repeated["text"],
        fixed={key for key in repeated["text"] if len(texts[key]) == 1},
        rotated=repeated["rotated"],
        figures=repeated["figure"],
        body=max(body, 1.0),
        marks=repeated["mark"],
        backgrounds=repeated["picture"],
        body_family=body_family,
        pages=counted,
    )
    result.places = _repeated_places(band_rows, result, on_side)
    result.number_places = _number_places(doc, counted_pages, frags, result, needed, guard)
    result.mates = _mate_zones(doc, counted_pages, frags, paths, result, guard)
    return result


def _number_places(
    doc: pymupdf.Document,
    pages: Sequence[int],
    frags: dict[int, list[_Row]],
    margins: _MarginFilter,
    needed: int,
    guard: _PageGuard,
) -> list[_Place]:
    """Where a bare number stands alone on the outermost line of an edge (`_edge_number`) on
    at least half of the pages and two, and counts up with the pages (`_counts_up`): the page
    number of a paper whose numbers stand in the body's type, a line from its text or less
    (an A4 paper's foot). One place is one height and one size, with the offsets of its
    series (`_offsets`): a number that is not on it is not the page's."""
    found: list[tuple[_Place, dict[int, set[int]]]] = []
    for number in pages:
        with guard(number):
            rows = [r for r in frags[number] if not r.vertical]
            height = doc[number].rect.height
            lines = _lines_of(rows)
            for top in (True, False):
                edge = sorted(lines, key=lambda ln: _line_box(ln)[1], reverse=not top)
                row = _edge_number(edge, height, top)
                if row is None or margins.prominent(row):
                    continue
                zone = "top" if top else "bottom"
                for place, values in found:
                    if place.holds(zone, 0, row):
                        values.setdefault(number, set()).add(_page_value(row.clean))
                        break
                else:
                    here = _Place(zone, None, (row.y0 + row.y1) / 2, row.size, numbered=True)
                    found.append((here, {number: {_page_value(row.clean)}}))
    return [
        replace(place, offsets=_offsets(values))
        for place, values in found
        if len(values) >= needed and _counts_up(values)
    ]


def _mate_zones(
    doc: pymupdf.Document,
    pages: Sequence[int],
    frags: dict[int, list[_Row]],
    paths: dict[int, list[_Path]],
    margins: _MarginFilter,
    guard: _PageGuard,
) -> dict[str, frozenset[int]]:
    """The zones where the number at the start or end of the line of a row taken by place
    counts up with the pages (`_counts_up`), on at least half of the pages that have such a
    row there, with the offsets of the series (`_offsets`)."""
    heads: dict[str, set[int]] = {}
    values: dict[str, dict[int, set[int]]] = {}
    for number in pages:
        with guard(number):
            rows = frags[number]
            page = doc[number]
            height = page.rect.height
            taken = margins.at_places(rows, (), height, number, _blanks(paths[number], page.rect))
            if not taken:
                continue
            mates = {id(r) for r, _ in margins.mate_rows(rows, taken, height)}
            for row in rows:
                zone = _box_zone(row.bbox, height, MARGIN_PLACE_BAND)
                if zone is None:
                    continue
                if id(row) in mates:
                    values.setdefault(zone, {}).setdefault(number, set()).add(
                        _page_value(row.clean)
                    )
                elif id(row) in taken:
                    heads.setdefault(zone, set()).add(number)
    return {
        zone: _offsets(series)
        for zone, series in values.items()
        if len(series) >= max(2, -(-len(heads.get(zone, ())) // 2)) and _counts_up(series)
    }


@dataclass(frozen=True)
class _Place:
    """A height in a band where rows of one size stand on the pages of one side, or on every
    page (`parity` None: the place tried where a row's side has none, or a number's place)."""

    zone: str
    parity: int | None
    y: float
    size: float
    numbered: bool = False  # its line carries the running page number
    texts: frozenset[str] = frozenset()  # words (`_norm_margin`) that stand there on 2+ pages
    offsets: frozenset[int] = frozenset()  # a number place's series: number minus page index

    def holds(self, zone: str, number: int, row: _Row) -> bool:
        return (
            zone == self.zone
            and (self.parity is None or number % 2 == self.parity)
            and abs((row.y0 + row.y1) / 2 - self.y) <= MARGIN_PLACE_PT
            and abs(row.size - self.size) <= MARGIN_SIZE_PT
        )


_WHOLE_NUMBER = re.compile(r"(?<![\w.])\d+(?!\w|\.\d)")


def _opens_with_mark(row: _Row) -> bool:
    """The row opens with a character set smaller than the rest (a footnote's mark)."""
    ink = row.ink
    return len(ink) > 1 and ink[0].size <= NOTE_MARK_RATIO * row.size


def _repeated_places(
    band_rows: Sequence[tuple[int, str, float, float, _Row]],
    margins: _MarginFilter,
    on_side: Counter[int],
) -> list[_Place]:
    """The places in a band where rows that could be a head or foot stand on at least half
    of the reference pages and at least two, and where the line is one by more than that: a
    number on it counts up with the pages (the page number), or the same words (with letters
    in them) stand there on enough pages. The head of a left page and the head of a right
    page are different places, so the pages of the row's own side are looked at first: half
    of them, and the words on two. Where that fails (a file of chosen pages: its odd and even
    pages are not a book's; the file is not told to have no sides, each row is tried) the row
    is tried at a place for every page: half of all the pages, and two, the words on as many
    pages as the place has, and the row the one row of words on its line, so that a line of
    body text broken into rows is never a place."""
    candidates = [
        (number, zone, row) for number, zone, _, _, row in band_rows if margins.furniture_look(row)
    ]
    by_page: dict[int, list[_Row]] = {}
    for number, _, _, _, row in band_rows:
        by_page.setdefault(number, []).append(row)
    alone: set[int] = set()
    for on_page in by_page.values():
        alone |= _alone_rows([r for r in on_page if not r.vertical])
    places: list[_Place] = []
    for number, zone, row in candidates:
        if any(place.holds(zone, number, row) for place in places):
            continue
        y = (row.y0 + row.y1) / 2
        for parity in (number % 2, None):
            if parity is None and id(row) not in alone:
                break
            here = _Place(zone, parity, y, row.size)
            rows: dict[int, list[_Row]] = {}
            for n, z, other in candidates:
                if here.holds(z, n, other) and (parity is not None or id(other) in alone):
                    rows.setdefault(n, []).append(other)
            # At least half of the pages of the place, and two: the words are held to the same
            # count as the place, so that a note that differs from page to page is no head.
            needed = max(2, -(-(sum(on_side.values()) if parity is None else on_side[parity]) // 2))
            if len(rows) < needed:
                continue
            numbered, texts = _repeats(rows, PLACE_SUPPORT if parity is not None else needed)
            if numbered or texts:
                places.append(replace(here, numbered=numbered, texts=texts))
                break
    return places


def _repeats(rows: dict[int, list[_Row]], pages: int) -> tuple[bool, frozenset[str]]:
    """What repeats at one place (`rows`: page index -> the rows there): whether a number on
    it counts up with the pages (`_counts_up`), and the words (`_norm_margin`, with letters in
    them) that stand there on `pages` of them."""
    numbers = {
        n: {int(v) for r in on_page for v in _WHOLE_NUMBER.findall(r.clean)}
        for n, on_page in rows.items()
    }
    seen = Counter(
        text
        for on_page in rows.values()
        for text in {_norm_margin(r.clean) for r in on_page}
        if sum(c.isalpha() for c in text) >= 3
    )
    return _counts_up(numbers), frozenset(text for text, n in seen.items() if n >= pages)


def _edge_number(edge: list[list[_Row]], height: float, top: bool) -> _Row | None:
    """The bare page number alone on the outermost line of an edge (`edge`: the page's lines,
    outermost first) within `MARGIN_SHAPE_BAND` of it, with other lines on the page."""
    if len(edge) < 2 or len(edge[0]) != 1 or not _is_page_digits(edge[0][0].clean):
        return None
    _, y0, _, y1 = _line_box(edge[0])
    return edge[0][0] if (y0 if top else height - y1) <= MARGIN_SHAPE_BAND * height else None

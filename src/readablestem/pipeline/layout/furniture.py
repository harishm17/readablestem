"""Page margins: the filter that drops the running heads, page numbers and watermarks that other
pages of the file show too, and the figures and marks found in a margin band.
"""

from __future__ import annotations

import itertools
import re
from collections import Counter
from collections.abc import Collection, Sequence
from dataclasses import dataclass, field

import pymupdf

from readablestem.core.types import BBox
from readablestem.pipeline import baseline_rules, page_type
from readablestem.pipeline.layout.access import _cached_page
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
from readablestem.pipeline.layout.lists import roman_value
from readablestem.pipeline.layout.rows import _page_rows, take_form_fields
from readablestem.pipeline.layout.shared import _area, _box_key, _Display, _Path, _Row

MARGIN_BAND = 0.07  # top/bottom share of the page that is its margin: no text begins there
MARGIN_PLACE_BAND = 0.14  # ... and where what repeats is searched for (`_MarginFilter`)
MARGIN_PLACE_PT = 2.0  # rows of two pages this near in height are in one place
MARGIN_SIZE_PT = 0.5  # ... and this near in font size are of one size
NOTE_MARK_RATIO = 0.85  # x row size: a first character this small is a note's mark
MARGIN_REFERENCE_PAGES = 24  # pages sampled to decide what repeats
BLANK_THICKNESS = 1.0  # a drawn blank is a line at most this thick (pt) ...
BLANK_WIDTH = 0.5  # ... and at most this share of the page's width

_FILL_IN = re.compile(r"_{3,}|\.{5,}")  # a blank to fill in: "Name ____", a form field's blank
_PAGE_DIGITS = re.compile(r"^(?:page\s+)?\d{1,4}(?:\s*(?:/|of)\s*\d{1,4})?$", re.IGNORECASE)
# The number a head opens or ends with: "316 9 • Work", "9 • Work 317", "Notes, page 3 of 9",
# "Handout-3".
_OUTER_NUMBER = re.compile(
    r"^(\d{1,4})(?=\s)|(?<=[\s\-\u2013\u2014])(\d{1,4})(?:\s*(?:/|of)\s*\d{1,4})?$", re.IGNORECASE
)
_WORD = re.compile(r"[^\W\d_]{2,}")


def _norm_margin(text: str) -> str:
    return re.sub(r"\d+", "#", " ".join(text.lower().split()))


def box_zone(box: BBox, height: float, band: float = MARGIN_BAND) -> str | None:
    centre = (box[1] + box[3]) / 2
    if centre <= height * band:
        return "top"
    if centre >= height * (1 - band):
        return "bottom"
    return None


def _margin_zone(row: _Row, height: float) -> str | None:
    return box_zone(row.bbox, height)


def _page_value(text: str) -> int | None:
    """The number of a row that could be a page's number and no more: 7 for "7", "- 7 -" and
    "Page 7 of 9", 4 for "iv"."""
    if is_page_digits(text):
        return int(re.findall(r"\d+", text)[0])
    return roman_value(text.strip(" -\u2013\u2014|"))


def is_page_digits(text: str) -> bool:
    """A page's number in digits, or "Page 3 of 9": not a roman numeral, which may be a word,
    and not a bare year, which is a date in a table or a foot."""
    text = text.strip(" -\u2013\u2014|")
    if text.isdecimal() and _is_year(int(text)):
        return False
    return bool(_PAGE_DIGITS.match(text))


def _is_year(number: int) -> bool:
    return 1900 <= number <= 2100


def _counts_up(values: dict[int, set[int]]) -> bool:
    """Do the numbers at one place count up with the pages? They go up by exactly the pages
    between, from one page to the next, on half of those steps (an excerpt put together from
    parts of a book jumps at each join). Numbers that only rise are content as often: the
    answers of a worksheet, the years of its sources. `values`: page index -> the numbers that
    stand at the place on that page. One page counts nothing."""
    steps = list(itertools.pairwise(sorted(values)))
    exact = sum(any(v + m - n in values[m] for v in values[n]) for n, m in steps)
    return exact >= max(1, -(-len(steps) // 2))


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
    page's width, so that a rule across the page that sets a head or foot off is none, and no
    shorter than any blank is (the strokes of a slide's navigation symbols)."""
    return [
        p.bbox
        for p in paths
        if p.kind == "hrule"
        and p.bbox[3] - p.bbox[1] <= BLANK_THICKNESS
        and baseline_rules.BLANK_MIN_PT <= p.bbox[2] - p.bbox[0] <= BLANK_WIDTH * rect.width
        and box_zone(p.bbox, rect.height, MARGIN_PLACE_BAND) is not None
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


def _line_number(line: Sequence[_Row]) -> _Row | None:
    """The page's number on a line, if it can hold one: the one number on it. A row of numbers
    is a table's or an axis's."""
    numbers = [r for r in line if _page_value(r.clean) is not None]
    return numbers[0] if len(numbers) == 1 else None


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
class _Place:
    """A height in the head or foot band where rows of one size stand, and what the pages show
    there."""

    zone: str
    y: float
    size: float
    pages: set[int] = field(default_factory=set)
    # The words of a row -> the pages that have them there.
    words: dict[str, set[int]] = field(default_factory=dict)
    # Page (`_position`) -> the numbers that could be the page's (`_numbers`), and the offsets
    # (number minus position) of those that count up with the pages.
    numbers: dict[int, set[int]] = field(default_factory=dict)
    offsets: frozenset[int] = frozenset()

    def holds(self, zone: str, row: _Row) -> bool:
        return (
            zone == self.zone
            and abs((row.y0 + row.y1) / 2 - self.y) <= MARGIN_PLACE_PT
            and abs(row.size - self.size) <= MARGIN_SIZE_PT
        )

    def counts(self, row: _Row, at: int) -> bool:
        """Is a number of the row its page's (`at`: `_position`) in a series that counts up with
        the pages?"""
        return any(v - at in self.offsets for v in _numbers(row))


def _position(page: int, skip: Collection[int]) -> int:
    """Where a page stands among the pages that are counted: the overlay steps of a slide have
    one number."""
    return page - sum(n < page for n in skip)


def _numbers(row: _Row) -> set[int]:
    """The numbers of a row that could be the page's: the row is no more than that, or it opens
    or ends with it (one set smaller than the row at its start is a footnote's mark)."""
    number = _page_value(row.clean)
    if number is not None:
        return {number}
    if row.ink and row.ink[0].size <= NOTE_MARK_RATIO * row.size:
        return set()
    found = {int(m[1] or m[2]) for m in _OUTER_NUMBER.finditer(row.clean)}
    return {number for number in found if not _is_year(number)}


@dataclass
class _MarginFilter:
    """What is not content because other pages of the file show it too: running heads and
    feet, page numbers, logos in the header/footer band, watermarks. One page alone proves
    nothing: a number or a word at the foot of a page may be its last answer. (The one line
    known by its words alone is arXiv's stamp up the side of a page, `_is_side_stamp`.)

    A line of the head or foot band (`MARGIN_PLACE_BAND`, which only bounds the search) is
    furniture when other pages show, at the same place (`_Place`):

    - a number that counts up with the pages (`_counts_up`): the page's number, and the head
      beside it on its line, whose words may change with the section;
    - the same words. A line set apart from the body text (`apart`) is dropped where the place
      is a head's (`_stands`). One set as the body is may be an instruction ("Show all
      work."), so it has to stand on that many pages itself, in the margin (`MARGIN_BAND`:
      further in, the text of a page begins), and it is read once, on the first page that
      has it. With the page's number in it ("Handout-3") it goes from the foot margin; at the
      head of a page it may be the label of a question ("Problem 3").

    A line with a blank to fill in never is, nor one the text goes on from (`page._attached`).
    """

    rotated: set[tuple[str, int, int]]  # rotated text repeated at the same place
    figures: set[tuple[str, tuple[int, int, int, int]]]  # (zone, box) of band figures
    body: float
    body_family: str = ""
    places: list[_Place] = field(default_factory=list)
    pages: frozenset[int] = frozenset()  # the pages looked at
    selected: frozenset[int] = frozenset()  # the pages that are read
    skip: frozenset[int] = frozenset()  # the pages left out: a deck's earlier overlay steps
    # (zone, box) of every drawing and image in the band that repeats: a logo however
    # small, a decorative line. Anything else in the band (a note in the margin) counts.
    marks: set[tuple[str, tuple[int, int, int, int]]] = field(default_factory=set)
    # Pictures covering the page that repeat (by xref): a template's background.
    backgrounds: set[int] = field(default_factory=set)

    def turned(self, row: _Row) -> bool:
        """A watermark or a stamp: turned text that repeats at its place."""
        return row.vertical and (_rotated_key(row) in self.rotated or _is_side_stamp(row))

    def numbers(self, rows: Sequence[_Row], height: float, page: int) -> set[int]:
        """The ids of the page's own numbers in its head and foot (`page`: 0-based). A page with
        none at a place where numbers count up may have it elsewhere (the first page of a chapter
        has it at the foot, the others at the head): a number that goes on such a count. What
        stands between a number and the edge of the page is the caller's to look at
        (`page._split_furniture`)."""
        at = _position(page, self.skip)
        found = [
            row
            for line in _lines_of(_band_rows(rows, height))
            if (row := _line_number(line)) is not None
            and row.size < HEADING_SIZE_RATIO * self.body  # (one set large is a chapter's)
        ]
        series = {o for place in self.places for o in place.offsets}
        return {id(row) for row in found if self._counts(row, height, at)} or {
            id(row) for row in found if any(v - at in series for v in _numbers(row))
        }

    def heads(
        self,
        rows: Sequence[_Row],
        numbers: Collection[int],
        height: float,
        page: int,
        blanks: Sequence[BBox] = (),
    ) -> list[list[_Row]]:
        """The lines of words of a page's running heads and feet, each with its page number;
        `numbers`: the ids of the page's own numbers. A line goes whole or not at all: a table's
        heading at the top of two pages may have one cell in common."""
        found: list[list[_Row]] = []
        at = _position(page, self.skip)
        for line in _lines_of(_band_rows(rows, height)):
            words = [r for r in line if _page_value(r.clean) is None]
            if not words or any(_is_fill_in(r, blanks) for r in words):
                continue
            numbered = any(id(r) in numbers for r in line)
            apart = all(self.apart(r) for r in words)  # (a line of text may hold an italic word)
            for row in words:
                place = self._place(row, height)
                same = place.words.get(row.clean, set()) if place else set()
                if place is None:
                    break
                if apart:
                    shown = numbered or len(same) >= 2 or place.counts(row, at)
                    if not (shown and self._stands(place.pages)):
                        break
                elif _margin_zone(row, height) == "bottom" and place.counts(row, at):
                    continue
                elif (
                    _margin_zone(row, height) is None
                    or not self._stands(same)
                    or page == min(same & self.selected, default=page)
                ):
                    break
            else:
                found.append(
                    [r for r in line if _page_value(r.clean) is None or self._counts(r, height, at)]
                )
        return found

    def _counts(self, row: _Row, height: float, at: int) -> bool:
        """Does the row hold the page's number, in a series at its own place?"""
        place = self._place(row, height)
        return place is not None and place.counts(row, at)

    def _place(self, row: _Row, height: float) -> _Place | None:
        zone = box_zone(row.bbox, height, MARGIN_PLACE_BAND)
        return next((p for p in self.places if zone and p.holds(zone, row)), None)

    def _stands(self, pages: Collection[int]) -> bool:
        """Are these half of the pages looked at, or of the odd or the even ones (the heads of
        a book differ left and right), and two at least?"""
        odd = frozenset(n for n in self.pages if n % 2)
        return any(
            len(side.intersection(pages)) >= max(2, -(-len(side) // 2))
            for side in (self.pages, odd, self.pages - odd)
        )

    def apart(self, row: _Row) -> bool:
        """Not set as the body text or as a heading: no larger than the body, nor bold at its
        size, and smaller than it, italic, or in another typeface."""
        if row.size >= HEADING_SIZE_RATIO * self.body or (
            row.bold and row.size > self.body - MARGIN_SIZE_PT
        ):
            return False
        return (
            row.size <= self.body - MARGIN_SIZE_PT
            or _row_italic(row)
            or bool(self.body_family and row.family and row.family != self.body_family)
        )

    def drops_figure(self, box: BBox, height: float) -> bool:
        zone = box_zone(box, height, MARGIN_PLACE_BAND)
        return zone is not None and (zone, _box_key(box)) in self.figures

    def drops_mark(self, box: BBox, height: float) -> bool:
        """A drawing or image in the header or footer band that repeats there (part of a
        logo or of the template), or that a repeated band figure holds."""
        zone = box_zone(box, height, MARGIN_PLACE_BAND)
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
    band_paths = [p for p in paths if box_zone(p.bbox, height, MARGIN_PLACE_BAND) is not None]
    figures = _merge_figures(
        _raster_figures(page, rect) + _vector_figures(band_paths, [], rect, document=document)
    )
    keys = set()
    for figure in figures:
        zone = box_zone(figure.bbox, height, MARGIN_PLACE_BAND)
        if zone is not None:
            keys.add((zone, _box_key(figure.bbox)))
    return keys


def _band_marks(page: pymupdf.Page, paths: list[_Path]) -> set[tuple[str, tuple]]:
    """(zone, rounded box) of every drawing and image in the header/footer band."""
    height = page.rect.height
    display = _Display.of(page)
    boxes = [p.bbox for p in paths] + [display.box(i["bbox"]) for i in page.get_image_info()]
    return {
        (zone, _box_key(b))
        for b in boxes
        if (zone := box_zone(b, height, MARGIN_PLACE_BAND)) is not None
    }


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


def page_is_picture(pdf_bytes: bytes, page: int) -> bool:
    """A picture covers the page, as a scan does: the letters over or under it are an OCR
    program's. Same document cache, turn and lock as `render_page`."""
    with _cached_page(pdf_bytes, page) as sheet:
        return sheet is not None and bool(_page_pictures(sheet))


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
    counts: Counter[tuple] = Counter()
    sizes: Counter[float] = Counter()
    families: Counter[str] = Counter()
    places: list[_Place] = []
    counted: list[int] = []
    for number in _reference_pages(doc.page_count, selected, skip):
        with guard(number):
            page = doc[number]
            if number not in frags:
                page_type.turn_page(page)  # a reference page is read upright too
                take_form_fields(page)  # what a field draws is not a margin's text
                frags[number] = _page_rows(page)
            if number not in paths:
                paths[number] = _page_paths(page)
            rows, height = frags[number], page.rect.height
            seen: set[tuple] = set()
            for row in rows:
                if row.vertical:
                    seen.add(("rotated", _rotated_key(row)))
                elif _margin_zone(row, height) is None:
                    for c in row.ink:
                        sizes[round(c.size * 2) / 2] += 1
                    families[row.family] += len(row.ink)
            seen.update(
                ("figure", key) for key in _band_figures(page, paths[number], document=document)
            )
            seen.update(("mark", key) for key in _band_marks(page, paths[number]))
            seen.update(("picture", xref) for xref in _page_pictures(page) if xref)
            counts.update(seen)
            counted.append(number)
    # Every page that is read is counted here, not the reference pages alone: the numbers of a
    # supplement start again at 1.
    for number in sorted({*counted, *(n for n in selected if n in frags)}):
        height = doc[number].rect.height
        _add_places(places, frags[number], height, number, _position(number, skip))
    for place in places:
        if _counts_up(place.numbers):
            place.offsets = _offsets(place.numbers)
    needed = max(2, -(-len(counted) // 2))  # at least half of the pages, and two
    repeated: dict[str, set] = {"rotated": set(), "figure": set(), "mark": set(), "picture": set()}
    for (kind, key), n in counts.items():
        if n >= needed:
            repeated[kind].add(key)
    body = max(sizes.items(), key=lambda kv: (kv[1], -kv[0]))[0] if sizes else 10.0
    return _MarginFilter(
        rotated=repeated["rotated"],
        figures=repeated["figure"],
        body=max(body, 1.0),
        body_family=max(families.items(), key=lambda kv: (kv[1], kv[0]))[0] if families else "",
        places=places,
        pages=frozenset(counted),
        selected=frozenset(selected),
        skip=frozenset(skip),
        marks=repeated["mark"],
        backgrounds=repeated["picture"],
    )


def outermost(row: _Row, others: Sequence[_Row], height: float) -> bool:
    """Is nothing of `others` further out than `row` in its head or foot, by more than its
    height? A page's own number is the last thing before the edge; a number with a line beyond
    it is the page's text (the upper half of a fraction, a value in a column of them)."""
    out = -1 if box_zone(row.bbox, height, MARGIN_PLACE_BAND) == "top" else 1
    middle = row.y0 + row.y1
    return not any(
        o is not row and not o.vertical and out * (o.y0 + o.y1 - middle) > row.height
        for o in others
    )


def _band_rows(rows: Sequence[_Row], height: float) -> list[_Row]:
    return [
        r
        for r in rows
        if not r.vertical and box_zone(r.bbox, height, MARGIN_PLACE_BAND) is not None
    ]


def _add_places(
    places: list[_Place], rows: Sequence[_Row], height: float, page: int, at: int
) -> None:
    """Count what a page shows in its head and foot bands into `places`."""
    for line in _lines_of(_band_rows(rows, height)):
        for row in line:
            zone = box_zone(row.bbox, height, MARGIN_PLACE_BAND) or ""
            place = next((p for p in places if p.holds(zone, row)), None)
            if place is None:
                place = _Place(zone, (row.y0 + row.y1) / 2, row.size)
                places.append(place)
            place.pages.add(page)
            if _WORD.search(row.clean):  # (not a letter: a panel's, a variable)
                place.words.setdefault(row.clean, set()).add(page)
            if (_page_value(row.clean) is None or row is _line_number(line)) and (
                values := _numbers(row)
            ):
                place.numbers.setdefault(at, set()).update(values)

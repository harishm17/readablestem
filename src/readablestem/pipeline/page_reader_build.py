"""The page reader's answer as one page of elements and fixes (`image_page.Built`).

`page_reader_answer` gives the answer as nodes; this module makes the page's elements and fixes
of them, with the builder and the checks of `image_page`. After it come the heading step, the
equation step (which reads the crop of a display equation that has no fix yet) and the review:

- headings, paragraphs and list items become elements, with a decision only where one asks
  (`image_page._prose_fix`); a printed label (`data-label`) is read where the element that
  carries it is (`_Walker._label`): a list item's is its `list_marker` (also in a figure's
  long description), a paragraph's the start of its text or its display equation's number;
  any other is words where the page prints it: before an inline element's words, at the
  start of a heading, cell, caption or note, a table's and a figure's at the start of the
  caption, a row's in its first cell (one between rows, cells or items: the next one's), a
  list's or a flow holder's (`div`, `aside`, ...) at the start of its first words (a
  paragraph before it when that is no paragraph; a list's in an item, the item's words). A label
  on words the build drops goes with them (`labels_lost`); `pre` is a preformatted
  paragraph; `aside` a paragraph with the role "aside"; a theorem, definition or proof block
  is its own paragraphs (its label is in their text);
- maths is converted by the existing path (`equation_step`): `\\( \\)` is an inline equation
  element in the text, `\\[ \\]` on its own is a display equation element (read again from its
  crop on a page with no text of its own), `\\cancel` and `\\boxed` stay in the LaTeX;
- a table is a grid through `table_step.grid_from_output` and its structure checks
  (`image_page._add_table`); a cell that is all maths or mixes words and maths keeps the maths
  as maths (a mixed cell is one LaTeX line with `\\text{}` around its words);
- a figure is today's `FigureFix`: the summary is the alt text, the long description and the
  facts are its long description (a formula in them is read as its speech text), `table.data`
  is its data table, and a further one is in `more_tables`; `data-enough="no"` is a decision
  (`description_not_enough`);
- text marks: `del` and `\\cancel` are the struck run, `strong`, `em`, `code`, `mark`, `br`,
  `blank` and `checkbox` are runs of their kinds; `data-medium` is pushed down to the elements
  of the block it is on (`Element.medium`); `data-src` is kept on the element as a hint, and
  places it (a box in the page picture, or the boxes of the text-layer lines it names);
- doubts: every doubt the reader wrote (`mark.unsure`, with or without the other reading, and
  `\\unsure{best}{other}` in maths), in any host (a paragraph, list item, heading, cell,
  caption, figure's summary, long description, fact or data table, a note), is counted once
  (`doubts`) and is one `ReaderDoubt` on the element that holds it. A pass over the finished
  page (`raise_doubts`) makes each such element ask for a decision (`reader_doubt`); the
  reviewer reads the reading and the other reading, or "unclear", on the card. A doubt on an
  element whose fix is made later (a heading, a display equation) is carried as `DOUBT_REASON`
  for `add_doubt_checks` to turn into that decision. `doubts_raised` counts the doubts on
  elements that ask, so it equals `doubts`. A doubt in words is also an "unsure" run
  (`Run.alt`) and one in maths still offers its symbol's alternatives
  (`reading_alternatives`, widened to the whole number or symbol) when it can be placed; the
  student's page shows neither;
- transcriber's notes: a `span.tn` in a paragraph, list item or text cell is an anchored note
  of its element or cell (`Element.notes`, `TableCell.notes`: the words stay out of its text);
  one standing alone after a heading, `pre`, display maths, a glossary entry, a table or a figure
  is that block's note at its end (the first block of the page, when it comes first); `data-kind`
  "look" or else "slip" (`core.types.Note`); the renderer writes them (`inline_text`,
  `assemble`). `left_out` and the rest of the report stay in the report; each `unreadable` entry
  is a figure element with the same required decision as a region of ink nothing accounts for;
- `data-medium` on words inside a block of another medium is an inline `handwritten` run; on a
  block (or on all of one block's words) it is the element's `medium`; `pre data-kind` is
  `Element.code_kind` ("algorithm" or "program", none: program).

All counts are numbers (`Built.record.reader`); no text of the page is in them.
"""

from __future__ import annotations

import difflib
import re
import unicodedata
from collections import Counter
from collections.abc import Collection, Generator, Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field, replace
from itertools import groupby, pairwise
from typing import Final, Literal

from readablestem.core import triage
from readablestem.core.types import (
    CELL_PART_MARKS,
    INLINE_MARKER_RE,
    TYPE_OF_ROLE,
    BBox,
    CellPart,
    Check,
    CropRead,
    Element,
    Fact,
    FigureFix,
    Fix,
    ImagePageRecord,
    Kind,
    Link,
    ModelCall,
    Note,
    ReaderDoubt,
    ReadingAlternatives,
    Run,
    ScriptRun,
    Status,
    TableCell,
    TableGrid,
    inline_marker,
)
from readablestem.pipeline import (
    assemble,
    equation_step,
    figure_details,
    figure_step,
    image_page,
    inline_text,
    language,
    page_reader_numbered,
    pdf_pages,
    reading_alternatives,
    source_facts,
    table_html,
    table_step,
)
from readablestem.pipeline.image_page import Built, _Builder
from readablestem.pipeline.maths_marks import formulas
from readablestem.pipeline.page_reader import VOCABULARY, LayerLine, ReaderPage
from readablestem.pipeline.page_reader_answer import INLINE, Answer, Node, Report
from readablestem.pipeline.page_reader_figures import Look
from readablestem.pipeline.pdf_pages.furniture import MARGIN_PLACE_BAND
from readablestem.pipeline.table_cells import TYPED_SIGN, TYPED_SIGNS, words_latex
from readablestem.pipeline.validate import check_alt, clean_alt, has_errors, without_picture_lead

DOUBT_REASON = "page_reader_doubt"
DOUBT_CHECK = "page_reader.doubt"
DOUBT_CODE = "reader_doubt"
# The same check where the doubt is no question for a person (`_doubt_check`): a note.
DOUBT_NOTED_CODE = "doubt_noted"
# A figure whose close-up was asked for and gave nothing: the first reading of it stands.
FIRST_READING_CODE = "fallback_answer"
_CLOSE_UP_LOST: Final = frozenset(
    {"failed", "refused", "cut_off", "unparsed", "budget", "unaligned"}
)
# Writing inside a described picture that the reader said it could not read: a note.
UNREAD_CHECK = "page_reader.unread"
UNREAD_CODE = "unread_in_picture"
LINE_WORDS: Final = 3  # words in a row that one reading of a picture has and another lacks: a line
# The page check's one flag that is a decision (S3: "omitted (words)" met the bar on both sets;
# every other kind stays in the log): a note on the page, optional tier, never a required one.
OMITTED_WORDS_CHECK = "page_reader.omitted_words"
OMITTED_WORDS_CODE = "words_omitted"
# On a block of the page that has no fix at build (a heading, a display equation) while its page
# holds no other place for the note: `add_omitted_words_checks` makes it once the steps have.
OMITTED_WORDS_REASON = "page_reader_omitted_words"
# The counts of a page's record that say words of the answer were not placed in the page: any
# of them gives the page the omitted-words note (`add_omitted_words_notes`).
WORDS_LOST: Final = (
    "labels_lost",
    "outside_chars",
    "words_unplaced",
    "report_unreadable",
)
NOT_ENOUGH_CHECK = figure_details.NOT_ENOUGH_CHECK
NOT_ENOUGH_CODE = figure_details.NOT_ENOUGH_CODE
MAX_SOURCE_HINT = 120
# Stands for a formula in a table caption's words while its LaTeX is cut out of them
# (`_Walker._caption_latex`); `scrub` takes the character out of every word of the page.
_MARK = "\x00"
_MARKED = re.compile(f"{_MARK}(\\d+){_MARK}")

_HEADINGS = frozenset({"h1", "h2", "h3", "h4", "h5", "h6"})
# What `_Walker.block` reads as a holder of blocks when it meets one in the page's flow (as
# `aside` is, with its role): its children are blocks, and its printed label starts the first
# of them that has words (`_Walker._waiting`). A row or cell outside a table is one too.
_FLOW_HOLDERS = frozenset({"#root", "div", "details", "summary", "thead", "tbody", "tr"}) | {
    "td",
    "th",
    "dd",
    "dt",
}
# The term of a glossary entry among the entry's words (`_Walker.definitions`): no tag of the
# reader's.
_TERM = "#term"
# For a display cut out of a list item (`_item_split`): the words of the item around it (`_said`),
# with `_HERE` between those before and those after.
_ITEM = "#item"
_HERE, _FORMULA = inline_marker("here"), inline_marker("other")
# Elements that are blocks: where one stands in words read as one text (a cell, a heading, a
# caption), its words are parted from the words around it (`_Walker._inline_node`, `plain`).
_BLOCK_LEVEL = (
    _FLOW_HOLDERS - {"#root"}
    | _HEADINGS
    | {"p", "pre", "ul", "ol", "li", "table"}
    | {
        "caption",
        "figure",
        "figcaption",
        "aside",
        "dl",
    }
)
MAX_LEVEL = 4  # how deep a list item is said to be, at most
_MARKER = re.compile(r"⟦[^⟧]*⟧")  # an inline formula in the words of a block
_STYLE_RUNS = {"strong": "strong", "em": "emphasis", "code": "code", "mark": "highlight"}


# --------------------------------------------------------------------------- the pieces


@dataclass
class Piece:
    """A page's answer and the request it answered."""

    answer: Answer
    request: ReaderPage
    # The answer's own text (the figure call quotes each figure as the answer wrote it).
    text: str = ""
    # What the figure call did for each figure of the answer, by the node that stands in it
    # (`page_reader_figures.refine`).
    looks: dict[int, Look] = field(default_factory=dict)


@dataclass
class PageReport:
    """What the reader said about the page besides its content, in memory (the texts are the
    model's own words about the page; the record carries only their counts)."""

    page_label: str | None = None
    left_out: list[dict[str, str]] = field(default_factory=list)
    unreadable: list[dict[str, str]] = field(default_factory=list)
    too_dense: list[dict[str, str]] = field(default_factory=list)
    logical_pages: list[dict[str, str]] = field(default_factory=list)
    continues_from_previous: bool = False
    continues_to_next: bool = False
    reviewer_notes: list[str] = field(default_factory=list)


def _whole(value: str | None, other: int) -> int:
    """A list's `start` or an item's `value` as the answer wrote it: `other` when it is no whole
    number of up to four digits."""
    return int(value) if value and re.fullmatch(r"[0-9]{1,4}", value) else other


def _span(cell: Node, name: str, room: int) -> int:
    """A cell's `rowspan` or `colspan` as the answer wrote it: a whole number from 1 up, and 1
    when it is missing or is not one. A span that overshoots is cut to `room` (the columns left
    in the grid, the rows left in the table), as HTML cuts it: it never costs the table."""
    value = cell.attrs.get(name, "")
    if not (value.isascii() and value.isdigit()):
        return 1
    # (only the leading digits are read: a longer number is cut to `room` all the same)
    return max(1, min(int(value[:9]), room))


def _table_rows(table: Node) -> list[list[Node]]:
    """The cells of each row `_Walker._rows` makes of the table, in order."""
    rows: list[list[Node]] = []
    for child in table.children:
        if not isinstance(child, Node) or child.tag == "caption":
            continue
        for group in (
            [child] if child.tag in {"thead", "tbody"} else [Node("tbody", children=[child])]
        ):
            for row in (c for c in group.children if isinstance(c, Node) and c.tag == "tr"):
                cells = [c for c in row.children if isinstance(c, Node) and c.tag in {"td", "th"}]
                if cells:
                    rows.append(cells)
    return rows


def _reach(rows: list[list[Node]], room: int | None) -> int:
    """The furthest column the table's cells reach, rowspans holding their slots: every cell one
    column wide when `room` is None, else each colspan cut to `room` columns from its start."""
    limit = table_step.MAX_TABLE_COLS
    taken: set[tuple[int, int]] = set()
    width = 1
    for r, cells in enumerate(rows):
        col = 0
        for cell in cells:
            while (r, col) in taken:
                col += 1
            if col >= limit:
                break
            row_span = _span(cell, "rowspan", len(rows) - r)
            col_span = 1 if room is None else _span(cell, "colspan", max(1, room - col))
            taken.update(
                (rr, cc) for rr in range(r, r + row_span) for cc in range(col, col + col_span)
            )
            col += col_span
            width = max(width, col)
    return min(width, limit)


def _table_width(rows: list[list[Node]]) -> int:
    """How many columns the table has, the room a colspan has: the widest row counted cell by
    cell, then widened by the spans that fit within it (`A` over two columns then `B` makes
    three). A span past that width is the "all the way across" habit (`colspan="100"` on a
    title row) and spans the table's columns: it never widens the table or empties its cells.
    A table where no row is all single cells (two headers over three cells, each two wide) is
    as wide as the stated spans of its rows of more than one cell add up to, when two such rows
    agree. At most `table_step.MAX_TABLE_COLS`."""
    limit = table_step.MAX_TABLE_COLS
    stated = Counter(
        sum(_span(cell, "colspan", limit) for cell in cells) for cells in rows if len(cells) > 1
    )
    agreed = (width for width, count in stated.items() if count > 1 and width <= limit)
    return max([_reach(rows, _reach(rows, None)), *agreed])


def _holds_notes(element: Element) -> bool:
    """A block of the page's content (not an inline formula, not the region standing for the
    page's own picture or one it left out)."""
    return (
        element.display != "inline"
        and not image_page.is_original(element)
        and image_page.IMAGE_PAGE_OMISSION_REASON not in element.reasons
    )


def inline_hosts(element: Element) -> bool:
    """Is a note of this element anchored in its words (`inline_text.hosts_notes`)?"""
    return inline_text.hosts_notes(element)


# The reader is shown the page's own text as lines numbered "L1", "L2" and so on
# (`ReaderPage.layer`). The numbers are ours, so no one who reads its words can use them.
_LINE_NUMBER = r"L\d+(?:(?:\s*[-–,]\s*|\s+and\s+)L?\d+)*"  # noqa: RUF001
_LINES_ASIDE = re.compile(rf"\s*\((?:lines?\s+)?{_LINE_NUMBER}\)")
_LINE_FIRST = re.compile(rf"\A{_LINE_NUMBER}:\s*")
_LINE_NAMED = re.compile(rf"(?:\b(lines?)\s+)?\b({_LINE_NUMBER})\b", re.IGNORECASE)
_LAYER_NAMED = re.compile(r"\b(?:(the)\s+)?text layer\b", re.IGNORECASE)


# An L with a number that the page itself prints, in any form of writing (L1, L₂, \(L_{1}\)): an
# inductor, a vertebra, a norm.
_PRINTED_L = re.compile(r"(?<![^\W\d_])L[\s_^{}\\()]{0,6}\d")


def _names_lines(piece: Piece) -> bool:
    """Is an L with a number in the reader's notes one of our lines? Not on a page sent without
    lines, nor on one with such a name of its own."""
    lines = [line.text for line in piece.request.layer]
    words = [n if isinstance(n, str) else n.text() for n in piece.answer.nodes]
    printed = unicodedata.normalize("NFKC", "\n".join([*lines, *words]))
    return bool(lines) and _PRINTED_L.search(printed) is None


def _plain_note(text: str, *, lines: bool) -> str:
    """The reader's note to the reviewer in the reviewer's words: "the PDF's own text" for the
    text layer, and a line it names by our number as "line 9" (`lines`: `_names_lines`)."""
    named = text
    if lines:
        named = _LINES_ASIDE.sub("", text)
        if first := _LINE_FIRST.match(named):
            named = named[first.end() :]
            named = named[:1].upper() + named[1:]
        named = _LINE_NAMED.sub(
            lambda m: f"{m[1] or ('Line' if m.start() == 0 else 'line')} {m[2].replace('L', '')}",
            named,
        )
    return _LAYER_NAMED.sub(
        lambda m: f"{'The' if m.start() == 0 or m[1] == 'The' else 'the'} PDF's own text", named
    )


def report_of(piece: Piece) -> PageReport:
    """What the answer's report says about the page."""
    report: Report = piece.answer.report
    named = any(map(_LINE_NAMED.search, report.reviewer_notes))
    lines = named and _names_lines(piece)
    return PageReport(
        page_label=report.page_label,
        left_out=report.left_out,
        unreadable=report.unreadable,
        too_dense=report.too_dense,
        logical_pages=report.logical_pages,
        continues_from_previous=report.continues_from_previous,
        continues_to_next=report.continues_to_next,
        reviewer_notes=[_plain_note(n, lines=lines) for n in report.reviewer_notes],
    )


# ------------------------------------------------------------------------------ placing

_BOX = re.compile(
    r"box:\s*(-?\d+(?:\.\d+)?)\s*,\s*(-?\d+(?:\.\d+)?)\s*,\s*(-?\d+(?:\.\d+)?)\s*,\s*(-?\d+(?:\.\d+)?)"
)
_LINE = re.compile(r"L(\d+)(?:\s*-\s*L?(\d+))?")


def _units_of_box(
    box: tuple[float, float, float, float], piece: Piece
) -> tuple[int, int, int, int] | None:
    """A box in the picture the model saw, as thousandths of the whole page's picture."""
    width, height = piece.request.picture_size
    if width <= 0 or height <= 0:
        return None
    x0, y0, x1, y1 = box
    units = (
        round(x0 / width * 1000),
        round(y0 / height * 1000),
        round(x1 / width * 1000),
        round(y1 / height * 1000),
    )
    return units


def _units_of_lines(
    numbers: list[int], layer: Sequence[LayerLine], frame: BBox
) -> tuple[int, int, int, int] | None:
    by_number = {line.number: line for line in layer}
    lines = [by_number[n] for n in numbers if n in by_number]
    fx0, fy0, fx1, fy1 = frame
    if not lines or fx1 <= fx0 or fy1 <= fy0:
        return None
    x0 = min(line.bbox[0] for line in lines)
    y0 = min(line.bbox[1] for line in lines)
    x1 = max(line.bbox[2] for line in lines)
    y1 = max(line.bbox[3] for line in lines)
    return (
        round((x0 - fx0) / (fx1 - fx0) * 1000),
        round((y0 - fy0) / (fy1 - fy0) * 1000),
        round((x1 - fx0) / (fx1 - fx0) * 1000),
        round((y1 - fy0) / (fy1 - fy0) * 1000),
    )


def place(src: str | None, piece: Piece, frame: BBox) -> tuple[int, int, int, int] | None:
    """Where a block says it came from (`data-src`), as a box in thousandths of the page, or
    None when it names nothing that can be found (the block then has the page's box)."""
    if not src:
        return None
    box = _BOX.search(src)
    if box is not None:
        x0, y0, x1, y1 = (float(v) for v in box.groups())
        return _units_of_box((x0, y0, x1, y1), piece)
    numbers = _cited_lines(src)
    return _units_of_lines(numbers, piece.request.layer, frame) if numbers else None


def _middle_in(box: BBox, area: BBox) -> bool:
    x, y = (box[0] + box[2]) / 2, (box[1] + box[3]) / 2
    return area[0] <= x <= area[2] and area[1] <= y <= area[3]


_WORD: Final = re.compile(r"[^\W_]{2,}")


@dataclass(frozen=True)
class _Printed:
    """A word as a line of the PDF prints it: the line, and its characters' places in it."""

    line: int
    start: int
    end: int
    folded: str


def _printed_words(lines: Sequence[LayerLine]) -> list[_Printed]:
    """The words of the lines, none across a change of font (a formula's letters are in one of
    their own, and may stand right beside a word)."""
    words = []
    for at, line in enumerate(lines):
        start = 0
        for _, run in groupby(line.glyphs, key=lambda glyph: glyph[0]):
            text = "".join(char for _, char in run)
            words += [
                _Printed(at, start + m.start(), start + m.end(), m.group().casefold())
                for m in _WORD.finditer(text)
            ]
            start += len(text)
    return words


@dataclass(frozen=True)
class _Place:
    """Where the PDF prints a formula that stands in a block of words."""

    box: BBox
    # What it stores there, a line each; empty where something of the block's own may be in it:
    # another formula, a lone letter, or a word that is not found on the lines.
    stored: tuple[str, ...] = ()


def printed_places(text: str, lines: Sequence[LayerLine]) -> dict[str, _Place]:
    """Equation id -> where the PDF prints it, for a block's `text` (with its markers)
    printed on `lines`: what stands between the words on either side of it, which the lines have
    too. Two formulas with no word between them have one place. None for an equation with no such
    word on either side, or on a line that does not run across the page."""
    printed = _printed_words(lines)
    said: list[str] = []
    before: dict[str, int] = {}  # each equation: how many words of the block are before it
    beside: dict[str, str] = {}  # and what is between it and the nearest word or end
    parts_of = INLINE_MARKER_RE.split(text)
    for k, part in enumerate(parts_of):
        if k % 2:
            before[part] = len(said)
            left_of = "" if k == 1 else "x"
            right_of = "" if k == len(parts_of) - 2 else "x"
            beside[part] = (
                _WORD.split(left_of + " " + parts_of[k - 1])[-1]
                + _WORD.split(parts_of[k + 1] + " " + right_of)[0]
            )
        else:
            said.extend(found.group().casefold() for found in _WORD.finditer(part))
    match = difflib.SequenceMatcher(None, said, [w.folded for w in printed], autojunk=False)
    same = [(b.a + k, b.b + k) for b in match.get_matching_blocks() for k in range(b.size)]
    worded = {printed[at].line for _, at in same}
    matched = {word for word, _ in same}
    places: dict[str, _Place] = {}
    for equation, count in before.items():
        left = max((at for word, at in same if word < count), default=None)
        right = min((at for word, at in same if word >= count), default=None)
        if left is None and right is None:
            continue
        first, start = (printed[left].line, printed[left].end) if left is not None else (0, 0)
        last, end = (
            (printed[right].line, printed[right].start)
            if right is not None
            else (len(lines) - 1, len(lines[-1].glyphs))
        )
        parts: list[BBox] = []
        stored: dict[int, str] = {}
        for at in range(first, last + 1):
            line = lines[at]
            stop = end if at == last else len(line.glyphs)
            stored[at] = line.stored_part(start if at == first else 0, stop)
            found = [
                across
                for (_, char), across in zip(
                    line.glyphs[start if at == first else 0 : stop],
                    line.across[start if at == first else 0 : stop],
                    strict=False,
                )
                if not char.isspace() and char not in ",.;:"
            ]
            if found:
                parts.append((found[0][0], line.bbox[1], found[-1][1], line.bbox[3]))
        if not parts:
            continue
        box = _around(parts)
        # (the parts of a fraction, a limit: lines of the block's own with none of its words)
        for at, line in enumerate(lines):
            x0, y0, x1, y1 = line.bbox
            if (
                at not in worded
                and box[0] <= (x0 + x1) / 2 <= box[2]
                and min(box[3], y1) - max(box[1], y0) > 0
            ):
                box = _around([box, line.bbox])
                stored[at] = line.stored
        own = (
            not any(ch.isalnum() for ch in beside[equation])
            and (count == 0 or count - 1 in matched)
            and (count == len(said) or count in matched)
        )
        texts = (stored[at] for at in sorted(stored))
        places[equation] = _Place(box, tuple(filter(None, texts)) if own else ())
    return places


def _around(boxes: Sequence[BBox]) -> BBox:
    x0, y0, x1, y1 = zip(*boxes, strict=True)
    return (min(x0), min(y0), max(x1), max(y1))


def _cited_lines(src: str) -> list[int]:
    """The numbers of the layer lines a `data-src` names, in its order."""
    numbers: list[int] = []
    for part in src.split(","):
        found = _LINE.fullmatch(part.strip())
        if found is None:
            continue
        first = int(found.group(1))
        last = int(found.group(2)) if found.group(2) else first
        if 0 < first <= last <= first + 500:
            numbers.extend(range(first, last + 1))
    return numbers


# A running head stands in this share of the page's height at the top, a running foot in as
# much at the bottom. `keep_head` goes on to where the text starts (a head that is a table of the
# course, the date and the authors is taller).
HEAD_BAND: Final = 0.15
_QUOTES: Final = re.compile(r"\s*»|«\s*|[\"\u201c\u201d]")
# (not another "heading": a title of the text)
RUNNING: Final = (
    re.compile(r"head(?!ing)|\b(?:running|page) heading", re.I),
    re.compile(r"\bfoot(er)?\b", re.I),
)
_PAGE = r"(?:p ?a ?g ?e|pg|seite|p[a\u00e1]gina|p[a\u00e1]g|strona|sida|sivu)"
_OF = r"(?:\s*(?:/|of|von|de|di|sur|av|z)\s*[\divxlc]{1,7}(?!\w))?"
_RAISED: Final = re.compile(r"[A-Za-z0-9]+(?:[,;\u2013-][A-Za-z0-9]+)*")


def _says_empty(piece: Piece, ink: image_page.Ink | None, frame: BBox) -> bool:
    """The answer has no content because the page has none: its report names every line the page
    stores as left out (a running head, a foot) and nothing it could not read, and between the
    margins nothing is printed but those lines."""
    report = piece.answer.report
    out = {n for x in report.left_out for n in _cited_lines(x.get("where") or "")}
    lines = piece.request.layer
    if ink is None or not lines or report.unreadable or report.too_dense:
        return False
    if any(line.number not in out for line in lines):
        return False
    rest = ink.mask.copy()
    margin = round(ink.height * MARGIN_PLACE_BAND)
    rest[:margin] = rest[ink.height - margin :] = False
    across, down = ink.width / (frame[2] - frame[0]), ink.height / (frame[3] - frame[1])
    for line in lines:
        x0, y0, x1, y1 = line.bbox
        top, left = int((y0 - frame[1]) * down), int((x0 - frame[0]) * across)
        bottom, right = round((y1 - frame[1]) * down) + 1, round((x1 - frame[0]) * across) + 1
        rest[max(0, top) : max(0, bottom), max(0, left) : max(0, right)] = False
    return not rest.any()


def keep_head(piece: Piece, frame: BBox) -> None:
    """Put the running head and foot the reader left out back at the top of the document's first
    page. They repeat what the document is (the course, the sheet's number, the day it is due,
    who teaches it and where), so they are read once, where the document starts, and left out of
    the pages after it. The words are the PDF's own lines, or the report's where those are the
    same characters (a raised "th" is a line of its own in the PDF) and leave no blank out; words
    the page has already are not said twice. Only what the report calls a head or a foot: a page
    number, a stamp and a line that is not on the page stay out."""
    band = HEAD_BAND * (frame[3] - frame[1])
    top, bottom = frame[1] + band, frame[3] - band
    out = {n for x in piece.answer.report.left_out for n in _cited_lines(x.get("where") or "")}
    if text := [line.bbox for line in piece.request.layer if line.number not in out]:
        top = max(top, min(box[1] for box in text))
        bottom = min(bottom, max(box[3] for box in text))
    said = _source_text(Node("#root", children=piece.answer.nodes))
    kept: list[Node | str] = []
    for foot in (False, True):
        words: dict[int, str] = {}  # (by the line each starts with)
        cited: list[int] = []
        label = piece.answer.report.page_label or None
        layer = {
            line.number: line
            for line in piece.request.layer
            if (line.bbox[1] >= bottom if foot else line.bbox[3] <= top)
        }
        for entry in piece.answer.report.left_out:
            what, why = entry.get("what") or "", entry.get("why") or ""
            if RUNNING[foot].search(f"{what} {why}") is None:
                continue
            lines = [n for n in _cited_lines(entry.get("where") or "") if n in layer]
            own = {n: _without_page_number(layer[n].stored, label) for n in lines}
            new = [n for n in lines if n not in cited and own[n] and not _says(said, own[n])]
            printed = " ".join(own[n] for n in new)
            if sum(map(str.isalpha, printed)) < 3:
                continue
            kept_lines = [" ".join(own[n].split()).rstrip(",;") for n in new]
            words[new[0]] = ", ".join(dict.fromkeys(kept_lines))
            if new == [n for n in lines if own[n]] and "__" not in printed:
                # the report writes the words after a colon or in brackets, maybe quoted
                for read in (what.partition(": ")[2], what.partition("(")[2].rstrip(")")):
                    if not _QUOTES.search(printed):
                        read = _QUOTES.sub("", read)
                    read = _without_page_number(read, label)
                    if _letters(read) == _letters(printed):
                        words[new[0]] = " ".join(read.split())
            cited += new
            said += f" {printed}"
        if words:
            source = ",".join(f"L{n}" for n in sorted(cited))
            text = ", ".join(words[n] for n in sorted(words))
            kept.append(Node("p", {"data-src": source}, children=[text]))
    piece.answer.nodes[:0] = kept


def _without_page_number(line: str, label: str | None) -> str:
    """A line of a running head or foot without the page's own number (`label`, what the report
    says it is) at its start or end ("Calculus I, Page 1 of 10", "1 | Page"), and nothing of a line
    that is only that. A bare number ends other names too ("Homework 1" on page 1), so it goes
    only with a word for a page, or where the line is no more than "1 of 3"."""
    if line.strip() == (label or "").strip():
        return ""
    own = re.search(r"\d+(?:[.\u2013-]\d+)*|^[ivxlc]+$", label or "", re.I)
    number = rf"{re.escape(own[0])}(?![\w\u2013-])" if own else r"\d{1,4}(?![\w\u2013-])"
    said = rf"\b{_PAGE}\W{{0,3}}{number}{_OF}(?:\s*{_PAGE}s?\b)?"
    if own:
        short = r"p\.\s*|p\s+" if own[0][0].isdigit() else r"p\.\s*"
        said += rf"|\b(?:{short}){number}{_OF}|(?<!\w){number}\s*\|\s*{_PAGE}\b"
    said = rf"[\[(]?(?:{said})[\])]?"
    alone = rf"|^\W*{number}{_OF}\W*$" if own else ""
    ends = re.compile(rf"^\W*{said}|{said}\W*$" + alone, re.I)
    return ends.sub("", line).strip(" ,;|\u00b7\u2013\u2014-").lstrip(" .:")


def _letters(text: str) -> list[str]:
    """The letters and digits of `text` in order of the alphabet, without accents (a PDF may
    store one as a sign of its own before its letter)."""
    chars = unicodedata.normalize("NFKD", text)
    return sorted(c for c in chars if c.isalnum() and unicodedata.category(c) != "Lm")


def _says(text: str, words: str) -> bool:
    """Does `text` hold these words and numbers as whole words, however they are spaced and
    punctuated? ("Due 16/3" is not said by "overdue", nor by "due" without its date.)"""
    signs = r"\W*".join(re.escape(ch) for ch in words.casefold() if ch.isalnum())
    return re.search(rf"(?<!\w){signs}(?!\w)", text.casefold()) is not None


def _stored_lines(src: str | None, layer: Sequence[LayerLine]) -> list[str]:
    """What the PDF stores on the lines a block cites."""
    by_number = {line.number: line.stored for line in layer}
    return [by_number[n] for n in _cited_lines(src or "") if n in by_number]


def _without_number(lines: list[str], labels: Sequence[str]) -> str:
    """What the PDF stores for a display formula (`lines`) without the formula's printed number
    (on its own line, or in brackets at the end of one)."""
    for label in filter(None, (label.strip("() ") for label in labels)):
        own = [i for i, line in enumerate(lines) if line.strip("() ") == label]
        if own and len(lines) > 1:
            del lines[own[-1]]
            continue
        end = re.compile(r"\(\s*" + re.escape(label) + r"\s*\)$")
        lines = [end.sub("", line).rstrip() for line in lines]
    return " ".join(line for line in lines if line)


# ------------------------------------------------------------------------------- maths


@dataclass
class _Doubt:
    symbol: str
    alt: str
    start: int  # where `symbol` starts in the clean LaTeX


_TAG = re.compile(r"\\tag(\*?)\s*\{([^{}]*)\}")


def split_tags(latex: str) -> tuple[str, list[str]]:
    r"""`latex` without its `\tag{n}` / `\tag*{n}` and the labels they stand for as printed
    ("(n)" and "n"). The converter does not read `\tag`, and a formula's number is the
    equation's label (`Element.equation_label`), not part of its maths. Only the reader's build
    does this: `equation_step.read_latex` also reads layout's equations and recorded LaTeX."""
    labels = [
        (found.group(2) if found.group(1) else f"({found.group(2)})").strip()
        for found in _TAG.finditer(latex)
    ]
    if not labels:
        return latex, []
    return _TAG.sub("", latex).strip(), [label for label in labels if label.strip("()")]


_SIGN_IN_WORDS: Final = re.compile(
    r"\\(text(?:rm|bf|it|sf|tt|normal|up)?|mbox)\s*\{([^{}]*[<>][^{}]*)\}"
)


def _signs_out(latex: str) -> str:
    r"""`\text{if i < n}` as `\text{if i } < \text{ n}`: the same line on the page. The converter
    refuses a `<` or `>` in words (`validate.TEXT_MODE_COMMANDS`), and takes the sign beside them.
    Not for a display: one that does not convert is read again from its picture."""

    def cut(found: re.Match[str]) -> str:
        return " ".join(
            TYPED_SIGNS.get(piece, piece) if at % 2 else f"\\{found[1]}{{{piece}}}"
            for at, piece in enumerate(TYPED_SIGN.split(found[2]))
            if piece
        )

    return _SIGN_IN_WORDS.sub(cut, latex)


def _same_label(first: str, second: str) -> bool:
    """Are two printed labels one? ("(2.1)" and "2.1" are, "(2.1)" and "(2.2)" are not.)"""
    return re.sub(r"[\s()\[\]]", "", first) == re.sub(r"[\s()\[\]]", "", second)


def _group(text: str, at: int) -> tuple[str, int] | None:
    """The balanced `{...}` group that opens at `text[at]`: its inside and the index after it."""
    if at >= len(text) or text[at] != "{":
        return None
    depth = 0
    for index in range(at, len(text)):
        char = text[index]
        if char == "\\":
            continue
        if char == "{" and (index == 0 or text[index - 1] != "\\"):
            depth += 1
        elif char == "}" and text[index - 1] != "\\":
            depth -= 1
            if depth == 0:
                return text[at + 1 : index], index + 1
    return None


def strip_unsure(latex: str) -> tuple[str, list[_Doubt]]:
    r"""`latex` without its `\unsure{best}{other}` marks (the best reading stays) and the doubts
    they were, with where each best reading starts in the clean string."""
    out: list[str] = []
    doubts: list[_Doubt] = []
    at = 0
    length = 0
    while True:
        found = latex.find("\\unsure", at)
        if found < 0:
            out.append(latex[at:])
            break
        out.append(latex[at:found])
        length += found - at
        first = _group(latex, found + len("\\unsure"))
        second = _group(latex, first[1]) if first else None
        if first is None or second is None:
            out.append("\\unsure")  # not a mark: left as written (the converter refuses it)
            length += len("\\unsure")
            at = found + len("\\unsure")
            continue
        best, inner = strip_unsure(first[0])
        for doubt in inner:
            doubts.append(_Doubt(doubt.symbol, doubt.alt, doubt.start + length))
        other, _ = strip_unsure(second[0])
        doubts.append(_Doubt(best, other.strip(), length))
        out.append(best)
        length += len(best)
        at = second[1]
    return "".join(out), doubts


def _widened(clean: str, doubt: _Doubt) -> _Doubt:
    """A doubt about one digit of a number is about the whole number, one about a letter is
    about the letter with its subscript or prime: the other reading is then the whole other
    number or symbol."""
    start, end = doubt.start, doubt.start + len(doubt.symbol)
    if not doubt.alt or not doubt.symbol:
        return doubt
    if re.fullmatch(r"[0-9.]+", doubt.symbol):
        left, right = start, end
        while left > 0 and clean[left - 1] in "0123456789.":
            left -= 1
        while right < len(clean) and clean[right] in "0123456789.":
            right += 1
        if (left, right) != (start, end):
            return _Doubt(clean[left:right], clean[left:start] + doubt.alt + clean[end:right], left)
        return doubt
    if re.fullmatch(r"[A-Za-z]|\\[A-Za-z]+", doubt.symbol):
        tail = re.match(r"(?:_\{[^{}]*\}|_[A-Za-z0-9]|'+)+", clean[end:])
        if tail:
            return _Doubt(doubt.symbol + tail.group(), doubt.alt + tail.group(), start)
    return doubt


def _occurrence(clean: str, doubt: _Doubt) -> int:
    found = 1
    while (span := reading_alternatives.find_symbol(clean, doubt.symbol, found)) is not None:
        if span[0] == doubt.start:
            return found
        found += 1
    return 0


def _alternatives(
    stored: str, clean: str, doubts: list[_Doubt], display: Literal["inline", "block"]
) -> tuple[ReadingAlternatives | None, int]:
    """The alternatives of a reading made from `clean` and stored as `stored`, and how many
    of the doubts they hold."""
    named = [
        reading_alternatives.Doubt(w.symbol, _occurrence(clean, w), [w.alt])
        for w in (_widened(clean, d) for d in doubts if d.alt and d.symbol)
    ]
    named = [d for d in named if d.occurrence]
    result = reading_alternatives.resolve_doubts(stored, named, display)
    return result, (len(result.symbols) if result else 0)


# ------------------------------------------------------------------------------ the text


_GAP: Final = "\u2003"


@dataclass
class _Text:
    """The words of a block: its text (inline equations as markers), the runs on it, the
    inline equation elements and the doubts the block holds."""

    text: str = ""
    runs: list[Run] = field(default_factory=list)
    equations: list[Element] = field(default_factory=list)
    invalid: int = 0
    doubts: list[ReaderDoubt] = field(default_factory=list)
    medium: str | None = None
    context: str | None = None  # the medium of the block the words are in
    notes: list[Note] = field(default_factory=list)  # anchored in `text` as it grows
    refs: list[tuple[int, int, str]] = field(default_factory=list)  # footnote marks: start,
    # end, `_note_key`
    unconverted: int = 0
    raw: bool = False  # code: whitespace is kept as printed
    # A table cell keeps its formulas as LaTeX, not as elements: a marker stands in `text` for
    # each, in order.
    maths: list[str] | None = None
    term_end: int | None = None  # where the term of a glossary entry ends (`_TERM`)

    def add(self, piece: str) -> None:
        if not piece:
            return
        spaced = not self.text or self.text[-1].isspace()
        self.text += piece.lstrip() if spaced and not self.raw else piece

    def gap(self) -> None:
        """A wide gap in a line (`\\quad` between two formulas): one em space."""
        if self.text:
            self.text = self.text[:-1] if self.text[-1] == " " else self.text
            self.text += _GAP

    def run(self, kind: str, start: int, alt: str = "") -> None:
        end = len(self.text)
        if end > start:
            self.runs.append(Run(kind=kind, start=start, end=end, alt=alt))  # ty: ignore[invalid-argument-type]


def _break(out: _Text) -> None:
    """A line break in `out` (as a `br` is), unless its words are empty or end in a space."""
    if out.text and not out.text[-1].isspace():
        start = len(out.text)
        out.add(" ")
        out.run("break", start)


def _lines(text: str) -> str:
    """`text` with its spaces made single and its line ends (`\\n`) kept."""
    return "\n".join(" ".join(line.split()) for line in text.split("\n"))


_WIDE_AROUND = re.compile(
    r"((?:\\q?quad(?![A-Za-z])\s*)*)(.*?)((?:\s*\\q?quad(?![A-Za-z]))*)", re.S
)


def _wide_space_around(latex: str) -> tuple[bool, str, bool]:
    r"""`\qquad nV = N`: the formula, and whether a wide space stands before it and after it. The
    space is the line's, not the formula's; one that is nothing else is a gap in the words."""
    found = _WIDE_AROUND.fullmatch(latex.strip())
    assert found is not None
    return bool(found[1]), found[2], bool(found[3])


class _Walker:
    def __init__(self, builder: _Builder, piece: Piece, counts: Counter[str]) -> None:
        self.builder = builder
        self.counts = counts
        self.piece = piece
        # Notes of a block that holds nothing else, before any block of the page has come:
        # they go on the first block. Every other note is placed by the block it is found in,
        # which passes a list of its own to whatever reads the words under it (`plain`), so
        # no note waits in a list that only some blocks empty.
        self.leading: list[tuple[str, str]] = []
        # The doubts of the part being read: each host (a block, a table, a figure) points this
        # at its own list while it reads (`_holding`). Doubts read where no block holds them (a
        # note that stands alone) wait here for the block they hang on (`_adopt`).
        self.stray: list[ReaderDoubt] = []
        self.leading_doubts: list[ReaderDoubt] = []
        self._sink = self.stray
        # While a figure's caption is read for its maths (`_marked_caption`): the figure, its
        # box and the inline equations found, so `_spoken` puts a marker where each goes.
        self._marking: tuple[str, BBox, list[Element]] | None = None
        # While a table's caption is read a second time for its LaTeX (`_caption_latex`): each
        # formula's LaTeX (None: one that does not convert).
        self._caption_maths: list[str | None] | None = None
        # Printed labels (`data-label`), by the `id` of the node that carries one: each reader
        # reads its node's label where the page prints it (`_label`), as words or as a field of
        # its own (a list item's marker, a paragraph's start or its equation's number). A label
        # no reader read, or read in a part the build then dropped (`_part`), is lost
        # (`build_page` counts both); a note's (`labels_noted`) is kept wherever it is read.
        self.labels_text: set[int] = set()
        self.labels_field: set[int] = set()
        self.labels_noted: set[int] = set()
        # The flow holders just entered (`div`, `aside`, ...) that carry a label, waiting for
        # the first block in them that has words to start with it (`_flush`).
        # (by `id`: a holder asks if its own is still there, for each holder in the answer)
        self._waiting: dict[int, Node] = {}
        # The figures of the page that hold writing the file may lack (role text-image or
        # table-image, nothing of it kept in the figure), with their boxes and whether the box
        # could be placed: `ask_for_lost_writing` decides once the whole page is built.
        self.writing: list[tuple[Fix, BBox, bool]] = []
        # What stands for each figure whose close-up gave nothing (`note_first_readings`).
        self.first_readings: list[Fix] = []
        # Pictures whose description stands for writing in them that could not be read: every
        # one but a picture of text or of a table, whose words are its content (`figure`).
        self.pictures: list[tuple[str, BBox]] = []
        # Captions that stood outside their table or figure, by the `id` of the one they belong
        # to, each with whether it stood before it (`_attach_captions`).
        self._extra_captions: dict[int, list[tuple[Node, bool]]] = {}
        self._cited: Counter[int] | None = None  # (`_citations`, made once)
        # The page's footnotes (the mark of each, "" when it has none, and its element's id) and
        # the marks that stand in the text: linked once the page is built (`_link_footnotes`).
        self.footnotes: list[tuple[str, str]] = []
        self.labelled: set[str] = set()  # (the ids of the items with a printed label)
        self.note_refs: list[_NoteRef] = []
        self._note_mark = ""  # (of the footnote whose first words come next)
        self._medium: str | None = None  # (of the block being read, for its flat words: `plain`)

    # -- printed labels ---------------------------------------------------------------

    def _label(self, node: Node, *, field: bool = False) -> str:
        """`node`'s printed label, read here (as a field of its own with `field`)."""
        label = image_page._clean_literal(node.attrs.get("data-label", ""))
        if label:
            (self.labels_field if field else self.labels_text).add(id(node))
        return label

    def _lead(self, *nodes: Node) -> str:
        """The labels of `nodes`, read as the words that start what follows them."""
        labels = [label for node in nodes if (label := self._label(node))]
        return f"{' '.join(labels)} " if labels else ""

    @contextmanager
    def _part(self) -> Generator[set[int]]:
        """Read a part the build may yet drop (a table with no rows, a figure's summary, long
        description or facts): the set it yields holds, once the part is read, the labels read
        in it, for `_drop`."""
        saved = self.labels_text, self.labels_field
        self.labels_text, self.labels_field = set(), set()  # (the part's own, kept apart)
        read: set[int] = set()
        try:
            yield read
        finally:
            read.update(self.labels_text, self.labels_field)
            saved[0].update(self.labels_text)
            saved[1].update(self.labels_field)
            self.labels_text, self.labels_field = saved

    def _drop(self, read: set[int]) -> None:
        """The labels of a part the build dropped are taken back, as its words are; a note's
        stay (its notes are kept: `labels_noted`)."""
        read = read - self.labels_noted
        self.labels_text -= read
        self.labels_field -= read

    def _flush(self, ctx: _Ctx) -> None:
        """The waiting labels of flow holders, as a paragraph of their own: the block that
        comes next has a label of its own or is no paragraph or heading."""
        if self._waiting:
            self.text_block(Node("p"), Kind.PARAGRAPH, ctx)

    # -- inline -----------------------------------------------------------------------

    def inline(self, children: Sequence[Node | str], parent_id: str, box: BBox, out: _Text) -> None:
        for child in children:
            if isinstance(child, str):
                self._words(child, parent_id, box, out)
            else:
                self._inline_node(child, parent_id, box, out)

    def _words(self, text: str, parent_id: str, box: BBox, out: _Text) -> None:
        at = 0
        for found in formulas(text):
            self._plain(text[at : found.start], out)
            own_line = found.display and out.maths is not None  # (a cell has no blocks)
            if own_line:
                _break(out)
            self._math(found.latex, parent_id, box, out)
            if own_line and not re.match(r"\s*[.,;:]", text[found.end :]):  # (its full stop)
                _break(out)
            at = found.end
        self._plain(text[at:], out)

    def _plain(self, text: str, out: _Text) -> None:
        out.add(image_page.scrub(text) if out.raw else re.sub(r"\s+", " ", image_page.scrub(text)))

    def _doubt(
        self, reading: str, alt: str, into: list[ReaderDoubt] | None = None, *, aside: bool = False
    ) -> ReaderDoubt:
        """One doubt the reader wrote, counted, on the part being read (or on `into`)."""
        doubt = ReaderDoubt(
            reading=image_page._clean_literal(_MARKER.sub(" a formula ", reading)),
            alt=image_page._clean_literal(alt),
            aside=aside,
        )
        self.counts["doubts"] += 1
        (self._sink if into is None else into).append(doubt)
        return doubt

    @contextmanager
    def _holding(self, into: list[ReaderDoubt]) -> Generator[None]:
        """Read a part whose doubts belong on `into`."""
        saved, self._sink = self._sink, into
        try:
            yield
        finally:
            self._sink = saved

    def _adopt(self, doubts: Sequence[ReaderDoubt]) -> None:
        """Doubts read where no block holds them (a note that stands alone, a display formula
        with nothing to write): the block before them holds them, the first block of the page
        when none is before, or nothing (counted)."""
        if not doubts:
            return
        elements = self.builder.elements
        at = next((i for i in range(len(elements) - 1, -1, -1) if _holds_notes(elements[i])), None)
        if at is None:
            self.leading_doubts.extend(doubts)
            return
        elements[at] = elements[at].model_copy(update={"doubts": [*elements[at].doubts, *doubts]})

    def _tag_words(self, labels: list[str]) -> str:
        """The words a formula's own `\\tag` stands for where the formula has no equation to
        label (inline, in a cell or in a description): the number, as plain text, counted."""
        self.counts["maths_tags_kept"] += len(labels)
        return f" {' '.join(labels)} " if labels else ""

    def _math(self, latex: str, parent_id: str, box: BBox, out: _Text) -> None:
        latex, labels = split_tags(latex)
        before, latex, after = _wide_space_around(latex)
        if before:
            out.gap()
        if latex.strip() or not (labels or before):  # (`\(\tag{1}\)` has no formula)
            self._formula(latex, parent_id, box, out)
        if after:
            out.gap()
        out.add(self._tag_words(labels))

    def _formula(self, latex: str, parent_id: str, box: BBox, out: _Text) -> None:
        clean, doubts = strip_unsure(_signs_out(latex))
        if out.maths is not None:  # a table cell: the formula stays LaTeX, its doubts the table's
            if clean.strip():
                out.add(inline_marker(str(len(out.maths))))
                out.maths.append(clean.strip())
            for doubt in doubts:
                self._doubt(doubt.symbol, doubt.alt)
            return
        element = image_page._inline_equation(clean, parent_id, box, self.builder)
        if element is None:  # no formula to hold them: the words they stand in do
            out.invalid += 1
            out.unconverted += 1
            for doubt in doubts:
                self._doubt(doubt.symbol, doubt.alt, out.doubts)
            literal = image_page._clean_literal(clean)
            out.add(f"[{literal}]" if literal else "")
            return
        fix = self.builder.fixes[element.id]
        assert fix.equation is not None
        update: dict[str, object] = {
            "doubts": [self._doubt(d.symbol, d.alt, []) for d in doubts] if doubts else []
        }
        alternatives, _ = (
            _alternatives(fix.equation.latex, clean, doubts, "inline") if doubts else (None, 0)
        )
        if alternatives is not None:
            update["alternatives"] = alternatives
        out.equations.append(element.model_copy(update=update))
        out.add(inline_marker(element.id))
        # (a mark the reader wrote inside the formula ends the sentence the formula is in)
        out.add(equation_step.split_trailing_punctuation(equation_step.read_latex(clean))[1])

    def _inline_node(self, node: Node, parent_id: str, box: BBox, out: _Text) -> None:
        tag = node.tag
        if tag in {"span", "p"} and "tn" in node.classes:
            if found := self._note_of(node):
                out.notes.append(Note(at=len(out.text), text=found[1], kind=found[0]))  # ty: ignore[invalid-argument-type]
            return
        if tag in _BLOCK_LEVEL:  # (a block in words read as one text: a line of its own, so
            # "Heat the flask." and "Wait 5 min." in one cell do not run together)
            _break(out)
        if lead := self._lead(node):  # (a printed label is read where it stands)
            out.add(lead if not out.text or out.text[-1].isspace() else f" {lead}")
        if tag == "br":
            start = len(out.text)
            out.add(" ")
            out.run("break", start)
            return
        if tag == "span" and {"blank", "checkbox"}.intersection(node.classes):
            kind = "blank" if "blank" in node.classes else "checkbox"
            self._mark_gap(out, kind, "____" if kind == "blank" else "☐")
            if _printed_in(node):  # ("____ (give the matrix)")
                out.add(" ")
                self.inline(node.children, parent_id, box, out)
            return
        if tag == "span" and "noteref" in node.classes:  # (parted from the word it follows, as
            # layout parts it: it is a link of its own)
            if shown := _note_key(image_page._clean_literal(_source_text(node))):
                if out.text and not out.text[-1].isspace():
                    out.add(" ")
                start = len(out.text)
                out.add(shown)
                out.refs.append((start, len(out.text), shown))
            return
        start = len(out.text)
        if tag == "pre" and not out.raw:  # (code in a cell: its line ends are the cell's)
            self.inline(_line_ends(node.children), parent_id, box, out)
            if node.attrs.get("data-kind") != "algorithm":
                out.run("code", start)
            _break(out)
            return
        if tag == _TERM:
            self.inline(node.children, parent_id, box, out)
            out.term_end = len(out.text)
            return
        if tag == "mark" and "unsure" in node.classes:
            self.inline(node.children, parent_id, box, out)
            alt = image_page._clean_literal(node.attrs.get("data-alt", ""))
            self._doubt(out.text[start:], alt, out.doubts)
            out.run("unsure", start, alt)
            return
        self.inline(node.children, parent_id, box, out)
        if tag == "del":
            out.run("deleted", start)
        elif tag in _STYLE_RUNS:
            out.run(_STYLE_RUNS[tag], start)
        if node.attrs.get("data-medium") == "handwritten" and out.context != "handwritten":
            out.run("handwritten", start)
        if tag in _BLOCK_LEVEL:
            _break(out)

    def _mark_gap(self, out: _Text, kind: str, glyph: str) -> None:
        if out.text and not out.text[-1].isspace():
            out.add(" ")
        start = len(out.text)
        out.text += glyph
        out.run(kind, start)

    def _note_of(self, node: Node) -> tuple[str, str] | None:
        """A transcriber's note's kind ("slip", unless `data-kind` says "look") and words, or
        None when it has none. A note inside it is part of it: one note, all its words."""
        with self._part() as read:
            text = image_page._clean_literal(
                self._lead(node) + "".join(self.plain(c, maths=True) for c in node.children)
            )
        if not text:
            return None
        self.labels_noted |= read
        return ("look" if node.attrs.get("data-kind") == "look" else "slip"), text

    def _counted(self, kind: str, host: str) -> None:
        self.counts["notes"] += 1
        self.counts[f"notes_{kind}"] += 1
        self.counts[f"notes_on_{host}"] += 1

    def _hang(self, notes: Sequence[tuple[str, str]]) -> None:
        """Notes that stand alone: the note of the block before them, after it (`Note.apart`; of
        the first block of the page when none is before), with the doubts read in them."""
        stray, self.stray[:] = list(self.stray), []
        self._adopt(stray)
        if not notes:
            return
        elements = self.builder.elements
        at = next((i for i in range(len(elements) - 1, -1, -1) if _holds_notes(elements[i])), None)
        if at is None:
            self.leading.extend(notes)
            return
        host = elements[at]
        apart = inline_hosts(host)
        end = len(host.text or "") if apart else 0
        for kind, _ in notes:
            self._counted(kind, host.kind.value)
        elements[at] = host.model_copy(
            update={
                "notes": [
                    *host.notes,
                    *(Note(at=end, text=t, kind=k, apart=apart) for k, t in notes),  # ty: ignore[invalid-argument-type]
                ]
            }
        )

    def place_leading(self) -> None:
        """Notes and doubts found before any block of the page: the first block's, at its
        start. What the page has no block for is counted."""
        self._adopt(self.stray)
        self.stray.clear()
        elements = self.builder.elements
        at = next((i for i, e in enumerate(elements) if _holds_notes(e)), None)
        if self.leading_doubts:
            if at is None:
                self.counts["doubts_unplaced"] += len(self.leading_doubts)
            else:
                elements[at] = elements[at].model_copy(
                    update={"doubts": [*self.leading_doubts, *elements[at].doubts]}
                )
        if not self.leading:
            return
        if at is None:
            self.counts["notes_unplaced"] += len(self.leading)
            return
        host = elements[at]
        for kind, _ in self.leading:
            self._counted(kind, host.kind.value)
        elements[at] = host.model_copy(
            update={
                "notes": [
                    *(Note(at=0, text=t, kind=k) for k, t in self.leading),  # ty: ignore[invalid-argument-type]
                    *host.notes,
                ]
            }
        )

    def notes_in(self, node: Node, sink: list[tuple[str, str]]) -> None:
        """Every note under a node (or the node), outermost only, onto `sink`: for words that
        no block reads (what a tag the builder has no block for holds)."""
        if _is_note(node):
            if found := self._note_of(node):
                sink.append(found)
            return
        for child in node.children:
            if isinstance(child, Node):
                self.notes_in(child, sink)

    def plain(
        self, node: Node | str, sink: list[tuple[str, str]] | None = None, *, maths: bool = False
    ) -> str:
        """The words under a node with maths as its speech (for text that has no place for a
        formula: a note). With `maths` (a figure's description) a formula that converts stays
        as `\\( \\)` LaTeX, which the page writes as maths (`figure_details`). A note under
        it goes onto `sink`, for the block that reads these words to place; with no `sink`
        (the words of a note itself) it is words like the rest."""
        if isinstance(node, str):
            return self._kept(node) if maths else self._spoken(node)
        if sink is not None and _is_note(node):
            if found := self._note_of(node):
                sink.append(found)
            return ""
        lead = self._lead(node)  # (a printed label is read where it stands, before its words)
        lead = f" {lead}" if lead else ""
        if node.tag == "br":
            return f"{lead} "
        # (flat words have no runs: a blank and a box are said as the page says them,
        # `inline_text.BLANK_WORDS` and `CHECKBOX_WORDS`, as struck words are below)
        if node.tag == "span" and {"blank", "checkbox"}.intersection(node.classes):
            blank = "blank" in node.classes
            said = inline_text.BLANK_WORDS if blank else inline_text.CHECKBOX_WORDS["not checked"]
            if _printed_in(node):
                said += f" {''.join(self.plain(c, sink, maths=maths) for c in node.children)}"
            return f"{lead} {said} " if blank else f"{lead} {said}"
        if node.tag == "span" and "noteref" in node.classes:  # ("Figure 1" and note 2: no 12)
            shown = _note_key(image_page._clean_literal(_source_text(node)))
            return f"{lead} (note {shown})" if shown else lead
        # (a block in it is parted from the words around it: "Heat." and "Wait." do not run on)
        parts: list[str] = []
        for child in node.children:
            said = self.plain(child, sink, maths=maths)
            block = isinstance(child, Node) and child.tag in _BLOCK_LEVEL
            parts.append(f" {said} " if block and said else said)
        words = "".join(parts)
        # (flat words have no runs: struck and handwritten ones are said as a page's are)
        if node.tag == "del" and words.strip():
            words = f" {inline_text.DELETED_BEFORE}{words.strip()}{inline_text.DELETED_AFTER} "
        by_hand = node.tag in INLINE and node.attrs.get("data-medium") == "handwritten"
        if by_hand and self._medium != "handwritten" and words.strip():
            before, after = inline_text.HANDWRITTEN_BEFORE, inline_text.HANDWRITTEN_AFTER
            words = f" {before}{words.strip()}{after} "
        if node.tag == "mark" and "unsure" in node.classes:
            self._doubt(words, node.attrs.get("data-alt", ""))
        return f"{lead}{words}"

    def _unspoken(self, latex: str) -> None:
        """A formula of a description that did not convert stays in the words as its LaTeX
        (the student would hear symbols and braces): a decision for the reviewer, who sees the
        LaTeX as the reading. Not a decision the model asked for, so no other reading."""
        self.counts["description_unspoken"] += 1
        self._doubt(latex, "not converted")

    def _spoken(self, text: str) -> str:
        pieces: list[str] = []
        at = 0
        marking = self._marking
        maths = self._caption_maths
        for found in formulas(text):
            before = text[at : found.start]
            pieces.append(image_page.scrub(before) if marking or maths is not None else before)
            latex = found.latex
            latex, labels = split_tags(latex)
            clean, doubts = strip_unsure(_signs_out(latex))
            if maths is not None:  # a caption read for its LaTeX: a mark stands for the formula
                cleaned = equation_step.read_latex(clean)
                ok = clean.strip() and equation_step._convert(cleaned, "inline")[0] is not None
                maths.append(cleaned if ok else None)
                mark = f"{_MARK}{len(maths) - 1}{_MARK}"
                pieces.append(
                    _apart("".join(pieces), mark, text[found.end :]) + self._tag_words(labels)
                )
                at = found.end
                continue
            if marking is not None and clean.strip():  # a formula of a caption: an equation
                parent, box, found_equations = marking
                element = image_page._inline_equation(clean, parent, box, self.builder)
                if element is not None:
                    found_equations.append(element)
                    mark = _apart("".join(pieces), inline_marker(element.id), text[found.end :])
                    pieces.append(mark + self._tag_words(labels))
                    at = found.end
                    continue
            cleaned = equation_step.read_latex(clean)
            mathml, _ = equation_step._convert(cleaned, "inline")
            speech = equation_step._speech(mathml)[0] if mathml is not None else ""
            self.counts["description_maths"] += 1
            for doubt in doubts:
                self._doubt(doubt.symbol, doubt.alt)
            if not speech and clean.strip():  # its LaTeX is said as it stands: a person decides
                self._unspoken(clean)
            pieces.append(
                f" {speech or image_page._clean_literal(clean)} {self._tag_words(labels)}"
            )
            at = found.end
        pieces.append(image_page.scrub(text[at:]) if marking or maths is not None else text[at:])
        return "".join(pieces)

    def _caption_latex(self, node: Node) -> str | None:
        r"""A table's caption with its formulas kept: one line of LaTeX, the words in `\text{}`
        and each formula as the reader wrote it (`TableGrid.caption_latex`, as a cell's is);
        None when it has no formula, one does not convert, or its words print a character
        `\text{}` cannot carry (`~ { } ^ \`): the caption's speech stands, as before. The
        caption's own reading (`plain`) has already counted its formulas, doubts and notes, so
        this second reading counts none of them."""
        found: list[str | None] = []
        saved = Counter(self.counts)
        self._caption_maths = found
        try:
            with self._holding([]):
                text = self.plain(node, [])
        finally:
            self._caption_maths = None
            self.counts.clear()
            self.counts.update(saved)
        if not found or None in found:
            return None
        parts: list[str] = []
        for at, piece in enumerate(_MARKED.split(text)):
            if at % 2:
                parts.append(found[int(piece)] or "")
            elif piece.strip():
                parts.append(table_html.text_latex(piece))
        return " ".join(parts)

    def _labelled(
        self, labels: str, caption: str | None, caption_latex: str | None
    ) -> tuple[str, str | None]:
        """A caption (and its LaTeX line) that starts with printed labels (`_lead`)."""
        if caption_latex is not None:
            caption_latex = f"{table_html.text_latex(labels)} {caption_latex}"
        return (f"{labels}{caption}" if caption else labels.strip()), caption_latex

    def _marked_caption(
        self, node: Node, parent: str, box: BBox
    ) -> tuple[str | None, list[Element]]:
        """A figure's caption with a marker where each of its formulas goes, and the inline
        equations those markers stand for (`parent`: the figure). The caption's own reading
        (`plain`) has already counted its formulas, doubts and notes, so this second reading
        counts none of them. None when no formula validates: the caption is only words."""
        found: list[Element] = []
        saved = Counter(self.counts)
        self._marking = (parent, box, found)
        try:
            with self._holding([]):
                text = self.plain(node, [])
        finally:
            self._marking = None
            self.counts.clear()
            self.counts.update(saved)
        if not found:
            return None, []
        return " ".join(text.split()) or None, found

    def _kept(self, text: str) -> str:
        """Words of a figure's description with each formula kept as maths: `\\(LaTeX\\)`
        read as an inline formula is (`equation_step.inline_reading`); one that does not
        convert stays as its LaTeX (counted, as an unconverted formula is)."""
        pieces: list[str] = []
        at = 0
        for found in formulas(text):
            pieces.append(text[at : found.start])
            latex = found.latex
            latex, labels = split_tags(latex)
            clean, doubts = strip_unsure(_signs_out(latex))
            reading = equation_step.inline_reading(clean) if clean.strip() else None
            self.counts["description_maths"] += 1
            for doubt in doubts:
                self._doubt(doubt.symbol, doubt.alt)
            if reading is None and clean.strip():
                self.counts["unconverted"] += 1
                self.counts["description_unconverted"] += 1
                self._unspoken(clean)
            kept = reading[0] if reading is not None else image_page._clean_literal(clean)
            said = "".join(pieces)
            pieces.append(_apart(said, f"\\({kept}\\)", text[found.end :]) if kept else " ")
            pieces.append(self._tag_words(labels))
            at = found.end
        pieces.append(text[at:])
        return "".join(pieces)

    # -- blocks -----------------------------------------------------------------------

    def blocks(self, children: Sequence[Node | str], ctx: _Ctx) -> None:
        pending: list[Node | str] = []
        carried: list[Node] = []  # (labels standing alone between blocks: `_loose`)
        placed = self._attach_captions(children)
        for child in children:
            if isinstance(child, str) or child.tag in INLINE:
                pending.append(child)
                continue
            carried += self._loose(pending, ctx)
            pending = []
            if id(child) not in placed:
                self.block(child, ctx)
        carried += self._loose(pending, ctx)
        if any(id(c) in self._waiting for c in carried):  # (no block came for them)
            self._flush(ctx)

    def _attach_captions(self, children: Sequence[Node | str]) -> set[int]:
        """Captions that stand beside the table or figure they belong to, outside it (a
        `<caption>` before its `<table>`, a `<figcaption>` after its `</figure>`): each is read
        with that table's or figure's own (`_captions_of`). A `caption` looks to the block after
        it first, a `figcaption` to the one before. Returns the ids of the captions so placed;
        one with no table or figure beside it is a paragraph (`block`)."""
        nodes = [c for c in children if isinstance(c, Node) or c.strip()]
        placed: set[int] = set()
        for at, child in enumerate(nodes):
            if not isinstance(child, Node) or child.tag not in {"caption", "figcaption"}:
                continue
            before = nodes[at - 1] if at else None
            after = nodes[at + 1] if at + 1 < len(nodes) else None
            order = (after, before) if child.tag == "caption" else (before, after)
            host = next(
                (h for h in order if isinstance(h, Node) and h.tag in {"table", "figure"}), None
            )
            if host is not None:
                self._extra_captions.setdefault(id(host), []).append((child, host is after))
                placed.add(id(child))
        return placed

    def _captions_of(self, host: Node, tag: str) -> list[Node]:
        """A table's or figure's captions (`tag`), its own and those beside it, in page order."""
        extra = self._extra_captions.get(id(host), [])
        own = [c for c in host.children if isinstance(c, Node) and c.tag == tag]
        return [
            *(c for c, first in extra if first),
            *own,
            *(c for c, first in extra if not first),
        ]

    def _loose(self, pending: list[Node | str], ctx: _Ctx) -> list[Node]:
        """Words that stand between blocks: a paragraph of their own (maths on its own line in
        them is a display, as in any paragraph). Printed labels that stand alone there (an
        unwrapped tag's, as a `section`'s) start the next block's words instead (`_waiting`):
        returned, for `blocks` to put down if no block comes."""
        labels = [
            c for c in pending if isinstance(c, Node) and _bare(c) and "data-label" in c.attrs
        ]
        if labels and all((isinstance(c, str) and not c.strip()) or _bare(c) for c in pending):
            self._waiting.update((id(c), c) for c in labels)
            return labels
        has_words = any(
            c.strip() if isinstance(c, str) else c.tag != "br" or "data-label" in c.attrs
            for c in pending
        )
        if has_words:
            self.paragraph(Node("p", children=list(pending)), ctx)
        return []

    def block(self, node: Node, ctx: _Ctx) -> None:
        inner = ctx.of(node)
        self._medium = inner.medium
        tag = node.tag
        holder = tag == "aside" or tag in _FLOW_HOLDERS
        if "footnote" in node.classes:
            self._note_mark = _note_key(node.attrs.get("data-label", ""))
        if tag in {"ul", "ol", "li", "table", "pre", "figure", "dl"}:
            self._flush(inner)  # (the waiting labels: no table, figure, list or `pre` starts so)
        if tag in _HEADINGS:
            self.text_block(node, Kind.HEADING, inner, level=int(tag[1]))
        elif tag == "p":
            if "tn" in node.classes:
                if found := self._note_of(node):
                    self._hang([found])
            else:
                self.paragraph(node, inner)
        elif tag in {"ul", "ol"}:
            self.list_block(node, inner, ordered=tag == "ol", flow=True)
        elif tag == "li":
            self.list_item(node, inner, ordered=False, index=1)
        elif tag == "table":
            self.table(node, inner)
        elif tag == "pre":
            self.pre(node, inner)
        elif tag == "figure":
            self.figure(node, inner)
        elif tag == "dl":
            self.definitions(node, inner)
        elif holder:  # its label starts the first block in it that has words (`_waiting`)
            if tag == "aside" and not inner.footnote:  # (a footnote has a form of its own)
                inner = replace(inner, role="aside")
            if image_page._clean_literal(node.attrs.get("data-label", "")):
                self._waiting[id(node)] = node
            self.blocks(node.children, inner)
            if id(node) in self._waiting:  # (it had no words: its label stands)
                self._flush(inner)
        else:  # (a `caption` or `figcaption` with no table or figure beside it: its words)
            self.text_block(node, Kind.PARAGRAPH, inner)

    # -- text blocks ------------------------------------------------------------------

    def _place(self, node: Node) -> tuple[BBox, bool, str | None]:
        src = node.attrs.get("data-src")
        units = place(src, self.piece, self.builder.box)
        box, usable = self.builder.bbox_units(units)
        hint = image_page._clean_literal(src)[:MAX_SOURCE_HINT] if src else None
        return box, usable, hint or None

    def _lines_of(self, src: str | None, box: BBox) -> list[LayerLine]:
        """The PDF's lines a block cites, or those inside the box it gives."""
        if not src:
            return []
        cited = set(_cited_lines(src))
        boxed = _BOX.search(src) is not None
        return [
            line
            for line in self.piece.request.layer
            if line.number in cited or (boxed and _middle_in(line.bbox, box))
        ]

    def _where_printed(self, out: _Text, src: str | None, box: BBox) -> None:
        """Give each formula in a sentence the place it is printed at, not its whole paragraph's
        (`printed_places`): it is what the reviewer is shown, and what is marked. Looked for on
        the lines the block cites, or those inside the box it gives."""
        if not out.equations:
            return
        lines = self._lines_of(src, box)
        places = printed_places(out.text, lines) if lines else {}
        out.equations = [
            e.model_copy(update={"bbox": places[e.id].box}) if e.id in places else e
            for e in out.equations
        ]

    def text_block(
        self,
        node: Node,
        kind: Kind,
        ctx: _Ctx,
        *,
        level: int = 0,
        extra: dict[str, object] | None = None,
        children: Sequence[Node | str] | None = None,
        empty: bool = False,
    ) -> Element | None:
        """A block of words. None when it has none, unless it stands all the same (`empty`: a
        list item that holds only blocks)."""
        box, usable, hint = self._place(node)
        element_id = self.builder.new_id()
        if not usable:
            self.builder.unplaced.add(element_id)
        out = _Text(context=ctx.medium)
        if kind is not Kind.LIST_ITEM:  # (an item's label is its marker: `list_item`)
            out.add(
                self._lead(*self._waiting.values())
            )  # (the labels of the flow holders it starts)
            self._waiting.clear()
            # (a paragraph's own label is the start of its text: a field of its own)
            if label := self._label(node, field=node.tag == "p" and kind is Kind.PARAGRAPH):
                out.add(f"{label} ")
        with self._holding(out.doubts):
            self.inline(node.children if children is None else children, element_id, box, out)
        out.text = out.text.rstrip()
        out.runs = _runs_to(out.runs, len(out.text))
        self._where_printed(out, node.attrs.get("data-src"), box)
        if not empty and not re.sub(r"\s", "", re.sub(r"⟦[^⟧]*⟧", "x", out.text)):
            self.builder.next_index -= 1 + len(out.equations)
            self.builder.fixes = {
                k: v
                for k, v in self.builder.fixes.items()
                if k not in {e.id for e in out.equations}
            }
            self._adopt([*out.doubts, *(d for e in out.equations for d in e.doubts)])
            self._hang([(n.kind, n.text) for n in out.notes])  # words that are only notes
            return None
        whole = [
            r
            for r in out.runs
            if r.kind == "handwritten" and (r.start, r.end) == (0, len(out.text))
        ]
        if whole:  # all the block's words: the block is handwritten
            out.runs = [r for r in out.runs if r not in whole]
            out.medium = "handwritten"
        self.counts["handwritten_runs"] += sum(1 for r in out.runs if r.kind == "handwritten")
        for note in out.notes:
            self._counted(note.kind, kind.value)
        medium = out.medium or ctx.medium
        reasons = [image_page.IMAGE_PAGE_REASON]
        if kind is Kind.HEADING:
            reasons.append(f"{pdf_pages.REASON_IMAGE_HEADING}{min(6, max(1, level or 1))}")
        fields: dict[str, object] = dict(extra or {})
        if out.term_end:
            fields["term_end"] = out.term_end
        if kind is Kind.PARAGRAPH and ctx.role == "aside":
            fields["role"] = "aside"
        if ctx.lang:
            fields["lang"] = ctx.lang  # (`text_pass` drops it where it is the document's own)
        refs = [_NoteRef(element_id, *found) for found in out.refs if found[1] <= len(out.text)]
        if ctx.footnote and kind is Kind.PARAGRAPH:
            if not self._note_mark and refs and not out.text[: refs[0].start].strip():
                self._note_mark = refs.pop(0).key  # (its own mark, written in its words)
            self.footnotes.append((self._note_mark, element_id))
            self._note_mark = ""
        self.note_refs.extend(refs)
        element = Element(
            id=element_id,
            kind=kind,
            page=self.builder.page,
            bbox=box,
            order=0,
            text=out.text,
            reasons=reasons,
            image_confidence="high",
            runs=out.runs,
            notes=[n.model_copy(update={"at": min(n.at, len(out.text))}) for n in out.notes],
            doubts=out.doubts,
            medium=medium,  # ty: ignore[invalid-argument-type]
            source_hint=hint,
            **fields,  # ty: ignore[invalid-argument-type]
        )
        self.builder.add(element)
        for equation in out.equations:
            self.builder.add(equation.model_copy(update={"medium": medium}))
        illegible = image_page.count_illegible(out.text)
        self.builder.illegible += illegible
        if kind is not Kind.HEADING:
            fix = image_page._prose_fix(element, illegible, out.invalid)
            self.builder.fixes[element_id] = fix
        self._tally(out, medium)
        return element

    def _tally(self, out: _Text, medium: str | None) -> None:
        self.counts["unconverted"] += out.unconverted
        self.counts["inline_maths"] += len(out.equations)
        if medium:
            self.counts["handwritten_blocks"] += 1

    def paragraph(self, node: Node, ctx: _Ctx) -> None:
        """A paragraph; one that holds maths on its own line is split around it."""
        segments: list[tuple[str, list[Node | str] | str]] = []
        words: list[Node | str] = []
        for child in node.children:
            if isinstance(child, str) and "\\[" in child:
                at = 0
                for found in formulas(child, inline=False):
                    words.append(child[at : found.start])
                    segments.append(("words", words))
                    segments.append(("display", found.latex))
                    words = []
                    at = found.end
                words.append(child[at:])
            else:
                words.append(child)
        segments.append(("words", words))
        if node.attrs.get("data-label"):
            self._flush(ctx)  # (its own label starts it: the holders' are a paragraph before it)
        if not any(kind == "display" for kind, _ in segments):
            self.text_block(node, Kind.PARAGRAPH, ctx)
            return
        first = segments[0][1]
        if not any(c.strip() if isinstance(c, str) else True for c in first):
            self._flush(ctx)  # (it starts with a display, which has no words to start)
        label = image_page._clean_literal(node.attrs.get("data-label", ""))
        own = dict(node.attrs)  # a footnote's label is its mark, never its equation's number
        if ctx.footnote:
            label = ""
        else:
            own.pop("data-label", None)
        # (the lines the paragraph cites are one display's when it holds nothing else)
        alone = sum(kind == "display" for kind, _ in segments) == 1 and not any(
            c.strip() if isinstance(c, str) else True
            for kind, value in segments
            if kind == "words"
            for c in value
        )
        # (what is printed around each, `_ITEM` for the words of the item it stands in)
        item = node.attrs.get(_ITEM)
        alone = alone and item is None
        around = [_said(v) if isinstance(v, list) else _FORMULA for _, v in segments]
        before, _, after = (item or f"{'x ' if ctx.footnote else ''}{_HERE}").partition(_HERE)
        for at, (kind, value) in enumerate(segments):
            if kind == "display":
                assert isinstance(value, str)
                said = [before, *around[:at], _HERE, *around[at + 1 :], after]
                words_around = None if alone else "".join(said)
                if self.display(value, node, ctx, label, around=words_around) and label:
                    self._label(node, field=True)  # (its equation's number)
                label = ""
            elif any(c.strip() if isinstance(c, str) else True for c in value):
                assert not isinstance(value, str)
                part = Node("p", dict(own))
                part.children = value
                self.text_block(part, Kind.PARAGRAPH, ctx)
                own.pop("data-label", None)

    def display(self, latex: str, node: Node, ctx: _Ctx, label: str, *, around: str | None) -> bool:
        """A display formula. Its own `\\tag{n}` is its printed number (`Element.equation_label`),
        as `data-label` is: when both are there and differ, the page's label stands and the
        reviewer decides which is right. False when it had nothing to write.

        What the PDF prints for it is kept (`Element.text`), which the screens read beside the
        reading. `around` is None where the block holds this display and nothing else: the
        lines it cites are the formula's, unless another block cites one of them too (two
        formulas on one printed line). Else it is the block's words with `_HERE` in the
        display's place, and what the lines have between those words is the formula's, and its
        place (`printed_places`)."""
        latex, tags = split_tags(latex)
        clean, doubts = strip_unsure(latex)
        units = place(node.attrs.get("data-src"), self.piece, self.builder.box)
        src = node.attrs.get("data-src")
        hint = (image_page._clean_literal(src)[:MAX_SOURCE_HINT] or None) if src else None
        before = len(self.builder.elements)
        # (one number is the display's label; several are a row's each, and no number is the
        # display's: they are kept as words after it, and the reviewer decides)
        several = len(tags) > 1
        tagged = "" if several else "".join(tags)
        self.counts["maths_tags_labels"] += len(tags)
        self.counts["maths_tags_several"] += several
        request = self.piece.request
        typed = request is not None and request.text_layer_lines > 0  # (a scan has no layer)
        image_page._add_equation(clean, label or tagged, units, self.builder, typed=typed)
        held = [self._doubt(d.symbol, d.alt, []) for d in doubts]
        if label and tagged and not _same_label(label, tagged):
            self.counts["maths_tags_disagree"] += 1
            held.append(self._doubt(f"number {tagged}", f"number {label}", [], aside=True))
        if several:
            held.append(
                self._doubt(
                    f"numbers {' '.join(tags)}", "one display, several numbers", [], aside=True
                )
            )
        if len(self.builder.elements) == before:  # nothing to write: the block before holds them
            self.counts["display_empty"] += 1
            self._adopt(held)
            return False
        element = self.builder.elements[-1]
        self.counts["display_maths"] += 1
        update: dict[str, object] = {"medium": ctx.medium, "source_hint": hint, "doubts": held}
        fix = self.builder.fixes.get(element.id)  # (None: its crop is read by the equation step)
        stored: list[str] = []
        if typed and fix is not None and around is not None:
            lines = self._lines_of(src, element.bbox)
            place_of = printed_places(around, lines).get("here") if lines else None
            if place_of is not None:
                update["bbox"] = place_of.box
                stored = list(place_of.stored)
        elif typed and fix is not None and not self._lines_shared(src):
            stored = _stored_lines(src, self.piece.request.layer)
        if fix is not None and (text := _without_number(stored, tags or [label])):
            update["text"] = text
            mathml = fix.equation.mathml if fix.equation is not None else ""
            # (a row, and what stands after a line break, is a line of its own on the page)
            rows = mathml.count("<mtr") > 1 or 'linebreak="newline"' in mathml
            if rows or not mathml or source_facts.structure_parts(mathml):
                update["reasons"] = [*element.reasons, source_facts.REASON_NOT_ONE_LINE]
        if element.page_latex is None:
            self.counts["unconverted"] += 1
        elif doubts:
            alternatives, _ = _alternatives(element.page_latex, clean, doubts, "block")
            if alternatives is not None:
                update["alternatives"] = alternatives
        if ctx.medium:
            self.counts["handwritten_blocks"] += 1
        self.builder.elements[-1] = element.model_copy(update=update)
        if several:  # the numbers stay on the page, as words after the display
            self.text_block(Node("p", {}, children=[" ".join(tags)]), Kind.PARAGRAPH, ctx)
        return True

    def _lines_shared(self, src: str | None) -> bool:
        """Does more than one block of this answer cite one of these layer lines?"""
        return any(self._citations()[n] > 1 for n in _cited_lines(src or ""))

    def _citations(self) -> Counter[int]:
        """How many blocks of the answer cite each layer line: the innermost ones (a list and
        its items cite the same lines)."""
        if self._cited is None:
            counted: Counter[int] = Counter()

            def walk(node: Node) -> bool:
                inner = [walk(c) for c in node.children if isinstance(c, Node)]
                own = set(_cited_lines(node.attrs.get("data-src", "")))
                if own and not any(inner):
                    counted.update(own)
                return bool(own) or any(inner)

            for block in self.piece.answer.nodes:
                if isinstance(block, Node):
                    walk(block)
            self._cited = counted
        return self._cited

    # -- lists ------------------------------------------------------------------------

    def list_block(
        self, node: Node, ctx: _Ctx, *, ordered: bool, head: str = "", flow: bool = False
    ) -> bool:
        """A list. `head`: printed labels that start the first item's words. The list's own
        label is a paragraph before it in the page's flow (`flow`), else it starts its first
        item's words; a label between items starts the next one's. True when an item took `head`
        (or there was none). A list right after another one in the same place says that it is
        a list of its own (`Element.list_start`)."""
        deeper = replace(ctx, level=ctx.level + 1)
        start = len(self.builder.elements)
        mine: list[Node] = []  # (the nodes whose labels this list put in `head`)
        if _has_label(node) and id(node) not in self.labels_text:
            if flow:
                self._waiting[id(node)] = node
                self._flush(ctx)
            else:
                head = f"{head}{self._lead(node)}"
                mine.append(node)
        index = _whole(node.attrs.get("start"), 1) - 1
        items = [c for c in node.children if isinstance(c, Node) and c.tag == "li"]
        # (no number is printed at the first of items that have one, and it gets none: at the top
        # of the page it is the end of an item of the page before, and elsewhere the next numbers
        # do not follow from it)
        choices = "options" in node.classes
        labels = [self._label(item, field=True) for item in items]
        at = next((i for i, label in enumerate(labels, 1) if label), 0)
        counts = at and re.sub(r"\W", "", labels[at - 1]) == str(at)
        first = not any(element.text for element in self.builder.elements)
        begun = ordered and not choices and at > 1 and (first or not counts)
        begun = begun and "start" not in node.attrs and "value" not in items[0].attrs
        for child in node.children:
            taken = False
            if begun and not head and child is items[0]:
                index += 1
                self.blocks(_as_paragraph(items[0]).children, ctx)
            elif isinstance(child, Node) and child.tag == "li":
                index = _whole(child.attrs.get("value"), index + 1)
                # (answer choices with no printed letter are given none)
                counted = ordered and not choices
                taken = self.list_item(child, deeper, ordered=counted, index=index, head=head)
            elif isinstance(child, Node) and child.tag in {"ul", "ol"}:  # a list in a list
                taken = self.list_block(child, deeper, ordered=child.tag == "ol", head=head)
            elif isinstance(child, Node) and _bare(child) and _has_label(child):  # (between items)
                head = f"{head}{self._lead(child)}"
                mine.append(child)
            elif isinstance(child, Node) or child.strip():  # no item: a block of its own where
                # it stands (a note in it is the previous block's)
                self.blocks([child], ctx)
            if taken:
                head = ""
                mine = []
        level = min(MAX_LEVEL, max(1, deeper.level))
        if choices:
            _pick_options(self.builder.elements, start, level)
        if head:  # (no item took them: they went with the list's missing words)
            self.labels_text.difference_update(id(n) for n in mine)
        self._starts(start, level)
        return not head

    def _starts(self, start: int, level: int) -> None:
        """The list written from `start` on, `level` deep, is marked as one of its own when a list
        stands right before it in the same place, unless its number goes on from that one's (one
        printed list, written as two)."""
        elements = self.builder.elements

        def item(at: int) -> bool:
            return elements[at].kind is Kind.LIST_ITEM and elements[at].list_level == level

        first = next((i for i in range(start, len(elements)) if item(i)), None)
        if first is None:
            return
        for at in range(first - 1, -1, -1):
            if item(at):
                if not assemble.goes_on(elements[at], elements[first]):
                    elements[first] = elements[first].model_copy(update={"list_start": True})
                return
            element = elements[at]
            inside = (
                (element.list_level or 1) > level
                if element.kind is Kind.LIST_ITEM
                else (element.item_level or 0) >= level or element.display == "inline"
            )
            if not inside:
                return

    def list_item(
        self, node: Node, ctx: _Ctx, *, ordered: bool, index: int, head: str = ""
    ) -> bool:
        """A list item: its printed label is its marker, the words it starts with are its text,
        and everything after them (more paragraphs, maths on its own line, lists, tables,
        figures) stands inside it as blocks (`_item_split`, `_inside`). True when it was
        written (so `head` was taken). An item with a printed label, or that holds a block that
        is no list, is written even when it has no words of its own; a bare one that holds only
        a list is that list's."""
        ctx = replace(ctx.of(node), level=max(1, ctx.level))
        first, own, after = _item_split(node)
        label = self._label(node, field=True)
        extra: dict[str, object] = {
            "list_marker": label or (f"{index}." if ordered else "•"),
            # (a printed number or letter is the item's marker, whichever list the reader chose)
            "list_ordered": ordered or any(c.isalnum() for c in label),
            "list_level": min(MAX_LEVEL, ctx.level),
        }
        blocks = [c for c in after if isinstance(c, Node) and "tn" not in c.classes]
        element = self.text_block(
            first,
            Kind.LIST_ITEM,
            ctx.of(first),
            extra=extra,
            children=[head, self._lead(first) if first is not node else "", *own],
            empty=bool(label) or any(c.tag not in {"ul", "ol"} for c in blocks),
        )
        if element is not None and label:
            self.labelled.add(element.id)
        self._inside(after, ctx)
        return element is not None

    def _inside(self, blocks: Sequence[Node | str], ctx: _Ctx) -> None:
        """The blocks that stand inside a list item or a definition, after its words: blocks of
        the page that say how deep they are (`Element.item_level`; those of an item nested in it
        have said so already)."""
        start = len(self.builder.elements)
        self.blocks(blocks, ctx)
        level = min(MAX_LEVEL, ctx.level)
        for at, element in enumerate(self.builder.elements[start:], start):
            nested = element.kind is Kind.LIST_ITEM or element.item_level is not None
            if not nested and element.display != "inline":
                self.builder.elements[at] = element.model_copy(update={"item_level": level})

    def definitions(self, node: Node, ctx: _Ctx) -> None:
        """A definition list: each term with the words its definition starts with as one
        paragraph (a glossary entry), and what comes after them, another definition of the same
        term too, as blocks that stand inside the entry (`_item_split`, `_inside`). Anything
        else in the list is a block of its own where it stands. The list's printed label starts
        the first entry's words; a term's and a definition's start theirs."""
        term: Node | None = None
        entry = False  # (an entry of this list stands open)
        within = replace(ctx, level=ctx.level + 1)
        head = (
            self._lead(node)
            if any(isinstance(c, Node) and c.tag in {"dt", "dd"} for c in node.children)
            else ""
        )
        for child in node.children:
            if not isinstance(child, Node):
                if child.strip():
                    self.blocks([child], ctx)
                continue
            if child.tag not in {"dt", "dd"}:
                self.blocks([child], ctx)
            elif child.tag == "dt":
                if term is not None:
                    self._term(term, head, ctx)
                    head = ""
                term, entry = child, False
            elif term is None and entry:
                self._inside([child], within)
            else:
                said = f"{head}{self._lead(term)}" if term is not None else head
                head = ""
                first, own, after = _item_split(child)
                attrs = {k: v for k, v in first.attrs.items() if k != "data-label"}
                joined = Node(
                    "p",
                    attrs,
                    children=[
                        *([Node(_TERM, children=[said, *term.children])] if term else [said]),
                        " ",
                        self._lead(child),
                        self._lead(first) if first is not child else "",
                        *own,
                    ],
                )
                self.text_block(joined, Kind.PARAGRAPH, ctx.of(child))
                self._inside(after, within.of(child))
                term, entry = None, term is not None
        if term is not None:
            self._term(term, head, ctx)

    def _term(self, term: Node, head: str, ctx: _Ctx) -> None:
        """A term with no definition after it: a paragraph of its words alone."""
        attrs = {k: v for k, v in term.attrs.items() if k != "data-label"}
        words = [head, self._lead(term), *term.children]
        self.text_block(Node("p", attrs, children=words), Kind.PARAGRAPH, ctx)

    # -- code -------------------------------------------------------------------------

    def pre(self, node: Node, ctx: _Ctx) -> None:
        box, usable, hint = self._place(node)
        element_id = self.builder.new_id()
        if not usable:
            self.builder.unplaced.add(element_id)
        out = _Text(raw=True, context=ctx.medium)
        if label := self._label(node):  # (its printed label: its first line)
            out.add(f"{label}\n")
        with self._holding(out.doubts):
            self.inline(node.children, element_id, box, out)
        cut = len(out.text) - len(out.text.lstrip("\n"))
        out.text = out.text.strip("\n").rstrip()
        moved = [(r, max(0, r.start - cut), min(r.end - cut, len(out.text))) for r in out.runs]
        if not out.text.strip():
            self.builder.next_index -= 1 + len(out.equations)
            self._adopt([*out.doubts, *(d for e in out.equations for d in e.doubts)])
            self._hang([(n.kind, n.text) for n in out.notes])
            return
        medium = out.medium or ctx.medium
        for note in out.notes:
            self._counted(note.kind, "paragraph")
        kind = "algorithm" if node.attrs.get("data-kind") == "algorithm" else "program"
        element = Element(
            id=element_id,
            kind=Kind.PARAGRAPH,
            page=self.builder.page,
            bbox=box,
            order=0,
            text=out.text,
            preformatted=True,
            code_kind=kind,
            # (what is typed in bold and what the program prints in plain type are told apart so)
            runs=[r.model_copy(update={"start": a, "end": b}) for r, a, b in moved if a < b],
            notes=[n.model_copy(update={"at": min(n.at, len(out.text))}) for n in out.notes],
            doubts=out.doubts,
            reasons=[image_page.IMAGE_PAGE_REASON],
            image_confidence="high",
            medium=medium,  # ty: ignore[invalid-argument-type]
            source_hint=hint,
        )
        self.builder.add(element)
        for equation in out.equations:
            self.builder.add(equation.model_copy(update={"medium": medium}))
        fix = image_page._prose_fix(element, 0, out.invalid)
        self.builder.fixes[element_id] = fix
        self.counts["code_blocks"] += 1
        self.counts[f"code_{kind}"] += 1
        self._tally(out, medium)

    # -- tables -----------------------------------------------------------------------

    def _cell(self, cell: Node, medium: str | None, lead: str = "") -> tuple[str, str, _CellMarks]:
        """A cell's text, LaTeX and marks, read as a block's words are (`_inline_node`:
        struck, bold, italic and handwritten words, blanks, boxes, doubts and notes, each
        anchored in the text as the words before it make it). Words alone are text, one formula
        alone is LaTeX, words and maths together are one LaTeX line with the words in `\\text{}`.
        What struck, handwritten, bold, italic and highlight cover in it is in its parts
        (`TableCell.parts`); its other runs are for text. The footnote marks at its end are no
        part of the line: they stay in the text (`TableCell.marks_at`). Where the line does not
        convert, the text holds its formulas as a paragraph does, their LaTeX in brackets. Its
        doubts are the table's. `lead`: the printed labels of its row (and row group) when it is
        the row's first cell; its own follows them."""
        out = _Text(context=medium, maths=[], doubts=self._sink)  # (its doubts: the host's)
        out.add(f"{lead}{self._lead(cell)}")
        self.inline(cell.children, "", self.builder.box, out)
        text = out.text.rstrip()
        if cell.attrs.get("data-medium") == "handwritten" and medium != "handwritten":
            out.run("handwritten", 0)
        runs = _runs_to(out.runs, len(text))
        notes = [n.model_copy(update={"at": min(n.at, len(text))}) for n in out.notes]
        refs = [r for r in out.refs if r[1] <= len(text)]
        maths = out.maths or []
        if not maths:
            return text, "", _CellMarks(notes, runs, refs)
        if not any(table_step.is_maths(latex) for latex in maths):
            # (letters and numbers alone, as the unit in "Velocity (c)": words where they stand)
            plain = [table_step.plain_text(latex) for latex in maths]
            words, marks = _cell_words(text, plain, _CellMarks(notes, runs, refs))
            return words, "", marks
        last = [*_MARKER.finditer(text)][-1].end()
        marks_at = None
        for start, end, _ in reversed(refs):
            if text[end:marks_at].strip(" ,") or start < last:
                break
            marks_at = start
        parts = _cell_parts(text[:marks_at].rstrip(), maths, runs)
        latex = " ".join(p.latex for p in parts)
        marks = _CellMarks(notes, runs, refs, at=marks_at)
        if table_step.to_mathml(equation_step.read_latex(latex)) is None:
            literal = [f"[{image_page._clean_literal(formula)}]" for formula in maths]
            words, marks = _cell_words(text, literal, marks)
            return words, latex, marks
        marks.runs = []
        marks.refs = [r for r in refs if marks_at is not None and r[0] >= marks_at]
        marks.parts = parts if any(p.marks for p in parts) else []
        words, marks = _cell_words(text, [""] * len(maths), marks)
        return words, latex, marks

    def _rows(
        self,
        table: Node,
        held: list[tuple[str, str]],
        medium: str | None,
        loose: list[Node | str],
    ) -> tuple[list[_TablePart], str | None, str | None]:
        """The table's rows with what their cells hold, in one part or more (`_parts_of_table`),
        and its caption (in words, and with its formulas as LaTeX when it has any; all its
        captions, those beside it included, `_captions_of`, as one). A note anywhere else in it
        (between rows) goes onto `held`: the table's own. Words in it that are in no cell or
        caption (a paragraph between rows) go onto `loose`, for the caller to place. A row's
        printed label (and its row group's, on its first row, and one between rows or cells)
        starts the next cell."""
        caption: str | None = None
        caption_latex: str | None = None
        rows: list[image_page.Row] = []
        heads: set[int] = set()  # (the rows of a `thead`)
        cell_notes: dict[tuple[int, int], _CellMarks] = {}
        taken: set[tuple[int, int]] = set()  # (row, column) slots a span holds
        listed = _table_rows(table)
        total = len(listed)  # (a span is cut at the table's last row)
        width = _table_width(listed)  # (and at the table's last column)
        if captions := self._captions_of(table, "caption"):
            read = captions[0] if len(captions) == 1 else Node("caption", children=[*captions])
            caption = image_page._clean_literal(self.plain(read, held)) or None
            caption_latex = self._caption_latex(read) if caption else None
        labelled: list[Node] = []  # (labels waiting for the next cell)

        def other(found: Node | str) -> None:  # (in the table, in no row or cell)
            if _has_words(found):
                loose.append(found)
            elif isinstance(found, Node) and not (_bare(found) and _has_label(found)):
                self.notes_in(found, held)

        for child in table.children:
            if not isinstance(child, Node) or child.tag == "caption":
                if isinstance(child, str):
                    other(child)
                continue
            if _bare(child) and _has_label(child):
                labelled.append(child)
                continue
            groups = [child] if child.tag in {"thead", "tbody"} else []
            for group in groups or [Node("tbody", children=[child])]:
                for found in (c for c in group.children if isinstance(c, str) or c.tag != "tr"):
                    other(found)
                if group is child:
                    labelled.append(group)
                for row in (c for c in group.children if isinstance(c, Node)):
                    if row.tag != "tr":  # (a label between rows: the next row's)
                        if _bare(row) and _has_label(row):
                            labelled.append(row)
                        continue
                    cells: list[image_page.Cell] = []
                    r, col = len(rows), 0
                    for found in (
                        c for c in row.children if isinstance(c, str) or c.tag not in {"td", "th"}
                    ):
                        other(found)
                    labelled.append(row)
                    for cell in (
                        c
                        for c in row.children
                        if isinstance(c, Node)
                        and (c.tag in {"td", "th"} or (_bare(c) and _has_label(c)))
                    ):
                        if cell.tag not in {"td", "th"}:  # (a label between cells: the next's)
                            labelled.append(cell)
                            continue
                        known = len(self._sink)
                        text, latex, marks = self._cell(cell, medium, self._lead(*labelled))
                        marks.doubts = self._sink[known:]
                        labelled = []
                        # The column the grid gives the cell (`table_step.grid_from_output`:
                        # the next one no cell of an earlier row's span holds); the spans are
                        # cut to the room there is before any slot is counted.
                        while (r, col) in taken:
                            col += 1
                        row_span = _span(cell, "rowspan", total - r)
                        col_span = _span(cell, "colspan", max(1, width - col))
                        taken.update(
                            (rr, cc)
                            for rr in range(r, r + row_span)
                            for cc in range(col, col + col_span)
                        )
                        if any((marks.notes, marks.runs, marks.refs, marks.parts, marks.doubts)):
                            cell_notes[(r, col)] = marks
                        col += col_span
                        cells.append(
                            image_page.Cell(
                                text=text,
                                latex=latex,
                                header="row" if cell.tag == "th" else "none",
                                row_span=row_span,
                                col_span=col_span,
                            )
                        )
                    if cells:
                        if group.tag == "thead":
                            heads.add(r)
                        rows.append(image_page.Row(cells=cells))
        return _parts_of_table(rows, heads, cell_notes), caption, caption_latex

    def table(
        self,
        node: Node,
        ctx: _Ctx,
        *,
        outer: tuple[
            Node,
            Node | None,
            list[tuple[str, str]],
            list[ReaderDoubt],
            list[ModelCall],
        ]
        | None = None,
    ) -> None:
        """A table. `outer` is a figure's part in it when the table was lifted out of the
        figure (`_lift_tables`): the figure, its figcaption (the first words of the caption),
        notes, doubts and close-up calls. The figure's printed label and the table's own start
        the caption (they are the caption when it has none). Words in the table that are in no
        row, cell or caption are paragraphs after it; a table with no rows leaves its caption
        as a paragraph. A table whose column headers change on the way down is a table for each
        set of them (`_parts_of_table`), the first with the caption and all that is the whole
        table's; what is in doubt in a cell goes with the cell."""
        figure, given, held, doubts, calls = outer or (None, None, [], [], [])
        if given is not None:  # (read first, with the table's own captions)
            self._extra_captions.setdefault(id(node), []).insert(0, (given, True))
        loose: list[Node | str] = []
        # (held: the table's own notes: its caption's, and any lost; doubts: everything
        # doubtful in it, in its cells and caption)
        with self._part() as read, self._holding(doubts):
            parts, caption, caption_latex = self._rows(node, held, ctx.medium, loose)
            labels = self._lead(*(n for n in (figure, node) if n is not None))
        if labels:
            caption, caption_latex = self._labelled(labels, caption, caption_latex)
        if not parts:
            self.counts["table_empty"] += 1
            self._adopt(doubts)
            if caption:  # (its words, with the labels read in them)
                self.text_block(Node("p", children=[caption]), Kind.PARAGRAPH, ctx)
            else:
                self._drop(read)
            self._hang(held)
            self.blocks(loose, ctx)
            return
        src = node.attrs.get("data-src")
        units = place(src, self.piece, self.builder.box)
        hint = (image_page._clean_literal(src)[:MAX_SOURCE_HINT] or None) if src else None
        before = len(self.builder.elements)
        for part in parts:
            whole = part is parts[0]  # (it carries what is the whole table's)
            at = len(self.builder.elements)
            image_page._add_table(
                part.rows,
                caption or "" if whole else "",
                units,
                self.builder,
                caption_latex=caption_latex if whole else None,
            )
            element = self.builder.elements[at]
            if units is None:
                self.builder.unplaced.add(element.id)
            fix = self.builder.fixes.get(element.id)
            if fix is not None and calls and whole:  # (the close-up calls of the figure it was in)
                fix.calls = [*fix.calls, *calls]
            grid = fix.table.grid if fix is not None and fix.table is not None else None
            held.extend(self._mark_cells(element.id, grid, part.marks, "cell"))
            if grid is not None:
                self.counts["unconverted"] += sum(
                    1 for c in grid.cells if c.latex and c.mathml is None
                )
            own = [] if whole else [d for m in part.marks.values() for d in m.doubts]
            doubts[:] = [d for d in doubts if not any(d is mine for mine in own)]
            self.builder.elements[at] = element.model_copy(
                update={"medium": ctx.medium, "source_hint": hint, "doubts": own}
            )
            self.counts["tables"] += 1
            if ctx.medium:
                self.counts["handwritten_blocks"] += 1
        for kind, _ in held:
            self._counted(kind, "table")
        self.builder.elements[before] = self.builder.elements[before].model_copy(
            update={
                "notes": [Note(at=0, text=t, kind=k) for k, t in held],  # ty: ignore[invalid-argument-type]
                "doubts": doubts,
            }
        )
        self.blocks(loose, ctx)

    def _mark_cells(
        self,
        owner: str | None,
        grid: TableGrid | None,
        found: Mapping[tuple[int, int], _CellMarks],
        host: str | None = None,
    ) -> list[tuple[str, str]]:
        """What the cells hold besides their words, put on the cells of `grid`; `owner`: the
        element whose table it is. The notes no cell takes are returned: all of them with no
        `host` (a figure's table: the notes are the figure's)."""
        cells = {(c.row, c.col): c for c in grid.cells} if grid is not None else {}
        lost: list[tuple[str, str]] = []
        for place_at, marks in found.items():
            target = cells.get(place_at)
            if target is None or host is None:
                lost.extend((n.kind, n.text) for n in marks.notes)
            else:
                target.notes = marks.notes
                for note in marks.notes:
                    self._counted(note.kind, host)
            if target is not None:
                target.runs = marks.runs
                target.marks_at = marks.at
                if target.mathml is not None:
                    target.parts = marks.parts
                if owner is not None:
                    self.note_refs.extend(_NoteRef(owner, *ref, target) for ref in marks.refs)
        return lost

    # -- figures ----------------------------------------------------------------------

    def _figure_content(
        self,
        node: Node,
        held: list[tuple[str, str]],
        owner: tuple[str, BBox] | None = None,
        skip: frozenset[int] = frozenset(),
    ) -> _FigureContent:
        """What a `<figure>` holds: its caption, summary, long description, facts and tables
        of values; its notes onto `held`. With `owner` (the figure's id and box) the caption's
        formulas are read as the figure's inline equations too (`caption_marked`). Its captions
        (those beside it included, `_captions_of`) are read as one; the last summary is the
        summary, and an earlier one, words in it outside these parts (text, a list, code, a
        heading) and a table's words in no row are lines of the long description (`_lines`). The
        figure's printed label and its data table's start the caption (they are the caption
        when it has none). `skip`: the `id`s of its tables and code built as blocks of the page
        (`_liftable`)."""
        content = _FigureContent()
        long_parts: list[str] = []
        if captions := self._captions_of(node, "figcaption"):
            read = captions[0] if len(captions) == 1 else Node("figcaption", children=[*captions])
            with self._holding(content.caption_doubts):
                content.caption = image_page._clean_literal(self.plain(read, held)) or None
            if owner is not None and content.caption:
                content.caption_marked, content.caption_equations = self._marked_caption(
                    read, *owner
                )
        summaries = [c for c in node.find("p") if "summary" in c.classes]
        summary = summaries[-1] if summaries else None
        labelled: list[Node] = [node]
        for child in _parts_of_figure(_without(node, skip)):
            if isinstance(child, Node) and child.tag == "figcaption":
                continue
            if isinstance(child, str):  # (words of the figure in none of its parts)
                if child.strip():
                    with self._part() as read:
                        long_parts.append(self._lines(Node("div", children=[child]), held))
                    content.long_read |= read
            elif _is_note(child):
                self.notes_in(child, held)
            elif child is summary:
                with self._part() as read:
                    content.summary = image_page._clean_literal(self.plain(child, held))
                content.summary_read |= read
            elif child.tag == "div" and "long" in child.classes:
                with self._part() as read:
                    long_parts.append(self._lines(child, held))
                content.long_read |= read
            elif child.tag == "ul" and "facts" in child.classes:
                lead: Node | None = child  # (the list's printed label starts its first fact)
                with self._part() as read:
                    for li in child.find("li"):
                        words = self.plain(li, held, maths=True)
                        if lead is not None and words.strip():
                            words, lead = f"{self._lead(lead)}{words}", None
                        if text := image_page._clean_literal(words):
                            content.facts.append(
                                Fact(
                                    text=text,
                                    kind=li.attrs.get("data-kind"),  # ty: ignore[invalid-argument-type]
                                    basis=li.attrs.get("data-basis"),  # ty: ignore[invalid-argument-type]
                                )
                            )
                content.facts_read |= read
            elif child.tag == "table":
                loose: list[Node | str] = []
                with self._part() as read:
                    parts, words, words_latex = self._rows(child, held, None, loose)
                    # (its words in no row: lines of the figure's description)
                    lines = [self._lines(Node("div", children=loose), held)]
                grids: list[TableGrid] = []
                for part in parts:
                    output = table_step.TableOutput(
                        is_data_table=True, caption="", rows=image_page._grid_rows(part.rows)
                    )
                    said = None if grids else words
                    grid = table_step.grid_from_output(output, caption=said, page_read=True)
                    held.extend(self._mark_cells(owner and owner[0], grid, part.marks))
                    grids += [grid] if grid is not None else []
                if not grids:  # (no rows, or none that make a grid: nothing of it is kept)
                    self._drop(read)
                    if _has_words(child):
                        self.counts["words_unplaced"] += 1
                    continue
                grids[0].caption_latex = words_latex
                content.tables.extend(grids)
                content.data_read |= read
                long_parts.extend(lines)
                content.bases.extend(child.attrs.get("data-basis") for _ in grids)
                if node.attrs.get("data-role") != "decoration":
                    # (and only its printed label starts the caption; a decoration keeps no
                    # data table, so its label is lost with it: `figure`)
                    labelled.append(child)
            elif child.tag == "p":
                with self._part() as read:
                    long_parts.append(
                        image_page._clean_literal(self.plain(child, held, maths=True))
                    )
                content.long_read |= read
            else:  # (any other part: lines of the long description, a list's as list lines)
                with self._part() as read:
                    long_parts.append(self._lines(Node("div", children=[child]), held))
                content.long_read |= read
        said = "\n".join(p for p in long_parts if p).strip()
        content.long_text = said or None
        if labels := self._lead(*labelled):
            content.caption, _ = self._labelled(labels, content.caption, None)
            if content.caption_marked is not None:
                content.caption_marked = f"{labels}{content.caption_marked}"
        return content

    @staticmethod
    def _figure_fields(attrs: dict[str, str], content: _FigureContent) -> FigureFix:
        """The fields a reader's `<figure>` gives (`attrs`: its attributes). Role `decoration`
        is a decorative figure; its few words are what is said of it when nothing proves it is
        decoration (`decoration.settle`, which clears them when something does)."""
        role = attrs.get("data-role", "")
        decorative = role == "decoration"
        return FigureFix(
            **({"role": role} if role in TYPE_OF_ROLE else {}),  # ty: ignore[invalid-argument-type]
            alt=without_picture_lead(clean_alt(content.summary)),
            decorative=decorative,
            needs=image_page._clean_literal(attrs.get("data-needs", "")) or None,
            enough=attrs.get("data-enough", "yes") != "no",
            # (text with more formulas than a page can draw is dropped, as the model's is)
            long_description=None
            if figure_details.too_many_formulas(content.long_text)
            else content.long_text,
            facts=[]
            if figure_details.too_many_formulas(*(f.text for f in content.facts))
            else content.facts,
            data_table=content.tables[0] if content.tables else None,
            more_tables=content.tables[1:],
            # (`_figure` holds the model's word against the figure's own text)
            data_basis=None
            if not content.tables
            else "printed"
            if set(content.bases) == {"printed"}
            else "estimated",
        )

    def _text_in(self, box: BBox) -> str:
        """The page's own text layer inside `box`: the lines whose centre lies in it."""
        x0, y0, x1, y1 = box
        return " ".join(
            line.text
            for line in self.piece.request.layer
            if x0 <= (line.bbox[0] + line.bbox[2]) / 2 <= x1
            and y0 <= (line.bbox[1] + line.bbox[3]) / 2 <= y1
        )

    def _first_reading(self, node: Node) -> FigureFix:
        """The reader's own figure as it was before the close-up call replaced it: the same
        fields the shipped one has, for whoever compares the two. Nothing it reads is counted
        again, and its doubts and notes are the shipped figure's (`figure`)."""
        saved = Counter(self.counts)
        try:
            with self._holding([]):
                return self._figure_fields(node.attrs, self._figure_content(node, []))
        finally:
            self.counts.clear()
            self.counts.update(saved)

    def _first_marks(
        self,
        first: Node,
        shown: tuple[str | None, FigureFix],
        held: list[tuple[str, str]],
        doubts: list[ReaderDoubt],
    ) -> None:
        """The notes and doubts of the reader's own figure, which the close-up call replaced:
        the ones the figure in its place (`shown`: caption and fix) does not already hold go onto
        it, counted once. A doubt is an aside where the close-up read the same words and was sure
        of them."""
        saved = Counter(self.counts)
        found_notes: list[tuple[str, str]] = []
        found_doubts: list[ReaderDoubt] = []
        try:
            with self._holding(found_doubts):
                content = self._figure_content(first, found_notes)
        finally:
            self.counts.clear()
            self.counts.update(saved)
        held.extend(n for n in dict.fromkeys(found_notes) if n not in held)
        writing = first.attrs.get("data-role") in figure_step.WRITING_ROLES
        sure = not doubts
        now, before = shown[1], shown[1].first_reading
        if sure and before is not None and _copy_of(now).split() == _copy_of(before).split():
            writing = False
        caption = content.caption_doubts
        if sure and content.caption == shown[0]:
            caption = [d.model_copy(update={"aside": True}) for d in caption]
        for doubt in _figure_doubts(caption, found_doubts, writing):
            if doubt not in doubts:
                doubts.append(doubt)
                self.counts["doubts"] += 1

    @staticmethod
    def _liftable(node: Node) -> list[Node]:
        """What a `<figure>` holds that is a block of the page: its code and pseudocode, in its
        description or beside it (a description has no lines and no indentation), and its
        tables that are no chart's values: a plain `<table>`, or any table in a figure of role
        `table-image`. A `<table class="data">` is a chart's estimated values and stays the
        figure's."""
        table_image = node.attrs.get("data-role") == "table-image"
        found: list[Node] = []
        for child in (c for c in node.children if isinstance(c, Node)):
            if child.tag == "div":
                found += [c for c in child.children if isinstance(c, Node) and c.tag == "pre"]
            elif child.tag == "pre" or (
                child.tag == "table" and (table_image or "data" not in child.classes)
            ):
                found.append(child)
        return found

    @staticmethod
    def _description(node: Node, lifted: list[Node]) -> list[Node | str]:
        """What a figure holds with words besides its blocks of the page (`_liftable`) and its
        captions. (The summary of a `table-image` figure that is only its tables names them.)"""
        named = node.attrs.get("data-role") == "table-image" and all(
            n.tag == "table" for n in lifted
        )
        return [
            c
            for c in _without(node, {id(n) for n in lifted}).children
            if _has_words(c)
            and not (isinstance(c, Node) and c.tag == "figcaption")
            and not (named and isinstance(c, Node) and "summary" in c.classes)
        ]

    def _lift_tables(self, node: Node, tables: list[Node], ctx: _Ctx) -> None:
        """A figure that is only tables of the page (`_liftable`) is built as those tables,
        with the figcaption for the first one's caption, and not as a figure (a figure with no
        summary has no place to write a table, so it was lost)."""
        held: list[tuple[str, str]] = []
        doubts: list[ReaderDoubt] = []
        captions = self._captions_of(node, "figcaption")
        caption = (  # (the first table's when it has none)
            None
            if not captions
            else captions[0]
            if len(captions) == 1
            else Node("figcaption", children=[*captions])
        )
        with self._holding(doubts):
            for child in node.children:
                if not isinstance(child, Node) or child.tag == "figcaption":
                    continue
                if not any(child is t for t in tables):
                    self.notes_in(child, held)  # (the summary and the rest of it: not a table's)
        look = self.piece.looks.get(id(node))
        if look is not None:
            self.counts[f"figure_close_up_{look.outcome}"] += 1
        self.counts["figure_tables_lifted"] += len(tables)
        first = len(self.builder.elements)
        for at, child in enumerate(tables):
            outer = (
                (node, caption, held, doubts, look.calls if look is not None else [])
                if not at
                else None
            )
            self.table(child, ctx, outer=outer)
        self._first_reading_stands(look, self._first_fix(first))

    def _first_fix(self, start: int) -> Fix | None:
        """The first fix of the elements built from `start` on."""
        fixes = (self.builder.fixes.get(e.id) for e in self.builder.elements[start:])
        return next((fix for fix in fixes if fix is not None), None)

    def _first_reading_stands(self, look: Look | None, fix: Fix | None) -> None:
        if look is not None and look.outcome in _CLOSE_UP_LOST and fix is not None:
            self.first_readings.append(fix)

    def _as_blocks(self, node: Node, ctx: _Ctx) -> None:
        """A figure that is only writing (code, an algorithm, lines of text) is built as that
        writing, block by block, its caption a paragraph where it stands: a figure with no summary
        has no place to write it. What it cost to look at, and the reader's word that it is not
        enough, go to its first block."""
        first = len(self.builder.elements)
        if _has_label(node):
            self._waiting[id(node)] = node
        beside = self._extra_captions.get(id(node), [])
        inside = _cited_as(node, node.attrs.get("data-src")).children
        self.blocks(
            [*(c for c, lead in beside if lead), *inside, *(c for c, lead in beside if not lead)],
            ctx,
        )
        self._flush(ctx)
        look = self.piece.looks.get(id(node))
        if look is not None:
            self.counts[f"figure_close_up_{look.outcome}"] += 1
        if fix := self._first_fix(first):
            self._first_reading_stands(look, fix)
            fix.calls = [*fix.calls, *(look.calls if look is not None else [])]
            if node.attrs.get("data-enough") == "no":
                _not_enough(fix)
                self.counts["figures_not_enough"] += 1
                triage.ask_if_checked(fix)
        self.counts["figures_as_text"] += 1

    def figure(self, node: Node, ctx: _Ctx) -> None:
        """A figure. Its tables and code of the page (`_liftable`) are built as blocks: in place
        of it when it holds nothing else (`_lift_tables`, `_as_blocks`), else after it, which
        keeps its description (`_figure_content`, which skips them)."""
        lifted = self._liftable(node)
        rest = self._description(node, lifted)
        # (a picture of writing with no summary: the words in it are the writing. A diagram with
        # code in it is still a diagram, and nobody has described it)
        role = node.attrs.get("data-role")
        listed = any(isinstance(c, Node) and "facts" in c.classes for c in rest)
        writing = (
            role == "text-image"
            and not listed
            and not any(isinstance(c, Node) and "summary" in c.classes for c in rest)
        )
        if lifted and not rest and all(n.tag == "table" for n in lifted):
            self._lift_tables(node, lifted, ctx)
            return
        if (lifted or rest) and (writing or (not rest and role in {"text-image", "table-image"})):
            self._as_blocks(node, ctx)
            return
        self._figure(node, ctx, frozenset(id(n) for n in lifted))
        for block in lifted:
            if block.tag == "table":
                self.counts["figure_tables_lifted"] += 1
                self.table(block, ctx)
            else:
                self.pre(block, ctx)

    def _figure(self, node: Node, ctx: _Ctx, lifted: frozenset[int]) -> None:
        """A figure's own element, without its tables of the page (`lifted`)."""
        box, usable, hint = self._place(node)
        held: list[tuple[str, str]] = []  # the figure's notes: wherever they stand in it
        doubts: list[ReaderDoubt] = []  # and its doubts, in whichever part they are
        element_id = self.builder.new_id()
        if not usable:
            self.builder.unplaced.add(element_id)
        with self._holding(doubts):
            content = self._figure_content(node, held, (element_id, box), lifted)
        writing = node.attrs.get("data-role") in figure_step.WRITING_ROLES
        doubts[:] = _figure_doubts(content.caption_doubts, doubts, writing)
        look = self.piece.looks.get(id(node))
        first = look.first if look is not None else None
        attrs = node.attrs
        caption = content.caption
        figure = self._figure_fields(attrs, content)
        if first is not None:  # (its status is already in the figure: `page_reader_figures`)
            figure.first_reading = self._first_reading(first)
            self._first_marks(first, (caption, figure), held, doubts)
        if figure.data_table is not None and figure.data_basis == "printed":
            # (the model's word that the values are printed, held against the PDF's own numbers
            # in the figure's box when that text plausibly is the table's: `figure_details.
            # value_basis`. A box that cannot be placed on a page with a text layer cannot be
            # held against it: an estimate)
            if usable:
                text = self._text_in(box)
                if any(figure_details.missing_from_text(t, text) for t in figure.tables):
                    figure.data_basis = "estimated"
            elif self.piece.request.text_layer_lines > 0:
                figure.data_basis = "estimated"
        elif (
            figure.data_table is not None
            and "estimated" not in content.bases
            and usable
            and all(
                figure_details.missing_from_text(t, self._text_in(box)) == [] for t in figure.tables
            )
        ):  # (the model did not say, and the figure's own text has every number)
            figure.data_basis = "printed"
        # (a part the figure does not keep: its labels go with its words; a decoration writes
        # no summary, long description, facts or data table: `figure_details.has_details`)
        for kept, read in (
            (not figure.decorative, content.summary_read),
            (not figure.decorative and figure.long_description is not None, content.long_read),
            (not figure.decorative and bool(figure.facts), content.facts_read),
            (not figure.decorative and figure.data_table is not None, content.data_read),
        ):
            if not kept:
                self._drop(read)
        alt = figure.alt
        illegible = image_page.count_illegible(alt)
        self.builder.illegible += illegible
        role = attrs.get("data-role", "")
        enough = figure.enough
        element = Element(
            id=element_id,
            kind=Kind.FIGURE,
            page=self.builder.page,
            bbox=box,
            order=0,
            caption=caption,
            caption_marked=content.caption_marked,
            notes=[Note(at=0, text=t, kind=k) for k, t in held],  # ty: ignore[invalid-argument-type]
            doubts=doubts,
            reasons=[image_page.IMAGE_PAGE_REASON],
            image_confidence="high",
            medium=attrs.get("data-medium") or ctx.medium,  # ty: ignore[invalid-argument-type]
            source_hint=hint,
        )
        for kind, _ in held:
            self._counted(kind, "figure")
        self.builder.add(element)
        for equation in content.caption_equations:
            self.builder.add(equation.model_copy(update={"medium": element.medium}))
        checks = check_alt(
            "" if figure.decorative else alt, decorative=figure.decorative, caption=caption
        )
        tier, required = image_page._tier_checks(Kind.FIGURE, illegible)
        if look is not None:
            self.counts[f"figure_close_up_{look.outcome}"] += 1
            figure.crop = CropRead(
                outcome=look.outcome, dpi=look.dpi, width=look.width, height=look.height
            )
        # (what a picture of writing says is its text: what the first look could not read in it is
        # a note only where the close-up read more of it, or marks what it could not read either)
        if usable and (role not in figure_step.WRITING_ROLES or _reads_more(figure)):
            self.pictures.append((element_id, box))
        fix = Fix(
            element_id=element_id,
            kind=Kind.FIGURE,
            status=Status.ACCEPTED,
            confidence=image_page.CONFIDENCE_VALUE["high"],
            figure=figure,
            checks=[*checks, *tier],
            calls=look.calls if look is not None else [],
            review="optional",
        )
        if not enough:
            _not_enough(fix)
        few_words = look is not None and look.outcome == "not_needed"  # (its summary says them)
        if not lifted and not few_words and figure_step.picture_writing_untranscribed(fix):
            self.writing.append((fix, box, usable))  # (a decision once the page is built)
        if has_errors(checks) or (not alt and not figure.decorative) or required:
            fix.status = Status.NEEDS_REVIEW
            fix.review = "required"
        triage.ask_if_checked(fix)
        if fix.review != "required" and fix.status is Status.ACCEPTED:
            fix.review = "optional"
        self.builder.fixes[element_id] = fix
        if not figure.decorative:
            self._first_reading_stands(look, fix)
        self.counts["figures"] += 1
        if not enough:
            self.counts["figures_not_enough"] += 1
        if attrs.get("data-needs"):
            self.counts["figures_with_needs"] += 1
        if role == "decoration":
            self.counts["figures_decoration"] += 1
        if element.medium:
            self.counts["handwritten_blocks"] += 1

    def _lines(self, node: Node, held: list[tuple[str, str]]) -> str:
        """A description's words, a paragraph or a list item to a line, its maths kept as
        maths: an item starts with its printed label, else a bulleted one with "• " and a
        numbered one with "1. ", so the structure is stored with the words (`figure_details`);
        its notes onto `held`. The description's own printed label starts its words; a list's
        is a line before its items. Everything keeps its order, and the items of a list in an
        item follow that item, two spaces deeper."""
        lines: list[str] = []
        loose: list[str] = [self._lead(node)]

        def close() -> None:
            if text := image_page._clean_literal("".join(loose)):
                lines.append(text)
            loose.clear()

        for child in node.children:
            if isinstance(child, Node) and child.tag in {"ul", "ol"}:
                close()
                lines.extend(self._list_lines(child, held))
            elif isinstance(child, Node) and child.tag == "pre":
                close()
                printed = self.plain(child, held, maths=True).splitlines()
                lines.extend(image_page._clean_literal(line) for line in printed)
            elif isinstance(child, Node) and child.tag in {"p", "div"} and not _is_note(child):
                close()
                lines.append(self._lines(child, held))
            else:
                loose.append(self.plain(child, held, maths=True))
        close()
        return "\n".join(p for p in lines if p)

    def _list_lines(self, node: Node, held: list[tuple[str, str]]) -> list[str]:
        items: list[tuple[Node, str, list[str]]] = []
        for li in (c for c in node.children if isinstance(c, Node)):
            if li.tag in {"ul", "ol"}:  # (a list in a list, in no item)
                items.append((li, "", self._list_lines(li, held)))
                continue
            inner = [c for c in li.children if isinstance(c, Node) and c.tag in {"ul", "ol"}]
            words = "".join(
                self.plain(c, held, maths=True)
                for c in li.children
                if not any(c is one for one in inner)
            )
            below = [line for one in inner for line in self._list_lines(one, held)]
            if image_page._clean_literal(words):  # (else they stand in the item's place)
                below = [figure_details.nested(line) for line in below]
            items.append((li, image_page._clean_literal(words), below))
        items = [item for item in items if item[1] or item[2]]
        lines = [label] if items and (label := self._label(node)) else []
        numbered = node.tag == "ol" and len(items) > 1
        for n, (li, words, below) in enumerate(items, start=1):
            if words:
                if label := self._label(li, field=True):
                    lines.append(f"{label} {words}")
                else:
                    mark = f"{n}. " if numbered else figure_details.LIST_MARK
                    lines.append(f"{mark}{words}")
            lines.extend(below)
        return lines


def _parts_of_figure(node: Node) -> Iterator[Node | str]:
    """The parts of a figure in order, a table of values out of the description it was written
    in: the words before and after it are parts of their own."""
    for child in node.children:
        if not (isinstance(child, Node) and child.tag == "div" and "long" in child.classes):
            yield child
            continue
        at = [i for i, c in enumerate(child.children) if isinstance(c, Node) and c.tag == "table"]
        if not at:
            yield child
            continue
        for start, stop in pairwise([-1, *at, len(child.children)]):
            if words := child.children[start + 1 : stop]:
                yield replace(child, attrs={}, children=words)
            if stop < len(child.children):
                yield child.children[stop]


def _without(node: Node, skip: Collection[int]) -> Node:
    """`node` without the parts of it whose `id` is in `skip`, in it or in its description."""
    if not skip:
        return node
    kept = [
        _without(c, skip) if isinstance(c, Node) and c.tag == "div" else c
        for c in node.children
        if id(c) not in skip
    ]
    return replace(node, children=kept)


def _cited_as(node: Node, src: str | None) -> Node:
    """`node` with each block in it that does not say where it is printed citing `src`."""
    if not src:
        return node
    kept: list[Node | str] = []
    for child in node.children:
        if isinstance(child, Node) and not _has_label(child):
            inside = _cited_as(child, src) if child.tag == "div" else child
            child = replace(inside, attrs={"data-src": src, **child.attrs})
        kept.append(child)
    return replace(node, children=kept)


def _as_paragraph(item: Node) -> Node:
    """`item` with the words it starts with in a paragraph, its blocks citing the lines it does."""
    at = next(
        (i for i, c in enumerate(item.children) if isinstance(c, Node) and c.tag not in INLINE),
        len(item.children),
    )
    words = item.children[:at]
    if any(isinstance(c, Node) or c.strip() for c in words):
        words = [Node("p", {}, children=words)]
    return _cited_as(
        replace(item, children=[*words, *item.children[at:]]), item.attrs.get("data-src")
    )


def _item_split(node: Node) -> tuple[Node, list[Node | str], list[Node | str]]:
    """What a list item or a definition starts with, and what stands in it after that: the node
    its own words are written in (itself, or the paragraph it starts with), those words, and the
    blocks. The words end at the first block, or at the first maths on its own line, which is a
    block too; when that maths is all the item says it stays its words, so the item has some."""
    children = list(node.children)
    while children and isinstance(children[0], str) and not children[0].strip():
        children.pop(0)
    lead = children[0] if children else None
    if (
        isinstance(lead, Node)
        and lead.tag == "p"
        and "tn" not in lead.classes
        and not (_has_label(lead) and _starts_with_display(lead.children))  # (its number)
    ):
        first, words, rest = lead, list(lead.children), children[1:]
    else:
        stop = next(
            (i for i, c in enumerate(children) if isinstance(c, Node) and c.tag not in INLINE),
            len(children),
        )
        first, words, rest = node, children[:stop], children[stop:]
    for i, child in enumerate(words):
        found = next(iter(formulas(child, inline=False)), None) if isinstance(child, str) else None
        if found is None:
            continue
        assert isinstance(child, str)
        before, tail = [*words[:i], child[: found.start]], [child[found.start :], *words[i + 1 :]]
        beside = [*before, child[found.end :], *words[i + 1 :]]
        alone = not any(isinstance(c, Node) or c.strip() for c in beside)
        if alone and not any(isinstance(c, Node) or c.strip() for c in rest):
            break
        attrs = {k: v for k, v in first.attrs.items() if k == "data-src"}
        # ("x": the item's marker is printed before its words)
        attrs[_ITEM] = f"x {_said(before)}{_HERE}{_said(rest) if first is node else ''}"
        return first, before, [Node("p", attrs, children=tail), *rest]
    return first, words, rest


def _said(children: Sequence[Node | str]) -> str:
    """The words of a block with a marker for each formula, as `printed_places` reads them. A
    printed label, or the place of an item's marker, is a letter: no word of the block."""
    out: list[str] = []
    for child in children:
        if isinstance(child, str):
            at = 0
            for found in formulas(child):
                out += [child[at : found.start], _FORMULA]
                at = found.end
            out.append(child[at:])
        else:
            label = "x " if child.tag == "li" or "data-label" in child.attrs else ""
            out.append(f" {label}{_said(child.children)} ")
    return "".join(out)


def _starts_with_display(children: Sequence[Node | str]) -> bool:
    text = next((c for c in children if isinstance(c, Node) or c.strip()), "")
    return isinstance(text, str) and text.lstrip().startswith("\\[")


def _bare(node: Node | str) -> bool:
    """An empty `span` or a `br`: words of no kind (a printed label may stand on one)."""
    return (
        isinstance(node, Node)
        and node.tag in {"span", "br"}
        and not (node.children or node.classes)
    )


def _has_label(node: Node | str) -> bool:
    """Does `node` carry a printed label with words (an empty one is no label to read or
    lose)?"""
    return isinstance(node, Node) and bool(
        image_page._clean_literal(node.attrs.get("data-label", ""))
    )


def _labelled_nodes(nodes: Sequence[Node | str]) -> Iterator[Node]:
    """Every node under `nodes` that carries a printed label."""
    for node in nodes:
        if isinstance(node, Node):
            if _has_label(node):
                yield node
            yield from _labelled_nodes(node.children)


def _replaced_labels(first: Node, fresh: Node | None) -> list[Node]:
    """The printed labels of the reader's figure (`first`) set against the figure that replaced
    it (`fresh`), by their words: the nodes of `first` that `fresh` does not carry."""
    waiting: dict[str, list[Node]] = {}
    for node in _labelled_nodes([first]):
        waiting.setdefault(image_page._clean_literal(node.attrs["data-label"]), []).append(node)
    for node in _labelled_nodes([fresh] if fresh is not None else []):
        same = waiting.get(image_page._clean_literal(node.attrs["data-label"]))
        if same:
            same.pop(0)
    return [n for nodes in waiting.values() for n in nodes]


def _apart(before: str, formula: str, after: str) -> str:
    """A formula among flat words, parted from a word or another formula it touches, not from
    the comma or the bracket beside it."""
    touches = not before or before[-1].isalnum() or before.endswith(("\\)", "\u27e7", _MARK))
    return f"{' ' if touches else ''}{formula}{' ' if after[:1].isalnum() else ''}"


def _line_ends(children: Sequence[Node | str]) -> list[Node | str]:
    """The words of code with a `br` for each line end."""
    out: list[Node | str] = []
    for child in children:
        if isinstance(child, Node):
            out.append(replace(child, children=_line_ends(child.children)))
            continue
        for n, line in enumerate(child.strip("\n").split("\n")):
            out += [Node("br"), line] if n else [line]
    return out


def _is_note(node: Node) -> bool:
    return node.tag in {"span", "p"} and "tn" in node.classes


def _has_words(node: Node | str) -> bool:
    """Are there words under `node` that are no note's?"""
    if isinstance(node, str):
        return bool(node.strip())
    return not _is_note(node) and any(_has_words(c) for c in node.children)


def count_notes(nodes: Sequence[Node | str]) -> int:
    """The notes with words in an answer: a note inside a note is one (the build's
    `notes_found`, which what it placed is checked against)."""
    found = 0
    for node in nodes:
        if isinstance(node, str):
            continue
        if _is_note(node):
            found += bool(image_page._clean_literal(node.text()))
        else:
            found += count_notes(node.children)
    return found


def count_placed(elements: Sequence[Element], fixes: dict[str, Fix]) -> int:
    """The notes the built blocks hold: on elements, and on the cells of their tables."""
    cells = sum(
        len(c.notes) for f in fixes.values() if f.table is not None for c in f.table.grid.cells
    )
    return cells + sum(len(e.notes) for e in elements)


@dataclass
class _CellMarks:
    """What a cell holds besides its words: its notes, runs and footnote marks (offsets into its
    text), and where the marks after its maths start (`TableCell.marks_at`)."""

    notes: list[Note]
    runs: list[Run]
    refs: list[tuple[int, int, str]] = field(default_factory=list)
    at: int | None = None
    parts: list[CellPart] = field(default_factory=list)  # (`TableCell.parts`)
    doubts: list[ReaderDoubt] = field(default_factory=list)  # (the table's, read in this cell)


def _runs_to(runs: Sequence[Run], length: int) -> list[Run]:
    """The runs of words whose end was cut to `length`: a space at the end of a run goes with it."""
    cut = [r.model_copy(update={"end": min(r.end, length)}) for r in runs]
    return [r for r in cut if r.end > r.start]


def _cell_words(text: str, pieces: Sequence[str], marks: _CellMarks) -> tuple[str, _CellMarks]:
    """A cell's words with `pieces` in place of the formulas in them (a marker for each), their
    spaces single; its marks move with the words."""
    words = ""
    moved: list[int] = []  # (where each character of `text` went)
    last = 0
    for found, piece in zip([*_MARKER.finditer(text), None], [*pieces, ""], strict=True):
        for ch in text[last : found.start() if found else len(text)]:
            moved.append(len(words))
            words += "" if ch.isspace() and (not words or words[-1].isspace()) else ch
        if found:
            moved += [len(words)] * len(found[0])
            words += piece
            last = found.end()
    words = words.rstrip()
    moved = [min(at, len(words)) for at in (*moved, len(words))]
    runs = [
        r.model_copy(update={"start": moved[r.start], "end": moved[r.end]})
        for r in marks.runs
        if moved[r.start] < moved[r.end]
    ]
    return words, _CellMarks(
        [n.model_copy(update={"at": moved[n.at]}) for n in marks.notes],
        runs,
        [(moved[a], moved[b], key) for a, b, key in marks.refs],
        None if marks.at is None else moved[marks.at],
        marks.parts,
    )


def _cell_parts(text: str, maths: Sequence[str], runs: Sequence[Run]) -> list[CellPart]:
    r"""A cell of words and maths (a marker in `text` for each formula) as LaTeX: its words in
    `\text{}`, a kept line end as one, in the parts its marks cut it into (one, with no marks)."""
    marking = [r for r in runs if r.kind in CELL_PART_MARKS]
    ends = {i for r in runs if r.kind == "break" for i in range(r.start, r.end)}
    line = "".join("\n" if i in ends else c for i, c in enumerate(text))
    held = {
        m.start(): (m.end(), latex) for m, latex in zip(_MARKER.finditer(text), maths, strict=True)
    }
    edges = {0, len(text), *(x for start, (end, _) in held.items() for x in (start, end))}
    edges |= {min(x, len(text)) for r in marking for x in (r.start, r.end)}
    parts: list[CellPart] = []
    worded = False  # (the piece before is words)
    for at, end in pairwise(sorted(edges)):
        words, rest = text[at:end], text[end:].strip()
        beside = worded or (rest and end not in held)
        worded = at not in held and bool(words.strip())
        if at in held:
            piece = held[at][1]
        elif worded:
            before = " " if words[0].isspace() and parts else ""
            after = " " if words[-1].isspace() else ""
            piece = words_latex(f"{before}{_lines(line[at:end])}{after}")
        elif not parts or not rest:
            continue
        elif "\n" in line[at:end]:
            piece = "\\text{\n}"
        elif beside:  # (a space the edge of a mark cut from the words it belongs to)
            piece = "\\text{ }"
        else:
            piece = "\\quad" if _GAP in words else "\\ "
        marks = [
            kind
            for kind in CELL_PART_MARKS
            if any(r.kind == kind and r.start <= at and end <= r.end for r in marking)
        ]
        if parts and parts[-1].marks == marks:
            parts[-1].latex += f" {piece}"
        else:
            parts.append(CellPart(latex=piece, marks=marks))
    return parts


@dataclass
class _TablePart:
    """The rows of a table that stand under one set of column headers, and what their cells hold
    besides their words, by (row, column)."""

    rows: list[image_page.Row]
    marks: dict[tuple[int, int], _CellMarks]


def _parts_of_table(
    rows: Sequence[image_page.Row],
    heads: Collection[int],
    marks: Mapping[tuple[int, int], _CellMarks],
) -> list[_TablePart]:
    """A table's rows (each `th` marked "row") with its column headers marked "col", cut where a
    new set of column headers starts: under one caption, the rows below stand under the headers
    nearest above them.

    Column headers are the first row, the rows of a `thead` (`heads`), and each other row of two
    or more filled cells, all headers, that shows it names the columns, when data follows:

    - right below column headers: its first column is empty, or held by a header above, or it
      stands under a header of several columns, or gives the units in brackets ("(s), (m/s)");
    - below data (a new set): its first cell is the first header again. No cell above reaches into
      it.

    Without that a row all in headers is a row set in bold ("Best for, files, video"). One
    heading alone in its row is a section's: right above a new set it goes with it."""

    def filled(at: int) -> list[image_page.Cell]:
        return [c for c in rows[at].cells if c.text.strip() or c.latex.strip()]

    def has_data(first: int, end: int) -> bool:
        return any(c.header == "none" for at in range(first, end) for c in filled(at))

    def named(at: int) -> bool:
        cells = filled(at)
        return len(cells) > 1 and all(c.header != "none" for c in cells)

    def reached(at: int) -> bool:
        return any(up + c.row_span > at for up in range(at) for c in rows[up].cells)

    def first(at: int) -> str:
        cell = rows[at].cells[0]
        return " ".join((cell.text or cell.latex).split()).casefold()

    def held(at: int) -> bool:  # (its first column, by a cell above)
        return any(up + rows[up].cells[0].row_span > at for up in range(at))

    def names_more(at: int) -> bool:  # (right below column headers)
        grouped = any(c.col_span > 1 for c in filled(at - 1))
        units = all((c.text or c.latex).strip()[:1] in {"(", "["} for c in filled(at))
        return named(at) and (not first(at) or held(at) or grouped or units)

    def names_again(at: int) -> bool:  # (below data)
        return named(at) and first(at) in {first(up) for up in columns if up >= starts[-1]}

    starts: list[int] = [0] if rows else []
    columns: set[int] = set()
    for at in range(len(rows)):
        head = at in heads and any(c.header != "none" for c in filled(at))
        below = at - 1 in columns and all(c.header != "none" for c in filled(at - 1))
        if at == 0 or (below and (head or (names_more(at) and has_data(at + 1, len(rows))))):
            columns.add(at)
        elif (
            (head or names_again(at))
            and has_data(starts[-1], at)
            and has_data(at + 1, len(rows))
            and not reached(at)
        ):
            title = filled(at - 1)
            own = len(title) == 1 and title[0].header != "none" and has_data(starts[-1], at - 1)
            columns.update({at, at - 1} if own else {at})
            starts.append(at - 1 if own else at)
        elif head:
            columns.add(at)
    made = [
        image_page.Row(
            cells=[
                replace(c, header="col") if at in columns and c.header != "none" else c
                for c in row.cells
            ]
        )
        for at, row in enumerate(rows)
    ]
    return [
        _TablePart(
            made[first:end],
            {(row - first, col): m for (row, col), m in marks.items() if first <= row < end},
        )
        for first, end in pairwise([*starts, len(rows)])
    ]


@dataclass
class _FigureContent:
    caption: str | None = None
    caption_marked: str | None = None  # with a marker for each formula (`caption_equations`)
    caption_equations: list[Element] = field(default_factory=list)
    caption_doubts: list[ReaderDoubt] = field(default_factory=list)
    summary: str = ""
    long_text: str | None = None
    facts: list[Fact] = field(default_factory=list)
    tables: list[TableGrid] = field(default_factory=list)  # its values
    bases: list[str | None] = field(default_factory=list)  # the model's word on each, if given
    # (the labels read in the summary, the long description and the facts: `_Walker._part`)
    summary_read: set[int] = field(default_factory=set)
    long_read: set[int] = field(default_factory=set)
    facts_read: set[int] = field(default_factory=set)
    data_read: set[int] = field(default_factory=set)  # (the tables' labels)


@dataclass
class _Ctx:
    medium: str | None = None
    level: int = 0
    role: str | None = None
    lang: str | None = None  # the passage's language, as the reader wrote it (`_language_of`)
    footnote: bool = False  # the words of a printed footnote

    def of(self, node: Node) -> _Ctx:
        """What holds for the words in `node`: its own marks, else those around it."""
        return replace(
            self,
            medium=node.attrs.get("data-medium") or self.medium,
            lang=_language_of(node) or self.lang,
            footnote=self.footnote or "footnote" in node.classes,
        )


def _language_of(node: Node) -> str | None:
    """The language the reader wrote on the block, or on the one element that is all it holds."""
    if tag := language.document_tag(node.attrs.get("lang", "")):
        return tag
    inside = [c for c in node.children if isinstance(c, Node) or c.strip()]
    only = inside[0] if len(inside) == 1 else None
    return _language_of(only) if isinstance(only, Node) and only.tag in INLINE else None


def _printed_in(node: Node) -> bool:
    """Is anything printed in this blank or box? (Its own name or line, or a tick, is not.)"""
    words = re.sub(r"[\s_.\u2026()\[\]\u2013\u2014-]", "", _source_text(node)).casefold()
    if "blank" in node.classes:
        return words not in {"", "blank"}
    return any(map(str.isalnum, words)) and words not in {"checkbox", "x"}


def _source_text(node: Node) -> str:
    words = "".join(c if isinstance(c, str) else _source_text(c) for c in node.children)
    return f"\n{words}\n" if node.tag in _BLOCK_LEVEL else words


def _note_key(mark: str) -> str:
    """A footnote's mark as it is matched: "[1]", "1." and "1" are one, and so are the ways to
    write an asterisk or a dagger."""
    for name, sign in ((r"\ddagger", "‡"), (r"\dagger", "†"), (r"\ast", "*"), ("\u2217", "*")):
        mark = mark.replace(name, sign)
    return re.sub(r"[\s()\[\]{}.:^\\]", "", mark)


# The marks that pick one of several printed choices, the one that says more first (a question all
# in bold may have its answer highlighted).
_PICKS = ("highlight", "strong")


def _pick_options(elements: list[Element], start: int, level: int) -> None:
    """The answer choices of one list (its items from `start` on): those that are bold or
    highlighted whole, where others are not, are picked (`Run.picked`)."""
    items = [
        at
        for at in range(start, len(elements))
        if elements[at].kind is Kind.LIST_ITEM and elements[at].list_level == level
    ]
    for kind in _PICKS:
        whole = {
            at: run
            for at in items
            for run in elements[at].runs
            if run.kind == kind and (run.start, run.end) == (0, len(elements[at].text or ""))
        }
        if 0 < len(whole) < len(items):
            for at, run in whole.items():
                elements[at] = elements[at].model_copy(
                    update={"runs": _with_pick(elements[at].runs, run)}
                )
            return


def _with_pick(runs: Sequence[Run], picked: Run) -> list[Run]:
    return [r.model_copy(update={"picked": True}) if r is picked else r for r in runs]


def _pick_repeated(elements: list[Element], fixes: Mapping[str, Fix]) -> None:
    """Choices that only the page shows to be choices (`Run.picked`): the bold or highlighted
    part is picked

    - where the same words, no sentence, stand on two lines of the page, or in two cells of a
      column, with another part of them set so ("Hit **Miss**" under "**Hit** Miss");
    - of a row divided by slashes ("increase / **no change** / decrease") that stands after a
      question, or that comes again on the page with another part set so. Three or more may have
      a statement of their own before them ("The rate will increase / **decrease** / stay"), and
      come again after another one.

    A title, a pair of words and a path have slashes too ("**hablar** / to speak"), and the
    header of a column says what the column holds: nothing is picked in them."""
    # (the words, by where they can be compared: (where, words) -> what is picked, who has it)
    found: dict[tuple[object, str], list[tuple[int, int, Element | TableCell, Run]]] = {}
    rows: dict[tuple[str, ...], list[tuple[object, bool, Element | TableCell, Run]]] = {}

    def read(where: object, text: str, runs: Sequence[Run], holder: Element | TableCell) -> None:
        for options, which, asked, run in _picked_of_rows(text, runs):
            rows.setdefault(options, []).append((which, asked, holder, run))
        if text.rstrip().endswith((".", "!", "?")):
            return
        for kind in _PICKS:
            if mine := [r for r in runs if r.kind == kind and r.start < len(text)]:
                run = mine[0]
                size = [len("".join(text[a:b].split())) for a, b in ((0, run.start), (0, run.end))]
                rest = f"{text[: run.start]}{text[run.end :]}"
                if len(mine) == 1 and any(c.isalnum() for c in rest):
                    key = (where, " ".join(text.split()).casefold())
                    found.setdefault(key, []).append((size[0], size[1], holder, run))
                return

    for element in elements:
        if element.kind in (Kind.PARAGRAPH, Kind.LIST_ITEM) and not element.preformatted:
            read("text", element.text or "", element.runs, element)
        fix = fixes.get(element.id)
        tables = [fix.table.grid] if fix is not None and fix.table is not None else []
        tables += fix.figure.tables if fix is not None and fix.figure is not None else []
        for grid in tables:
            for cell in grid.cells:
                if not cell.mathml and cell.header is None:
                    read((id(grid), cell.col), cell.text, cell.runs, cell)
    picks = [
        (holder, run)
        for same in found.values()
        if max(start for start, *_ in same) >= min(end for _, end, *_ in same)
        for _, _, holder, run in same
    ]
    picks += [
        (holder, run)
        for same in rows.values()
        for _, asked, holder, run in same
        if asked or len({which for which, *_ in same}) > 1
    ]
    for holder, run in picks:
        holder.runs = _with_pick(holder.runs, run)


def _picked_of_rows(
    text: str, runs: Sequence[Run]
) -> Iterator[tuple[tuple[str, ...], object, bool, Run]]:
    """The rows divided by slashes in a text of which one part alone is highlighted, or else bold:
    the parts, which one that is and after what statement, whether the row stands after a
    question, and the run."""
    if "/" not in text or not any(r.kind in _PICKS for r in runs):
        return
    words = INLINE_MARKER_RE.sub(lambda m: _FORMULA * len(m[0]), text)
    ends = [(r.start, r.end) for r in runs if r.kind == "break"]
    for (_, first), (last, _) in pairwise([(0, 0), *ends, (len(text), len(text))]):
        near = [r for r in runs if r.kind in _PICKS and r.start < last and first < r.end]
        for row in _divided(words[first:last]) if near else []:
            spans = [(first + a, first + b) for a, b in row]
            for kind in _PICKS:
                on = [
                    (at, r)
                    for at, (a, b) in enumerate(spans)
                    for r in near
                    if r.kind == kind and r.start < b and a < r.end
                ]
                if len(on) != 1:
                    continue
                [(which, run)] = on
                stem = len(spans) > 2  # (its first part may hold the statement too)
                starts = run.start <= spans[which][0] or (stem and which == 0)
                if starts and spans[which][1] <= run.end:
                    options = tuple(" ".join(text[a:b].split()).casefold() for a, b in spans)
                    asked = text[: spans[0][0]].rstrip(" ([").endswith("?")
                    if stem:
                        statement = " ".join(text[first : spans[0][1]].split()).casefold()
                        yield options[1:], (which, statement), asked, run
                    else:
                        yield options, which, asked, run
                    break


# What ends a row of choices divided by slashes, and the slashes: those with space round them, or
# those without where the line has no other.
_ROW_END = re.compile(r"[:;?()\[\]]|\.(?=\s)")
_SLASHES = (re.compile(r"\s+/\s+"), re.compile(r"/"))
_FORMULA = "\ufffc"  # (stands for each character of an inline equation's marker)


def _divided(line: str) -> list[list[tuple[int, int]]]:
    """The rows divided by slashes on a line (each part as offsets). Each part has a letter or a
    formula ("8/10" is a score); one letter or a formula against another with no space between
    may be a fraction ("m/s"), so they are none."""
    rows = []
    edges = [-1, *(m.start() for m in _ROW_END.finditer(line)), len(line)]
    for start, end in ((a + 1, b) for a, b in pairwise(edges)):
        slash = _SLASHES[0] if _SLASHES[0].search(line, start, end) else _SLASHES[1]
        cuts = [(start, start), *(m.span() for m in slash.finditer(line, start, end)), (end, end)]
        row = []
        for (_, a), (b, _) in pairwise(cuts):
            words = line[a:b].rstrip(" .,!")
            row.append((a + len(words) - len(words.lstrip()), a + len(words)))
        letters = [sum(c.isalpha() for c in line[a:b]) for a, b in row]
        formulas = [_FORMULA in line[a:b] for a, b in row]
        spaced = slash is _SLASHES[0]
        if len(row) > 1 and all(
            n + f > 0 if spaced else n > 1 and not f for n, f in zip(letters, formulas, strict=True)
        ):
            rows.append(row)
    return rows


def _link_footnotes(
    elements: list[Element], refs: Sequence[_NoteRef], footnotes: Sequence[tuple[str, str]]
) -> list[Element]:
    """`elements` with a link from each footnote mark (`refs`) to the footnote (`footnotes`: its
    mark, its element's id) that has the same mark: the next one after it, else the last (two
    columns may each have their own "*"). A number with no footnote on the page (a list of
    references elsewhere) is raised text, so it does not read as an amount. "a,b" is two marks
    when the page has a footnote for each."""
    at = {e.id: i for i, e in enumerate(elements)}
    out = list(elements)
    keys = {key for key, _ in footnotes}
    single: list[_NoteRef] = []
    for ref in refs:
        parts = list(re.finditer(r"[^,;]+", ref.key))
        if len(parts) > 1 and ref.key not in keys and all(p[0] in keys for p in parts):
            single += [
                replace(ref, start=ref.start + p.start(), end=ref.start + p.end(), key=p[0])
                for p in parts
            ]
        else:
            single.append(ref)
    for ref in single:
        ids = [i for key, i in footnotes if key == ref.key and i != ref.element_id and i in at]
        if ref.element_id not in at:
            continue
        here = at[ref.element_id]
        if not ids:
            raised = ScriptRun(start=ref.start, end=ref.end, kind="sup")
            if not _RAISED.fullmatch(ref.key):
                continue
            if ref.cell is not None:
                ref.cell.script_runs = [*ref.cell.script_runs, raised]
            else:
                runs = [*out[here].script_runs, raised]
                out[here] = out[here].model_copy(update={"script_runs": runs})
            continue
        target = next((i for i in ids if at[i] > here), ids[-1])
        link = Link(start=ref.start, end=ref.end, kind="internal", target_id=target)
        if ref.cell is not None:
            ref.cell.links = [*ref.cell.links, link]
        else:
            out[here] = out[here].model_copy(update={"links": [*out[here].links, link]})
    return out


@dataclass
class _NoteRef:
    """A footnote's mark in the text: where it stands (offsets into the text of the element, or
    of the table's `cell`) and the mark (`_note_key`)."""

    element_id: str
    start: int
    end: int
    key: str
    cell: TableCell | None = None


def _figure_doubts(
    caption: Sequence[ReaderDoubt], inside: Sequence[ReaderDoubt], writing: bool
) -> list[ReaderDoubt]:
    """A figure's doubts, its caption's first. One about a label `inside` the picture is an aside:
    the description stands, and a reader who says it is not enough asks by itself. The caption,
    and the words of a picture of `writing`, are read as the page's text is."""
    aside = [d if writing else d.model_copy(update={"aside": True}) for d in inside]
    return [*caption, *aside]


def _copy_of(figure: FigureFix) -> str:
    """What a figure of writing says was in the picture."""
    cells = (c.text for t in figure.tables for c in t.cells)
    return " ".join(filter(None, (figure.long_description or figure.alt, *cells)))


def _reads_more(figure: FigureFix) -> bool:
    """Has a figure a line that the reading before its close-up lacked, or a mark for one that
    cannot be read?"""
    if figure.first_reading is None:
        return False
    now, before = _copy_of(figure), _copy_of(figure.first_reading)
    if image_page.count_illegible(now) > image_page.count_illegible(before):
        return True
    a, b = before.split(), now.split()
    steps = difflib.SequenceMatcher(None, a, b, autojunk=False).get_opcodes()
    return any((j2 - j1) - (i2 - i1) >= LINE_WORDS for _, i1, i2, j1, j2 in steps)


def _doubt_check(element: Element, fix: Fix) -> Check:
    """The check for the doubts an element holds: a question when one of them matters
    (`ReaderDoubt.aside`, `reading_alternatives.matters`), else a note."""
    cells = fix.table.grid.cells if fix.table is not None else ()
    latex = fix.equation.latex if fix.equation is not None else None
    said = (element.text, element.caption, element.page_latex, latex, *(c.text for c in cells))
    words = " ".join(filter(None, said))
    asks = any(
        not d.aside and reading_alternatives.matters(d.reading, d.alt, words)
        for d in element.doubts
    )
    code = DOUBT_CODE if asks else DOUBT_NOTED_CODE
    return Check(name=DOUBT_CHECK, passed=False, severity="warning", code=code)


def _put_check(fix: Fix, check: Check) -> bool:
    """One more check on a fix: it asks (`triage.ask_if_checked`), or it is a note, and a fix that
    listed none is an optional item now. Returns whether it made the fix ask."""
    fix.checks = [*fix.checks, check]
    asked = triage.ask_if_checked(fix)
    if fix.review == "none":
        fix.review = "optional"
    return asked


def _not_enough(fix: Fix) -> None:
    """The picture's description may not be enough: said once, for a person to look at."""
    if all(c.code != NOT_ENOUGH_CODE for c in fix.checks):
        check = Check(name=NOT_ENOUGH_CHECK, passed=False, severity="warning", code=NOT_ENOUGH_CODE)
        fix.checks = [*fix.checks, check]


def _picture_around(bbox: BBox, pictures: Sequence[tuple[str, BBox]]) -> str | None:
    """The picture whose box holds the middle of `bbox`."""
    x, y = (bbox[0] + bbox[2]) / 2, (bbox[1] + bbox[3]) / 2
    return next((i for i, (a, b, c, d) in pictures if a <= x <= c and b <= y <= d), None)


# ------------------------------------------------------------------------------- the page


def build_page(
    page: int,
    piece: Piece,
    *,
    box: BBox,
    png: bytes | None,
    model: str | None,
) -> Built | None:
    """The page the answer makes, or None when nothing on it was usable. `png` is the page's
    picture the first request sent (it trims the boxes to the ink)."""
    try:
        ink = image_page.Ink(png) if png else None
    except Exception:  # an unreadable picture only costs the trimming
        ink = None
    builder = _Builder(page, box, ink, model=model)
    builder.elements.append(image_page._original_figure(builder).model_copy(update={"order": 0}))
    counts: Counter[str] = Counter()
    walker = _Walker(builder, piece, counts)
    piece.answer.nodes = page_reader_numbered.numbered(piece.answer.nodes)
    walker.blocks(piece.answer.nodes, _Ctx())
    dropped = piece.answer.dropped
    counts["attrs_dropped"] += sum(n for name, n in dropped.items() if not name.startswith("tag:"))
    for name, n in dropped.items():  # ("attr:x" as "dropped_attr_x"): only the
        # vocabulary's own words are named, the model's own are "other" (they may be words
        # of the page)
        kind, _, word = name.partition(":")
        if kind != "tag":
            known = word in VOCABULARY.attributes or word in VOCABULARY.classes
            counts[f"dropped_{kind}_{word if known else 'other'}"] += n
    # (a close-up's figure stands in the answer where the reader's stood: its labels are
    # the page's)
    hosts = {id(n) for n in _labelled_nodes(piece.answer.nodes)}
    read = walker.labels_text | walker.labels_field
    counts["labels_as_text"] += len((hosts & walker.labels_text) - walker.labels_field)
    counts["labels_lost"] += len(hosts - read)
    for look in piece.looks.values():  # (a label of the reader's figure that the
        # close-up's does not print is lost with it, and one the close-up's loses)
        if look.first is not None:
            counts["labels_lost"] += len(_replaced_labels(look.first, look.fresh))
    if tags := sum(n for name, n in dropped.items() if name.startswith("tag:")):
        counts["tags_dropped"] += tags
    # (the tags of a figure the close-up replaced count as the tags of the page's)
    unwrapped = piece.answer.unwrapped + sum(
        (look.unwrapped for look in piece.looks.values() if look.fresh is not None),
        Counter[str](),
    )
    counts["tags_unwrapped"] += sum(unwrapped.values())
    for tag, number in unwrapped.items():
        counts[f"unwrapped_{tag}"] += number
    # (words of the answer no wrapper read, and a report that could not be read: what the
    # reader said it could not read is lost with it; both get the omitted-words note)
    if piece.answer.outside_chars:
        counts["outside_chars"] += piece.answer.outside_chars
    if piece.answer.report_unreadable:
        counts["report_unreadable"] += piece.answer.report_unreadable
    counts["page_label"] += bool(piece.answer.report.page_label)
    counts["too_dense"] += len(piece.answer.report.too_dense)
    counts["reviewer_notes"] += len(piece.answer.report.reviewer_notes)
    counts["notes_found"] += count_notes(piece.answer.nodes)
    for entry in piece.answer.report.unreadable:
        counts["unreadable"] += 1
        units = place(entry.get("where"), piece, box)
        bbox, _ = builder.bbox_units(units)
        picture = _picture_around(bbox, walker.pictures) if units is not None else None
        if picture is not None:  # (writing in a picture: its description stands for it)
            if all(c.code != UNREAD_CODE for c in builder.fixes[picture].checks):
                unread = Check(
                    name=UNREAD_CHECK, passed=False, severity="warning", code=UNREAD_CODE
                )
                _put_check(builder.fixes[picture], unread)
            counts["unreadable_in_picture"] += 1
            continue
        image_page.add_omitted_region(builder, bbox)
    walker.place_leading()
    ask_for_lost_writing(builder.elements, builder.fixes, builder.unplaced, walker.writing)
    note_first_readings(walker.first_readings)
    counts["doubts_raised"] = raise_doubts(builder.elements, builder.fixes)
    counts["notes_placed"] = count_placed(builder.elements, builder.fixes)
    counts["notes_lost"] = abs(counts["notes_found"] - counts["notes_placed"])
    counts["footnotes"] = len(walker.footnotes)
    builder.elements = _link_footnotes(builder.elements, walker.note_refs, walker.footnotes)
    _pick_repeated(builder.elements, builder.fixes)
    builder.elements = [e.model_copy(update={"order": i}) for i, e in enumerate(builder.elements)]
    by_kind: Counter[str] = Counter()
    for element in builder.elements:
        if (
            image_page.is_original(element)
            or image_page.IMAGE_PAGE_OMISSION_REASON in element.reasons
            or element.display == "inline"
        ):
            continue
        by_kind[element.kind.value] += 1
    blocks = sum(by_kind.values())
    if blocks == 0 and not _says_empty(piece, ink, box):
        return None
    required = sum(1 for f in builder.fixes.values() if triage.tier_for(f) == "required")
    optional = sum(1 for f in builder.fixes.values() if f.review == "optional")
    record = ImagePageRecord(
        page=page,
        outcome="converted",
        blocks=blocks,
        by_kind=dict(sorted(by_kind.items())),
        illegible=builder.illegible,
        omitted=builder.omitted,
        required=required,
        optional=optional,
        route="page_reader",
        reader=dict(sorted(counts.items())),
    )
    built = Built(page, builder.elements, builder.fixes, record)
    built.reader_report = report_of(piece)
    built.footnotes = [element_id for _, element_id in walker.footnotes]
    built.labelled = frozenset(walker.labelled)
    return built


# The words that must stand inside a figure's box, in elements of the page whose own boxes were
# placed, for them to hold the writing of a picture the reader kept as a figure: three lines of
# a page or so. A scan's own word count is unknown (nothing in the file says what a picture
# holds), so the floor is on what is written out: a title or a caption of one line is not the
# writing of a picture of writing or of a table, and the reader that wrote the picture's text out
# as paragraphs of the page wrote more than that.
HELD_WRITING_MIN_WORDS = 30


def note_first_readings(fixes: Sequence[Fix]) -> None:
    """One note for the figures of a page whose close-up gave nothing (`fixes`): on the figure, or
    on the first of several, for all of them."""
    if fixes:
        name = "figure.close_up" if len(fixes) == 1 else "page_reader.close_ups"
        check = Check(name=name, passed=False, severity="warning", code=FIRST_READING_CODE)
        _put_check(fixes[0], check)


def ask_for_lost_writing(
    elements: Sequence[Element],
    fixes: dict[str, Fix],
    unplaced: set[str],
    writing: Sequence[tuple[Fix, BBox, bool]],
) -> int:
    """A picture of writing or of a table that the reader kept as a described figure holds
    content the file may lack, and a person is asked (`picture_writing_lost`) when it has no copy
    kept: the figure has no long text and no shown table (`figure_details.copy_kept`), and the
    page's elements whose own boxes were placed (an element in
    `unplaced`, or an equation with no box, carries the whole page's box and is nowhere in
    particular) do not write it out, that is hold fewer than `HELD_WRITING_MIN_WORDS` words
    inside the figure's box (an element counts when its whole box lies in the figure's, so a
    neighbour's words that only reach into it do not). Where they hold that many, the reader
    wrote out what it read of the picture beside it, and the figure keeps the optional notice
    instead. A figure whose own box could not be placed is judged without that test. Returns the
    decisions made."""
    asked = 0
    for fix, box, usable in writing:
        figure = fix.figure
        if figure is None or figure_details.paragraphs(figure.long_description):
            continue
        if usable and (
            sum(
                _words_held(e, fixes)
                for e in elements
                if e.id != fix.element_id
                and e.id not in unplaced
                and image_page.NO_BOX_REASON not in e.reasons
                and e.kind is not Kind.FIGURE
                and e.display != "inline"
                and image_page.IMAGE_PAGE_OMISSION_REASON not in e.reasons
                and _within(e.bbox, box)
            )
            >= HELD_WRITING_MIN_WORDS
        ):
            continue
        fix.checks = [
            *fix.checks,
            Check(
                name="figure.transcription",
                passed=False,
                severity="warning",
                code="picture_writing_lost",
            ),
        ]
        asked += triage.ask_if_checked(fix)
    return asked


def _words_held(element: Element, fixes: dict[str, Fix]) -> int:
    """The words an element of the page writes out: its text, or for a table the words of the
    cells of its grid (a table the reader placed has no text of its own, its grid is on its
    fix)."""
    fix = fixes.get(element.id)
    if element.kind is Kind.TABLE and fix is not None and fix.table is not None:
        return sum(len((c.text or c.latex or "").split()) for c in fix.table.grid.cells)
    return len((element.text or "").split())


def _within(inner: BBox, box: BBox) -> bool:
    """The whole of `inner` lies inside `box`."""
    return box[0] <= inner[0] and box[1] <= inner[1] and inner[2] <= box[2] and inner[3] <= box[3]


def raise_doubts(elements: list[Element], fixes: dict[str, Fix]) -> int:
    """Every element that holds a doubt of the reader (`Element.doubts`) asks for the decision
    (`reader_doubt`) or, where no doubt of it matters, has a note (`_doubt_check`): on its own
    fix, or, where it has none yet (a heading, a display
    equation), by `DOUBT_REASON` for `add_doubt_checks` to make once the steps have made it.
    Returns the doubts the elements hold: with the build's count of doubts written, all of
    them are raised or none is lost."""
    raised = 0
    for i, element in enumerate(elements):
        if not element.doubts:
            continue
        raised += len(element.doubts)
        fix = fixes.get(element.id)
        if fix is None:
            if DOUBT_REASON not in element.reasons:
                elements[i] = element.model_copy(
                    update={"reasons": [*element.reasons, DOUBT_REASON]}
                )
            continue
        if all(c.name != DOUBT_CHECK for c in fix.checks):
            _put_check(fix, _doubt_check(element, fix))
    return raised


def _put_omitted_note(fix: Fix) -> None:
    """The omitted-words note on `fix`, once. A fix that lists no card (a clean inline or display
    equation is tier "none") is raised to optional so the note shows; a failed fix holds its card
    as at build and takes the note all the same."""
    if not any(c.name == OMITTED_WORDS_CHECK for c in fix.checks):
        check = Check(
            name=OMITTED_WORDS_CHECK, passed=False, severity="warning", code=OMITTED_WORDS_CODE
        )
        _put_check(fix, check)


def add_omitted_words_notes(built: Mapping[int, Built]) -> dict[int, Counter[str]]:
    """One optional-tier note for each page whose answer's words the build could not all place
    (`WORDS_LOST`): a printed label it lost (`labels_lost`: a label that was handwritten, in a
    picture, a list's marker, or on a page with no text layer), words outside the answer's
    wrappers (`outside_chars`), words in a part of the answer that has no place in the page
    (`words_unplaced`), or a report that could not be read, with what the reader said it could
    not read in it (`report_unreadable`); reader-on only. What was lost has no
    element of the page that maps to it exactly, so the decision is the page's. It sits on the
    page's first paragraph or
    list item that has a fix at build; a page with none of those has it on its first fixed
    element of any kind (a table, a figure); a page whose blocks are headings and display
    equations (their fixes are made by later steps) carries `OMITTED_WORDS_REASON` on its first
    such block for `add_omitted_words_checks`. Returns, by page, the counts for its record:
    "omitted_note_placed", "omitted_note_deferred", and "omitted_note_unplaced" (the page holds
    no block)."""
    counts: dict[int, Counter[str]] = {}
    for number, made in built.items():
        if not any(made.record.reader.get(key, 0) > 0 for key in WORDS_LOST):
            continue
        found = counts.setdefault(number, Counter())
        fixed = [(e, made.fixes[e.id]) for e in made.elements if e.id in made.fixes]
        text = [(e, f) for e, f in fixed if f.kind in (Kind.PARAGRAPH, Kind.LIST_ITEM)]
        host = (text or fixed or [None])[0]
        if host is not None:
            _put_omitted_note(host[1])
            found["omitted_note_placed"] += 1
            continue
        for i, element in enumerate(made.elements):
            if _holds_notes(element):
                if OMITTED_WORDS_REASON not in element.reasons:
                    made.elements[i] = element.model_copy(
                        update={"reasons": [*element.reasons, OMITTED_WORDS_REASON]}
                    )
                found["omitted_note_deferred"] += 1
                break
        else:
            found["omitted_note_unplaced"] += 1
    return counts


def add_omitted_words_checks(
    elements: Sequence[Element], fixes: dict[str, Fix]
) -> dict[int, Counter[str]]:
    """After the steps have made their fixes: the omitted-words note of a page whose first block
    had no fix at build (a heading, a display equation: `OMITTED_WORDS_REASON`) goes on it now.
    Returns, by page, the notes that could not be placed (the block has no fix): each moves from
    "omitted_note_deferred" to "omitted_note_unplaced" in the page's record."""
    lost: dict[int, Counter[str]] = {}
    for element in elements:
        if OMITTED_WORDS_REASON not in element.reasons:
            continue
        fix = fixes.get(element.id)
        if fix is None:
            lost.setdefault(element.page, Counter())["omitted_note_unplaced"] += 1
            continue
        _put_omitted_note(fix)
    return lost


def add_to_records(records: Sequence[ImagePageRecord], counts: Mapping[int, Counter[str]]) -> None:
    """Put the omitted-words note counts of `add_omitted_words_notes` and
    `add_omitted_words_checks` into the page records' reader counts, in place. A note that was
    deferred and then could not be placed (`omitted_note_unplaced` from the second step) leaves
    the deferred count."""
    for record in records:
        found = counts.get(record.page)
        if not found:
            continue
        reader = dict(record.reader)
        for key, number in found.items():
            reader[key] = reader.get(key, 0) + number
        if found["omitted_note_unplaced"] and reader.get("omitted_note_deferred"):
            reader["omitted_note_deferred"] = max(
                0, reader["omitted_note_deferred"] - found["omitted_note_unplaced"]
            )
        record.reader = dict(sorted((k, v) for k, v in reader.items() if v))


def add_doubt_checks(elements: Sequence[Element], fixes: dict[str, Fix]) -> int:
    """After the steps have made their fixes: the doubts the reader marked on an element whose
    fix did not exist at build (a heading, a display equation) become the decision or the note
    they are (`_doubt_check`). Returns how many fixes were made to ask."""
    asked = 0
    for element in elements:
        fix = fixes.get(element.id)
        if DOUBT_REASON not in element.reasons or fix is None:
            continue
        if fix.status is Status.FAILED or any(c.name == DOUBT_CHECK for c in fix.checks):
            continue
        asked += _put_check(fix, _doubt_check(element, fix))
    return asked

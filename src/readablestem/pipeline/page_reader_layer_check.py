"""The page reader's words against the page's own text layer, at $0.

The reader is told to reproduce a page and sometimes leaves words out without saying so. The text
layer of a typed page has those words, so the two can be compared without a model. This runs on
every page the reader built (`run`, after the pass and before the steps).

- What is compared: the words of the layer's lines, numbered as the reader was shown them
  (`page_reader.layer_lines`, so a `data-src` cites them), without page furniture, maths runs and
  words with a character the layer cannot name or its font stores for another glyph
  (`stored_wrongly`). Hidden text is in no such line. A page with no layer is skipped, with a code
  in its counts. So is one too long to align, or whose comparison failed (`NOT_CHECKED`): the
  person is told, and asked when the second look did not come either.
- Lost lines (`_lost_lines`). A line with several ordinary words the page has nowhere, in any
  order, is put back in its place as a paragraph with an optional note (`LINES_ADDED_CODE`: the
  words are the file's own, so nobody is asked), or, when the line holds maths, whose shape a text
  layer does not store, with one required decision for the page (`LINES_MISSING_REASON`). So is a
  short line nothing cites, and a cell of a table that is missing whole. What the
  reader says it left out is no excuse, except for a line that repeats or stands in the margin.
  A garbled line is not put back on a scanned page with handwriting: it is what an OCR program
  made of the handwriting (`_garbled`). A note says which words were left out.
- A word dropped inside a line (`_restorable`) is put back when the words on both sides agree, in
  one plain text that cites the line. The restored words are the layer's own characters.
- A changed number, sign or unit in a sentence (`_changed_numbers`), and a table whose numbers are
  not those of its lines (`_table_numbers`), are noted and not changed.

A restore and a number leave a note of kind "layer". The notes are the reviewer's: they are on the
review screen and never in the student's file (`inline_text.STUDENT_NOTE_KINDS`).

The counts go on the page's reader counts (`record_counts`), and never a word of the document.
"""

from __future__ import annotations

import difflib
import logging
import re
import time
import unicodedata
from collections import Counter
from collections.abc import Callable, Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from functools import cache
from itertools import groupby, islice
from typing import Final

from readablestem.core import triage
from readablestem.core.types import (
    INLINE_MARKER_RE,
    BBox,
    Check,
    Element,
    Fix,
    Kind,
    Note,
    Status,
    TableGrid,
)
from readablestem.pipeline import hyphens, layout, page_reader, text_layer_compare
from readablestem.pipeline.font_codes import draws_no_letters
from readablestem.pipeline.image_page import (
    IMAGE_PAGE_OMISSION_REASON,
    IMAGE_PAGE_REASON,
    Built,
    is_original,
)
from readablestem.pipeline.layout import access
from readablestem.pipeline.layout.furniture import (
    MARGIN_BAND,
    box_zone,
    is_page_digits,
    page_is_picture,
)
from readablestem.pipeline.layout.ownership import PageLedger
from readablestem.pipeline.maths_marks import formulas
from readablestem.pipeline.notices import LINES_MISSING_REASON
from readablestem.pipeline.output_chars import NOT_TEXT
from readablestem.pipeline.page_reader_build import HEAD_BAND, RUNNING
from readablestem.pipeline.signs import MINUS, sign_class
from readablestem.pipeline.text_layer_compare import UNNAMED, Stored, mathml_text, without

log = logging.getLogger(__name__)


LINES_ADDED_CODE: Final = "text.lines_added"
LETTERS_MIN: Final = 3  # a dropped stretch shorter than this is not put back (a digit is)
MOVED_MIN: Final = 20  # a stretch this long found whole elsewhere in the document was moved
UNDECODED_SHARE: Final = 0.05  # share of the layer's characters it cannot name: not a clean layer
MAX_TOKENS: Final = 4000  # words (layer or output) past which a page is not aligned
# The counts of a page that has a text layer and was not compared with it.
NOT_CHECKED: Final = frozenset({"layer_skipped_failed", "layer_skipped_too_long"})
# Ordinary words a line must miss to be lost: fewer are often a formula's names or a label.
LOST_WORDS: Final = 3
SAME_SPOT: Final = 0.5  # of the smaller line's box: two lines that share more are on one spot
BELOW_LETTERS: Final = 0.35  # of a line's box: the part under the middle of its letters' feet
ORDINARY_LETTERS: Final = 4  # a word with fewer may be a name in a formula ("log", "max")
_LETTER_MARK: Final = 9  # Unicode's combining classes up to here: a letter's own marks
_NUMBERS_NAMED: Final = 6  # of a table's numbers that differ, in the note about it
_SPLIT: Final = 4  # pieces a word may be stored in (a hyphen, a ligature, an accent)


def _marks() -> str:
    """The combining marks of the first plane as a character class. Python's word characters
    leave them out, which would cut a Hindi or a vowelled Arabic word into letters."""
    codes = [c for c in range(0x300, 0xFE30) if unicodedata.category(chr(c))[0] == "M"]
    starts = sorted(set(codes) - {c + 1 for c in codes})
    ends = sorted(set(codes) - {c - 1 for c in codes})
    return "".join(f"{chr(a)}-{chr(b)}" for a, b in zip(starts, ends, strict=True))


# Scripts with no space between words, each letter of which is compared as a word: Chinese and
# Japanese, where a word has about two letters; Thai, Lao, Burmese and Khmer, where it has more.
_IDEOGRAPHS: Final = "\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff"
_UNSPACED: Final = "\u0e00-\u0eff\u1000-\u109f\u1780-\u17ff"
_MARKS: Final = _marks()
_TOKEN = re.compile(
    rf"[{_IDEOGRAPHS}{_UNSPACED}][{_MARKS}]*"
    rf"|(?:(?![{_IDEOGRAPHS}{_UNSPACED}])[^\W_]|(?<=\w)[{_MARKS}])+"
)
_IDEOGRAPH = re.compile(f"[{_IDEOGRAPHS}]")
_UNSPACED_LETTER = re.compile(f"[{_UNSPACED}]")
_MATHRUN = re.compile(r"⟨[^⟩]*⟩|\^\{[^}]*\}|_\{[^}]*\}")
# (a word is tried from its start, or from the character itself, never from between its letters)
_UNNAMED_WORD = re.compile(
    rf"(?:(?<!\w)\w*|)(?:{NOT_TEXT.pattern}|{re.escape(UNNAMED)})(?:\w|{NOT_TEXT.pattern})*"
)
_MATH_ALNUM = re.compile("[\U0001d400-\U0001d7ff]")  # letters and digits drawn as maths symbols
_COMMAND = re.compile(r"\\[A-Za-z]+")
_CITES = re.compile(r"L(\d+)(?:\s*-\s*L?(\d+))?")
# A number with its sign and percent sign, where every dash is "-" (`_dashed`): one between two
# letters or digits is a range's or a word's.
_NUMBER = re.compile(r"(?:(?<![\w)\]])-)?\d+(?:[.,]\d+)*(?:\s?%)?")
_DASH_APART = re.compile(r"(?<!\S)-\s+\d")
_TEXT_KINDS = frozenset({Kind.PARAGRAPH, Kind.LIST_ITEM})


def fold(text: str) -> str:
    """A word as the layer and the output compare it: ligatures spelled out, case folded, and
    without its accents, which a PDF may draw as characters of their own (a mark that is a part of
    its letter, as the vowels of Hindi are, stays). The letters of a right-to-left word are in no
    order: a PDF stores the two of a ligature the other way round."""
    plain = unicodedata.normalize("NFKD", text).casefold()
    letters = [c for c in plain if unicodedata.combining(c) <= _LETTER_MARK]
    if any(unicodedata.bidirectional(c) in ("R", "AL") for c in letters):
        letters.sort()
    return "".join(letters)


def ordinary(folded: str) -> float:
    """How much of an ordinary word these letters are, in any alphabet: 1 for a word of
    `ORDINARY_LETTERS` or more, 0 for a shorter one or one with a digit, and a part of one for a
    letter of a script that has no spaces."""
    if _IDEOGRAPH.match(folded):
        return 1 / 2
    if _UNSPACED_LETTER.match(folded):
        return 1 / ORDINARY_LETTERS
    return float(len(folded) >= ORDINARY_LETTERS and not any(map(str.isnumeric, folded)))


# ------------------------------------------------------------------------------ the layer


@dataclass(frozen=True)
class _Word:
    folded: str
    start: int  # offsets of the word in its line's text (or the element's text)
    end: int
    owner: int  # the layer line's number, or the index of the output element


def _words(text: str, owner: int) -> list[_Word]:
    return [
        _Word(folded, m.start(), m.end(), owner)
        for m in _TOKEN.finditer(text)
        if (folded := fold(m.group()))
    ]


@dataclass
class _Layer:
    lines: dict[int, str]  # number -> the line's text as the reader was shown it
    boxes: dict[int, BBox]
    words: list[_Word]  # the words of the lines that are compared, in order
    fonts: dict[int, str]  # number -> the font most of the line is set in
    wordless: set[int]  # the compared lines with no word to compare (a formula)
    height: float  # of the page
    uneven: set[int]  # the lines that print more than their words in a row (`_uneven`)
    rules: Callable[[], list[BBox]]  # the thin lines drawn on the page
    clean: bool = True  # few enough characters without a name to vouch for the page
    skipped: str = ""  # why the page is not compared ("" when it is)


def cited_lines(hint: str | None) -> set[int]:
    """The layer line numbers a `data-src` such as "L3-L7" or "L12,L14" names."""
    found: set[int] = set()
    for first, last in _CITES.findall(hint or ""):
        low = int(first)
        found.update(range(low, max(low, int(last or first)) + 1))
    return found


PAGE_NUMBER_BAND: Final = 0.15  # a page number alone on its line this near the edge is furniture


def _furniture_boxes(check: layout.CheckPage, furniture: Collection[int]) -> list[tuple]:
    """The boxes of the page's rows that layout let go of as furniture (a running head or foot,
    a page number, a watermark: `layout.furniture._MarginFilter`, the ledger's "furniture"
    glyphs), and of a page number alone in the head or foot band."""
    boxes = []
    for row in check.rows:
        ink = [c for c in row.chars if not c.blank and c.gid >= 0]
        number = is_page_digits("".join(c.c for c in row.chars).strip()) and bool(
            box_zone(row.bbox, check.height, PAGE_NUMBER_BAND)
        )
        if number or (ink and all(c.gid in furniture for c in ink)):
            boxes.append(row.bbox)
    return boxes


def stored_wrongly(pdf_bytes: bytes, built: Mapping[int, Built]) -> frozenset[Stored]:
    """The characters the document's fonts store for another glyph, learned from every element
    beside the lines it cites: `text_layer_compare.stored_wrongly`, which the equation step uses
    too. A table or a figure is no witness: its words are not all from the lines it cites."""
    pieces: list[tuple[list[Stored], str]] = []
    for page, b in built.items():
        lines = {x.number: x for x in page_reader.layer_lines(access.page_blocks(pdf_bytes, page))}
        maths = {
            key: mathml_text(fix.equation.mathml)
            for key, fix in b.fixes.items()
            if fix.equation is not None and fix.equation.mathml
        }
        for e in b.elements:
            cited = [lines[n] for n in cited_lines(e.source_hint) if n in lines]
            # (a hyphen that breaks a line's last word is gone from the joined word: that says
            # nothing against its font)
            stored = [
                g
                for line in cited
                for g in line.glyphs[: -1 if line.text[-1:] in hyphens.HYPHENS else None]
            ]
            if not stored or e.kind in (Kind.TABLE, Kind.FIGURE):
                continue
            parts = INLINE_MARKER_RE.split(e.text or "")  # words, marker's id, words, ...
            said = [maths.get(x, "") if k % 2 else x for k, x in enumerate(parts)]
            pieces.append((stored, " ".join([e.list_marker or "", *said, maths.get(e.id, "")])))
    return text_layer_compare.stored_wrongly(pieces)


def _inside(box: BBox, boxes: Iterable[BBox | tuple]) -> bool:
    x, y = (box[0] + box[2]) / 2, (box[1] + box[3]) / 2
    return any(a <= x <= c and b <= y <= d for a, b, c, d in boxes)


def _layer(
    pdf_bytes: bytes,
    page: int,
    furniture: Collection[int],
    wrong: Collection[Stored],
) -> _Layer:
    """The compared words of a page's text layer, or why it is not compared. `furniture`: the
    page's glyph ids that layout let go of as furniture (`PageLedger.lost["furniture"]`).
    `wrong`: the characters a font stores for another glyph, which have no name here (nor has a
    letter that stands for a bullet in a font of pictures); the rest of their lines is compared
    as ever."""

    def skipped(why: str) -> _Layer:
        return _Layer({}, {}, [], {}, set(), 0.0, set(), list, skipped=why)

    lines = page_reader.layer_lines(access.page_blocks(pdf_bytes, page))
    if not lines:
        return skipped("no_layer")
    check = layout.check_page(pdf_bytes, page)
    if check is None:
        return skipped("no_page")
    shown = access.displayed(pdf_bytes, page, [line.bbox for line in lines])
    lines = [replace(line, bbox=box) for line, box in zip(lines, shown, strict=True)]
    furnished = _furniture_boxes(check, furniture)
    total = sum(len(line.text) for line in lines)
    undecoded = sum(len(NOT_TEXT.findall(line.text)) for line in lines)
    rules = cache(lambda: layout.page_rules(pdf_bytes, page))
    layer = _Layer({}, {}, [], {}, set(), check.height, set(), rules)
    layer.clean = undecoded <= UNDECODED_SHARE * total
    for line in lines:
        bullets = {g for g in line.glyphs if draws_no_letters(g[0]) and g[1].isalnum()}
        text = without(line.text, line.glyphs, {*wrong, *bullets})
        layer.lines[line.number] = text
        layer.boxes[line.number] = line.bbox
        layer.fonts[line.number] = Counter(font for font, _ in line.glyphs).most_common(1)[0][0]
        if _inside(line.bbox, furnished):
            continue  # a running head or foot, a page number, a watermark
        prose = _MATHRUN.sub(lambda m: " " * len(m.group()), text)
        prose = _MATH_ALNUM.sub(" ", prose)  # a maths symbol in a text font is maths, not a word
        # (a word with a character that has no name is not known)
        prose = _UNNAMED_WORD.sub(lambda m: " " * len(m.group()), prose)
        words = _words(prose, line.number)
        layer.words += words
        if not words:
            layer.wordless.add(line.number)
    layer.uneven = _uneven(lines)
    layer.skipped = "" if layer.words else "no_lines"
    return layer


def _uneven(lines: Sequence[page_reader.LayerLine]) -> set[int]:
    """The lines whose words in a row are not what the page shows: letters or digits at another
    height with no mark of it in the layer's text (a power, the parts of a fraction), or other
    words on the same spot (one of the two is covered, or they are parts of one formula)."""
    found = {line.number for line in lines if not line.level}
    down = sorted(lines, key=lambda line: line.bbox[1])
    for i, a in enumerate(down):
        for b in islice(down, i + 1, None):
            if b.bbox[1] >= a.bbox[3]:
                break  # (so does every line after it)
            width = min(a.bbox[2], b.bbox[2]) - max(a.bbox[0], b.bbox[0])
            height = min(a.bbox[3], b.bbox[3]) - max(a.bbox[1], b.bbox[1])
            if width <= 0 or height <= 0 or a.text == b.text:
                continue
            if width * height >= SAME_SPOT * min(_size(a.bbox), _size(b.bbox)):
                found |= {a.number, b.number}
    return found


def _size(box: BBox) -> float:
    return (box[2] - box[0]) * (box[3] - box[1])


def _ruled(layer: _Layer, number: int, after: int | None = None) -> bool:
    """Is a line drawn through the words of line `number`, or over them within the line, as the
    bar of a root is? With `after`, the line printed under it: is a fraction's bar between the
    two? An underline is neither, of this line or of the one above, and a line much longer than
    the words is a table's or a frame's."""
    box = layer.boxes[number]
    height = box[3] - box[1]
    foot = box[3] - BELOW_LETTERS * height  # where the letters stand, and an underline is under
    if after is None:
        return any(
            box[0] - height <= x0 < box[2]
            and box[0] < x1 <= box[2] + height
            and box[1] <= (y0 + y1) / 2 <= foot
            and not _underlines(layer, number, (x0, y0, x1, y1))
            for x0, y0, x1, y1 in layer.rules()
        )
    under = layer.boxes[after]
    return any(
        x0 - 2 <= under[0]
        and under[2] <= x1 + 2
        and abs((x0 + x1) - (under[0] + under[2])) <= height
        and x1 - x0 <= max(box[2] - box[0], under[2] - under[0]) + 2 * height
        and foot <= (y0 + y1) / 2 <= under[1] + BELOW_LETTERS * height
        for x0, y0, x1, y1 in layer.rules()
    )


def _underlines(layer: _Layer, number: int, rule: BBox) -> bool:
    """Is `rule`, at the top of line `number`, under the letters of a line above it?"""
    x0, x1, y = rule[0], rule[2], (rule[1] + rule[3]) / 2
    top = layer.boxes[number][1]
    return any(
        box[1] < top
        and box[3] - BELOW_LETTERS * (box[3] - box[1]) <= y <= box[3]
        and box[0] - 2 <= x0
        and x1 <= box[2] + 2
        for box in layer.boxes.values()
    )


# ----------------------------------------------------------------------------- the output


def _latex_words(latex: str | None, owner: int) -> list[_Word]:
    """The words of some LaTeX with its commands taken out, with no offsets in any text."""
    if not latex:
        return []
    return [_Word(w.folded, -1, -1, owner) for w in _words(_COMMAND.sub(" ", latex), owner)]


def _plain_words(text: str | None, owner: int) -> list[_Word]:
    return [_Word(w.folded, -1, -1, owner) for w in _words(text or "", owner)]


def _note_words(text: str, owner: int) -> list[_Word]:
    """A note's words, and those of the formulas in it (`Note.text`), in order."""
    out: list[_Word] = []
    at = 0
    for found in formulas(text):
        out += _plain_words(text[at : found.start], owner) + _latex_words(found.latex, owner)
        at = found.end
    return out + _plain_words(text[at:], owner)


def _output(built: Built) -> list[_Word]:
    """The words of everything the page built, in reading order. A text element's own words
    carry their offsets in its text; markers, list markers, equations and table cells stand in
    the stream without them (so nothing is ever restored beside them)."""
    equations: dict[str, str | None] = {}
    for e in built.elements:
        if e.kind is Kind.EQUATION:
            fix: Fix | None = built.fixes.get(e.id)
            equations[e.id] = e.page_latex or (
                fix.equation.latex if fix is not None and fix.equation is not None else None
            )
    within = {m.group(1) for e in built.elements for m in INLINE_MARKER_RE.finditer(e.text or "")}
    out: list[_Word] = []
    for index, e in enumerate(built.elements):
        if e.id in within:
            continue  # (its marker's place in the text says it)
        if e.kind is Kind.FIGURE:  # the picture says nothing; its caption is the page's text
            out += _plain_words(e.caption, index)
            continue
        if e.kind is Kind.EQUATION:
            out += _latex_words(equations.get(e.id), index)
            out += _plain_words(e.equation_label, index)
            continue
        if e.kind is Kind.LIST_ITEM:
            out += _plain_words(e.list_marker, index)
        # (a table's words are its cells' in the fix: the element's own `text` is what layout
        # read, and is not what the page shows when the table is kept as an image)
        text = "" if e.kind is Kind.TABLE else e.text or ""
        at = 0
        for marker in INLINE_MARKER_RE.finditer(text):
            out += [
                _Word(w.folded, w.start + at, w.end + at, index)
                for w in _words(text[at : marker.start()], index)
            ]
            out += _latex_words(equations.get(marker.group(1)), index)
            at = marker.end()
        rest = text[at:]
        out += [_Word(w.folded, w.start + at, w.end + at, index) for w in _words(rest, index)]
        for note in e.notes:  # words the reader wrote about the block are on the page
            out += _note_words(note.text, index)
        fix = built.fixes.get(e.id)
        if e.kind is Kind.TABLE and fix is not None and fix.table is not None:
            for cell in fix.table.grid.cells:
                out += _plain_words(cell.text, index)
                out += _latex_words(cell.latex, index)
            out += _plain_words(fix.table.grid.caption, index)
            out += _latex_words(fix.table.grid.caption_latex, index)
    return out


def _strings(value: object) -> Iterable[str]:
    if isinstance(value, str):
        yield value
    elif isinstance(value, Mapping):
        for inner in value.values():
            yield from _strings(inner)
    elif isinstance(value, list | tuple):
        for inner in value:
            yield from _strings(inner)


def _commands(built: Built) -> set[str]:
    """The names the page's LaTeX writes as commands (`\\cosh`), which are words in the PDF."""
    latex = [e.page_latex for e in built.elements]
    for fix in built.fixes.values():
        if fix.equation is not None:
            latex.append(fix.equation.latex)
        if fix.table is not None:
            latex += [cell.latex for cell in fix.table.grid.cells]
    return {fold(c[1:]) for text in latex for c in _COMMAND.findall(text or "")}


# The kinds whose own text is what the PDF prints there, not what the page shows.
_SHOWN_OTHERWISE = frozenset({Kind.FIGURE, Kind.EQUATION, Kind.TABLE})


def letters(elements: Iterable[Element]) -> str:
    """The words of the elements' own text, one space between and around them (the document's,
    for the "moved elsewhere" rule, which matches a run of whole words); formulas and tables
    are not in it."""
    words = [
        w.folded
        for e in elements
        if e.kind not in _SHOWN_OTHERWISE
        for w in _words(e.text or "", 0)
    ]
    return f" {' '.join(words)} " if words else " "


# --------------------------------------------------------------------------- the alignment


@dataclass
class Dropped:
    """A stretch of the layer's words (`first` to `stop`) with nothing in its place."""

    first: int
    stop: int
    at: int  # the output word index the gap is at: the words before it are `out[:at]`


def _run(words: Sequence[str]) -> str:
    """Whole words as one string a run of whole words can be looked for in."""
    return f" {' '.join(words)} "


def _dropped(layer: list[_Word], out: list[_Word], elsewhere: str) -> list[Dropped]:
    """The stretches the output leaves out between two words that agree."""
    ostream = _run([w.folded for w in out])
    by_line: dict[int, list[str]] = {}
    for w in layer:
        by_line.setdefault(w.owner, []).append(w.folded)
    lf = [w.folded for w in layer]
    of = [w.folded for w in out]
    opcodes = difflib.SequenceMatcher(None, lf, of, autojunk=False).get_opcodes()
    # The output's words that have no partner among the layer's, page-wide (a block, a table's
    # cell or a figure's caption anywhere on the page), as the runs they stand in: a stretch the
    # layer has that one of these runs holds whole was moved or written elsewhere, not left out.
    spare: list[tuple[int, str]] = [
        (j1, _run(of[j1:j2])) for tag, _, _, j1, j2 in opcodes if tag in ("insert", "replace")
    ]
    found: list[Dropped] = []
    for tag, a, b, at, _ in opcodes:
        if tag != "delete":
            continue
        stretch = "".join(lf[a:b])
        if len(stretch) < LETTERS_MIN and not any(c.isdigit() for c in stretch):
            continue
        touched = {layer[k].owner for k in range(a, b)}
        if all(
            sum(map(len, by_line[t])) >= MOVED_MIN and _run(by_line[t]) in ostream for t in touched
        ):
            continue  # every line it touches stands whole on the page: moved
        if len(stretch) >= MOVED_MIN and _run(lf[a:b]) in elsewhere:
            continue  # found whole elsewhere in the document: moved
        # (a stretch shorter than MOVED_MIN letters is never excused here: a word of a line the
        # reader dropped is likely to stand in some other block of the page by chance)
        if len(stretch) >= MOVED_MIN and any(
            start != at and _run(lf[a:b]) in text for start, text in spare
        ):
            continue  # the page has these words as a run elsewhere, with no partner there
        found.append(Dropped(a, b, at))
    return found


# ---------------------------------------------------------------------------- lost lines


def _by_line(layer: _Layer) -> dict[int, list[int]]:
    """The words of each line, by index."""
    found: dict[int, list[int]] = {}
    for i, word in enumerate(layer.words):
        found.setdefault(word.owner, []).append(i)
    return found


def _named(built: Built, *, running: bool = False) -> set[int]:
    """The lines the reader says it left out; `running`: as a running head or foot."""
    return {
        n
        for entry in getattr(built.reader_report, "left_out", ())
        if not running or any(x.search(f"{entry.get('what')} {entry.get('why')}") for x in RUNNING)
        for n in cited_lines(entry.get("where"))
    }


def _missing(layer: _Layer, built: Built) -> set[int]:
    """The layer's words (by index) the page has nowhere, in any order: a word the page has
    fewer times than its text layer does is missing as many times, first on the lines the reader
    says it left out, then on those the page has the least of, then on those nothing cites."""
    out = [w.folded for w in _output(built)]
    lf = [w.folded for w in layer.words]
    have = Counter(out)
    joined = {
        "".join(out[i : i + n]) for n in range(1, _SPLIT + 1) for i in range(len(out) - n + 1)
    } | _commands(built)

    def split(i: int) -> bool:  # stored in pieces, or together with its neighbours
        return (
            any(
                "".join(lf[a : a + n]) in joined
                for n in range(1, _SPLIT + 1)
                for a in range(max(0, i - n + 1), i + 1)
            )
            or any(  # two words of the page stored as one (the labels of a figure, "sinhcosh")
                lf[i][:cut] in joined and lf[i][cut:] in joined
                for cut in range(LETTERS_MIN, len(lf[i]) - LETTERS_MIN + 1)
            )
        )

    runs = {tuple(out[i : i + 2]) for i in range(len(out) - 1)}
    named = _named(built)
    cited = {n for e in built.elements for n in cited_lines(e.source_hint)}
    kept: dict[int, tuple[bool, float, bool]] = {}
    for line, at in _by_line(layer).items():
        pairs = [(lf[i], lf[i + 1]) for i in at[:-1]]
        share = sum(p in runs for p in pairs) / len(pairs) if pairs else 1.0
        kept[line] = line not in named, share, line in cited
    places: dict[str, list[int]] = {}
    for i, word in enumerate(lf):
        places.setdefault(word, []).append(i)
    missing: set[int] = set()
    for word, at in places.items():
        short = len(at) - have[word]
        if have[word] == 0:
            missing.update(i for i in at if not split(i))
        elif short > 0:
            missing.update(sorted(at, key=lambda i: kept[layer.words[i].owner])[:short])
    return missing


def _unread_fonts(pages: Iterable[tuple[_Layer, Built, set[int]]]) -> set[str]:
    """The fonts whose characters say other letters than the page shows: most of their words on
    lines an element cites are not on the page, and the element has other words in their place.
    A lost line has no other words in its place. And the fonts most of whose words hold a
    character that has no name."""
    words: Counter[str] = Counter()
    absent: Counter[str] = Counter()
    other: Counter[str] = Counter()
    printed: Counter[str] = Counter()
    unnamed: Counter[str] = Counter()
    for layer, built, missing in pages:
        for n, text in layer.lines.items():
            for word in text.split():
                printed[layer.fonts[n]] += 1
                unnamed[layer.fonts[n]] += _UNNAMED_WORD.search(word) is not None
        stored = Counter(w.folded for w in layer.words)
        by_line = _by_line(layer)
        read: dict[int, list[str]] = {}
        for w in _output(built):
            read.setdefault(w.owner, []).append(w.folded)
        for index, element in enumerate(built.elements):
            cited = [n for n in cited_lines(element.source_hint) if n in by_line]
            spare = sum(1 for w in read.get(index, ()) if w not in stored)
            for n in cited:
                gone = sum(1 for i in by_line[n] if i in missing)
                words[layer.fonts[n]] += len(by_line[n])
                absent[layer.fonts[n]] += gone
                other[layer.fonts[n]] += min(gone, spare)
                spare -= min(gone, spare)
    unread = {f for f in words if 2 * absent[f] > words[f] and 2 * other[f] > absent[f]}
    return unread | {f for f in printed if 2 * unnamed[f] > printed[f]}


# ------------------------------------------------------------------------------ the repair


def _has_maths(text: str) -> bool:
    """Does the layer mark maths in this line: a run in a maths font, a raised or lowered one, or
    a character it cannot name?"""
    return any(mark in text for mark in ("⟨", "^{", "_{")) or bool(NOT_TEXT.search(text))


def _restorable(
    flag: Dropped, page: _Layer, out: list[_Word], built: Built
) -> tuple[int, int, str] | None:
    """(element index, offset of the right-hand word, words to put there) when the stretch meets
    every condition of a restore, else None."""
    layer = page.words
    i1, i2 = flag.first, flag.stop
    j = flag.at
    if i1 == 0 or i2 >= len(layer) or j < 1 or j >= len(out):
        return None
    line = layer[i1].owner
    if any(layer[k].owner != line for k in range(i1 - 1, i2 + 1)):
        return None
    text = page.lines[line]
    if _has_maths(text) or line in page.uneven or _ruled(page, line):
        return None
    left, right = out[j - 1], out[j]
    if left.owner != right.owner or left.start < 0 or right.start < 0:
        return None
    if left.folded != layer[i1 - 1].folded or right.folded != layer[i2].folded:
        return None
    element = built.elements[left.owner]
    if element.kind not in _TEXT_KINDS or element.preformatted or element.term_end is not None:
        return None
    if element.links or element.script_runs:
        return None
    if line not in cited_lines(element.source_hint):
        return None
    body = element.text or ""
    if body[left.end : right.start] != " ":
        return None
    # (the offsets are the words' own: refuse if either one is not where the words say it is)
    if fold(body[left.start : left.end]) != left.folded:
        return None
    if fold(body[right.start : right.end]) != right.folded:
        return None
    if (
        text[layer[i1 - 1].end : layer[i1].start] != " "
        or text[layer[i2 - 1].end : layer[i2].start] != " "
    ):
        return None
    if any(
        left.start < r.start < right.end or left.start < r.end < right.end for r in element.runs
    ):
        return None
    # (a note between the two words stays where it is, before the restored words; one inside
    # either word would be cut in two)
    if any(left.start < n.at < left.end or right.start < n.at < right.end for n in element.notes):
        return None
    words = text[layer[i1].start : layer[i2 - 1].end]
    if _MATH_ALNUM.search(words):  # a maths symbol set in a text font, between the words
        return None
    return left.owner, right.start, words


def _insert(element: Element, at: int, words: str) -> Element:
    """The element with `words` and a space put in at offset `at` of its text, and every run
    and note after it moved (a run around it grows)."""
    inserted = f"{words} "
    shift = len(inserted)
    text = element.text or ""
    runs = [
        r.model_copy(update={"start": r.start + shift, "end": r.end + shift})
        if r.start >= at
        else r.model_copy(update={"end": r.end + shift})
        if r.end > at
        else r
        for r in element.runs
    ]
    notes = [n.model_copy(update={"at": n.at + shift}) if n.at >= at else n for n in element.notes]
    return element.model_copy(
        update={"text": text[:at] + inserted + text[at:], "runs": runs, "notes": notes}
    )


# ------------------------------------------------------------------------------- the notice


def _script(match: re.Match[str]) -> str:
    inner = match.group(2)
    return f"{match.group(1)}{inner}" if len(inner) == 1 else f"{match.group(1)}({inner})"


def _printed(text: str) -> str:
    """A layer line as printed text for a note: the maths marks taken off, and a raised or
    lowered run written as `^2`, `_i` or `^(n+1)`, never with the layer's braces."""
    text = re.sub(r"([\^_])\{([^}]*)\}", _script, hyphens.STORED_THRICE.sub("-", text))
    return re.sub(r"\s+", " ", text.replace("⟨", "").replace("⟩", "")).strip()


def _restored_note(words: str) -> str:
    return f"Restored from the page's own text, which the reading had left out: {_printed(words)}"


def _garbled_note(words: str) -> str:
    return f"Left out here as misread handwriting, from the page's own text: “{words}”."


def _noted(element: Element, text: str, at: int | None = None) -> Element:
    note = Note(at=len(element.text or "") if at is None else at, text=text, kind="layer")
    return element.model_copy(update={"notes": [*element.notes, note]})


# ------------------------------------------------------------- a number, a sign or a unit

_UNREAD = "⟨"  # stands for a formula, or for a word with a glyph that has no name
_SET_AS_MATHS = re.compile(r"(?<!\S)\S*(?:⟨[^⟩]*+⟩|[\^_]\{[^}]*+\})\S*")  # (whole words only)
# punctuation around a word, which the reading may set otherwise
_EDGE = "()[]{},.;:?!\"'\u201c\u201d\u2018\u2019\u2026"


def _dashed(text: str) -> str:
    """The text in compatibility form, with every minus, hyphen and dash as one sign."""
    plain = unicodedata.normalize("NFKC", text)
    return "".join("-" if sign_class(c) == MINUS else c for c in plain)


def _spaced_words(text: str) -> list[tuple[str, int]]:
    """The words of `text` between its spaces, signs and all (every dash is one sign), without
    the punctuation around them, each with the offset it ends at."""
    words = []
    for found in re.finditer(r"\S+", text):
        word = _dashed(found.group()).strip(_EDGE)
        unread = _UNREAD in word or NOT_TEXT.search(word)
        if word:  # (not the dots that lead to a page number)
            words.append((_UNREAD if unread else word, found.end()))
    return words


def _one_number(a: Sequence[str], b: Sequence[str], old: str, new: str) -> bool:
    """Do two texts have the same numbers in the same order, but for the one that `old` and `new`
    write with another sign or value?"""
    printed, read = ([n for w in words for n in _NUMBER.findall(w)] for words in (a, b))
    return (
        _NUMBER.sub("", old) == _NUMBER.sub("", new)
        and _NUMBER.findall(old) != _NUMBER.findall(new)
        and len(printed) == len(read)
        and sum(x != y for x, y in zip(printed, read, strict=True)) == 1
    )


def _changed_numbers(element: Element, lines: Mapping[int, str]) -> list[tuple[int, str, str]]:
    """Where a text's number, or the sign or unit beside a number, is not the one in the lines it
    cites: (offset, the words of the page's own text there, the reading's). Only a word between
    words that agree, against one word or none: anything longer is another line order or a
    formula, and says nothing. The first and the last word have one such neighbour, and count when
    the text has as many numbers as its lines and only this one differs (`_one_number`)."""
    cited = [lines[n] for n in sorted(cited_lines(element.source_hint)) if n in lines]
    if element.kind in (Kind.EQUATION, Kind.TABLE, Kind.FIGURE) or not cited or not element.text:
        return []
    layer = _spaced_words(_SET_AS_MATHS.sub(_UNREAD, " ".join(cited)))
    # (the same length, so the offsets are the text's own)
    read = _spaced_words(
        INLINE_MARKER_RE.sub(lambda m: _UNREAD.center(len(m.group())), element.text)
    )
    marker = [w for w, _ in _spaced_words(element.list_marker or "")]
    printed_marker = bool(marker) and [w for w, _ in layer[: len(marker)]] == marker
    if printed_marker:  # (an item's text is without it)
        read = [*((w, 0) for w in marker), *read]
    a, b = [w for w, _ in layer], [w for w, _ in read]
    found = []
    for tag, i, i2, j, j2 in difflib.SequenceMatcher(None, a, b, autojunk=False).get_opcodes():
        old, new = "".join(a[i:i2]), "".join(b[j:j2])
        if tag == "equal" or max(i2 - i, j2 - j) > 1 or _UNREAD in old + new:
            continue
        before, after = "".join(a[:i][-1:]), "".join(a[i2 : i2 + 1])
        if not (before and after) and not ((before or after) and _one_number(a, b, old, new)):
            continue
        if not before and old == f"-{new}" and element.kind is Kind.LIST_ITEM:
            continue  # (the dash is the item's mark)
        if _UNREAD in (before, after):  # a formula took the number in, or gave it up
            continue
        if (
            any(c.isdigit() for c in old + new)
            or before[-1:].isdigit()
            or (after[:1].isdigit() and not any(c.isalpha() for c in old + new))
        ):
            printed, said = (" ".join(filter(None, (before, w, after))) for w in (old, new))
            found.append((read[j2 - 1][1], printed, said))
    return found


def _table_numbers(element: Element, grid: TableGrid, lines: Mapping[int, str]) -> str:
    """What a table's numbers and those of the lines it cites say of each other, in any order, or
    "" when they agree. Cells and lines with maths can give a number and are asked for none."""
    cited = [lines[n] for n in cited_lines(element.source_hint) if n in lines]
    if not cited:
        return ""

    def numbers(texts: Iterable[str | None]) -> Counter[str]:
        plain = (_dashed(t) for t in texts if t)
        return Counter("".join(n.split()) for t in plain for n in _NUMBER.findall(t))

    # (a dash set apart from the number after it is its sign, or an empty cell)
    unsure = [
        t
        for t in cited
        if _MATHRUN.search(t)
        or UNNAMED in t
        or NOT_TEXT.search(t)
        or _DASH_APART.search(_dashed(t))
    ]
    printed = numbers(t for t in cited if t not in unsure)
    read = numbers(cell.text for cell in grid.cells if not cell.latex)
    said_too = numbers(
        [grid.caption, element.caption, element.equation_label, *unsure]
        + [cell.latex for cell in grid.cells]
        + [note.text for note in element.notes]
    )
    # (nor do they say which sign a number has)
    either = Counter[str]()
    for n, times in said_too.items():
        either.update(
            {f"{sign}{n.strip('-%')}{of}": times for sign in ("", "-") for of in ("", "%")}
        )
    absent = list((printed - read - either).elements())
    # (a value of a cell that spans rows may be printed once and read in each)
    other = [n for n in read if n not in printed and n not in either]
    if not absent and not other:
        return ""
    said = [
        ", ".join(ns[:_NUMBERS_NAMED]) + (", …" if ns[_NUMBERS_NAMED:] else "") or "none"
        for ns in (absent, other)
    ]
    return (
        "The numbers of this table are not those of the page's own text. Only in the page's own "
        f"text: {said[0]}. Only in the reading: {said[1]}."
    )


# ----------------------------------------------------------------- the lost lines put back


def _line_words(layer: _Layer) -> dict[int, str]:
    return {n: _run([layer.words[i].folded for i in at]) for n, at in _by_line(layer).items()}


def _edge(layer: _Layer) -> dict[int, str]:
    """The lines at the page's head and foot, with their words: in the band, or with no other
    text above them, or below (a small book page printed on a large sheet)."""
    band = HEAD_BAND * layer.height
    lines = _line_words(layer)
    boxes = {n: layer.boxes[n] for n in lines}
    first = min((b[3] for b in boxes.values()), default=0.0)
    last = max((b[1] for b in boxes.values()), default=layer.height)
    return {
        n: lines[n]
        for n, b in boxes.items()
        if b[3] <= band or b[1] >= layer.height - band or b[1] < first or b[3] > last
    }


def _left_out_rightly(
    built: Built, layer: _Layer, elsewhere: str, repeated: Mapping[str, int]
) -> set[int]:
    """The lines that are no loss. At the page's edge: a running head or foot by the reader's own
    word, or a line another page has (they are read once, where the document starts:
    `page_reader_build.keep_head`). Anywhere, of the lines the reader says it left out: one the
    document has more than once (`repeated`: the foot of each slide on a sheet), and one in the
    margin (a printer's mark)."""
    edge = _edge(layer)
    head = _named(built, running=True)
    band = MARGIN_BAND * layer.height
    out = {n for n, words in edge.items() if n in head or words in elsewhere}
    for n, words in _line_words(layer).items():
        box = layer.boxes[n]
        margin = box[3] <= band or box[1] >= layer.height - band
        if (n in head and words in elsewhere) or (
            n in _named(built) and (margin or repeated.get(words, 0) > 1)
        ):  # (a running head taller than the edge's band)
            out.add(n)
    return out


def _described(built: Built, layer: _Layer, words: Mapping[int, set[str]]) -> set[int]:
    """The lines whose missing words (`words`) are in one figure's description: its own labels,
    in or beside its box, or a longer line the description has as it stands."""
    found: set[int] = set()
    for element in built.elements:
        fix = built.fixes.get(element.id)
        if fix is None or fix.figure is None:
            continue
        said = [
            w.folded
            for text in _strings(fix.figure.model_dump(exclude={"first_reading", "crop"}))
            for w in _words(text, 0)
        ]
        known, stream = set(said), _run(said)
        x0, y0, x1, y1 = element.bbox
        for line, lost in words.items():
            box = layer.boxes[line]
            pad = 2 * (box[3] - box[1])
            beside = _inside(box, [(x0 - pad, y0 - pad, x1 + pad, y1 + pad)])
            if (beside and lost <= known) or _run(
                [layer.words[i].folded for i in _by_line(layer)[line]]
            ) in stream:
                found.add(line)
    return found


def _copies(layer: _Layer, whole: Mapping[int, str]) -> dict[int, int]:
    """How many times the page prints the words of each line. Two on the same spot are one: a
    PDF can draw a line twice to make it bold."""
    spots: dict[str, list[tuple[float, float]]] = {}
    for line, words in whole.items():
        x0, y0, x1, y1 = layer.boxes[line]
        middle, near = ((x0 + x1) / 2, (y0 + y1) / 2), (y1 - y0) / 2
        seen = spots.setdefault(words, [])
        if not any(abs(x - middle[0]) < near and abs(y - middle[1]) < near for x, y in seen):
            seen.append(middle)
    return {line: len(spots[words]) for line, words in whole.items()}


def _lost_lines(
    built: Built,
    layer: _Layer,
    missing: set[int],
    excused: Collection[int],
    apart: Collection[int] = (),
) -> set[int]:
    """The lines whose words the page lacks: `LOST_WORDS` ordinary words of one line; or, with one
    ordinary word, a line of a table none of whose words is there (a cell), and a line, or lines
    in a row, that no element cites and most of whose words are not there ("4. Define momentum."),
    but for the lines `apart` (a figure's labels). Not a line whose words stand together on the
    page as often as the PDF prints them, nor one that was read otherwise: the text that cites it
    has as many words that neither its lines nor a line nobody cites has, each counted for one
    line, those with the least to explain first."""
    lf = [w.folded for w in layer.words]
    lines = _by_line(layer)
    cited = {n for e in built.elements for n in cited_lines(e.source_hint)}
    # The words each line stores, with those that go on from it: a word cut at the end of a line is
    # stored in pieces.
    pieces = {
        n: {"".join(lf[i : i + k]) for i in at for k in range(1, _SPLIT + 1)}
        for n, at in lines.items()
    }
    uncited = set[str]().union(*(words for n, words in pieces.items() if n not in cited))
    out = _output(built)
    gone = {n: [i for i in at if i in missing] for n, at in lines.items()}
    unexplained = {n: len(at) for n, at in gone.items()}
    for index, element in enumerate(built.elements):
        own = cited_lines(element.source_hint)
        stored = uncited.union(*(pieces.get(n, ()) for n in own))
        other = sum(w.owner == index and w.start >= 0 and w.folded not in stored for w in out)
        short = {n for n in own if unexplained.get(n)}
        for line in sorted(short, key=lambda n: (unexplained[n], n)):
            read = min(unexplained[line], other)
            unexplained[line] -= read
            other -= read
    said = _run([w.folded for w in out])
    whole = _line_words(layer)
    copies = _copies(layer, whole)

    def there(line: int) -> bool:
        return len(re.findall(f"(?={re.escape(whole[line])})", said)) >= copies[line]

    cells = {n for e in built.elements if e.kind is Kind.TABLE for n in cited_lines(e.source_hint)}
    found: set[int] = set()
    words: dict[int, set[str]] = {}
    for line, at in gone.items():
        plain = [lf[i] for i in at if ordinary(lf[i])]
        cell = line in cells and line not in apart and len(at) == len(lines[line])
        # (a line some words of which are read otherwise lacks only the words left over)
        if line in excused or min(len(plain), unexplained[line]) < (1 if cell else LOST_WORDS):
            continue
        # (a table that goes on in a second column prints its head again: one is enough)
        if not (whole[line] in said if cell else there(line)):
            found.add(line)
            words[line] = set(plain)
    order = {n: k for k, n in enumerate(whole)}
    unsaid = [
        n
        for n, at in lines.items()
        if n not in cited and n not in excused and n not in apart
        if 2 * len(gone[n]) > len(at) and not there(n)
    ]
    for _, group in groupby(enumerate(unsaid), key=lambda pair: order[pair[1]] - pair[0]):
        row = [n for _, n in group]
        if any(ordinary(lf[i]) for n in row for i in gone[n]):
            found.update(row)
            words.update({n: {lf[i] for i in gone[n]} for n in row})
    return found - _described(built, layer, words)


def _stretches(
    layer: _Layer, lines: Collection[int], missing: set[int], apart: Collection[int]
) -> list[range]:
    """The stretches of words the lost `lines` hold, in order: from a line's first missing word
    to its last (the whole of a line that misses most of its words: the page has the others for
    another place), with the missing words that go on from it into the lines beside it, but for
    the lines `apart`, which are no part of the text (a running head, a figure's labels)."""
    at: dict[int, list[int]] = {}
    for number, words in _by_line(layer).items():
        gone = [i for i in words if i in missing]
        at[number] = words if 2 * len(gone) > len(words) else gone
    missing = {i for n, words in at.items() if n in lines or n not in apart for i in words}
    found: list[range] = []
    for line in sorted(lines, key=lambda n: at[n][0]):
        first, stop = at[line][0], at[line][-1] + 1
        while first - 1 in missing:
            first -= 1
        while stop in missing:
            stop += 1
        if found and first <= found[-1].stop:
            found[-1] = range(found[-1].start, max(stop, found[-1].stop))
        else:
            found.append(range(first, stop))
    return found


@dataclass
class _Lost:
    """A paragraph of lost words, as the page prints them."""

    lines: list[int]
    text: str
    box: BBox
    unsure: bool = False  # its words in a row may not be what the page shows


def _garbled(lost: _Lost) -> bool:
    """Are few of its words words ("r_;, Kq+ +o graph 7' s")? On a scanned page with handwriting
    such a line is what an OCR program made of it."""
    words = lost.text.split()
    return sum(w.strip(".,;:!?()\"'").isalpha() and len(w) > 2 for w in words) * 3 < len(words)


def _joined(before: str, after: str) -> str:
    """Two printed lines as one text: a word cut at a hyphen is one word, and keeps the hyphen
    only when it is a compound's."""
    if not re.search(r"[^\W\d_][-\u2010]$", before) or hyphens.is_suspended(before, after):
        return f"{before} {after}"
    cut = after[:1].islower() and not hyphens.keeps_hyphen(before, after)
    return f"{before[:-1] if cut else before}{after}"


def _paragraphs(layer: _Layer, stretch: range, cited: Collection[int]) -> list[_Lost]:
    """The printed text of a lost stretch, a paragraph for each block of its lines: a line that
    starts lower than the next, or a gap between them, starts another."""
    words = layer.words
    first, last = words[stretch.start], words[stretch.stop - 1]
    owners = {words[i].owner for i in stretch}
    # (the formulas between two lost lines are lost with them, unless an element cites them)
    owners |= {n for n in layer.wordless - set(cited) if first.owner < n < last.owner}
    found: list[_Lost] = []
    for number in sorted(owners):
        text = layer.lines[number]
        unsure = (
            number in layer.wordless
            or number in layer.uneven
            or _has_maths(text)
            or bool(_MATH_ALNUM.search(text))
            or _ruled(layer, number)
        )
        starts = (
            number != first.owner or not stretch.start or words[stretch.start - 1].owner != number
        )
        ends = (
            number != last.owner
            or stretch.stop == len(words)
            or words[stretch.stop].owner != number
        )
        text = _printed(text[0 if starts else first.start : None if ends else last.end])
        box = layer.boxes[number]
        height = box[3] - box[1]
        above = found[-1] if found else None
        if above is not None:
            before = layer.boxes[above.lines[-1]]
            same_row = min(box[3], before[3]) - max(box[1], before[1]) > height / 2
            follows = -height / 2 < box[1] - before[3] < height and (
                box[0] < before[2] and before[0] < box[2]
            )
            if same_row or follows:
                # (pieces of one row at two heights, or a fraction's bar between two lines)
                apart = (
                    abs(box[3] - before[3]) > page_reader.LEVEL * height
                    if same_row
                    else _ruled(layer, above.lines[-1], number)
                )
                above.lines.append(number)
                above.unsure = above.unsure or unsure or apart
                above.text = _joined(above.text, text)
                above.box = (
                    min(above.box[0], box[0]),
                    min(above.box[1], box[1]),
                    max(above.box[2], box[2]),
                    max(above.box[3], box[3]),
                )
                continue
        found.append(_Lost([number], text, box, unsure))
    return found


def _place(elements: Sequence[Element], lost: _Lost) -> int:
    """Where a lost paragraph goes among the page's elements: after the one that cites the
    nearest line before it, else before the first that cites a later one, else by its box."""
    line, top = lost.lines[0], lost.box[1]
    before: dict[int, int] = {}
    after: list[int] = []
    for index, element in enumerate(elements):
        cited = cited_lines(element.source_hint)
        if earlier := [n for n in cited if n < line]:
            before[index] = max(earlier)
        elif cited:
            after.append(index)
    if before:
        nearest = max(before.values())
        ties = [i for i, n in before.items() if n == nearest]
        above = [i for i in ties if elements[i].bbox[1] <= top]
        index = above[-1] if above else ties[0]
        inside = {elements[index].id}
        index += 1
        while index < len(elements) and elements[index].parent_id in inside:
            index += 1
        return index
    if after:
        return after[0]
    return max((i + 1 for i, e in enumerate(elements) if e.bbox[1] <= top), default=0)


def _put_back(built: Built, losses: Sequence[_Lost]) -> None:
    """Each lost paragraph as an element of the page, in place: with an optional note when its
    words can be read one way only, else (`_Lost.unsure`) with a decision."""
    used = [int(n) for e in built.elements for n in re.findall(r"-e(\d+)", e.id)]
    for number, lost in enumerate(losses, max(used, default=-1) + 1):
        at = _place(built.elements, lost)
        inside = None
        if 0 < at < len(built.elements):
            above, below = built.elements[at - 1], built.elements[at]
            above = next((e for e in built.elements if e.id == above.parent_id), above)
            if below.item_level or (below.kind is Kind.LIST_ITEM and not below.list_start):
                inside = above.list_level if above.kind is Kind.LIST_ITEM else above.item_level
        element = Element(
            id=f"p{built.page + 1}-e{number}",
            kind=Kind.PARAGRAPH,
            page=built.page,
            bbox=lost.box,
            order=0,
            text=lost.text,
            reasons=[IMAGE_PAGE_REASON],
            source_hint=",".join(f"L{n}" for n in lost.lines),
            item_level=inside,
        )
        built.elements.insert(at, element)
        if not lost.unsure:
            added = Check(
                name="page_reader.lines", passed=False, severity="warning", code=LINES_ADDED_CODE
            )
            built.fixes[element.id] = Fix(
                element_id=element.id,
                kind=element.kind,
                status=Status.ACCEPTED,
                review="optional",
                checks=[added],
            )
            continue
        built.fixes[element.id] = Fix(
            element_id=element.id,
            kind=element.kind,
            status=Status.NEEDS_REVIEW,
            review=triage.required(LINES_MISSING_REASON, element.kind, element_id=element.id),
            sources=["text"],
            reason=LINES_MISSING_REASON,
        )
    built.elements[:] = [e.model_copy(update={"order": i}) for i, e in enumerate(built.elements)]


# ----------------------------------------------------------------------------------- the pass


def _restore(built: Built, layer: _Layer, elsewhere: str, counts: Counter[str]) -> None:
    """Put back what stands between two words that agree, and note the numbers that differ, in
    place."""
    out = _output(built)
    elements = list(built.elements)
    restores: dict[int, list[tuple[int, str]]] = {}
    for gap in _dropped(layer.words, out, elsewhere):
        found = _restorable(gap, layer, out, built)
        if found is not None:
            restores.setdefault(found[0], []).append((found[1], found[2]))
    for index, places in restores.items():
        for at, words in sorted(places, reverse=True):  # right to left: earlier offsets stand
            elements[index] = _noted(
                _insert(elements[index], at, words),
                _restored_note(words),
                at=at + len(words),
            )
            counts["layer_restored"] += 1
    for index, element in enumerate(elements):
        for at, printed, read in _changed_numbers(element, layer.lines):
            elements[index] = _noted(
                elements[index],
                f"The page's own text has “{printed}” where the reading has “{read}”.",
                at=at,
            )
            counts["layer_numbers_noted"] += 1
        fix = built.fixes.get(element.id)
        grid = fix.table.grid if fix is not None and fix.table is not None else None
        if grid is not None and (differ := _table_numbers(element, grid, layer.lines)):
            elements[index] = _noted(elements[index], differ)
            counts["layer_tables_noted"] += 1
    built.elements[:] = elements


def check_pages(
    pdf_bytes: bytes,
    built: Mapping[int, Built],
    laid: Sequence[Element],
    ledgers: Mapping[int, PageLedger] | None = None,
) -> dict[int, Counter[str]]:
    """Compare every page the reader built with its text layer, and put back or note what it
    finds, in place. `laid`: what layout read of the whole document: its elements on the pages the
    reader did not build are, with the other built pages' own text, "elsewhere" for the moved
    rule. `ledgers`: what layout let go of on each page (`PageLedger`), whose furniture the check
    leaves out. Returns the counts by page, for `record_counts`."""
    rest = letters(e for e in laid if e.page not in built)
    streams = {n: letters(b.elements) for n, b in built.items()}
    wrong = stored_wrongly(pdf_bytes, built)
    counts: dict[int, Counter[str]] = {n: Counter() for n in sorted(built)}
    compared: dict[int, tuple[_Layer, str, set[int]]] = {}
    repeated: Counter[str] = Counter()  # the lines of all the pages, by their words

    def on_page(number: int, step: Callable[[int], None]) -> None:
        started = time.perf_counter()
        try:
            step(number)
        except Exception as exc:  # report and repair only: a page it cannot judge is left as built
            log.warning("layer check failed on page %d: %s", number, type(exc).__name__)
            counts[number]["layer_skipped_failed"] += 1
        counts[number]["layer_ms"] += int((time.perf_counter() - started) * 1000)

    def compare(number: int) -> None:
        ledger = (ledgers or {}).get(number)
        furniture = ledger.lost.get("furniture", ()) if ledger is not None else ()
        layer = _layer(pdf_bytes, number, furniture, wrong)
        skipped = layer.skipped
        if not skipped and max(len(layer.words), len(_output(built[number]))) > MAX_TOKENS:
            skipped = "too_long"
        if skipped:
            counts[number][f"layer_skipped_{skipped}"] += 1
            return
        if not layer.clean:
            counts[number]["layer_unclean"] += 1
        counts[number]["layer_letters"] += sum(len(w.folded) for w in layer.words)
        elsewhere = rest + " ".join(s for n, s in streams.items() if n != number)
        repeated.update(_line_words(layer).values())
        _restore(built[number], layer, elsewhere, counts[number])
        compared[number] = layer, elsewhere, _missing(layer, built[number])

    def put_back(number: int) -> None:
        page = built[number]
        layer, elsewhere, missing = compared[number]
        # a stretch with a decision of its own already
        asked = [e.bbox for e in page.elements if IMAGE_PAGE_OMISSION_REASON in e.reasons]
        excused = _left_out_rightly(page, layer, elsewhere, repeated) | {
            n for n, box in layer.boxes.items() if layer.fonts[n] in unread or _inside(box, asked)
        }
        figures = [e.bbox for e in page.elements if e.kind is Kind.FIGURE and not is_original(e)]
        labels = {n for n, box in layer.boxes.items() if _inside(box, figures)}
        lines = _lost_lines(page, layer, missing, excused, labels)
        cited = {n for e in page.elements for n in cited_lines(e.source_hint)}
        losses = [
            lost
            for stretch in _stretches(layer, lines, missing, excused | labels)
            for lost in _paragraphs(layer, stretch, cited)
        ]
        if any(e.medium == "handwritten" for e in page.elements):
            guessed = [lost for lost in losses if _garbled(lost)]
            if guessed and page_is_picture(pdf_bytes, number):
                counts[number]["layer_garbled"] += len(guessed)
                for lost in guessed:
                    at = max(_place(page.elements, lost) - 1, 0)
                    page.elements[at] = _noted(page.elements[at], _garbled_note(lost.text))
                losses = [lost for lost in losses if lost not in guessed]
        if losses:
            _put_back(page, losses)
            counts[number]["layer_lost"] += len(losses)

    for number in counts:
        on_page(number, compare)
    unread = _unread_fonts((x, built[n], missing) for n, (x, _, missing) in compared.items())
    for number in compared:
        on_page(number, put_back)
    return counts

"""The page reader's words against the page's own text layer, at $0 (OP-46 step 2, "Fix 2").

The reader is told to reproduce a typed page and sometimes leaves words out without saying so
(OP-46: four words of an author's grammar slips on one page, in a run of 36 typed pages). A
page whose text layer is visible and decodes cleanly has those words in it, so the answer can be
compared with them without a model. This runs on the pages the reader built (`run`, after the
pass and before the steps), and only on a page where the layer is the page's own words. That
is every page the reader built, whichever pass built it: a page of the reader's route and a page
of the image-page pass (`image_page` / ADR 0007) are both checked, the image-page pages only
counted (`layer_unrestored`: they have no `data-src` lines to restore into):

- Scope. Not a page with hidden, covered or unseen text (`PageTypeResult.text.left_out`), not a
  turned or /Rotate'd page, not one whose text layer has too many characters it cannot name, and
  not a page too long to align in a moment. Each skip has a code in the page's counts.
- What is compared. The layer's lines as the reader was shown them (`page_reader.layer_lines`,
  so the numbers are the ones a `data-src` cites), minus lines that rules independent of the
  model leave out: page furniture (the lines layout's own ledger let go of as running heads,
  footers and page numbers, `PageLedger.lost["furniture"]`, matched by their glyph ids; and, as a
  fallback, a line of page digits in the top or bottom `PAGE_NUMBER_BAND` of the page, as
  `layout.furniture` finds them), the running-head and footer strips
  (`layout.furniture.MARGIN_BAND`), lines inside layout's own figure and picture boxes or the
  reading's figures that no block of the reading cites (a block that cites one, a ruled table
  or a boxed example, is compared with it), lines holding a character the layer cannot name,
  and maths-font runs. A line the reader listed in
  `left_out` as not on the page is compared like any other: a visible, cleanly decoded line is
  on the page.
- How. The layer's words (letters and digits) are aligned with the words of everything the page
  built (text, list markers, equation LaTeX with its commands taken out, table cells) as
  sequences of words; only inside a stretch the words do not settle (a ligature or a hyphen split
  a word, MathML splits maths into one-letter tokens) are the letters aligned. A stretch of 3 or
  more layer characters (or any digit) with no partner is a flag, unless:
  every line it touches has `MOVED_MIN` or more letters and appears in the page's output as a
  run of the same words (the line moved: a short line such as "Figure 2" is not enough, so a
  dropped short line is never excused by an equal-looking one elsewhere); or the stretch has
  `MOVED_MIN` or more letters and the same run of words is found elsewhere in the document (a
  caption or footnote moved to another page); or the stretch has `MOVED_MIN` or more letters
  and stands as a run of the same words in one stretch of the page's output that has no layer
  partner either (moved within the page).
- 2a, restore. Only when a flag is whole words missing between two words that align, all of one
  layer line without a maths, raised or lowered run, and those two aligning words are next to
  each other, one space apart, in the text of one paragraph or list item whose `data-src` cites
  that line, with no run boundary, note, link, colour or script run between them. The restored
  words are the layer's own characters (sliced from the line, never from the letter stream) and
  every offset after them is moved.
  A restore never takes a slice with a character drawn as a maths letter or digit. A restore
  makes a note of kind "layer" (the words put back, a power or subscript as `x^2`, never the
  LaTeX braces). The notes are the reviewer's: they are on the review screen and never in the
  student's file (`inline_text.STUDENT_NOTE_KINDS` is the "look" kind only), and the job page
  says how many pages have one (`notices.LAYER_WORDS_NOTED`).
- 2b, every other flag is counted (`layer_unrestored`). Flags sharing layer lines are one group; a
  group of `DROP_MIN` letters or more (one stretch, or stretches holding `LINE_SHARE` of their
  lines' letters), or of whole lines no equation cites (a table's row), is a dropped stretch; it
  becomes the required decision the product has for writing the reading left out
  (`image_page.omitted_region`) at its place in the reading, with a "layer" note of the layer's
  words for the reviewer (`LAYER_DECISION_REASON`: those words were not put back). Shorter groups
  are counted only: in a blind check of the notes on census pages (2026-12-11) 1 of 12 was a real
  loss; the rest were words the reader wrote in another block, running heads outside the margin band
  and pieces of equations. Two more excuses keep those out of the decisions: a whole line found once
  among the output's own unpartnered runs (a margin mark moved beside its question), and whole lines
  of a figure's labels that its description gives. Right-to-left lines are compared in reading order
  and combining marks stay in their word.

The counts go on the page's reader counts like the other page checks (`record_counts`): letters
compared, flags, restored, unrestored, the skip code, milliseconds. Never a word of the
document: a restore's note carries the words put back to the reviewer's screen only.
"""

from __future__ import annotations

import difflib
import logging
import re
import time
import unicodedata
from collections import Counter
from collections.abc import Callable, Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Final

from readablestem.core.types import (
    INLINE_MARKER_RE,
    LAYER_DECISION_REASON,
    BBox,
    Element,
    Fix,
    Kind,
    Note,
)
from readablestem.pipeline import image_page, layout, page_reader
from readablestem.pipeline.image_page import Built
from readablestem.pipeline.layout import access
from readablestem.pipeline.layout.furniture import MARGIN_BAND, box_zone, is_page_digits
from readablestem.pipeline.layout.ownership import PageLedger
from readablestem.pipeline.output_chars import GAP
from readablestem.pipeline.page_type import PageTypeResult

log = logging.getLogger(__name__)


def unknown(ch: str) -> bool:
    """A glyph the text layer cannot name (U+FFFD, the gap mark, private use, unassigned)."""
    return ch in ("�", GAP) or unicodedata.category(ch) in ("Co", "Cn", "Cc")


LETTERS_MIN: Final = 3  # a stretch with no partner shorter than this is not a flag (a digit is)
MOVED_MIN: Final = 20  # a stretch this long found whole elsewhere in the document was moved
UNDECODED_SHARE: Final = 0.05  # share of the layer's characters it cannot name: not a clean layer
MAX_TOKENS: Final = 4000  # words (layer or output) past which a page is not aligned
FIGURE_SHARE: Final = 0.8  # a figure box this much of the page is the page's picture: not a figure
DROP_MIN: Final = 20  # a flag of this many letters the check cannot restore asks a person
LINE_SHARE: Final = 0.5  # flags of one line holding this share of its letters: the line is lost


def _marks() -> str:
    """The combining marks `\\w` does not match (an accent typed as its own character, an
    Arabic or Devanagari vowel sign), as the body of a character class: a mark belongs to the
    word it sits on, so "Cafe" and a combining acute are one word, as "Café" is."""
    marks = [
        c
        for c in map(chr, range(0x300, 0x10000))
        if unicodedata.category(c).startswith("M") and not re.match(r"\w", c)
    ]
    ranges: list[list[str]] = []
    for c in marks:
        if ranges and ord(c) == ord(ranges[-1][1]) + 1:
            ranges[-1][1] = c
        else:
            ranges.append([c, c])
    return "".join(re.escape(a) if a == b else f"{re.escape(a)}-{re.escape(b)}" for a, b in ranges)


_TOKEN = re.compile(f"(?:[^\\W_]|[{_marks()}])+")
_MATHRUN = re.compile(r"⟨[^⟩]*⟩|\^\{[^}]*\}|_\{[^}]*\}")
_MATH_ALNUM = re.compile("[\U0001d400-\U0001d7ff]")  # letters and digits drawn as maths symbols
_COMMAND = re.compile(r"\\[A-Za-z]+")
_CITES = re.compile(r"L(\d+)(?:\s*-\s*L?(\d+))?")
_TEXT_KINDS = frozenset({Kind.PARAGRAPH, Kind.LIST_ITEM})


def fold(text: str) -> str:
    """A word as the layer and the output compare it: ligatures spelled out, case folded."""
    return unicodedata.normalize("NFKC", text).casefold()


# ------------------------------------------------------------------------------ the layer


@dataclass(frozen=True)
class _Word:
    folded: str
    start: int  # offsets of the word in its line's text (or the element's text)
    end: int
    owner: int  # the layer line's number, or the index of the output element


def _words(text: str, owner: int) -> list[_Word]:
    return [_Word(fold(m.group()), m.start(), m.end(), owner) for m in _TOKEN.finditer(text)]


@dataclass
class _Layer:
    lines: dict[int, str]  # number -> the line's text as the reader was shown it
    words: list[_Word]  # the words of the lines that are compared, in order
    skipped: str = ""  # why the page is not compared ("" when it is)
    boxes: dict[int, BBox] = field(default_factory=dict)  # number -> the line's box


def _right_to_left(text: str) -> bool:
    """A line mostly in a right-to-left script (Arabic, Hebrew): the text layer gives its words
    in the order they are drawn, left to right, which is the reverse of the order they are
    read."""
    kinds = [unicodedata.bidirectional(c) for c in text]
    return sum(k in ("R", "AL") for k in kinds) > sum(k == "L" for k in kinds)


def _cites(hint: str | None) -> set[int]:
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


def _layer(
    pdf_bytes: bytes,
    page: int,
    furniture: Collection[int] = (),
    cited: Collection[int] = (),
    pictures: Sequence[BBox] = (),
) -> _Layer:
    """The compared words of a page's text layer, or why it is not compared. `furniture`: the
    page's glyph ids that layout let go of as furniture (`PageLedger.lost["furniture"]`).
    `cited`: the lines a block of the reading (not a figure) cites as its own: a line inside a
    layout figure box that a block cites is that block's text (a ruled table, a boxed worked
    example: layout boxes them as figures), and is compared. `pictures`: the boxes of the
    reading's own figures; a line in one that no block cites is the figure's text, as a line in
    layout's figure box is."""
    check = layout.check_page(pdf_bytes, page)
    if check is None:
        return _Layer({}, [], "no_page")
    if access.page_rotation(pdf_bytes, page):
        return _Layer({}, [], "rotated")
    lines = page_reader.layer_lines(access.page_blocks(pdf_bytes, page))
    if not lines:
        return _Layer({}, [], "no_layer")
    page_area = check.width * check.height
    figures = [
        b
        for b in [*check.figures, *pictures]
        if (b[2] - b[0]) * (b[3] - b[1]) < FIGURE_SHARE * page_area
    ]
    furnished = _furniture_boxes(check, furniture)
    total = sum(len(line.text) for line in lines)
    undecoded = sum(1 for line in lines for ch in line.text if unknown(ch))
    if total and undecoded / total > UNDECODED_SHARE:
        return _Layer({}, [], "layer_not_clean")
    words: list[_Word] = []
    for line in lines:
        x0, y0, x1, y1 = line.bbox
        if y1 < MARGIN_BAND * check.height or y0 > (1 - MARGIN_BAND) * check.height:
            continue  # running head, footer or page number
        cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
        if line.number not in cited and any(
            a <= cx <= c and b <= cy <= d for a, b, c, d in figures
        ):
            continue  # the figure's own text
        if any(a <= cx <= c and b <= cy <= d for a, b, c, d in furnished):
            continue  # a running head or foot, a page number, a watermark
        if any(unknown(ch) for ch in line.text):
            continue
        prose = _MATHRUN.sub(lambda m: " " * len(m.group()), line.text)
        prose = _MATH_ALNUM.sub(" ", prose)  # a maths symbol in a text font is maths, not a word
        found = _words(prose, line.number)
        words += found[::-1] if _right_to_left(line.text) else found
    return _Layer(
        {line.number: line.text for line in lines},
        words,
        "" if words else "no_lines",
        {line.number: line.bbox for line in lines},
    )


# ----------------------------------------------------------------------------- the output


def _latex_words(latex: str | None, owner: int) -> list[_Word]:
    """The words of some LaTeX with its commands taken out, with no offsets in any text."""
    if not latex:
        return []
    return [_Word(w.folded, -1, -1, owner) for w in _words(_COMMAND.sub(" ", latex), owner)]


def _plain_words(text: str | None, owner: int) -> list[_Word]:
    return [_Word(w.folded, -1, -1, owner) for w in _words(text or "", owner)]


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
    out: list[_Word] = []
    for index, e in enumerate(built.elements):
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
            out += _plain_words(note.text, index)
        fix = built.fixes.get(e.id)
        if e.kind is Kind.TABLE and fix is not None and fix.table is not None:
            for cell in fix.table.grid.cells:
                out += _plain_words(cell.text, index)
                out += _latex_words(cell.latex, index)
            out += _plain_words(fix.table.grid.caption, index)
            out += _latex_words(fix.table.grid.caption_latex, index)
    return out


def letters(elements: Iterable[Element]) -> str:
    """The words of the elements' own text, one space between and around them (the document's,
    for the "moved elsewhere" rule, which matches a run of whole words); formulas and tables
    are not in it."""
    words = [
        w.folded for e in elements if e.kind is not Kind.FIGURE for w in _words(e.text or "", 0)
    ]
    return f" {' '.join(words)} " if words else " "


# --------------------------------------------------------------------------- the alignment


@dataclass
class Flag:
    """A stretch of the layer's words (`first` to `stop`) the output has no partner for."""

    first: int
    stop: int
    at: int  # the output word index the gap is at: the words before it are `out[:at]`
    pure: bool  # whole words with the output's words equal on both sides, nothing in between
    stretch: str


def _run(words: Sequence[str]) -> str:
    """Whole words as one string a run of whole words can be looked for in."""
    return f" {' '.join(words)} "


def _flags(
    layer: list[_Word], out: list[_Word], elsewhere: str, described: Collection[str] = ()
) -> list[Flag]:
    """The stretches of the layer's words the output has no partner for, less those it can
    account for. `described`: the words of the page's figure descriptions."""
    ostream = _run([w.folded for w in out])
    by_line: dict[int, list[str]] = {}
    for w in layer:
        by_line.setdefault(w.owner, []).append(w.folded)
    lf = [w.folded for w in layer]
    of = [w.folded for w in out]
    flags: list[Flag] = []
    matcher = difflib.SequenceMatcher(None, lf, of, autojunk=False)
    opcodes = matcher.get_opcodes()
    # The output's words that have no partner among the layer's, page-wide (a block, a table's
    # cell or a figure's caption anywhere on the page), as the runs they stand in: a stretch the
    # layer has that one of these runs holds whole was moved or written elsewhere, not left out.
    spare: list[tuple[int, str]] = [
        (j1, _run(of[j1:j2])) for tag, _i1, _i2, j1, j2 in opcodes if tag in ("insert", "replace")
    ]
    # The same runs, each taken once by the lines it accounts for (`_take`).
    untaken = list(spare)
    for tag, i1, i2, j1, j2 in opcodes:
        if tag == "delete":
            runs = [(i1, i2, j1, True)]
        elif tag == "replace":
            runs = [(a, b, j1, False) for a, b in _letter_gaps(lf[i1:i2], of[j1:j2], i1)]
        else:
            continue
        for a, b, at, pure in runs:
            stretch = "".join(lf[a:b])
            if len(stretch) < LETTERS_MIN and not any(c.isdigit() for c in stretch):
                continue
            touched = {layer[k].owner for k in range(a, b)}
            if all(
                sum(map(len, by_line[t])) >= MOVED_MIN and _run(by_line[t]) in ostream
                for t in touched
            ):
                continue  # every line it touches stands whole on the page: moved
            if len(stretch) >= MOVED_MIN and _run(lf[a:b]) in elsewhere:
                continue  # found whole elsewhere in the document: moved
            # (a stretch shorter than MOVED_MIN letters is never excused here: a word of a line the
            # reader dropped is likely to stand in some other block of the page by chance)
            if len(stretch) >= MOVED_MIN and any(
                start != j1 and _run(lf[a:b]) in text for start, text in spare
            ):
                continue  # the page has these words as a run elsewhere, with no partner there
            segments = _segments(layer, a, b)
            whole = all(words == by_line[line] for line, words in segments)
            if whole and _take(untaken, j1, [words for _, words in segments]):
                continue  # each of its whole lines stands elsewhere on the page, unpartnered
            if whole and described and all(w in described for w in lf[a:b]):
                continue  # whole lines of a figure's labels, given in its description
            flags.append(Flag(a, b, at, pure, stretch))
    return flags


def _segments(layer: Sequence[_Word], first: int, stop: int) -> list[tuple[int, list[str]]]:
    """The words of a stretch, line by line: (line number, its words in the stretch)."""
    out: list[tuple[int, list[str]]] = []
    for k in range(first, stop):
        if k == first or layer[k].owner != layer[k - 1].owner:
            out.append((layer[k].owner, []))
        out[-1][1].append(layer[k].folded)
    return out


def _take(untaken: list[tuple[int, str]], at: int, segments: Sequence[Sequence[str]]) -> bool:
    """Whether every line's words of a stretch (each the whole of its line, the caller's check)
    stand as a run in one of the output's runs that
    have no partner in the layer (not the one at the stretch's own place, `at`), each run of
    words taken once: a short line moved to its place in the reading (a mark in the margin
    read beside its question) is accounted for by its own words, and a dropped line is not
    accounted for by words another line of the layer already explains. On success the runs
    are taken out of `untaken`."""
    left = list(untaken)
    for words in segments:
        run = _run(words)
        for n, (start, text) in enumerate(left):
            if start != at and run in text:
                left[n] = (start, text.replace(run, " ", 1))
                break
        else:
            return False
    untaken[:] = left
    return True


def _letter_gaps(layer: Sequence[str], out: Sequence[str], base: int) -> list[tuple[int, int]]:
    """Inside a stretch the words do not settle: the ranges (layer word indices, whole-sequence
    numbering from `base`) whose letters have no partner among the output's letters."""
    starts: list[int] = []
    stream = ""
    for w in layer:
        starts.append(len(stream))
        stream += w
    other = "".join(out)
    gaps: list[tuple[int, int]] = []
    matcher = difflib.SequenceMatcher(None, stream, other, autojunk=False)
    for tag, i1, i2, *_ in matcher.get_opcodes():
        if tag not in ("delete", "replace"):
            continue
        first = max(k for k, s in enumerate(starts) if s <= i1)
        last = max(k for k, s in enumerate(starts) if s < i2)
        if gaps and gaps[-1][1] > first + base:
            gaps[-1] = (gaps[-1][0], last + base + 1)
        else:
            gaps.append((first + base, last + base + 1))
    return gaps


# ------------------------------------------------------------------------------ the repair


def _restorable(
    flag: Flag, layer: list[_Word], out: list[_Word], lines: dict[int, str], built: Built
) -> tuple[int, int, str] | None:
    """(element index, offset of the right-hand word, words to put there) when the flag meets
    every condition of 2a, else None."""
    i1, i2 = flag.first, flag.stop
    j = flag.at
    if not flag.pure or i1 == 0 or i2 >= len(layer) or j < 1 or j >= len(out):
        return None
    line = layer[i1].owner
    if any(layer[k].owner != line for k in range(i1 - 1, i2 + 1)):
        return None
    text = lines[line]
    if any(mark in text for mark in ("⟨", "^{", "_{")) or any(unknown(c) for c in text):
        return None
    left, right = out[j - 1], out[j]
    if left.owner != right.owner or left.start < 0 or right.start < 0:
        return None
    if left.folded != layer[i1 - 1].folded or right.folded != layer[i2].folded:
        return None
    element = built.elements[left.owner]
    if element.kind not in _TEXT_KINDS or element.preformatted or element.term_end is not None:
        return None
    if element.links or element.colour_runs or element.script_runs:
        return None
    if line not in _cites(element.source_hint):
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


def _owner(out: list[_Word], at: int) -> int:
    """The index of the element the gap at output word `at` is in: the one holding the word
    before it, else the one after; -1 when the page has no words."""
    if not out:
        return -1
    return out[at - 1].owner if at > 0 else out[0].owner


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


# ----------------------------------------------------------------------------- the decisions


def _described(built: Built) -> frozenset[str]:
    """The words of the page's figure descriptions (short, long and the facts): a figure's
    labels that the layer holds outside the figure's box are written there, not dropped."""
    found: set[str] = set()
    for fix in built.fixes.values():
        figure = fix.figure
        if figure is None:
            continue
        texts = [figure.alt, figure.long_description or "", *(f.text for f in figure.facts)]
        found.update(w.folded for t in texts for w in _words(t, -1))
    return frozenset(found)


def _layer_text(layer: _Layer, words: Sequence[_Word]) -> str:
    """The layer's own characters for some of its words, line by line, as printed text."""
    parts: list[str] = []
    for line in dict.fromkeys(w.owner for w in words):
        own = [w for w in words if w.owner == line]
        text = layer.lines[line]
        if _right_to_left(text):  # its words in the order they are read, not drawn
            parts.append(" ".join(text[w.start : w.end] for w in own))
        else:
            parts.append(text[min(w.start for w in own) : max(w.end for w in own)])
    return _printed(" ".join(parts))


def _next_id(page: int, elements: Sequence[Element]) -> Callable[[], str]:
    """A maker of element ids of the page's form ("p{page+1}-e{n}") that no element holds."""
    taken = [int(m.group(1)) for e in elements if (m := re.fullmatch(rf"p{page + 1}-e(\d+)", e.id))]
    numbers = iter(range(max(taken, default=-1) + 1, 1 << 30))
    return lambda: f"p{page + 1}-e{next(numbers)}"


def _after(elements: Sequence[Element], index: int) -> int:
    """Where a block goes that follows element `index` in the reading (-1: the page's first
    block): after it and the inline formulas that stand in its text, and after the page's
    original picture."""
    at = index + 1
    while at < len(elements) and (
        elements[at].display == "inline" or image_page.is_original(elements[at])
    ):
        at += 1
    return at


def _lost(
    flags: Sequence[Flag], layer: Sequence[_Word], maths: Collection[int] = ()
) -> list[list[Flag]]:
    """The flags that say words of the page are lost, in groups that touch the same layer
    lines: a group of `DROP_MIN` letters or more, made of one stretch, or of stretches that
    hold `LINE_SHARE` of the letters of the lines they touch (a dropped line whose words partly
    align with words elsewhere on the page is cut into several short stretches, while a line
    the reader wrote with a few letters read differently is not lost); and, whatever its size,
    a group holding `LINE_SHARE` of its lines' letters (whole lines: a table's row, a short
    heading) none of which an equation cites (`maths`: an equation's digits and names stand in
    its LaTeX in another order, and the maths check holds them)."""
    groups: list[tuple[set[int], list[Flag]]] = []
    for flag in flags:
        lines = {layer[k].owner for k in range(flag.first, flag.stop)}
        joined = [g for g in groups if g[0] & lines]
        for g in joined:
            groups.remove(g)
            lines |= g[0]
        groups.append((lines, [f for g in joined for f in g[1]] + [flag]))
    letters: Counter[int] = Counter()
    for w in layer:
        letters[w.owner] += len(w.folded)
    lost = []
    for lines, group in groups:
        found = sum(len(f.stretch) for f in group)
        whole = found >= LINE_SHARE * sum(letters[n] for n in lines)
        if (found >= DROP_MIN and (len(group) == 1 or whole)) or (
            whole and not lines.intersection(maths)
        ):
            lost.append(sorted(group, key=lambda f: f.first))
    return lost


def _ask_dropped(
    built: Built,
    elements: list[Element],
    groups: Sequence[Sequence[Flag]],
    layer: _Layer,
    out: Sequence[_Word],
) -> int:
    """Each stretch of the layer the reading left out and the check could not put back, as
    the required decision the product has for writing the reading left out
    (`image_page.omitted_region`): a picture of those lines, at their place in the reading,
    with the layer's words in a note for the reviewer. Stretches at the same place are one
    decision. Returns how many it made; `elements` gets them, in place."""
    places: dict[int, list[Flag]] = {}
    for group in groups:
        at = group[0].at
        places.setdefault(_owner(list(out), at) if at > 0 else -1, []).extend(group)
    new_id = _next_id(built.page, elements)
    for index in sorted(places, reverse=True):  # right to left: earlier places stand
        words = [layer.words[k] for f in places[index] for k in range(f.first, f.stop)]
        boxes = [layer.boxes[n] for n in dict.fromkeys(w.owner for w in words)]
        bbox: BBox = (
            min(b[0] for b in boxes),
            min(b[1] for b in boxes),
            max(b[2] for b in boxes),
            max(b[3] for b in boxes),
        )
        element, fix = image_page.omitted_region(new_id(), built.page, bbox)
        element = _noted(element, _dropped_note(_layer_text(layer, words)), at=0)
        element = element.model_copy(update={"reasons": [*element.reasons, LAYER_DECISION_REASON]})
        elements.insert(_after(elements, index), element)
        built.fixes[element.id] = fix
    return len(places)


# ------------------------------------------------------------------------------- the notice


def _script(match: re.Match[str]) -> str:
    inner = match.group(2)
    return f"{match.group(1)}{inner}" if len(inner) == 1 else f"{match.group(1)}({inner})"


def _printed(text: str) -> str:
    """A layer line as printed text for a note: the maths marks taken off, and a raised or
    lowered run written as `^2`, `_i` or `^(n+1)`, never with the layer's braces."""
    text = re.sub(r"([\^_])\{([^}]*)\}", _script, text)
    return re.sub(r"\s+", " ", text.replace("⟨", "").replace("⟩", "")).strip()


def _restored_note(words: str) -> str:
    return f"Restored from the page's own text, which the reading had left out: {_printed(words)}"


def _dropped_note(words: str) -> str:
    return f"The page's own text has these words here, and the reading left them out: {words}"


def _noted(element: Element, text: str, at: int | None = None) -> Element:
    note = Note(at=len(element.text or "") if at is None else at, text=text, kind="layer")
    return element.model_copy(update={"notes": [*element.notes, note]})


# ----------------------------------------------------------------------------------- the pass


def check_page(
    pdf_bytes: bytes,
    page: int,
    built: Built,
    elsewhere: str,
    page_type: PageTypeResult | None,
    furniture: Collection[int] = (),
) -> Counter[str]:
    """Compare one built page with its text layer and repair or note what it finds, in place.
    Returns the page's counts."""
    counts: Counter[str] = Counter()
    started = time.perf_counter()
    try:
        _compare(pdf_bytes, page, built, elsewhere, page_type, furniture, counts)
    except Exception as exc:  # report and repair only: a page it cannot judge is left as built
        log.warning("layer check failed on page %d: %s", page, type(exc).__name__)
        counts["layer_skipped_failed"] += 1
    counts["layer_ms"] = int((time.perf_counter() - started) * 1000)
    return counts


def _compare(
    pdf_bytes: bytes,
    page: int,
    built: Built,
    elsewhere: str,
    page_type: PageTypeResult | None,
    furniture: Collection[int],
    counts: Counter[str],
) -> None:
    if page_type is not None and (page_type.text.left_out or page_type.turn):
        counts[
            "layer_skipped_hidden_text" if page_type.text.left_out else "layer_skipped_turned"
        ] += 1
        return
    cited = {n for e in built.elements if e.kind is not Kind.FIGURE for n in _cites(e.source_hint)}
    pictures = [e.bbox for e in built.elements if e.kind is Kind.FIGURE and e.bbox is not None]
    layer = _layer(pdf_bytes, page, furniture, cited, pictures)
    if layer.skipped:
        counts[f"layer_skipped_{layer.skipped}"] += 1
        return
    out = _output(built)
    if len(layer.words) > MAX_TOKENS or len(out) > MAX_TOKENS:
        counts["layer_skipped_too_long"] += 1
        return
    counts["layer_letters"] += sum(len(w.folded) for w in layer.words)
    flags = _flags(layer.words, out, elsewhere, _described(built))
    counts["layer_flags"] += len(flags)
    if not flags:
        return
    elements = list(built.elements)
    restores: dict[int, list[tuple[int, str]]] = {}
    unrestored: list[Flag] = []
    for flag in flags:
        found = _restorable(flag, layer.words, out, layer.lines, built)
        if found is None:
            unrestored.append(flag)
        else:
            restores.setdefault(found[0], []).append((found[1], found[2]))
    for index, places in restores.items():
        for at, words in sorted(places, reverse=True):  # right to left: earlier offsets stand
            elements[index] = _noted(
                _insert(elements[index], at, words),
                _restored_note(words),
                at=at + len(words),
            )
            counts["layer_restored"] += 1
    # A flag that is not restored is counted. One of `DROP_MIN` letters or more is a required
    # decision at its place (`_ask_dropped`); a shorter one is only counted: in a blind check of
    # the notes on census pages (2026-12-11) 1 of 12 was a real loss, the rest words written in
    # another block, running heads and pieces of equations.
    counts["layer_unrestored"] += len(unrestored)
    maths = {n for e in built.elements if e.kind is Kind.EQUATION for n in _cites(e.source_hint)}
    dropped = _lost(unrestored, layer.words, maths)
    counts["layer_asked_dropped"] += _ask_dropped(built, elements, dropped, layer, out)
    built.elements[:] = [e.model_copy(update={"order": i}) for i, e in enumerate(elements)]


def check_pages(
    pdf_bytes: bytes,
    built: Mapping[int, Built],
    others: Iterable[Element],
    page_types: Mapping[int, PageTypeResult],
    ledgers: Mapping[int, PageLedger] | None = None,
) -> dict[int, Counter[str]]:
    """`check_page` on every page the reader built. `others`: the elements of the document's
    pages the reader did not build (with the other built pages' own text, they are "elsewhere"
    for the moved rule). `ledgers`: what layout let go of on each page (`PageLedger`), whose
    furniture the check leaves out. Returns the counts by page, for `record_counts`."""
    rest = letters(others)
    streams = {n: letters(b.elements) for n, b in built.items()}
    out: dict[int, Counter[str]] = {}
    for number in sorted(built):
        elsewhere = rest + " ".join(s for n, s in streams.items() if n != number)
        ledger = (ledgers or {}).get(number)
        out[number] = check_page(
            pdf_bytes,
            number,
            built[number],
            elsewhere,
            page_types.get(number),
            ledger.lost.get("furniture", ()) if ledger is not None else (),
        )
    return out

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
  (`layout.furniture.MARGIN_BAND`), lines inside the figures layout made of the page (a frame, a
  shaded box or a page's background is no figure: its text is the page's), lines
  holding a character the layer cannot name or its font stores for another glyph
  (`stored_wrongly`, the equation step's test), and maths-font runs. A line the reader listed in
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
- 2b, every other flag is counted (`layer_unrestored`) and not noted. In a blind check of the
  notes on census pages (2026-12-11) 1 of 12 was a real loss; the rest were words the reader
  wrote in another block (a margin note, a table read row by row), running heads outside the
  margin band and pieces of equations.

- 2c, a changed number. The words above are letters and digits, so a sign or a "%" is in none of
  them, and a wrong digit is one more count. Each text is therefore also compared with the lines
  it cites, word by word with its signs (`_changed_numbers`): one word that differs between two
  words that agree, and is a number or the sign or unit beside one, gets a "layer" note at its
  place, with both readings. The reading stands: the note is for the reviewer's eye. On the 40
  pages the reader built of twelve test documents (706 numbers) it makes no note; of 277 wrong
  digits, signs and units planted there it notes 185 (2026-12-22).

The counts go on the page's reader counts like the other page checks (`record_counts`): letters
compared, flags, restored, unrestored, numbers noted, the skip code, milliseconds. Never a word of
the document: a note carries its words to the reviewer's screen only.
"""

from __future__ import annotations

import difflib
import logging
import re
import time
import unicodedata
from collections import Counter
from collections.abc import Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Final

from readablestem.core.types import INLINE_MARKER_RE, BBox, Element, Fix, Kind, Note
from readablestem.pipeline import hyphens, layout, page_reader, text_layer_compare
from readablestem.pipeline.image_page import Built
from readablestem.pipeline.layout import access
from readablestem.pipeline.layout.furniture import MARGIN_BAND, box_zone, is_page_digits
from readablestem.pipeline.layout.ownership import PageLedger
from readablestem.pipeline.output_chars import NOT_TEXT
from readablestem.pipeline.page_type import PageTypeResult
from readablestem.pipeline.signs import MINUS, sign_class
from readablestem.pipeline.text_layer_compare import UNNAMED, Stored, mathml_text, without

log = logging.getLogger(__name__)


LETTERS_MIN: Final = 3  # a stretch with no partner shorter than this is not a flag (a digit is)
MOVED_MIN: Final = 20  # a stretch this long found whole elsewhere in the document was moved
UNDECODED_SHARE: Final = 0.05  # share of the layer's characters it cannot name: not a clean layer
MAX_TOKENS: Final = 4000  # words (layer or output) past which a page is not aligned

_TOKEN = re.compile(r"[^\W_]+")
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
            cited = [lines[n] for n in _cites(e.source_hint) if n in lines]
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


def _layer(
    pdf_bytes: bytes,
    page: int,
    furniture: Collection[int],
    figures: Collection[BBox],
    wrong: Collection[Stored],
) -> _Layer:
    """The compared words of a page's text layer, or why it is not compared. `furniture`: the
    page's glyph ids that layout let go of as furniture (`PageLedger.lost["furniture"]`).
    `figures`: the boxes of the figures layout made of the page.
    `wrong`: the characters a font stores for another glyph, which have no name here; the rest
    of their lines is compared as ever."""
    check = layout.check_page(pdf_bytes, page)
    if check is None:
        return _Layer({}, [], "no_page")
    if access.page_rotation(pdf_bytes, page):
        return _Layer({}, [], "rotated")
    lines = page_reader.layer_lines(access.page_blocks(pdf_bytes, page))
    if not lines:
        return _Layer({}, [], "no_layer")
    furnished = _furniture_boxes(check, furniture)
    total = sum(len(line.text) for line in lines)
    undecoded = sum(len(NOT_TEXT.findall(line.text)) for line in lines)
    if total and undecoded / total > UNDECODED_SHARE:
        return _Layer({}, [], "layer_not_clean")
    named = {line.number: without(line.text, line.glyphs, wrong) for line in lines}
    words: list[_Word] = []
    for line in lines:
        x0, y0, x1, y1 = line.bbox
        if y1 < MARGIN_BAND * check.height or y0 > (1 - MARGIN_BAND) * check.height:
            continue  # running head, footer or page number
        cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
        if any(a <= cx <= c and b <= cy <= d for a, b, c, d in figures):
            continue  # the figure's own text
        if any(a <= cx <= c and b <= cy <= d for a, b, c, d in furnished):
            continue  # a running head or foot, a page number, a watermark
        if NOT_TEXT.search(line.text):
            continue
        prose = named[line.number].replace(UNNAMED, " ")
        prose = _MATHRUN.sub(lambda m: " " * len(m.group()), prose)
        prose = _MATH_ALNUM.sub(" ", prose)  # a maths symbol in a text font is maths, not a word
        words += _words(prose, line.number)
    return _Layer(named, words, "" if words else "no_lines")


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


def _flags(layer: list[_Word], out: list[_Word], elsewhere: str) -> list[Flag]:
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
            flags.append(Flag(a, b, at, pure, stretch))
    return flags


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
    if any(mark in text for mark in ("⟨", "^{", "_{")) or NOT_TEXT.search(text):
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
    text = re.sub(r"([\^_])\{([^}]*)\}", _script, text)
    return re.sub(r"\s+", " ", text.replace("⟨", "").replace("⟩", "")).strip()


def _restored_note(words: str) -> str:
    return f"Restored from the page's own text, which the reading had left out: {_printed(words)}"


def _noted(element: Element, text: str, at: int | None = None) -> Element:
    note = Note(at=len(element.text or "") if at is None else at, text=text, kind="layer")
    return element.model_copy(update={"notes": [*element.notes, note]})


# ------------------------------------------------------------- a number, a sign or a unit

_UNREAD = "⟨"  # stands for a formula, or for a word with a glyph that has no name
_SET_AS_MATHS = re.compile(r"\S*(?:⟨[^⟩]*⟩|[\^_]\{[^}]*\})\S*")
# punctuation around a word, which the reading may set otherwise
_EDGE = "()[]{},.;:?!\"'\u201c\u201d\u2018\u2019\u2026"


def _spaced_words(text: str) -> list[tuple[str, int]]:
    """The words of `text` between its spaces, signs and all (every dash is one sign), without
    the punctuation around them, each with the offset it ends at."""
    words = []
    for found in re.finditer(r"\S+", text):
        plain = unicodedata.normalize("NFKC", found.group()).strip(_EDGE)
        word = "".join("-" if sign_class(c) == MINUS else c for c in plain)
        unread = _UNREAD in word or NOT_TEXT.search(word)
        words.append((_UNREAD if unread else word, found.end()))
    return words


def _changed_numbers(element: Element, lines: Mapping[int, str]) -> list[tuple[int, str, str]]:
    """Where a text's number, or the sign or unit beside a number, is not the one in the lines it
    cites: (offset, the words of the page's own text there, the reading's). Only a word between
    words that agree, against one word or none: anything longer is another line order or a
    formula, and says nothing."""
    cited = [lines[n] for n in sorted(_cites(element.source_hint)) if n in lines]
    if element.kind in (Kind.EQUATION, Kind.TABLE, Kind.FIGURE) or not cited or not element.text:
        return []
    layer = _spaced_words(_SET_AS_MATHS.sub(_UNREAD, " ".join(cited)))
    # (the same length, so the offsets are the text's own)
    read = _spaced_words(
        INLINE_MARKER_RE.sub(lambda m: _UNREAD.center(len(m.group())), element.text)
    )
    a, b = [w for w, _ in layer], [w for w, _ in read]
    found = []
    for tag, i, i2, j, j2 in difflib.SequenceMatcher(None, a, b, autojunk=False).get_opcodes():
        old, new = "".join(a[i:i2]), "".join(b[j:j2])
        if tag == "equal" or max(i2 - i, j2 - j) > 1 or _UNREAD in old + new:
            continue
        if i == 0 or j == 0 or i2 == len(a) or j2 == len(b):
            continue
        before, after = a[i - 1], a[i2]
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


# ----------------------------------------------------------------------------------- the pass


def check_page(
    pdf_bytes: bytes,
    page: int,
    built: Built,
    elsewhere: str,
    page_type: PageTypeResult | None,
    furniture: Collection[int] = (),
    figures: Collection[BBox] = (),
    wrong: Collection[Stored] = (),
) -> Counter[str]:
    """Compare one built page with its text layer and repair or note what it finds, in place.
    `wrong`: the characters the document's fonts store for another glyph (`stored_wrongly`).
    Returns the page's counts."""
    counts: Counter[str] = Counter()
    started = time.perf_counter()
    try:
        _compare(pdf_bytes, page, built, elsewhere, page_type, furniture, figures, wrong, counts)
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
    figures: Collection[BBox],
    wrong: Collection[Stored],
    counts: Counter[str],
) -> None:
    if page_type is not None and (page_type.text.left_out or page_type.turn):
        counts[
            "layer_skipped_hidden_text" if page_type.text.left_out else "layer_skipped_turned"
        ] += 1
        return
    layer = _layer(pdf_bytes, page, furniture, figures, wrong)
    if layer.skipped:
        counts[f"layer_skipped_{layer.skipped}"] += 1
        return
    out = _output(built)
    if len(layer.words) > MAX_TOKENS or len(out) > MAX_TOKENS:
        counts["layer_skipped_too_long"] += 1
        return
    counts["layer_letters"] += sum(len(w.folded) for w in layer.words)
    flags = _flags(layer.words, out, elsewhere)
    counts["layer_flags"] += len(flags)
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
    # A flag that is not restored is counted, not noted: in a blind check of the notes on
    # census pages (2026-12-11) 1 of 12 was a real loss, the rest words written in another
    # block, running heads and pieces of equations. Only a restore, which puts the page's own
    # words back between two words that align, is noted.
    counts["layer_unrestored"] += len(unrestored)
    for index, element in enumerate(elements):
        for at, printed, read in _changed_numbers(element, layer.lines):
            elements[index] = _noted(
                elements[index],
                f"The page's own text has “{printed}” where the reading has “{read}”.",
                at=at,
            )
            counts["layer_numbers_noted"] += 1
    built.elements[:] = elements


def check_pages(
    pdf_bytes: bytes,
    built: Mapping[int, Built],
    laid: Sequence[Element],
    page_types: Mapping[int, PageTypeResult],
    ledgers: Mapping[int, PageLedger] | None = None,
) -> dict[int, Counter[str]]:
    """`check_page` on every page the reader built. `laid`: what layout read of the whole
    document: its elements on the pages the reader did not build are, with the other built pages'
    own text, "elsewhere" for the moved rule; its figures on a built page are that page's.
    `ledgers`: what layout let go of on each page (`PageLedger`), whose furniture the check
    leaves out. Returns the counts by page, for `record_counts`."""
    rest = letters(e for e in laid if e.page not in built)
    streams = {n: letters(b.elements) for n, b in built.items()}
    wrong = stored_wrongly(pdf_bytes, built)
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
            [e.bbox for e in laid if e.page == number and e.kind is Kind.FIGURE],
            wrong,
        )
    return out

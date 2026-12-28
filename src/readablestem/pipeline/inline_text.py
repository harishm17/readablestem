"""How `assemble` writes running text: inline equations, links and language.

Two seams, so the text features land here and not in `assemble.py`
(what the output looks like: docs/output.md "Links and
cross-references", "Language"):

- `render_inline_text`: the one place inline text becomes HTML (paragraphs, list items,
  headings, captions). It escapes the text, puts each inline equation at its marker,
  and writes the element's spans (`core.inline`): links (`<a href>`) and struck text
  (`<del>`).
  Offsets are into `Element.text` as stored, markers included. A span that starts or
  ends inside a marker, reaches past the text or overlaps an earlier span of its own
  kind is skipped; a web link is written only while `core.types.is_safe_href` still
  holds, and a link inside the document only to a well-formed id. Links are outermost
  and never wrap an inline equation (a wide equation is a tab stop of its own, which
  cannot sit inside a link): a link across one is written in pieces around it. Raised and
  lowered runs (`Element.script_runs`: Na+, H2O, cm3) are written as `<sup>` and `<sub>`,
  innermost; a lowered and a raised run side by side (SO4 2-, the two numbers before a
  nuclide's symbol) are written as one stacked pair (`student_sheet.SCRIPT_STACK`). Struck text
  (`Element.runs`, kind "deleted": a cancelled date) sits inside links and outside
  `<sup>`/`<sub>` (a struck run cut in two would be said twice), and is written as `<del>` with
  the tool's own words "deleted:" before it and "end deleted" after it, visually hidden, so a
  listener hears that the words are struck whether or not the screen reader announces `<del>`
  (most do not by default), and a format that keeps text but not the tag (Word keeps both) still
  says so.
  Highlighted, bold, italic and fixed-pitch words (`Element.runs`, kinds "highlight",
  "strong", "emphasis" and "code") are written as `<mark>`, `<strong>`, `<em>` and `<code>`,
  in that order from the outside, inside
  struck text and outside raised and lowered text, so every combination nests: the text is cut at
  each edge of each run, and a piece is wrapped in the tags of the runs that cover it. The
  kinds may overlap each other (bold and italic on the same words); two runs of one kind
  that overlap are one run, the earliest. An inline equation a run covers is inside its tag,
  as it is inside struck and handwritten words, except in `<code>`; a blank or a checkbox is
  never inside one (the run is written in pieces around it).
  A kept line end (`Element.runs`, kind "break": a poem's line, an address line) is the one
  space it covers, written as `<br>` in its place, inside whatever else covers it.
- `passage_attrs`: ` lang="..."` on the element's own block (`<p>`, `<li>`, `<h2>`...)
  when `Element.lang` is set.

Text without links is written exactly as before these features existed, and so is text without
struck runs: the `<del>` rule (`student_sheet.DELETED`) is added to the stylesheet only for a
document that has one.

Rendering reads the stored element only (no options), so the review screen's re-render
of a stored result writes the same file.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from itertools import pairwise

from readablestem.core import inline
from readablestem.core.types import (
    INLINE_MARKER_RE,
    Element,
    Kind,
    Link,
    Note,
    Run,
    ScriptRun,
    is_safe_href,
)
from readablestem.pipeline import student_sheet
from readablestem.pipeline.language import is_language_tag
from readablestem.pipeline.safe_html import escape_text
from readablestem.pipeline.table_html import AUTHORED_CLASS

# HTML for the inline equation with this element id, or None when the id is not an
# equation of this document (the marker then stays as text: a layout bug made visible).
EquationHtml = Callable[[str], str | None]
# Adds CSS to the document's stylesheet, once per name (`_Renderer.add_style`).
AddStyle = Callable[[str, str], None]
LinkAttrs = Callable[[Link], str]

# A lowered and a raised run side by side, written one above the other as they are
# printed (the count and the charge of SO4 2-, the mass number and the atomic number of
# a nuclide). The two stay in the order of the text, which is the order a screen reader
# says them in (4, then 2-; 14, then 6); the raised one is drawn on top either way, by the
# direction of the column. Added to the stylesheet only for a document that has one.
STACK_CLASS = "script-stack"
STACK_LOW_FIRST = "script-stack-low-first"  # the lowered run comes first in the text
# Struck text: the words said around it (the tool's own words, so they carry its class and
# are marked English like every other word of the tool's), and its look. The line through is
# a text decoration, which forced colors keep, in the text's own colour, so it shows on a
# dark page too; it is drawn thicker than a browser's default so it is not lost at small
# sizes. Added to the stylesheet only for a document that has struck text.
DELETED_BEFORE = "deleted: "
DELETED_AFTER = " end deleted"
DELETED_CLASS = "deleted-run"
# Blanks and printed checkboxes (`Element.runs`, kinds "blank" and "checkbox"; found by
# `text_pass.token_runs`). The characters the page printed are kept, hidden from a screen
# reader (`aria-hidden`), and the tool's own words stand in for them, visually hidden, so a
# blank is heard as "blank" and a box as "Checkbox, not checked:" (SW36). A format that keeps
# text but not the tags (Word) shows both, which still says what the line is.
TOKEN_KINDS = ("blank", "checkbox")
# A blank typed as underscores (three or more, the way a drawn blank is written into the text
# by `layout._mark_blanks`) and a printed checkbox: ballot box, with check, with X.
TOKEN_RE = re.compile(r"_{3,}|[☐☑☒]")
BLANK_WORDS = "blank"
# In a table's cell: an empty cell is "blank" too, and a student has to know which to fill in.
CELL_BLANK_WORDS = "answer blank"
FILLED_WORDS = "blank, filled in: "  # a form field that has a value (SW39)
CHECKBOX_WORDS = {"not checked": "Checkbox, not checked: ", "checked": "Checkbox, checked: "}
CHECKED_BOXES = frozenset("\u2611\u2612")  # ballot box with check, ballot box with X
# The runs that mark words by how they are set, with the tag each is written as (outermost first).
STYLE_TAGS = {
    "highlight": "mark",
    "strong": "strong",
    "emphasis": "em",
    "code": "code",
    "page": "span",
}
INLINE_CODE_CLASS = "inline-code"
HIGHLIGHT_CLASS = "highlight-run"
# The page number a contents entry ends in is a `<span>` with this class, for a stylesheet to set
# it apart; no other run has a class.
PAGE_NUMBER_CLASS = "page-number"
STYLE_CLASSES = {"page": PAGE_NUMBER_CLASS}
# Words written by hand inside a block that is set in print (`Run` kind "handwritten"): said
# around, as struck text is, in the tool's own words, visually hidden.
HANDWRITTEN_BEFORE = "handwritten: "
HANDWRITTEN_AFTER = " end handwritten"
HANDWRITTEN_CLASS = "handwritten-run"
# Printed choices of which emphasis picks one ("**T** F" in an answer key): a screen reader and a
# braille display do not say bold, so the picked one is said as marked (`_picked`). The choices
# are known by what stands on the line: slashes between them ("increase / **no change**"), or
# letters and words that are choices wherever they stand side by side (`CHOICES_RE`). Those that
# only the page round the line shows are picked before (`Run.picked`).
MARKED_BEFORE = "marked: "
MARKED_AFTER = " end marked"
# (No comma, "Yes, no ..." is prose, and no opening bracket alone.)
_THEN = r"(?:\s*[)\]]\s*(?:[/|]|or\b)?\s*[(\[]?\s*|\s*[/|]\s*|\s+(?:or\s+)?)"
CHOICES_RE = re.compile(
    r"(?<!\w)(?:"
    + "|".join(
        _THEN.join(words)
        for one, two in (
            ("T", "F"),
            ("Y", "N"),
            ("(?i:true)", "(?i:false)"),
            ("(?i:yes)", "(?i:no)"),
        )
        for words in ((one, two), (two, one))
    )
    + rf"|A{_THEN}B{_THEN}C(?:{_THEN}D(?:{_THEN}E)?)?)(?!\w)"
)
# A transcriber's note (`Note`): "Transcriber's note: ... end note", both ends in the words that
# are said, in its own class and the tool's own (`AUTHORED_CLASS`: it is not the page's words, so
# no check of the page against its source counts it). Written inline in a paragraph, a list item
# and a text cell; after the block for every other host (`Renderer.block_notes`).
NOTE_BEFORE = "Transcriber's note: "
NOTE_AFTER = " end note"
NOTE_CLASS = "transcriber-note"
# The notes the student's page shows. A "look" note says how the page looks. A "slip" note is
# the reader's judgment that the author slipped ("as printed"): it waits in the review chips
# until it has passed its bar on notes graders judged (plan 2.6), so the student's page is
# written without it. A "layer" note is the tool's own: the words it put back from the page's own
# text. It is the reviewer's (`web.reading_chips.layer_notes`), and the job page counts the
# pages that have one (`notices.from_layer_notes`).
STUDENT_NOTE_KINDS = frozenset({"look"})
# An element id a link may point at ("p3-e12"), as the assembler writes ids.
LINK_TARGET = re.compile(r"[A-Za-z0-9_.:\-]{1,64}")


def _href(link: Link) -> str | None:
    if link.kind in ("uri", "typed"):
        return link.href if link.href and is_safe_href(link.href) else None
    if link.target_id and LINK_TARGET.fullmatch(link.target_id):
        return f"#{link.target_id}"
    return None


def _usable[S: (Link, ScriptRun, Run)](
    spans: Sequence[S], text: str, markers: Sequence[tuple[int, int]]
) -> list[S]:
    """Spans inside the text, not starting or ending inside a marker, without overlaps
    (the earliest wins)."""

    def inside(offset: int) -> bool:
        return any(start < offset < end for start, end in markers)

    out: list[S] = []
    for span in sorted(spans, key=lambda s: (s.start, s.end)):
        if span.end > len(text) or inside(span.start) or inside(span.end):
            continue
        if out and span.start < out[-1].end:
            continue
        out.append(span)
    return out


@dataclass(frozen=True)
class _Segment:
    start: int
    end: int
    maths: str | None  # the equation's HTML when this segment is a placed marker
    link: int | None  # index into the usable links
    script: str | None = None  # "sup" or "sub" when this piece is a raised or lowered run
    deleted: bool = False  # inside struck text
    token: int | None = None  # index of the blank or checkbox run this piece is
    line_end: bool = False  # the space of a kept line end, written as `<br>`
    styles: tuple[str, ...] = ()  # the style kinds ("strong", ...) that cover this piece
    hand: bool = False  # inside words written by hand
    picked: tuple[bool, bool] = (False, False)  # a picked choice (`_picked`) starts, ends here


def render_inline_text(
    text: str,
    *,
    element: Element | None,
    equation: EquationHtml,
    add_style: AddStyle | None = None,
    link_attrs: LinkAttrs | None = None,
) -> str:
    """`text` as HTML: escaped, with inline-equation markers replaced by `equation(id)`,
    and the element's spans written (see the module docstring).

    `element` is the element whose stored `text` this is, or None when the text is something
    else (a caption, a heading a reviewer retyped): only then do the offsets of its spans apply.
    `add_style` adds the CSS the written spans need. `link_attrs` gives the extra attributes
    (with a leading space, already escaped) of the `<a>` written for a link, e.g. a footnote
    mark's role; it is called once per link that is written.
    """
    markers = [(m.start(), m.end()) for m in INLINE_MARKER_RE.finditer(text)]
    placed: dict[int, tuple[int, str]] = {}
    for match in INLINE_MARKER_RE.finditer(text):
        maths = equation(match.group(1))
        if maths is not None:  # not one of ours: leave the characters as text
            placed[match.start()] = (match.end(), maths)
    links: list[tuple[Link, str]] = []
    scripts: list[ScriptRun] = []
    struck: list[Run] = []
    tokens: list[Run] = []
    line_ends: list[Run] = []
    styled: dict[str, list[Run]] = {}
    hand: list[Run] = []
    notes: list[tuple[int, Note]] = []
    if element is not None:
        found = inline.spans(element)
        scripts = _usable(found.scripts, text, markers)
        for link in _usable(found.links, text, markers):
            href = _href(link)
            if href is not None:
                links.append((link, href))
        struck = _usable([r for r in found.runs if r.kind == "deleted"], text, markers)
        tokens = _usable([r for r in found.runs if r.kind in TOKEN_KINDS], text, markers)
        line_ends = [r for r in found.runs if r.kind == "break" and text[r.start : r.end].isspace()]
        for kind in STYLE_TAGS:
            if mine := _usable([r for r in found.runs if r.kind == kind], text, markers):
                styled[kind] = mine
        hand = _usable([r for r in found.runs if r.kind == "handwritten"], text, markers)
        if hosts_notes(element):
            covers = [
                *markers,
                *((k.start, k.end) for k, _ in links),
                *((r.start, r.end) for r in (*scripts, *struck, *tokens, *hand)),
                *((r.start, r.end) for mine in styled.values() for r in mine),
            ]
            notes = _note_points(
                [n for n in student_notes(found.notes) if not n.apart], text, covers
            )
    if not (links or scripts or struck or tokens or styled or line_ends or hand or notes):
        return _plain(text, placed)
    code = element is not None and element.preformatted
    picked = [] if code or not styled else _picked(text, styled, line_ends)
    segments = _segments(
        text,
        placed,
        [k for k, _ in links],
        scripts,
        struck,
        tokens,
        styled,
        line_ends,
        hand,
        [at for at, _ in notes],
        picked,
    )
    if add_style is not None and _stacked(segments):
        add_style(STACK_CLASS, student_sheet.SCRIPT_STACK)
    if add_style is not None and struck:
        add_style(DELETED_CLASS, student_sheet.DELETED)
    if add_style is not None and any("code" in s.styles for s in segments):
        add_style(INLINE_CODE_CLASS, student_sheet.INLINE_CODE)
    if add_style is not None and any("highlight" in s.styles for s in segments):
        add_style(HIGHLIGHT_CLASS, student_sheet.HIGHLIGHT)
    if add_style is not None and notes:
        add_style(NOTE_CLASS, student_sheet.NOTE)
    hrefs, kinds = [href for _, href in links], [k for k, _ in links]
    if not notes:
        return _write(text, segments, hrefs, kinds, link_attrs, tokens)
    out: list[str] = []
    done = 0
    for at, note in notes:  # the text up to each note, the note, the rest
        upto = sum(1 for seg in segments if seg.end <= at)
        out.append(_write(text, segments[done:upto], hrefs, kinds, link_attrs, tokens))
        out.append(note_inline(note, text, at))
        done = upto
    out.append(_write(text, segments[done:], hrefs, kinds, link_attrs, tokens))
    return "".join(out)


def hosts_notes(element: Element) -> bool:
    """Is a note of this element written inside its words (a paragraph, a list item, a text
    cell, a glossary entry), not after it (a heading, program code or pseudocode, display maths,
    a table, a figure: `Renderer.block_notes`)?"""
    return element.kind in (Kind.PARAGRAPH, Kind.LIST_ITEM) and not element.preformatted


def student_notes(notes: Sequence[Note]) -> list[Note]:
    """The notes the student's page shows (`STUDENT_NOTE_KINDS`)."""
    return [n for n in notes if n.kind in STUDENT_NOTE_KINDS]


def _note_points(
    notes: Sequence[Note], text: str, covers: Sequence[tuple[int, int]]
) -> list[tuple[int, Note]]:
    """Each note with where it is written, in text order: its anchor, kept inside the text and
    moved out of whatever it would cut (a marker, a link, struck or handwritten words:
    a note never sits inside one) to the end of that."""
    points: list[tuple[int, Note]] = []
    for note in notes:
        at = min(note.at, len(text))
        moved = True
        while moved:
            moved = False
            for start, end in covers:
                if start < at < end:
                    at, moved = end, True
        points.append((at, note))
    return sorted(points, key=lambda p: p[0])


def note_inline(note: Note, text: str, at: int) -> str:
    """One note written inside the words `text` at `at`: a space around it where the words
    run straight into it, so it is heard apart."""
    lead = " " if at > 0 and not text[at - 1].isspace() else ""
    trail = " " if at < len(text) and not text[at].isspace() and text[at] not in ".,;:)" else ""
    return f"{lead}{note_span(note)}{trail}"


def note_span(note: Note) -> str:
    return (
        f'<span class="{NOTE_CLASS} {AUTHORED_CLASS}">{NOTE_BEFORE}{escape_text(note.text)}'
        f"{NOTE_AFTER}</span>"
    )


def note_block(note: Note) -> str:
    """One note written after a block, a paragraph of its own."""
    return (
        f'<p class="{NOTE_CLASS} {AUTHORED_CLASS}">{NOTE_BEFORE}{escape_text(note.text)}'
        f"{NOTE_AFTER}</p>"
    )


def token_runs_in(text: str) -> list[Run]:
    """The blanks and printed checkboxes `text` shows, as runs (SW36). The one rule: for an
    element's text (`text_pass.token_runs`) and for words that have no element of their own
    (a table's cells and caption, a figure's caption)."""
    return [
        Run(start=m.start(), end=m.end(), kind="checkbox" if m.group()[0] != "_" else "blank")
        for m in TOKEN_RE.finditer(text)
    ]


def words_holder(
    text: str,
    links: Sequence[Link] = (),
    runs: Sequence[Run] = (),
    scripts: Sequence[ScriptRun] = (),
    *,
    blank: str = "",
) -> Element:
    """An element for words that have none of their own (a caption, a table cell), so they
    are written as an element's text is: its `links`, `runs` and raised `scripts` (offsets into
    `text`), and the blanks and checkboxes it shows (`token_runs_in`). `blank`: what its blanks
    are called, when that is not `BLANK_WORDS`."""
    marked = sorted([*runs, *token_runs_in(text)], key=lambda r: (r.start, r.end))
    if blank:
        marked = [r.model_copy(update={"alt": blank}) if r.kind == "blank" else r for r in marked]
    return Element(
        id="words", kind=Kind.PARAGRAPH, page=0, bbox=(0, 0, 0, 0), order=0,
        text=text, links=list(links), runs=marked, script_runs=list(scripts),
    )  # fmt: skip


def render_words(text: str, links: Sequence[Link] = (), *, blank: str = "") -> str:
    """`text`, words with no element of their own (a caption, a table cell), as HTML: escaped,
    with `links` (offsets into `text`, a Word or LaTeX source's caption) and its blanks and
    checkboxes written as an element's are. A `\\n` in them is the end of a line (`<br>`)."""
    ends = [Run(start=i, end=i + 1, kind="break") for i, c in enumerate(text) if c == "\n"]
    if not links and not ends and not TOKEN_RE.search(text):
        return escape_text(text)
    holder = words_holder(text, links, ends, blank=blank)
    return render_inline_text(text, element=holder, equation=lambda _id: None)


def _plain(text: str, placed: dict[int, tuple[int, str]]) -> str:
    """Escaped text with the placed equations (the output before links)."""
    out, pos = [], 0
    for start in sorted(placed):
        end, maths = placed[start]
        out.append(escape_text(text[pos:start]))
        out.append(maths)
        pos = end
    out.append(escape_text(text[pos:]))
    return "".join(out)


# What ends a row of choices divided by slashes, and the slashes: those with space round them, or
# those without where the line has no other.
_ROW_END = re.compile(r"[:;?()\[\]]|\.(?=\s)")
_SLASHES = (re.compile(r"\s+/\s+"), re.compile(r"/"))
_FORMULA = "\ufffc"  # (stands for each character of an inline equation's marker)


def _divided(line: str) -> list[list[tuple[int, int]]]:
    """The rows of choices divided by slashes on a line (each choice as offsets). Each choice has
    a letter or a formula ("8/10" is a score); one letter or a formula against another with no
    space between may be a fraction ("m/s"), so they are none."""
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


def _side_by_side(line: str) -> list[list[tuple[int, int]]]:
    """The choices `CHOICES_RE` finds on a line (each as offsets), but not a part of a longer row
    of the same letters (a line of a truth table: "F T F F T")."""
    rows = []
    for choices in CHOICES_RE.finditer(line):
        words = [w for w in re.finditer(r"\w+", choices.group()) if w.group() != "or"]
        same = {w.group() for w in words}
        before = re.search(r"(\w+)[\s()\[\]/|]*$", line[: choices.start()])
        after = re.match(r"[\s()\[\]/|]*(\w+)", line[choices.end() :])
        if any(m is not None and m[1] in same for m in (before, after)):
            continue
        rows.append([(choices.start() + w.start(), choices.start() + w.end()) for w in words])
    return rows


def _segments(
    text: str,
    placed: dict[int, tuple[int, str]],
    links: list[Link],
    scripts: Sequence[ScriptRun] = (),
    struck: Sequence[Run] = (),
    tokens: Sequence[Run] = (),
    styled: Mapping[str, Sequence[Run]] | None = None,
    line_ends: Sequence[Run] = (),
    hand: Sequence[Run] = (),
    anchors: Sequence[int] = (),
    picked: Sequence[tuple[int, int]] = (),
) -> list[_Segment]:
    """The text cut at every marker, link and run edge and at each note, each piece with what
    covers it."""
    styled = styled or {}
    cuts = {0, len(text), *anchors, *(at for span in picked for at in span)}
    for start, (end, _) in placed.items():
        cuts |= {start, end}
    for span in (
        *links,
        *scripts,
        *struck,
        *tokens,
        *line_ends,
        *hand,
        *(r for v in styled.values() for r in v),
    ):
        cuts |= {span.start, span.end}
    edges = sorted(cuts)
    segments = []
    for start, end in pairwise(edges):
        maths = placed[start][1] if start in placed and placed[start][0] == end else None
        link = next(
            (i for i, k in enumerate(links) if k.start <= start and end <= k.end and maths is None),
            None,
        )
        script = next(
            (r.kind for r in scripts if r.start <= start and end <= r.end and maths is None), None
        )
        deleted = any(r.start <= start and end <= r.end for r in struck)
        token = next(
            (
                i
                for i, r in enumerate(tokens)
                if r.start <= start and end <= r.end and maths is None
            ),
            None,
        )
        # A blank is written as it is: no style tag goes round it. (Nor `<code>` round maths.)
        styles = tuple(
            kind
            for kind in STYLE_TAGS
            if token is None
            and (maths is None or kind != "code")
            and any(r.start <= start and end <= r.end for r in styled.get(kind, ()))
        )
        line_end = maths is None and any(r.start <= start and end <= r.end for r in line_ends)
        written = any(r.start <= start and end <= r.end for r in hand)
        edge = (any(start == s for s, _ in picked), any(end == e for _, e in picked))
        segments.append(
            _Segment(
                start, end, maths, link, script, deleted, token, line_end, styles, written, edge
            )
        )
    return segments


def _picked(
    text: str, styled: Mapping[str, Sequence[Run]], line_ends: Sequence[Run]
) -> list[tuple[int, int]]:
    """Where a line of the text has several printed choices of which one alone is highlighted, or
    else bold: that one. A question all in bold still says which answer is highlighted."""
    found = [(r.start, r.end) for runs in styled.values() for r in runs if r.picked]
    words = INLINE_MARKER_RE.sub(lambda m: _FORMULA * len(m[0]), text)
    edges = [(0, 0), *((r.start, r.end) for r in line_ends), (len(text), len(text))]
    for (_, first), (last, _) in pairwise(edges):
        line = words[first:last]
        for row in (*_side_by_side(line), *_divided(line)):
            spans = [(first + a, first + b) for a, b in row]
            for kind in ("highlight", "strong"):
                runs = styled.get(kind, ())
                covered = [s for s in spans if any(r.start <= s[0] and s[1] <= r.end for r in runs)]
                touched = [s for s in spans if any(r.start < s[1] and s[0] < r.end for r in runs)]
                if len(covered) == 1 and covered == touched:
                    found += covered
                    break
    apart: list[tuple[int, int]] = []
    for start, end in sorted(found):
        if not apart or start >= apart[-1][1]:
            apart.append((start, end))
    return apart


def _stacked(segments: Sequence[_Segment]) -> bool:
    """Is there a lowered and a raised run side by side?"""
    return any(a.script and b.script and a.script != b.script for a, b in pairwise(segments))


def _token(kind: str, shown: str, blank: str) -> str:
    """A blank or a checkbox as the page printed it, with the words that say it (`blank`: a
    blank's)."""
    if kind == "blank" and shown.strip("_"):  # a filled field: its value is what is said
        return f'<span class="blank">{_hidden(FILLED_WORDS)}{escape_text(shown)}</span>'
    if kind == "blank":
        return (
            f'<span class="blank">{_hidden(blank)}'
            f'<span aria-hidden="true">{escape_text(shown)}</span></span>'
        )
    state = "checked" if shown in CHECKED_BOXES else "not checked"
    return (
        f'<span class="checkbox">{_hidden(CHECKBOX_WORDS[state])}'
        f'<span aria-hidden="true">{escape_text(shown)}</span></span>'
    )


def _inner(text: str, segments: Sequence[_Segment], tokens: Sequence[Run] = ()) -> str:
    """The pieces as HTML: maths as written, raised and lowered runs in `<sup>` and `<sub>`
    (a pair side by side in one stacked span), blanks and checkboxes with their words, the
    rest escaped."""
    out: list[str] = []
    i = 0
    while i < len(segments):
        seg = segments[i]
        starts, ends = seg.picked
        out.append(_hidden(MARKED_BEFORE) if starts else "")
        if seg.token is not None:
            # One run cut by a link or struck edge is written once, whole, where it
            # starts: its later pieces may be in another group of the callers above.
            run = tokens[seg.token]
            if seg.start == run.start:
                word_before = run.kind == "blank" and text[: run.start][-1:].isalnum()
                word_after = run.kind == "blank" and text[run.end :][:1].isalnum()
                out.append(" " if word_before else "")  # "Score____" is not said "Scoreblank"
                said = run.alt or BLANK_WORDS
                out.append(_token(run.kind, text[run.start : run.end], said))
                out.append(" " if word_after else "")
        elif seg.maths:
            out.append(seg.maths)
        elif seg.line_end:
            out.append("<br>")
        elif seg.script:
            tag = seg.script
            following = segments[i + 1] if i + 1 < len(segments) else None
            this = f"<{tag}>{escape_text(text[seg.start : seg.end])}</{tag}>"
            if following is not None and following.script and following.script != tag:
                other = following.script
                that = f"<{other}>{escape_text(text[following.start : following.end])}</{other}>"
                # Text order for the reader; the raised run is drawn on top (`SCRIPT_STACK`).
                css = STACK_CLASS if tag == "sup" else f"{STACK_CLASS} {STACK_LOW_FIRST}"
                out.append(f'<span class="{css}">{this}{that}</span>')
                ends = ends or following.picked[1]
                i += 1
            else:
                out.append(this)
        else:
            out.append(escape_text(text[seg.start : seg.end]))
        out.append(_hidden(MARKED_AFTER) if ends else "")
        i += 1
    return "".join(out)


def _hidden(words: str) -> str:
    return f'<span class="visually-hidden {AUTHORED_CLASS}">{words}</span>'


def _handwritten(text: str, segments: Sequence[_Segment], tokens: Sequence[Run] = ()) -> str:
    """The pieces with each stretch of words written by hand said as such (`HANDWRITTEN_*`),
    outside struck text."""
    out: list[str] = []
    i = 0
    while i < len(segments):
        j = i
        while j < len(segments) and segments[j].hand == segments[i].hand:
            j += 1
        inner = _struck(text, segments[i:j], tokens)
        if segments[i].hand:
            inner = (
                f'<span class="{HANDWRITTEN_CLASS}">{_hidden(HANDWRITTEN_BEFORE)}{inner}'
                f"{_hidden(HANDWRITTEN_AFTER)}</span>"
            )
        out.append(inner)
        i = j
    return "".join(out)


def _struck(text: str, segments: Sequence[_Segment], tokens: Sequence[Run] = ()) -> str:
    """The pieces with each stretch of struck text as `<del>`, said as struck (`DELETED_*`)."""
    out: list[str] = []
    i = 0
    while i < len(segments):
        j = i
        while j < len(segments) and segments[j].deleted == segments[i].deleted:
            j += 1
        inner = _styled(text, segments[i:j], tokens)
        if segments[i].deleted:
            inner = f"{_hidden(DELETED_BEFORE)}<del>{inner}</del>{_hidden(DELETED_AFTER)}"
        out.append(inner)
        i = j
    return "".join(out)


def _styled(
    text: str,
    segments: Sequence[_Segment],
    tokens: Sequence[Run] = (),
    kinds: Sequence[str] = tuple(STYLE_TAGS),
) -> str:
    """The pieces with each stretch under a run of style in its tag (`STYLE_TAGS`, the first
    kind outermost): the pieces are grouped by the first kind, each group by the next inside
    it, so a bold run that italic starts and stops in is one `<strong>`, not three."""
    if not kinds:
        return _inner(text, segments, tokens)
    kind, rest = kinds[0], kinds[1:]
    out: list[str] = []
    i = 0
    while i < len(segments):
        covered = kind in segments[i].styles
        j = i
        while j < len(segments) and (kind in segments[j].styles) == covered:
            j += 1
        inner = _styled(text, segments[i:j], tokens, rest)
        tag = STYLE_TAGS[kind]
        attr = f' class="{STYLE_CLASSES[kind]}"' if kind in STYLE_CLASSES else ""
        out.append(f"<{tag}{attr}>{inner}</{tag}>" if covered else inner)
        i = j
    return "".join(out)


def _write(
    text: str,
    segments: list[_Segment],
    hrefs: list[str],
    links: Sequence[Link] = (),
    link_attrs: LinkAttrs | None = None,
    tokens: Sequence[Run] = (),
) -> str:
    out: list[str] = []
    i = 0
    while i < len(segments):
        j = i
        while j < len(segments) and segments[j].link == segments[i].link:
            j += 1
        inner = _handwritten(text, segments[i:j], tokens)
        link = segments[i].link
        shown = "".join(text[s.start : s.end] for s in segments[i:j])
        if link is not None and shown.strip():
            extra = link_attrs(links[link]) if link_attrs is not None and links else ""
            out.append(f'<a href="{escape_text(hrefs[link])}"{extra}>{inner}</a>')
        else:
            out.append(inner)
        i = j
    return "".join(out)


def passage_attrs(element: Element) -> str:
    """Attributes for the element's own block tag, each with a leading space: ` lang`
    when the passage is in another language than the document ("" otherwise)."""
    if element.lang and is_language_tag(element.lang):
        return f' lang="{escape_text(element.lang)}"'
    return ""

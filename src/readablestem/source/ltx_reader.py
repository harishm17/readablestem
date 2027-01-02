"""LaTeXML's XHTML (with Presentation MathML) as the pipeline's document model.

`read(xhtml, project)` returns a `Reading`: elements in reading order, the fixes that are
settled without a model (equations and tables), the pictures of the figures (read from the
project's own files, `source.figures`) and the notices. The figure step, assembly, review, the
record and the exports take it from there like a PDF's.

What each part becomes:

- headings (`h1`..`h6`, abstract, theorem titles), paragraphs, lists (one `list_item` per item,
  with its marker and nesting), descriptions (a glossary entry), listings (preformatted text);
- the number LaTeX gave a heading or a caption is kept beside its words (`Element.printed`) and
  written before them on the page;
- an equation (`equation`, `align`, ... rows) or an inline `$...$`: an **exact** equation. Its
  LaTeX is the source's own (LaTeXML's `alttext`), its MathML is LaTeXML's, accepted through the
  existing sanitiser (`web.mathml`, ADR 0008) and spoken by the usual reading. A formula LaTeXML
  could not read (`ltx_ERROR`, an unknown macro) is a required decision showing the TeX, with our
  own LaTeX conversion as the proposal when that works (`\\ce` is one);
- a link to a web or mail address is a link; a link to a place in the document (LaTeXML wrote
  `\\ref`, `\\eqref`, `\\autoref`, `\\cite`, `\\pageref` and a contents entry as `#id`) is an
  internal link to the element that id became (`link_internal`): a heading, a numbered
  equation, a theorem's paragraph, a figure, a table, a bibliography or list item, or the
  paragraph that holds the id. The words stay as they are; an id that became no element
  (`Reading` made nothing there) and a link inside the element it names make no link. A link
  in a heading, in a footnote (written after its sentence), in a table cell (`TableCell.links`)
  or in a caption (`Element.caption_links`, `TableGrid.caption_links`) is kept;
- a formula in a heading, a note or a figure's caption is an equation like any other, inside
  those words (`Element.caption_marked`); one in a table's caption is kept in
  `TableGrid.caption_latex`. Where only plain words can stand (a table's caption in words, an
  item's marker) a formula is written as it is read aloud (`said`);
- a table (`tabular`): a grid with its header rows and spans, an accepted fix; one over the
  limits of a grid is a list, one item a row, and a required notice (`word_table_flattened`);
- a figure: one element per picture; the picture is the project's image file as a PNG; with
  no usable picture the figure is a required decision (`source_figure_missing`). A picture
  outside a float (centered, in a sentence, a list item or a table cell) is a figure of its own
  straight after the block that holds it (the words it cut stay two words). A drawing in a
  paragraph whose svg has boxes (a formula or a `\\parbox` in a `picture`) is no figure: its words
  follow the paragraph. A table that loses a picture from a cell this way is a required decision
  (`source_table_picture`). The words and blocks of a float beside its caption and pictures are
  read in order after them;
- an error node in running text stays in the text as written; the conversion stops such a
  source (`source.report.stop`), so raw code never reaches a student. Every error counted here
  adds the required notice `source_error`. A formula LaTeX could not read in a table, which has
  no equation element of its own, makes the table a required decision (`source_formula_unread`).

Every error node (`ltx_ERROR`) is counted once, wherever it is, and each is tied to the element
that holds it where the reader can (`Reading.marks`, for `source.report`): inline, inside a
formula, or in a block the reader took whole (a figure, a table, loose text).

Nothing is left out without a word: after the walk, every text and picture in LaTeXML's body
that no rule read and that is not under an entry of `SKIP` is counted (`Reading.unread_words`,
`unread_pictures`, the first words in `unread_start`), and a count above 0 is the required
notice `source_unread`. So is what stands in the boxes of a drawing that became a figure: the
picture made of its svg does not show them.

Nothing here runs TeX or opens a file outside the project folder.
"""

from __future__ import annotations

import re
from collections.abc import Collection, Sequence
from copy import copy
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal
from xml.etree.ElementTree import Element as Node

import defusedxml.ElementTree as SafeET

from readablestem.core import inline, triage
from readablestem.core.page_checks import make
from readablestem.core.types import (
    INLINE_MARKER_RE,
    MAX_TABLE_CELLS,
    MAX_TABLE_COLS,
    MAX_TABLE_ROWS,
    Check,
    Element,
    EquationFix,
    Fix,
    HeadingFix,
    Kind,
    Link,
    Notice,
    Run,
    ScriptRun,
    SourceFigure,
    SourceMark,
    Status,
    TableCell,
    TableFix,
    TableGrid,
    inline_marker,
)
from readablestem.pipeline.table_cells import words_latex
from readablestem.source import figures
from readablestem.source.intake import CHARS_PER_PAGE
from readablestem.source.report import clean

MAX_XHTML_BYTES = 60 * 1024 * 1024
MAX_DEPTH = 80
Display = Literal["block", "inline"]
MAX_ELEMENTS = 20_000
MAX_MATH_CHARS = 200_000
BOX = (0.0, 0.0, 1.0, 1.0)
UNKNOWN_FIGURE_REASON = "source_figure_missing"
SOURCE_ERROR_NOTICE = "source_error"
SOURCE_UNREAD_NOTICE = "source_unread"
COLOUR_NOTICE = "colour_used"  # optional: passages in colour the converted file does not keep
FLATTENED_NOTICE = "word_table_flattened"  # required: a table too large for a grid is a list
# A failed check that makes a table a required decision because the reader could not write all
# of it faithfully: a formula the file's converter could not read; a picture taken out of a
# cell. A check, not a reason: review shows a table's checks, and hides its reason once its grid
# is in the document.
SOURCE_READ_CHECK = "source.read"
FORMULA_UNREAD = "source_formula_unread"
TABLE_PICTURE = "source_table_picture"
UNREAD_START_WORDS = 12
# Written in a sentence where a picture stood: the picture is a figure of its own straight after
# the block (`_Reader.loose`).
PICTURE_MARK = " (picture below) "
PICTURE_ABOVE = " (picture above) "  # in a figure's `tabular`: the figure's pictures come first
DRAWING_MARK = " (text of a drawing below) "  # for a drawing that is no figure (`_Reader.opened`)
_SPACE = re.compile("[ \\t\\r\\n\\u00a0]+")
_LEVEL = re.compile(r"^h([1-6])$")
# What the reader leaves out on purpose, by tag or class, and why. Every other text and
# picture in LaTeXML's body is read by a rule or counted as not read (`_count_unread`).
SKIP: dict[str, str] = {
    "head": "the page's head: LaTeXML's title and links, not the document",
    "script": "code in the page, never shown",
    "style": "styling in the page, never shown",
    "nav": "LaTeXML's navigation and contents list, made again from the headings",
    "ltx_page_footer": "LaTeXML's footer: the program's name and the time of the run",
    "ltx_tag": "a number LaTeX made: an item's marker and an equation's number are read from "
    "it, a heading's and a caption's are kept beside its words (`Element.printed`)",
    "ltx_note_mark": "a footnote's mark: the note is written where the mark is",
    "ltx_note_type": 'the word LaTeXML writes before a note\'s text ("thanks:")',
    "ltx_phantom": "words LaTeX keeps room for and does not print (`\\phantom`)",
}
_INLINE_TAGS = frozenset(("span", "a", "em", "strong", "b", "i", "math", "br", "sup", "sub"))
_SKIP_TAGS = frozenset(k for k in SKIP if not k.startswith("ltx_"))
_SKIP_CLASSES = frozenset(k for k in SKIP if k.startswith("ltx_"))
# A formula of these alone is one line of characters: it can stand in plain words as it is.
_LINE_OF_MATHS = frozenset(("math", "mrow", "mstyle", "mi", "mn", "mo", "mtext"))
_INVISIBLE = dict.fromkeys(range(0x2061, 0x2065))  # the operators nobody sees (times, apply)
_DRAWN_WORDS = frozenset(("text", "foreignObject"))  # where a drawing's svg holds its words
# Struck text (ulem's `\\sout` and `\\xout`): kept and marked as deleted (`core.types.Run`).
STRUCK = frozenset({"ltx_ulem_sout", "ltx_ulem_xout"})


class ReadError(ValueError):
    """The XHTML is not usable (not well formed, too large, no document)."""


def _local(tag: object) -> str:
    return tag.rsplit("}", 1)[-1] if isinstance(tag, str) else ""


def _classes(node: Node) -> set[str]:
    return set((node.get("class") or "").split())


def _squash(text: str) -> str:
    return _SPACE.sub(" ", text).strip()


# What a source says about how words are set: bold, italic, fixed-pitch and highlighted. A
# reader collects them as spans (kind, start, end, None) of the text it writes and
# `style_runs` makes the runs the PDF path writes (`text_pass.style_runs`).
STYLE_KINDS = ("strong", "emphasis", "code", "highlight")
Span = tuple[str, int, int, object]  # kind, start, end, what the kind needs (a link's address)


def squashed(raw: str, spans: list[Span]) -> tuple[str, list[Span]]:
    """`raw` with runs of white space made one space and trimmed, and `spans` (offsets into
    `raw`) moved to the same words in that text; a span with no words left is dropped."""
    text = _SPACE.sub(" ", raw)
    lead = len(text) - len(text.lstrip(" "))
    text = text.strip()
    moved = [0] * (len(raw) + 1)
    position, previous = 0, False
    for i, ch in enumerate(raw):
        moved[i] = position
        space = _SPACE.fullmatch(ch) is not None
        if not (space and previous):
            position += 1
        previous = space
    moved[len(raw)] = position
    kept = []
    for kind, a, b, extra in spans:
        a, b = max(0, moved[a] - lead), min(len(text), max(0, moved[b] - lead))
        if b > a:
            kept.append((kind, a, b, extra))
    return text, kept


def style_runs(text: str, spans: list[Span]) -> list[Run]:
    """The runs (`strong`, `emphasis`, `code`, `highlight`) of the style spans in `spans`,
    offsets into `text`: what the PDF path writes for the same words. Spans of one kind are
    joined where they touch or overlap; a style that covers `STYLE_SHARE` of the block's
    letters and digits or more is the block's own (a theorem set in italic, a bold line) and
    makes no run, except a highlight and an `\\emph` that stands upright in italic text; a run
    never holds an inline-equation marker; a piece is kept only when it has a letter or a
    digit, and one italic letter is no run (the PDF path's rule: a variable typed in the text)."""
    from readablestem.pipeline.text_pass import STYLE_SHARE

    markers = [(m.start(), m.end()) for m in INLINE_MARKER_RE.finditer(text)]
    plain = [not c.isspace() for c in text]
    for a, b in markers:
        plain[a:b] = [False] * (b - a)
    found: list[Run] = []

    def joined_of(kind: str, upright: bool = False) -> list[list[int]]:
        joined: list[list[int]] = []
        for _, start, end, _extra in sorted(
            (s for s in spans if s[0] == kind and (s[3] == "upright") == upright),
            key=lambda s: s[:3],
        ):
            if joined and start <= joined[-1][1]:
                joined[-1][1] = max(joined[-1][1], end)
            else:
                joined.append([start, end])
        return joined

    for kind in STYLE_KINDS:
        joined = joined_of(kind)
        covered = sum(sum(plain[a:b]) for a, b in joined)
        if kind != "highlight" and covered and covered >= STYLE_SHARE * sum(plain):
            joined = []  # the block's own style
        if kind == "emphasis":  # an `\\emph` in italic text: set apart by being upright
            joined = [*joined, *joined_of(kind, upright=True)]
        for a, b in joined:
            cuts = [a, *(x for m in markers if a <= m[0] and m[1] <= b for x in m), b]
            for start, end in zip(cuts[::2], cuts[1::2], strict=True):
                while start < end and text[start].isspace():
                    start += 1
                while end > start and text[end - 1].isspace():
                    end -= 1
                if not any(c.isalnum() for c in text[start:end]):
                    continue
                if kind == "emphasis" and end - start == 1:
                    continue  # one italic letter is a variable typed in the text, not emphasis
                found.append(Run(start=start, end=end, kind=kind))
    return sorted(found, key=lambda r: (r.start, r.end))


def place_of(element: Element, elements: Sequence[Element]) -> int:
    """Where the element itself stands, looked for from the end, where the last one made is.
    (`list.index` and `list.remove` hold every field of the elements before it against its own.)"""
    return next(i for i in range(len(elements) - 1, -1, -1) if elements[i] is element)


def add_words(
    element: Element,
    words: str,
    spans: Sequence[Span],
    refs: list[tuple[Element, int, int, str]],
    *,
    links_only: bool = False,
) -> int:
    """`words` at the end of `element`'s text (after a space), with the runs and links of their
    `spans` (offsets into `words`); with `links_only`, the links alone (a heading's words are bold
    already). A link to a place in the document goes to `refs`, for `link_internal`. How many
    passages in a colour of their own there are."""
    before = f"{element.text} " if element.text and words else element.text or ""
    text = element.text = before + words
    # a term loses its colon after its spans were made: a span ends where the words end
    spans = [(kind, first, min(last, len(words)), extra) for kind, first, last, extra in spans]
    at, coloured = len(before), 0
    if not links_only:
        for run in style_runs(words, list(spans)):
            moved = {"start": run.start + at, "end": run.end + at}
            inline.add(element, run.model_copy(update=moved))
    markers = [(m.start(), m.end()) for m in INLINE_MARKER_RE.finditer(text)]
    for kind, first, last, extra in spans:
        start, end = first + at, min(last + at, len(text))
        if start >= end or (links_only and kind not in ("uri", "ref")):
            continue
        if any(a < start < b or a < end < b for a, b in markers):
            continue  # a span may not start or end inside an inline marker
        try:
            if kind == "uri":
                inline.add(element, Link(kind="uri", start=start, end=end, href=str(extra)))
            elif kind == "ref":
                refs.append((element, start, end, str(extra)))
            elif kind in ("sup", "sub"):
                inline.add(element, ScriptRun(start=start, end=end, kind=kind))
            elif kind in ("deleted", "break"):
                inline.add(element, Run(start=start, end=end, kind=kind))
            elif kind == "colour":
                coloured += _coloured_passage(element, start, end, extra)
        except ValueError:
            continue
    return coloured


def _upright(item: Node) -> str | None:
    """ "upright" for an `\\emph` LaTeXML sets upright (it stands in italic text)."""
    classes = _classes(item)
    return "upright" if "ltx_emph" in classes and "ltx_font_upright" in classes else None


def _style_of(item: Node) -> str | None:
    """How LaTeXML says an inline element is set: `\\textbf` and `{\\bf}` give
    `ltx_font_bold`, `\\textit` and `\\emph` `ltx_font_italic`, `\\texttt` and `\\verb`
    `ltx_font_typewriter`. An `\\emph` set upright (inside italic text, a theorem's) is the
    emphasis there."""
    classes = _classes(item)
    if "ltx_font_bold" in classes:
        return "strong"
    if "ltx_font_italic" in classes or ("ltx_emph" in classes and "ltx_font_upright" in classes):
        return "emphasis"
    if "ltx_font_typewriter" in classes and _local(item.tag) != "pre":
        return "code"
    return None


def _children(node: Node) -> list[Node]:
    return [c for c in node if isinstance(c.tag, str)]


def _skipped(node: Node) -> bool:
    """Whether `node` is left out on purpose by an entry of `SKIP`."""
    return _local(node.tag) in _SKIP_TAGS or bool(_classes(node) & _SKIP_CLASSES)


def _is_picture(node: Node) -> bool:
    return _local(node.tag) in ("img", "svg") or "ltx_picture" in _classes(node)


def _boxes(picture: Node) -> list[Node]:
    """The boxes of a drawing that hold a formula or a block: what MuPDF leaves out of its image."""
    return [n for n in picture.iter() if _local(n.tag) == "foreignObject"]


def _itertext(node: Node) -> str:
    return "".join(node.itertext())


def _has_words(node: Node) -> bool:
    """Whether `node` holds text outside its pictures."""
    stack = [node]
    while stack:
        item = stack.pop()
        if (item.text or "").strip():
            return True
        for child in _children(item):
            if (child.tail or "").strip():
                return True
            if not _is_picture(child):
                stack.append(child)
    return False


# What LaTeXML writes for a picture whose author gave it no words.
_LATEXML_ALT = frozenset({"[Uncaptioned image]", "Refer to caption"})


def _picture_link_label(link: Node) -> str | None:
    """For a link that holds only a picture: the words to give it, which are the picture's
    alt text, else the address it goes to (a person who hears the link read has nothing else
    to go by); "" when it goes to a place in the document, which has no words to give. None
    when the link holds words or no picture."""
    pictures = [n for n in link.iter() if _is_picture(n)]
    if not pictures or _has_words(link):
        return None
    from readablestem.pipeline.tagged import usable_alt

    words = [_squash(p.get("alt") or "") for p in pictures]
    if alt := next((a for w in words if w not in _LATEXML_ALT and (a := usable_alt(w))), ""):
        return alt
    href = link.get("href") or ""
    if href.startswith(("http://", "https://")):
        return href
    if href.startswith("mailto:"):
        return href.removeprefix("mailto:")
    return ""


def needs_decision(fix: Fix, code: str) -> Fix:
    """`fix` as a required decision with the failed check `SOURCE_READ_CHECK` `code` (once):
    an accepted item waits for the instructor; a failed one stays failed."""
    if any(c.name == SOURCE_READ_CHECK and c.code == code for c in fix.checks):
        return fix
    return fix.model_copy(
        update={
            "status": Status.NEEDS_REVIEW if fix.status is Status.ACCEPTED else fix.status,
            "review": triage.required(code, fix.kind, element_id=fix.element_id),
            "checks": [*fix.checks, Check(name=SOURCE_READ_CHECK, passed=False, code=code)],
        }
    )


def headers_to_choose(fix: Fix, grid: TableGrid) -> Fix:
    """`fix` of a source table whose file marks no header (`header_source` "none") as a required
    choice, the one a PDF table with no header has (`table.headers` `no_headers`, WS5.2): read
    to a blind student, a table with no header is bare cells. A person chooses the first row,
    the first column or both, or says it is not a table; nothing is guessed, no model is asked.
    A one-row table and a table that is not data are left as they are."""
    if grid.header_source != "none" or not grid.is_data or grid.rows < 2:
        return fix
    return fix.model_copy(
        update={
            "status": Status.NEEDS_REVIEW if fix.status is Status.ACCEPTED else fix.status,
            "review": triage.required("no_headers", Kind.TABLE, element_id=fix.element_id),
            "checks": [
                *fix.checks,
                Check(name="table.headers", passed=False, severity="warning", code="no_headers"),
            ],
        }
    )


@dataclass(frozen=True)
class _Lead:
    """Words that open the block after them: a theorem's title, or a description's `term`."""

    node: Node
    term: bool = False


@dataclass
class Reading:
    title: str | None = None
    lang: str = "en"
    elements: list[Element] = field(default_factory=list)
    fixes: dict[str, Fix] = field(default_factory=dict)
    images: dict[str, bytes] = field(default_factory=dict)  # figure element id -> PNG
    notices: list[Notice] = field(default_factory=list)
    errors: int = 0
    # Every error node in the document (`error_nodes`) and, in document order, where each
    # one went (`marks`); the pictures a figure asked for that could not be read (`figures`).
    error_nodes: int = 0
    marks: list[SourceMark] = field(default_factory=list)
    figures: list[SourceFigure] = field(default_factory=list)
    # What no rule read and no entry of `SKIP` covers: words, pictures, and the first words.
    unread_words: int = 0
    unread_pictures: int = 0
    unread_start: str = ""


class _Reader:
    def __init__(self, project: Path, graphics: dict[str, str] | None = None) -> None:
        self.project = project
        self.deferred: list[Node] = []  # `span` list items found inside a paragraph
        self.graphics = graphics or {}
        self.out = Reading()
        self.chars = 0
        self.counter = 0
        self.errors = 0
        self.marked: dict[int, str | None] = {}  # id of an error node -> its element's id
        self.pending: list[Node] = []  # error nodes met before their element was made
        # What the rules read, for the count of what they did not (`_count_unread`): nodes whose
        # text and children's tails were written, nodes taken whole (a picture, a table read
        # inside a float), and the pictures met in running text that wait for their block's
        # element (`_flush_pictures`).
        self.read: set[int] = set()
        self.done: set[int] = set()
        # drawings whose words are written (`_walk`), not a figure of them, and what in them is read
        # with those words: their boxes, lines and notes
        self.opened: set[int] = set()
        self.loose: list[Node] = []
        # inside `\\begin{verse}` or an author block: line ends are kept (a "break" run)
        self.keep_lines = False
        # how many list items and definitions the next element stands in (`Element.item_level`)
        self.inside = 0
        self.lead: _Lead | None = None  # the next element is it, or opens with it (`_paragraph`)
        self.pictured: set[str] = set()  # figure elements made from a picture
        self.coloured = 0  # passages printed in a colour of their own (counted, not kept)
        # LaTeXML's id of a node -> the element it became (or the first one made inside it), and
        # the links of the file to such an id (`\ref`, `\eqref`, `\cite`, a contents entry):
        # element, start, end, the id. They become links once every element exists (`link_refs`).
        self.ids: dict[str, str] = {}
        self.refs: list[tuple[Element, int, int, str]] = []
        # the same for words in a table's cells: table element id, row, col, start, end, id
        self.cell_refs: list[tuple[str, int, int, int, int, str]] = []
        # and for the words of a figure's or table's caption: element id, start, end, id
        self.caption_refs: list[tuple[str, int, int, str]] = []
        self.unread_formulas: set[str] = set()  # tables with a formula that could not be read
        self.tables_flattened = 0

    def _take(self, node: Node) -> str:
        """The text of `node` and all below it, now read."""
        self.read.update(id(n) for n in node.iter())
        return _itertext(node)

    def _plain(self, node: Node) -> str:
        return self._take(node)

    def _mark(self, node: Node, element: Element | None = None) -> None:
        """Tie an error node to `element`, or to the next element made (a heading's text is
        read before its element exists)."""
        if id(node) in self.marked:
            return
        self.marked[id(node)] = element.id if element is not None else None
        if element is None:
            self.pending.append(node)

    # ------------------------------------------------------------------ elements

    def _new(self, kind: Kind, **fields) -> Element:
        if self.counter >= MAX_ELEMENTS:
            raise ReadError("too many elements")
        self._end_lead()  # no paragraph took it: it stands before what comes next
        self.counter += 1
        if kind is Kind.LIST_ITEM:
            fields["list_level"] = self.inside + 1
        elif self.inside and fields.get("display") != "inline":
            fields["item_level"] = self.inside
        page = self.chars // CHARS_PER_PAGE
        element = Element(
            id=f"p{page + 1}-e{self.counter}",
            kind=kind,
            page=page,
            bbox=BOX,
            order=self.counter,
            **fields,
        )
        self.out.elements.append(element)
        for node in self.pending:
            self.marked[id(node)] = element.id
        self.pending = []
        return element

    def _heading_fix(self, element: Element, level: int, text: str) -> None:
        self.out.fixes[element.id] = Fix(
            element_id=element.id,
            kind=Kind.HEADING,
            status=Status.ACCEPTED,
            confidence=1.0,
            heading=HeadingFix(level=min(max(level, 1), 6), text=text),
            checks=[Check(name="source.exact", passed=True)],
        )

    # ------------------------------------------------------------------ walking

    def _tie(self, node: Node, element: Element, *, below: bool = True) -> None:
        """The ids on `node` (and, with `below`, every node under it) name `element`; an id
        already tied to an element made inside `node` keeps it."""
        for item in node.iter() if below else (node,):
            if (name := item.get("id")) and name not in self.ids:
                self.ids[name] = element.id

    def walk(self, node: Node, depth: int = 0) -> None:
        before, first = self.counter, len(self.out.elements)
        took = self._walk(node, depth)
        if len(self.out.elements) > first:
            # a node is the first element made inside it; a block read whole holds its ids too
            self._tie(node, self.out.elements[first], below=took)
        if not took:
            return
        if self.counter > before:
            # a block taken whole: an error node in it that no rule placed is in its last element
            holder = self.out.elements[-1]
            for inner in node.iter():
                if "ltx_ERROR" in _classes(inner):
                    self._mark(inner, holder)
        # a picture in it that no rule made a figure of follows it as a figure of its own
        self.loose.extend(self._pictures_in(node))
        self._flush_pictures()
        self._deferred_items(False)

    def _pictures_in(self, node: Node) -> list[Node]:
        """The pictures under `node` (outermost ones: an `svg` inside an `ltx_picture` is one
        picture) that no rule has made a figure of yet, in document order."""
        found: list[Node] = []

        def visit(item: Node, depth: int) -> None:
            if depth > MAX_DEPTH or _skipped(item):
                return
            if _is_picture(item):
                if id(item) not in self.done:
                    found.append(item)
                return
            for child in _children(item):
                visit(child, depth + 1)

        visit(node, 0)
        return found

    def _flush_pictures(self) -> None:
        """A figure for each picture met in the block just read, straight after it."""
        pictures, self.loose = self.loose, []
        for picture in pictures:
            if id(picture) not in self.done:
                self._picture_element(picture, None)

    def _walk(self, node: Node, depth: int) -> bool:
        """Read `node`; True when one rule took it whole (not its children one by one)."""
        if depth > MAX_DEPTH:
            raise ReadError("too deep")
        tag = _local(node.tag)
        classes = _classes(node)
        if _skipped(node) or id(node) in self.done:
            return False  # left out on purpose (`SKIP`), or already read by its float
        if tag == "p" and (drawn := [n for n in node.iter() if self._opens(n)]):
            # a picture whose svg holds blocks (a formula in a `picture`): its words are the
            # content, after those of the paragraph it stands in
            inner = {id(n): n for picture in drawn for n in picture.iter()}.values()
            parts = [n for n in inner if _local(n.tag) in _DRAWN_WORDS]
            self.done.update(id(n) for n in drawn)
            self.opened.update(id(n) for n in drawn)
            self.opened.update(id(n) for n in inner if "ltx_note_content" in _classes(n))
            if _has_words(node):
                self._paragraph(node)
            self.read.add(id(node))
            self.read.difference_update(id(n) for n in inner)  # (a note marks all in it as read)
            for part in parts:
                if id(part) in self.opened or id(part) in self.done:
                    continue  # (read with the one it is in, or in a figure)
                self.opened.add(id(part))
                if _local(part.tag) == "text":  # a line of words, read whole
                    self.opened.update(id(n) for n in part.iter() if _local(n.tag) in _DRAWN_WORDS)
                    self._paragraph(part)
                else:
                    self._walk_children(part, depth + 1)
            return True
        if _is_picture(node):  # a picture on its own, outside any float
            self._picture_element(node, None)
            return True
        if "ltx_dates" in classes:  # \date: a line of its own
            _drop_brackets(node)
            self._paragraph(node)
            return True
        if tag == "math":  # display maths outside any equation table
            self._display_math([node], None)
            return True
        if m := _LEVEL.match(tag):
            self._section_heading(node, int(m.group(1)), classes)
            return True
        if tag == "p":
            self._paragraph(node)
            return True
        if tag in ("ul", "ol") or classes & {"ltx_itemize", "ltx_enumerate", "ltx_biblist"}:
            self._list(node)
            return True
        if tag == "dl" or "ltx_description" in classes:
            self._description(node, depth)
            return True
        if tag == "table" and classes & {"ltx_equation", "ltx_equationgroup"}:
            self._equation_table(node)
            return True
        if tag == "table" and "ltx_tabular" in classes:
            self._table(node, caption=None)
            return True
        if _is_figure(node):
            self._figure(node, depth)
            return True
        if classes & {"ltx_listing", "ltx_verbatim"} or tag == "pre":
            self._listing(node)
            return True
        if "ltx_theorem" in classes or "ltx_proof" in classes:
            self._theorem(node, depth)
            return True
        if "ltx_authors" in classes:
            self._authors(node)
            return True
        if tag == "blockquote" and "ltx_quote" in classes:
            # \begin{quote} and \begin{quotation}: the plain paragraphs in it are a block quotation
            # (verse, which LaTeXML marks `ltx_role_verse`, stays as it was read)
            first = len(self.out.elements)
            verse = "ltx_role_verse" in classes
            kept, self.keep_lines = self.keep_lines, verse or self.keep_lines
            try:
                self._walk_children(node, depth)
            finally:
                self.keep_lines = kept
            if not verse:
                for element in self.out.elements[first:]:
                    if (
                        element.kind is Kind.PARAGRAPH
                        and not element.preformatted
                        and element.term_end is None
                    ):
                        element.role = "quote"
            return False
        if tag in ("span", "a", "em", "strong", "b", "i") and not _children_blocks(node):
            # loose inline text directly inside a container: a paragraph of its own, whose
            # formulas are equations like any paragraph's
            self._paragraph(node)
            return True
        if tag in ("div", "dd") and (node.text or "").strip() and not _blocks_below(node):
            # a block holding its text with no `p`: a paragraph,
            # not children only, which would leave that text unread
            self._paragraph(node)
            return True
        self._walk_children(node, depth)
        return False

    def _opens(self, node: Node) -> bool:
        """Whether `node` is a drawing with boxes that no rule has made a figure of."""
        figure = id(node) in self.done and id(node) not in self.opened
        return _is_picture(node) and not figure and bool(_boxes(node))

    def _walk_children(self, node: Node, depth: int) -> None:
        for child in _children(node):
            self.walk(child, depth + 1)

    def _authors(self, node: Node) -> None:
        """The author block: one paragraph for each author, with the ends of its lines kept (where
        they work, an address, an email) and what `\\thanks` says as a note (SW18.3). A block
        with no author in it is read as one paragraph."""
        creators = [c for c in node.iter() if "ltx_creator" in _classes(c)]
        self._take(node)
        kept, self.keep_lines = self.keep_lines, True
        try:
            for creator in creators or [node]:
                self._paragraph(creator)
        finally:
            self.keep_lines = kept

    def _section_heading(self, node: Node, level: int, classes: set[str]) -> None:
        if "ltx_runin" in classes:  # a theorem's "Theorem 1." title: handled with its body
            return
        if "ltx_title_abstract" in classes:
            level = 2
        titled = bool(classes & {"ltx_title_document", "ltx_title_titlepage"})
        notes: list[Node] = []  # `\thanks` on the title: a line of its own, not in the title
        element = self._new(Kind.HEADING, bold=True)
        text, spans = self._inline_text(
            node, element, skip_tags=True, notes=notes if titled else None, marks=False
        )
        if not text:  # a heading of only a picture: the picture alone
            self._drop(element)
            self._flush_pictures()
            return
        self._add_words(element, text, spans, links_only=True)
        element.printed = _printed_tag(node)
        self._heading_fix(element, level, text)
        if titled and self.out.title is None:
            self.out.title = text
        for note in notes:
            line = Node("span")
            line.append(note)
            self._paragraph(line)

    def _theorem(self, node: Node, depth: int) -> None:
        for child in _children(node):
            if _local(child.tag).startswith("h") and "ltx_runin" in _classes(child):
                self._wait(child)
            else:
                self.walk(child, depth + 1)
        self._end_lead()

    def _wait(self, words: Node, *, term: bool = False) -> None:
        """`words` open the next block. A title or a term that waits already is written first (a
        term and then a theorem's title): this is the only place that sets `self.lead`."""
        self._end_lead()
        self.lead = _Lead(words, term)

    def _end_lead(self) -> None:
        """A title or a term that no paragraph took is a paragraph of its own."""
        if self.lead is not None:
            self._paragraph(None)

    # ------------------------------------------------------------------ text

    def _drop(self, element: Element) -> None:
        del self.out.elements[place_of(element, self.out.elements)]
        self.counter -= 1

    def _paragraph(self, node: Node | None, *, skip_tags: bool = False) -> Element | None:
        """A paragraph of the words of `node`, opened by the title or the term that waits for it
        (`self.lead`; with no `node`, only that). None when it holds no words."""
        lead, self.lead = self.lead, None
        element = self._new(Kind.PARAGRAPH, text="")
        if lead is not None:
            words, spans = self._inline_text(lead.node, element)
            self._add_words(element, words.rstrip(":") if lead.term else words, spans)
        if node is not None:
            opened = len(element.text or "")
            self._add_words(element, *self._inline_text(node, element, skip_tags=skip_tags))
            if lead is not None and lead.term and 0 < opened < len(element.text or ""):
                element.term_end = opened
                self.inside += 1  # until the next term (`_description`)
        if not element.text:  # nothing to write (only a picture, or what this step hides)
            self._drop(element)
        self._flush_pictures()
        return element if element.text else None

    def _add_words(
        self, element: Element, words: str, spans: Sequence[Span], *, links_only: bool = False
    ) -> None:
        self.coloured += add_words(element, words, spans, self.refs, links_only=links_only)
        self.chars += len(words)

    def _inline_text(
        self,
        node: Node,
        owner: Element,
        *,
        skip_tags: bool = False,
        notes: list[Node] | None = None,
        marks: bool = True,
        spoken: bool = False,
    ) -> tuple[str, list[Span]]:
        """The text of `node` with an inline marker where each formula is (formulas become
        equation elements whose parent is `owner`; with `spoken` they are written as they are
        read aloud, and a "maths" span holds the TeX), and the spans (links, raised and lowered
        runs, struck text) as (kind, start, end, data). A picture met here is left for the
        caller's block (`self.loose`, `_flush_pictures`). A note is written where it stands as
        " (note: ...)", or, with `notes`, handed to the caller. A picture in a sentence leaves
        `PICTURE_MARK` or `DRAWING_MARK` where it stood, except with `marks` off (a heading's or
        a caption's words: the picture follows as a figure of its own)."""
        parts: list[str] = []
        spans: list[Span] = []
        length = [0]
        self.read.add(id(node))

        # a picture here stood in a sentence, not on its own
        beside_words = marks and _has_words(node)
        in_link = [False]  # inside a link that holds only a picture (its words are `label`)
        after_break = [False]  # a kept line end was just written: no space follows it
        in_note = [False]  # a note's own mark and number are left out, its items are its words
        gap = [False]  # a picture stood between two letters: the words it cut are two words
        opened: set[int] = set()  # the nodes whose words are written

        def emit(text: str) -> None:
            if gap[0]:
                gap[0] = False
                if text[:1].isalnum():
                    text = f" {text}"
            if after_break[0]:
                text = text.lstrip(" ")
                if not text:
                    return
                after_break[0] = False
            elif parts and parts[-1].endswith(" ") and text.startswith(" "):
                text = text[1:]  # two spaces become one below: say so here, so the spans match
                if not text:
                    return
            parts.append(text)
            length[0] += len(text)

        def trim() -> None:
            while parts and not parts[-1].strip(" "):
                length[0] -= len(parts.pop())
            if parts:
                trimmed = parts[-1].rstrip(" ")
                length[0] -= len(parts[-1]) - len(trimmed)
                parts[-1] = trimmed

        def note(item: Node, depth: int) -> None:
            before = len(parts), length[0]
            emit(" (note: ")
            start, kept, in_note[0] = length[0], in_note[0], True
            # the whole of it in order (beside an author's name, words stand between the notes),
            # then a note that is in a picture in it
            for content in [item, *(c for c in item.iter() if "ltx_note_content" in _classes(c))]:
                if id(content) not in opened and id(content) not in self.opened:
                    inside(content, depth)
            in_note[0] = kept
            if length[0] > start:
                trim()
                emit(")")
            else:
                del parts[before[0] :]
                length[0] = before[1]

        def inside(item: Node, depth: int) -> None:
            opened.add(id(item))
            if item.text:
                emit(_SPACE.sub(" ", item.text))
            for child in _children(item):
                visit(child, depth + 1)
                if child.tail:
                    emit(_SPACE.sub(" ", child.tail))

        def line_end() -> None:
            """The end of a line LaTeX broke (`\\\\`): a space, which in a verse is also a kept line
            end (`Run` "break", as the PDF reader's), never beside another space."""
            if not self.keep_lines:
                emit(" ")
                return
            trim()
            if not parts:
                return  # a break before any words ends no line
            spans.append(("break", length[0], length[0] + 1, None))
            emit(" ")
            after_break[0] = True

        def visit(item: Node, depth: int) -> None:
            if depth > MAX_DEPTH:
                raise ReadError("too deep")
            tag = _local(item.tag)
            classes = _classes(item)
            if id(item) in self.done and id(item) not in self.opened:
                return
            if skip_tags and "ltx_tag" in classes:
                return
            if tag in ("script", "style") or (in_note[0] and classes & _SKIP_CLASSES):  # SKIP
                return
            if "ltx_phantom" in classes:
                emit(" ")
                return
            if tag == "span" and "ltx_item" in classes and not in_note[0]:
                self.deferred.append(item)  # a list inside a line (a `\\parbox`): its own item
                return
            if _is_picture(item):
                self.loose.append(item)  # a figure of its own after this block
                if beside_words:
                    # where it stood, so its absence from the sentence is said (a picture
                    # link's words are written after it instead)
                    if not in_link[0]:
                        words = id(item) in self.opened and _itertext(item).strip()
                        emit(DRAWING_MARK if words else PICTURE_MARK)
                else:
                    gap[0] = bool(parts) and parts[-1][-1:].isalnum()
                return
            self.read.add(id(item))
            if tag == "math":
                if not spoken:
                    emit(inline_marker(self._inline_math(item, owner).id))
                    return
                start = length[0]
                emit(self._said(item, owner))
                spans.append(("maths", start, length[0], item.get("alttext") or ""))
            elif tag == "br":
                line_end()
            elif "ltx_ERROR" in classes:
                self.errors += 1
                self._mark(item, owner)
                emit(_squash(self._take(item)))
            elif classes & {"ltx_note", "ltx_author_notes"}:
                self._take(item)
                if notes is None:
                    note(item, depth)
                    return
                notes.append(copy(item))
                notes[-1].tail = None
            else:
                if "ltx_ref" in classes:
                    _drop_place(item)
                start = length[0]
                label = _picture_link_label(item) if beside_words and tag == "a" else None
                if label is not None:
                    in_link[0] = True
                inside(item, depth)
                if label is not None:
                    in_link[0] = False
                    # the link's words, where the picture is not (`_picture_link_label`)
                    if label:
                        if parts and parts[-1][-1:].isalnum():
                            emit(" ")
                        start = length[0]
                        emit(label)
                    else:  # a link to a place here has no words: the mark stands outside it
                        emit(PICTURE_MARK)
                        start = length[0]
                if tag == "a":
                    href = item.get("href") or ""
                    if length[0] > start and href.startswith(("http://", "https://", "mailto:")):
                        spans.append(("uri", start, length[0], href))
                    elif length[0] > start and len(href) > 1 and href.startswith("#"):
                        spans.append(("ref", start, length[0], href[1:]))
                elif tag in ("sup", "sub") and length[0] > start:
                    spans.append((tag, start, length[0], None))
                if classes & STRUCK and length[0] > start:
                    spans.append(("deleted", start, length[0], None))
                if (look := _style_of(item)) and length[0] > start:
                    spans.append((look, start, length[0], _upright(item)))
                if tag == "span" and length[0] > start and (rgb := _style_colour(item)):
                    spans.append(("colour", start, length[0], rgb))

        inside(node, 0)
        raw = "".join(parts)
        text = _squash(raw)
        # `_squash` may drop space at both ends: shift spans by what was removed from the front,
        # and end those that reach into the space removed from the back where the text ends
        lead = len(raw) - len(raw.lstrip(" \u00a0\t\r\n"))
        shifted = []
        for kind, a, b, extra in spans:
            a, b = max(0, a - lead), min(len(text), max(0, b - lead))
            if b > a:
                shifted.append((kind, a, b, extra))
        return text, shifted

    # ------------------------------------------------------------------ lists

    def _list(self, node: Node) -> None:
        items = [c for c in _children(node) if _local(c.tag) == "li"]
        ordered = _local(node.tag) == "ol" or "ltx_enumerate" in _classes(node)
        ordered = ordered or _loses_marks(items)
        first = len(self.out.elements)
        for item in items:
            self._item(item, ordered)
        self._starts(first)

    def _starts(self, first: int) -> None:
        """The list (a `description` too) written from `first` on is one of its own when a list,
        or a list and then a display, stands right before it in the same place
        (`Element.list_start`)."""
        elements = self.out.elements
        if first == len(elements):
            return
        for before in reversed(elements[:first]):
            entry = before.term_end is not None and (before.item_level or 0) == self.inside
            if entry or before.list_level == self.inside + 1:
                elements[first].list_start = True
                return
            deeper = (before.list_level or before.item_level or 0) > self.inside
            if not deeper and before.kind is not Kind.EQUATION:
                return

    def _item(self, node: Node, ordered: bool) -> None:
        """A list item: its marker, the words that open it, then its other blocks in order."""
        self.read.add(id(node))
        tag: Node | None = None
        body: list[Node] = []
        for child in _children(node):
            if "ltx_tag" in _classes(child):
                tag = child
            else:
                body.append(child)
        element = self._new(Kind.LIST_ITEM, text="", list_ordered=ordered)
        self.inside += 1
        if tag is not None:
            element.list_marker = self._inline_text(tag, element, spoken=True)[0] or None
        blocks = _item_blocks(body)
        if blocks and _is_words(blocks[0]):
            opening = blocks.pop(0)
            tags = _local(opening.tag) != "p"  # an entry of a contents list: not its number
            self._add_words(element, *self._inline_text(opening, element, skip_tags=tags))
        self._tie(node, element, below=False)
        self._flush_pictures()  # a picture in the item follows it
        self._deferred_items(ordered)
        for block in blocks:
            if _is_list(block):
                self._list(block)
            else:
                self.walk(block, 1)
        self.inside -= 1
        self._tie(node, element)  # what no element made in the item holds

    def _deferred_items(self, ordered: bool) -> None:
        """The items of a list set inside a line (a `\\parbox`, a boxed minipage) arrive as `span`
        items inside the paragraph: each is an item of its own, in order."""
        while self.deferred:
            item = self.deferred.pop(0)
            self._item(item, ordered or _loses_marks([item]))

    def _description(self, node: Node, depth: int) -> None:
        """Each term and what is said of it: a glossary entry (`Element.term_end`) when words
        follow the term, then the other blocks in order, inside that entry."""
        outside, first = self.inside, len(self.out.elements)
        for child in _children(node):
            if _local(child.tag) == "dt":
                self.inside = outside
                self._wait(child, term=True)
            else:
                self.walk(child, depth + 1)
        self._end_lead()
        self.inside = outside
        self._starts(first)

    def _listing(self, node: Node) -> None:
        # A line of a `listings` listing ends in its own newline; joining them again would
        # leave a blank line between every two lines of the code.
        lines = [
            "".join(line.itertext()).rstrip("\n")
            for line in node.iter()
            if "ltx_listingline" in _classes(line)
        ]
        whole = self._take(node)
        text = "\n".join(lines) if lines else whole
        text = text.strip("\n")
        if text.strip():
            element = self._new(Kind.PARAGRAPH, text=text)
            element.preformatted = True
            self.chars += len(text)

    # ------------------------------------------------------------------ maths

    def _math_parts(self, math: Node, display: Display, owner: Element) -> tuple[str, str, bool]:
        """(latex, mathml, has_error) of one `<math>`, whose error nodes are `owner`'s."""
        self._take(math)
        latex = (math.get("alttext") or "").strip()
        failed = any(_local(n.tag) == "merror" or "ltx_ERROR" in _classes(n) for n in math.iter())
        for node in math.iter():
            if "ltx_ERROR" in _classes(node):
                self._mark(node, owner)
        math.set("display", display)
        return latex, _serialise_math(math), failed

    def _exact(
        self, element: Element, latex: str, mathml: str, failed: bool, display: Display
    ) -> None:
        """Set the fix for an equation element from LaTeXML's reading of it."""
        fix, failed = equation_fix(element, latex, mathml, failed, display)
        self.errors += failed
        self.out.fixes[element.id] = fix

    def _inline_math(self, math: Node, owner: Element) -> Element:
        element = self._new(Kind.EQUATION, display="inline", parent_id=owner.id)
        self._exact(element, *self._math_parts(math, "inline", element), "inline")
        return element

    def _said(self, math: Node, owner: Element) -> str:
        """A formula where only plain words can stand: its characters when it is one line of them
        (a bullet, a Greek letter), else the words it is read as."""
        latex, mathml, failed = self._math_parts(math, "inline", owner)
        if not failed and all(_local(n.tag) in _LINE_OF_MATHS for n in math.iter()):
            return _squash(_itertext(math).translate(_INVISIBLE))
        scratch = Element(id="said", kind=Kind.EQUATION, page=0, bbox=BOX, order=0)
        fix, failed = equation_fix(scratch, latex, mathml, failed, "inline")
        if failed:
            self.unread_formulas.add(owner.id)
        return said(fix, latex)

    def _display_math(
        self, maths: list[Node], label: str | None, apart: Collection[int] = ()
    ) -> None:
        """One display equation of `maths` in order, with a space before each place in `apart`."""
        element = self._new(Kind.EQUATION, display="block", equation_label=label)
        latexes, parts, failed = [], [], False
        for math in maths:
            latex, mathml, bad = self._math_parts(math, "block", element)
            latexes.append(re.sub(r"^\\displaystyle\s*", "", latex).strip())
            parts.append(mathml)
            failed = failed or bad
        if len(maths) == 1:
            latex, mathml = latexes[0], parts[0]
        else:
            for at in apart:
                latexes[at] = rf"\quad {latexes[at]}"
            latex = " ".join(x for x in latexes if x)
            mathml = _join_math(maths, apart)
        if not latex and not mathml:
            self._drop(element)
            return
        self._exact(element, latex, mathml, failed, "block")
        self.chars += len(latex)

    def _equation_table(self, node: Node) -> None:
        rows = [r for r in node.iter() if _local(r.tag) == "tr"]
        parents = {id(child): item for item in node.iter() for child in item}
        for row in rows:
            # `aligned` alone in an `equation` is a group with one number, in its first row
            numbers = [
                cell
                for cell in row.iter()
                if _classes(cell) & {"ltx_tag_equation", "ltx_tag_equationgroup"}
            ]
            # a formula in the number itself (`\tag{$*$}`, `\eqno(7)`) is not the equation's
            own = {id(n) for cell in numbers for n in cell.iter()}
            maths: list[Node] = []
            apart: list[int] = []  # the maths that begin a second equation of the row
            before_it: set[str] = set()  # how the last cell with a formula is set
            for cell in _children(row):
                found = [m for m in cell.iter() if _local(m.tag) == "math" and id(m) not in own]
                # `x &= 1 & y &= 2`: the columns go right, left, right, left. An empty column
                # (`&&`) is not in the file, so a left one may follow a left one.
                here = _classes(cell) & {"ltx_align_right", "ltx_align_left"}
                if maths and found and ("ltx_align_right" in here or here & before_it):
                    apart.append(len(maths))
                maths += found
                before_it = here if found else before_it
            if not maths or _squash(_text_without_math(row)):
                # words between the rows (\intertext, with or without a formula in them): a
                # paragraph between the equations
                self._paragraph(row)
                continue
            label = ""
            for cell in numbers:
                label = _squash(self._plain(cell))
            before = len(self.out.elements)
            self._display_math(maths, label or None, apart)
            if len(self.out.elements) > before:  # the row's own number is what `\eqref` names
                self._tie(row, self.out.elements[before])
                if (holder := parents.get(id(row))) is not None:
                    self._tie(holder, self.out.elements[before], below=False)

    # ------------------------------------------------------------------ tables

    def _table(self, node: Node, caption: Node | None) -> Element | None:
        """A grid (one table element), or its caption and one list item per row when it is too
        large; the pictures in its cells follow it as figures (`self.loose`), unless the figure
        it stands in has them already. The element that holds the caption, if any."""
        cell_refs: list[tuple[int, int, int, int, str]] = []
        pictures = self._pictures_in(node)
        mark = PICTURE_MARK if pictures else PICTURE_ABOVE
        grid = _grid(node, cell_refs, mark)
        words = {word for c in grid.cells for word in c.text.split()} if grid is not None else set()
        if words == set(PICTURE_ABOVE.split()):
            self._take(node)  # it only sets the figure's pictures side by side
            return None
        element = self._new(Kind.TABLE, text=None)
        if grid is None:
            self._drop(element)
            holder = self._paragraph(caption, skip_tags=True) if caption is not None else None
            self.loose.extend(pictures)  # after the caption, whose paragraph would take them
            self._flatten_table(node, mark)
            return holder
        self.loose.extend(pictures)
        self._take(node)  # every cell's text and formulas are in the grid
        for inner in node.iter():
            if "ltx_ERROR" in _classes(inner):
                self._mark(inner, element)
        element.table = grid
        self.cell_refs += [(element.id, *ref) for ref in cell_refs]
        if caption is not None:
            words = self._inline_text(caption, element, skip_tags=True, marks=False, spoken=True)
            table_caption(element, *words, self.caption_refs)
        fix = Fix(
            element_id=element.id,
            kind=Kind.TABLE,
            status=Status.ACCEPTED,
            confidence=1.0,
            table=TableFix(grid=grid),
            checks=[Check(name="source.exact", passed=True)],
        )
        # a cell whose picture follows the table reads as empty in it
        fix = needs_decision(fix, TABLE_PICTURE) if pictures else fix
        self.out.fixes[element.id] = headers_to_choose(fix, grid)
        self.chars += sum(len(c.text) for c in grid.cells)
        return element

    def _flatten_table(self, node: Node, mark: str) -> None:
        """A table too large for a grid: one list item per row, its cells joined by " | ", each
        read as running text (a formula is an equation of the item; links and bold, italic and
        code runs are kept). It is no longer a table: a required notice (`FLATTENED_NOTICE`)."""
        before, first = self.counter, len(self.out.elements)
        for row in (r for r in node.iter() if _local(r.tag) == "tr"):
            pictured = {id(c) for c in _children(row) if any(_is_picture(n) for n in c.iter())}
            cells = [c for c in _children(row) if id(c) in pictured or _squash(self._plain(c))]
            if not cells:
                continue
            item = self._new(Kind.LIST_ITEM, text="", list_ordered=False)
            pieces: list[str] = []
            spans: list[Span] = []
            shown = 0
            for cell in cells:
                # the pictures of the table follow it already (`_table`): not again here
                loose, errors = list(self.loose), self.errors
                text, found = self._inline_text(cell, item)
                self.loose, self.errors = loose, errors
                if not text and id(cell) in pictured:
                    text = mark.strip()
                if not text:
                    continue
                shift = shown + 3 if pieces else 0
                spans += [(kind, a + shift, b + shift, extra) for kind, a, b, extra in found]
                pieces.append(text)
                shown = shift + len(text)
            self._add_words(item, " | ".join(pieces), spans)
            for inner in row.iter():
                if "ltx_ERROR" in _classes(inner):
                    self._mark(inner, item)
        self.tables_flattened += self.counter > before
        self._starts(first)

    # ------------------------------------------------------------------ figures

    def _figure(self, node: Node, depth: int) -> None:
        """A float: its tables (a table float) or pictures, the first with the caption, then
        everything else in it in order (words beside the picture, a note under the table,
        subfigures). A float with neither, and no subfigure, is a figure with no picture. Of
        several captions each goes to its own picture or table (`_own_captions`), and one that
        has none is a line of its own."""
        if "ltx_transformed_outer" in _classes(node):  # a `sidewaysfigure`: the same, turned
            node[:] = [part for turned in node for figure in turned for part in figure]
        captions = [
            c for c in _children(node)
            if _local(c.tag) == "figcaption" or "ltx_caption" in _classes(c)
        ]  # fmt: skip
        caption = captions[-1] if captions else None
        for cap in captions:
            self._take(cap)
        nested = self._outermost(node, _is_figure)
        inside = {id(n) for sub in nested for n in sub.iter()}
        holders: list[Element] = []
        tables: list[Node] = []
        if "ltx_table" in _classes(node):
            tables = self._outermost(
                node, lambda n: _local(n.tag) == "table" and "ltx_tabular" in _classes(n)
            )
            tables = [t for t in tables if id(t) not in inside]
        owners = tables or [p for p in self._pictures_in(node) if id(p) not in inside]
        own = _own_captions(node, captions, owners)
        taken = {id(cap) for cap in own.values()}
        for table in tables:
            element = self._table(table, own.get(id(table)))
            if element is not None:
                holders.append(element)
                self._number(node, element, own.get(id(table)), caption)
            self._flush_pictures()  # a picture in a cell follows its table
            self.done.update(id(n) for n in table.iter())
        for picture in self._pictures_in(node):
            if id(picture) not in inside:
                element = self._picture_element(picture, own.get(id(picture)))
                holders.append(element)
                self._number(node, element, own.get(id(picture)), caption)
        left = [cap for cap in captions if id(cap) not in taken]
        previous = self.out.elements[-1] if self.out.elements else None
        if (
            not holders
            and not nested
            and caption is not None
            and all(c in captions for c in _children(node))
            and previous is not None
            and previous.id in self.pictured
            and previous.caption is None
        ):
            # `\captionof` after a picture: a float that is only a caption, the picture's own
            self._figure_caption(previous, caption)
            previous.printed = _printed_tag(caption)
            holders.append(previous)
            left = captions[:-1]
        if not holders and not nested and not _float_words(node, captions):
            # a float with nothing in it but its caption (a drawing LaTeX could not make): a
            # figure with no picture. One with words of its own is read as those words.
            holders.append(self._picture_element(None, caption))
            if caption is not None:
                holders[0].printed = _printed_tag(caption)
            left = captions[:-1]
        if holders:
            # an error in the float's text that is not a formula is the float's own (`_mark`
            # keeps the first tie)
            in_formula = {id(n) for m in node.iter() if _local(m.tag) == "math" for n in m.iter()}
            for inner in node.iter():
                if "ltx_ERROR" in _classes(inner) and id(inner) not in inside | in_formula:
                    self._mark(inner, holders[0])
        for child in _children(node):
            if child not in captions:
                self.walk(child, depth + 1)
        for cap in left:  # subfigures or words with no picture of the float's own, for one
            line = self._paragraph(cap, skip_tags=True)
            if line is not None:
                line.printed = _printed_tag(cap)
        if captions or tables:
            self.pictured.clear()  # a later float's lone caption is not for a picture in this one

    def _number(self, node: Node, element: Element, own: Node | None, last: Node | None) -> None:
        """The number of `element`'s `own` caption. LaTeXML gives a float (`node`) one id and one
        number, its `last` caption's: a `\\ref` to it leads to the element with that caption."""
        if own is not None:
            element.printed = _printed_tag(own)
            if own is last:
                self._tie(node, element, below=False)

    def _figure_caption(self, element: Element, caption: Node) -> None:
        words, spans = self._inline_text(caption, element, skip_tags=True, marks=False)
        figure_caption(self.out, element, words, spans, self.caption_refs)

    def _outermost(self, node: Node, match) -> list[Node]:
        """The nodes under `node` (not `node` itself) that `match`, not inside one another."""
        found: list[Node] = []

        def visit(item: Node, depth: int) -> None:
            if depth > MAX_DEPTH:
                raise ReadError("too deep")
            for child in _children(item):
                if match(child):
                    found.append(child)
                else:
                    visit(child, depth + 1)

        visit(node, 0)
        return found

    def _picture_element(self, picture: Node | None, caption: Node | None) -> Element:
        """A figure element for `picture` (None: a float with no picture at all). A picture
        that cannot be read is a required decision (`UNKNOWN_FIGURE_REASON`) naming its file."""
        element = self._new(Kind.FIGURE)
        if caption is not None:
            self._figure_caption(element, caption)
        png = None
        if picture is not None:
            self.pictured.add(element.id)
            self.done.update(id(n) for n in picture.iter())
            png = self._picture(picture)
            if png is None and (name := self._picture_name(picture)):
                self.out.figures.append(SourceFigure(element_id=element.id, name=name))
        if png is None:
            self.out.fixes[element.id] = Fix(
                element_id=element.id,
                kind=Kind.FIGURE,
                status=Status.FAILED,
                reason=UNKNOWN_FIGURE_REASON,
                review=triage.required(UNKNOWN_FIGURE_REASON, Kind.FIGURE, element_id=element.id),
                sources=["source_read"],
            )
        else:
            self.out.images[element.id] = png
        self.chars += max(len(element.caption or ""), CHARS_PER_PAGE // 3)
        return element

    def _picture_name(self, node: Node) -> str:
        """The file a picture asked for, as written in the source ("" for a drawing)."""
        if _local(node.tag) != "img":
            return ""
        src = (node.get("src") or "").split("?", 1)[0].split("#", 1)[0]
        if not src or src.startswith("data:"):
            src = self.graphics.get(node.get("id") or "", "")
        return clean(src)

    def _picture(self, node: Node) -> bytes | None:
        tag = _local(node.tag)
        if tag == "img":
            src = (node.get("src") or "").split("?", 1)[0].split("#", 1)[0]
            if not src or src.startswith("data:"):
                # LaTeXML was told not to convert graphics: the file's name is in its XML
                src = self.graphics.get(node.get("id") or "", "")
            return figures.figure_png(self.project, src)
        if tag == "svg" or "ltx_picture" in _classes(node):
            svg = next((n for n in node.iter() if _local(n.tag) == "svg"), None)
            if svg is None:
                return None
            return figures.svg_to_png(_serialise_svg(svg))
        return None


def _float_words(node: Node, captions: list[Node]) -> bool:
    """Whether a float holds words of its own: text or a formula outside its captions and
    outside the error nodes LaTeX left for what it could not read."""
    left_out = {id(n) for c in captions for n in c.iter()}
    left_out |= {id(n) for e in node.iter() if "ltx_ERROR" in _classes(e) for n in e.iter()}
    for item in node.iter():
        if id(item) in left_out or _skipped(item):
            continue
        if _local(item.tag) == "math" or (item.text or "").strip():
            return True
        if item is not node and (item.tail or "").strip():
            return True
    return False


def _is_figure(node: Node) -> bool:
    return _local(node.tag) == "figure" or bool(_classes(node) & {"ltx_figure", "ltx_table"})


def _own_captions(node: Node, captions: list[Node], owners: list[Node]) -> dict[int, Node]:
    """The caption of each of a float's `owners` (its pictures or tables) that has one, by the
    owner's `id`. One caption goes to the first owner. As many as there are owners go one to one.
    Fewer go each to the first of the owners before it, or after it when the float starts with a
    caption. In any other order the last caption is the float's, on its first owner."""
    if not captions or not owners:
        return {}
    if len(captions) == 1:
        return {id(owners[0]): captions[0]}
    if len(captions) == len(owners):
        return {id(owner): cap for owner, cap in zip(owners, captions, strict=True)}
    parts = {id(n) for n in [*captions, *owners]}
    heads = {id(cap) for cap in captions}
    order = [n for n in node.iter() if id(n) in parts]
    own: dict[int, Node] = {}
    first: Node | None = None  # of the owners since the last caption, or that caption
    if id(order[0]) not in heads:
        for n in order:
            if id(n) not in heads:
                first = n if first is None else first
            elif first is not None:
                own[id(first)], first = n, None
    else:
        for n in order:
            if id(n) in heads:
                first = n
            elif first is not None:
                own[id(n)], first = first, None
    return own if len(own) == len(captions) else {id(owners[0]): captions[-1]}


def _children_blocks(node: Node) -> bool:
    return any(
        _local(c.tag) in ("p", "div", "ul", "ol", "table", "figure", "section") for c in node.iter()
    )


def _blocks_below(node: Node) -> bool:
    """A block element under `node`, not counting `node` itself."""
    return any(_children_blocks(c) for c in _children(node))


def _is_list(node: Node) -> bool:
    """A list nested in a list item (itemize, enumerate, a contents list)."""
    return _local(node.tag) in ("ul", "ol") or bool(
        _classes(node) & {"ltx_itemize", "ltx_enumerate"}
    )


def _item_blocks(body: list[Node]) -> list[Node]:
    """The blocks of a list item in order: those of its paragraphs (`ltx_para`), and each run of
    inline nodes (a bibliography entry, a contents entry) as one `span`."""
    blocks: list[Node] = []
    line: Node | None = None
    for node in body:
        if _local(node.tag) in _INLINE_TAGS:
            if line is None:
                line = Node("span")
                blocks.append(line)
            line.append(node)
            continue
        line = None
        inside = "ltx_para" in _classes(node) or _local(node.tag) == "div"
        if _is_figure(node) and any("ltx_drawing" in _classes(n) for n in node.iter()):
            inside = False  # the float of a drawing (`bindings/tikz`) keeps its caption and number
        blocks += _children(node) if inside else [node]
    return blocks


def _loses_marks(items: list[Node]) -> bool:
    """Whether the items of a list without order have marks that are text ("[12]", "a)") and that
    the page would leave out. It draws the bullets of such a list, and writes its marks only when
    one has two words ("Step 1", "Smith (1960)": `assemble._list_style`). The marks of an ordered
    list are always there, so these items count as ordered. A plain bullet between such marks is
    then written as text too, in a list of its own."""
    tags = [c for item in items for c in _children(item) if "ltx_tag" in _classes(c)]
    marks = [_squash(_itertext(tag)) for tag in tags]
    return any(c.isalnum() for mark in marks for c in mark) and not any(" " in m for m in marks)


def _is_words(block: Node) -> bool:
    """Whether a block can be the words that open a list item: a line of text, or one formula
    with no number of its own."""
    if _local(block.tag) in ("p", "span"):
        return True
    return (
        "ltx_equation" in _classes(block)
        and sum(_local(n.tag) == "math" for n in block.iter()) == 1
        and not any("ltx_tag" in _classes(n) for n in block.iter())
    )


def _drop_brackets(node: Node) -> None:
    """Take LaTeXML's own brackets off the date it writes as "(May 2026)"."""
    node.text = (node.text or "").lstrip().removeprefix("(")
    inside = _children(node)
    if inside:
        inside[-1].tail = (inside[-1].tail or "").rstrip().removesuffix(")")
    else:
        node.text = node.text.rstrip().removesuffix(")")


_STYLE_COLOUR = re.compile(r"(?:^|;)\s*color\s*:\s*#([0-9a-fA-F]{6})\s*(?:;|$)")


def _style_colour(node: Node) -> tuple[int, int, int] | None:
    """The colour LaTeXML wrote on a span (`style="color:#FF0000;"`, xcolor), as sRGB."""
    found = _STYLE_COLOUR.search(node.get("style") or "")
    if found is None:
        return None
    hexed = found.group(1)
    return int(hexed[0:2], 16), int(hexed[2:4], 16), int(hexed[4:6], 16)


def _coloured_passage(element: Element, start: int, end: int, extra: object) -> bool:
    """Is this span a passage printed in a colour that is not body text (the PDF path's own
    rule: `contrast.is_run_colour`), with a letter, a digit or a formula in it once trimmed
    of spaces? Such passages are counted (`COLOUR_NOTICE`), not kept."""
    from readablestem.pipeline.contrast import is_run_colour

    rgb = extra
    if not (isinstance(rgb, tuple) and len(rgb) == 3) or not is_run_colour(rgb, None):
        return False
    text = element.text or ""
    while start < end and text[start].isspace():
        start += 1
    while end > start and text[end - 1].isspace():
        end -= 1
    piece = text[start:end]
    return any(c.isalnum() for c in piece) or bool(INLINE_MARKER_RE.search(piece))


def _drop_place(ref: Node) -> None:
    """LaTeXML writes a reference to a number without a letter or digit (`\\tag{*}`) with the place
    it stands in, "* \u2023 1.2": the number alone is what LaTeX prints."""
    for at, child in enumerate(ref):
        if "\u2023" in (child.tail or ""):
            child.tail = None
            del ref[at + 1 :]
            return


def _printed_tag(node: Node) -> str | None:
    """The number LaTeX printed in front of a heading or caption ("1.2 ", "Figure 3: "), with
    one space after it (`Element.printed`), None when there is none."""
    for child in _children(node):
        if "ltx_tag" in _classes(child) and (number := _squash(_itertext(child))):
            return f"{number} "
    return None


# ---------------------------------------------------------------------------- MathML helpers


def _drop_empty_tokens(math: Node) -> None:
    """An empty `<mi/>` in a row (LaTeXML's placeholder before a leading relation) says nothing
    and is dropped; one that is a script's base is a real empty base and stays."""
    for parent in list(math.iter()):
        if _local(parent.tag) not in ("mrow", "math"):
            continue
        for child in list(parent):
            if _local(child.tag) == "mi" and not (child.text or "").strip() and not len(child):
                parent.remove(child)


def _serialise_math(math: Node) -> str:
    from xml.etree.ElementTree import tostring

    _drop_empty_tokens(math)
    tail, math.tail = math.tail, None  # `tostring` would write the text after the formula
    try:
        text = tostring(math, encoding="unicode")
    finally:
        math.tail = tail
    return "" if len(text) > MAX_MATH_CHARS else text


def _join_math(maths: list[Node], apart: Collection[int] = ()) -> str:
    """One `<math>` holding the children of several, in order (an aligned equation's cells), with
    a space before each place in `apart`."""
    from xml.etree.ElementTree import tostring

    inner = []
    for at, math in enumerate(maths):
        _drop_empty_tokens(math)
        if at in apart:
            inner.append('<mspace width="1em"/>')
        for child in list(math):
            tail, child.tail = child.tail, None
            inner.append(tostring(child, encoding="unicode"))
            child.tail = tail
    return (
        '<math xmlns="http://www.w3.org/1998/Math/MathML" display="block"><mrow>'
        + "".join(inner)
        + "</mrow></math>"
    )


def _serialise_svg(svg: Node) -> bytes:
    from xml.etree.ElementTree import tostring

    return tostring(svg, encoding="utf-8")


def said(fix: Fix, latex: str) -> str:
    """An equation in words, for a place that holds only plain words: its reading, else its
    `latex`."""
    return (fix.equation.speech if fix.equation is not None else "") or latex


def equation_fix(
    element: Element, latex: str, mathml: str, failed: bool, display: Display
) -> tuple[Fix, bool]:
    """The fix of an equation a source states exactly, and whether it failed the product's checks
    (the second value). `latex` is the source's own, `mathml` the converter's, accepted through the
    sanitiser (`web.mathml`, ADR 0008) and spoken by the usual reading. A formula that failed (or
    whose MathML the sanitiser refuses) is shown as written (`element.text` is set) and is a
    required decision, with our own LaTeX conversion as the proposal when that works. Shared by
    the LaTeX reader and the Word reader (`source.docx_reader`), so a source equation is judged
    by one set of checks."""
    from readablestem.pipeline.speech import SPEECH_VERSION, SpeechError, mathml_to_speech
    from readablestem.pipeline.validate import author_factorials
    from readablestem.web.mathml import UnsafeMathML, sanitize_mathml

    latex = re.sub(r"^\\displaystyle\s*", "", latex).strip()
    mathml_ok = ""
    if not failed and mathml:
        try:
            mathml_ok = str(sanitize_mathml(mathml, normal=True))
        except UnsafeMathML:
            failed = True
    if not failed and not mathml_ok:
        failed = True
    if failed:
        element.text = latex or None  # shown as written where nothing better exists
        proposal = _own_conversion(latex, display)
        fix = Fix(
            element_id=element.id,
            kind=Kind.EQUATION,
            status=Status.NEEDS_REVIEW if proposal is not None else Status.FAILED,
            reason=None if proposal is not None else "invalid_latex",
            confidence=None,
            equation=proposal,
            checks=[Check(name="source.macro", passed=False, code="unknown_command")],
            review=triage.required("unknown_command", Kind.EQUATION, element_id=element.id),
            sources=["source_read"],
        )
        return fix, True
    speech, speech_check = "", None
    try:
        speech = mathml_to_speech(mathml_ok)
    except SpeechError:
        speech_check = Check(
            name="speech.generated", passed=False, severity="warning", code="speech_failed"
        )
    checks = [Check(name="source.exact", passed=True)]
    if speech_check is not None or not speech:
        checks.append(
            speech_check
            or Check(name="speech.generated", passed=False, severity="warning", code="speech_empty")
        )
    fix = Fix(
        element_id=element.id,
        kind=Kind.EQUATION,
        status=Status.ACCEPTED,
        confidence=1.0,
        equation=EquationFix(
            latex=author_factorials(latex),
            mathml=mathml_ok,
            speech=speech,
            speech_version=SPEECH_VERSION,
            display=display,
        ),
        checks=checks,
        review="optional" if len(checks) > 1 else "none",
    )
    return fix, False


def _own_conversion(latex: str, display: Display) -> EquationFix | None:
    """Our own LaTeX conversion of a formula LaTeXML could not read, as the proposal for the
    decision; None when it does not convert."""
    if not latex:
        return None
    try:
        from readablestem.pipeline.equation_step import _speech, read_latex
        from readablestem.pipeline.speech import SPEECH_VERSION
        from readablestem.pipeline.validate import (
            LatexConversionError,
            author_factorials,
            check_latex,
            has_errors,
            safe_latex_to_mathml,
            tex_white_space,
        )

        cleaned = read_latex(author_factorials(tex_white_space(latex)))
        if has_errors(check_latex(cleaned)):
            return None
        mathml = safe_latex_to_mathml(cleaned, display)
        speech, _ = _speech(mathml)
        return EquationFix(
            latex=cleaned,
            mathml=mathml,
            speech=speech,
            speech_version=SPEECH_VERSION,
            display=display,
        )
    except (LatexConversionError, ValueError, KeyError, RecursionError):
        return None
    except Exception:
        return None


# ---------------------------------------------------------------------------- tables


def _grid(table: Node, refs: list[tuple[int, int, int, int, str]], mark: str) -> TableGrid | None:
    """The grid of `table`, with `mark` where a picture stood. `refs` takes the links of its cells
    to a place in the document as (row, col, start, end, id): they are made once every element
    exists (`link_internal`)."""
    from readablestem.pipeline.validate import author_factorials

    rows: list[tuple[Node, str]] = []  # (tr, section)
    for section in table:
        tag = _local(section.tag)
        if tag in ("thead", "tbody", "tfoot"):
            rows += [(r, tag) for r in section if _local(r.tag) == "tr"]
        elif tag == "tr":
            rows.append((section, "tbody"))
    if not rows:
        return None
    occupied: set[tuple[int, int]] = set()
    cells: list[TableCell] = []
    n_cols = 0
    header_rows = 0
    for r, (row, section) in enumerate(rows):
        if section == "thead":
            header_rows = r + 1
        col = 0
        for cell in row:
            tag = _local(cell.tag)
            if tag not in ("td", "th"):
                continue
            while (r, col) in occupied:
                col += 1
            try:
                row_span = max(1, min(int(cell.get("rowspan", "1")), 50))
                col_span = max(1, min(int(cell.get("colspan", "1")), 50))
            except ValueError:
                row_span = col_span = 1
            text, styled = squashed(*_cell_text(cell, mark))
            links: list[Link] = []
            for kind, a, b, extra in styled:
                if kind == "ref":
                    refs.append((r, col, a, b, str(extra)))
                elif kind == "uri" and not any(k.start < b and a < k.end for k in links):
                    try:
                        links.append(Link(kind="uri", start=a, end=b, href=str(extra)))
                    except ValueError:
                        continue
            latex = mathml = None
            maths = [m for m in cell.iter() if _local(m.tag) == "math"]
            pictured = any(_is_picture(n) for n in cell.iter())
            if len(maths) == 1 and not pictured and not _squash(_text_without_math(cell)):
                latex = author_factorials((maths[0].get("alttext") or "").strip()) or None
                mathml = _serialise_math(maths[0]) or None
            elif maths and not any("ltx_ERROR" in _classes(n) for n in cell.iter()):
                # words and formulas: the whole cell as maths
                latex, mathml = _mixed_cell(cell, mark)
            header = None
            if tag == "th":
                header = "col" if section == "thead" or "ltx_th_column" in _classes(cell) else "row"
            cells.append(
                TableCell(
                    row=r, col=col, row_span=row_span, col_span=col_span, text=text,
                    latex=latex, mathml=mathml, header=header,
                    runs=[] if latex else style_runs(text, styled),
                    links=[] if latex else links,
                )
            )  # fmt: skip
            for dr in range(row_span):
                for dc in range(col_span):
                    occupied.add((r + dr, col + dc))
            col += col_span
            n_cols = max(n_cols, col)
    n_rows = max((c.row + c.row_span for c in cells), default=0)
    if not n_rows or n_rows > MAX_TABLE_ROWS or n_cols > MAX_TABLE_COLS:
        return None
    if len(cells) > MAX_TABLE_CELLS:
        return None
    # holes (ragged rows) become empty cells, so every slot is covered
    covered = {(r, c) for cell in cells for r in range(cell.row, cell.row + cell.row_span)
               for c in range(cell.col, cell.col + cell.col_span)}  # fmt: skip
    for r in range(n_rows):
        for c in range(n_cols):
            if (r, c) not in covered:
                cells.append(TableCell(row=r, col=c, text=""))
    if header_rows >= n_rows:
        header_rows = 0
    header_cols = _header_cols(cells, header_rows, n_cols)
    marked = bool(header_rows or header_cols or any(c.header for c in cells))
    grid = TableGrid(
        rows=n_rows, cols=n_cols, cells=cells, header_rows=header_rows, header_cols=header_cols,
        is_data=True, source="local", header_source="source" if marked else "none",
    )  # fmt: skip
    from readablestem.core.types import grid_problems

    if grid_problems(grid) and header_cols:
        grid = grid.model_copy(update={"header_cols": 0})
    return grid if not grid_problems(grid) else _lenient(grid)


def figure_caption(
    out: Reading,
    element: Element,
    words: str,
    spans: Sequence[Span],
    refs: list[tuple[str, int, int, str]],
) -> None:
    """`words` (with an inline marker for each formula, an equation of `element`) as the caption
    of a figure: in plain words `caption`, with its formulas `caption_marked`, and its links."""
    if not words:
        return
    inside = {e.id: e for e in out.elements if e.parent_id == element.id}

    def spoken(marker: re.Match[str]) -> str:
        found = inside.get(marker.group(1))
        return said(out.fixes[found.id], found.text or "") if found is not None else ""

    element.caption = INLINE_MARKER_RE.sub(spoken, words)
    element.caption_marked = words if element.caption != words else None
    _caption_links(element.id, element.caption_links, spans, refs)


def table_caption(
    element: Element, words: str, spans: Sequence[Span], refs: list[tuple[str, int, int, str]]
) -> None:
    """`words` (each formula as it is read, under a "maths" span with its TeX) as the caption of
    a table: `caption`, the same line in LaTeX when it holds a formula, and its links."""
    grid = element.table
    if grid is None or not words:
        return
    grid.caption = words
    line: list[str] = []
    at = 0
    maths = [span for span in spans if span[0] == "maths"]
    for _, start, end, latex in maths:
        line += [words_latex(words[at:start]), str(latex)]
        at = end
    if maths:
        line.append(words_latex(words[at:]))
        grid.caption_latex = " ".join(piece for piece in line if piece)
    _caption_links(element.id, grid.caption_links, spans, refs)


def _caption_links(
    owner: str,
    links: list[Link],
    spans: Sequence[Span],
    refs: list[tuple[str, int, int, str]],
) -> None:
    """The links among `spans` (offsets into a caption's words) on `links`: a web address now, a
    reference to a place in the document in `refs` for `link_internal`, with the id of `owner`,
    the element that holds the caption."""
    for kind, start, end, extra in spans:
        if kind == "ref":
            refs.append((owner, start, end, str(extra)))
        elif kind == "uri" and not any(k.start < end and start < k.end for k in links):
            try:
                links.append(Link(kind="uri", start=start, end=end, href=str(extra)))
            except ValueError:
                continue


def _header_cols(cells: list[TableCell], header_rows: int, n_cols: int) -> int:
    """How many leading columns are row headers: those whose every filled cell below the header
    rows LaTeXML wrote as `th` (a `ltx_th_row` cell). Nothing is guessed from the look of the
    table, and a table that LaTeXML gave no `th` has none."""
    count = 0
    while count < n_cols - 1:
        column = [c for c in cells if c.col == count and c.row >= header_rows and not c.is_empty]
        if not column or any(c.header != "row" for c in column):
            break
        count += 1
    return count


def _lenient(grid: TableGrid) -> TableGrid | None:
    """A grid with structural problems (a header cell below the header rows, say) written with
    no header rows rather than refused: the serialiser copes with the rest."""
    from readablestem.core.types import grid_problems

    plain = grid.model_copy(
        update={
            "header_rows": 0,
            "header_cols": 0,
            "header_source": "none",
            "cells": [c.model_copy(update={"header": None}) for c in grid.cells],
        }
    )
    return plain if not grid_problems(plain) else None


def _one_line(latex: str | None) -> str:
    """LaTeXML ends the lines of a long formula with `%`, which shows where they are joined."""
    return (latex or "").replace("%\n", "")


def _cell_text(cell: Node, mark: str) -> tuple[str, list[Span]]:
    """The text of a cell as written and the spans of its styled words and links (offsets into
    it). A picture leaves `mark`, also in a cell that holds nothing else."""
    parts: list[str] = []
    spans: list[Span] = []
    length = 0
    in_link = False  # inside a link that holds only a picture (`_picture_link_label`)

    def visit(item: Node) -> None:
        nonlocal length, in_link
        if item.text:
            parts.append(item.text)
            length += len(item.text)
        for child in _children(item):
            start = length
            if _is_picture(child):  # a figure of its own after the table (`_table`)
                if not in_link:
                    parts.append(mark)
                    length += len(mark)
            elif _local(child.tag) == "math":
                shown = _one_line(child.get("alttext")) or "".join(child.itertext())
                parts.append(shown)
                length += len(shown)
            elif "ltx_phantom" not in _classes(child):  # SKIP
                is_link = _local(child.tag) == "a"
                label = _picture_link_label(child) if is_link else None
                if label is not None:
                    in_link = True
                visit(child)
                if label is not None:
                    in_link = False
                    if label and parts and parts[-1][-1:].isalnum():
                        parts.append(" ")
                        length += 1
                    text = label or mark
                    parts.append(text)
                    length += len(text)
                    start = length - len(label or "")
                if _local(child.tag) == "a" and length > start:
                    href = child.get("href") or ""
                    if href.startswith(("http://", "https://", "mailto:")):
                        spans.append(("uri", start, length, href))
                    elif len(href) > 1 and href.startswith("#"):
                        spans.append(("ref", start, length, href[1:]))
                if (look := _style_of(child)) and length > start:
                    spans.append((look, start, length, _upright(child)))
            if child.tail:
                parts.append(child.tail)
                length += len(child.tail)

    visit(cell)
    return "".join(parts), spans


def _mixed_cell(cell: Node, mark: str) -> tuple[str | None, str | None]:
    """A cell of words and formulas as one formula (SW18.3): the cell in LaTeX, the words in
    `\\text{}`, and the MathML of it, LaTeXML's own for each formula and `<mtext>` for the words,
    through the sanitiser every source equation goes through. (None, None) when it does not
    pass: the cell is then its text, as before."""
    from html import escape
    from xml.etree.ElementTree import tostring

    from readablestem.pipeline.validate import author_factorials

    parts: list[str | Node] = []  # words, and each formula's node

    def say(words: str) -> None:
        if parts and isinstance(before := parts[-1], str):
            parts[-1] = before + words  # one run of words: its spaces are squashed together
        else:
            parts.append(words)

    def visit(item: Node) -> None:
        if item.text:
            say(item.text)
        for child in _children(item):
            if _local(child.tag) == "math":
                parts.append(child)
            elif _is_picture(child):
                say(mark)
            else:
                visit(child)
            if child.tail:
                say(child.tail)

    visit(cell)
    latex: list[str] = []
    inner: list[str] = []
    for index, part in enumerate(parts):
        if isinstance(part, str):
            words = _SPACE.sub(" ", part)
            if index == 0:
                words = words.lstrip(" ")
            if index == len(parts) - 1:
                words = words.rstrip(" ")
            if words:
                latex.append(words_latex(words))
                inner.append(f"<mtext>{escape(words.replace(' ', chr(160)), quote=False)}</mtext>")
            continue
        _drop_empty_tokens(part)
        latex.append(author_factorials(_one_line(part.get("alttext")).strip()))
        tail, part.tail = part.tail, None
        try:
            inner.extend(tostring(child, encoding="unicode") for child in part)
        finally:
            part.tail = tail
    source = " ".join(piece for piece in latex if piece)
    markup = (
        '<math xmlns="http://www.w3.org/1998/Math/MathML" display="inline"><mrow>'
        + "".join(inner)
        + "</mrow></math>"
    )
    if len(markup) > MAX_MATH_CHARS or not source:
        return None, None
    from readablestem.web.mathml import UnsafeMathML, sanitize_mathml

    try:
        return source, str(sanitize_mathml(markup, normal=True))
    except UnsafeMathML:
        return None, None


def _text_without_math(cell: Node) -> str:
    """The text of `cell` outside its formulas and what `SKIP` leaves out by class."""
    parts = [cell.text or ""]
    for child in _children(cell):
        if _local(child.tag) != "math" and not _classes(child) & _SKIP_CLASSES:
            parts.append(_text_without_math(child))
        parts.append(child.tail or "")
    return "".join(parts)


# ---------------------------------------------------------------------------- entry


def graphics_of(xml: bytes, project: Path) -> dict[str, str]:
    """The image file each `graphics` element of LaTeXML's XML shows, by its id (the same id the
    XHTML's `img` has), found the way LaTeX finds it (`figures.find`) in `project`. Anything that
    is not well formed gives an empty map."""
    try:
        root = SafeET.fromstring(xml, forbid_dtd=True, forbid_entities=True)
    except Exception:
        return {}
    found: dict[str, str] = {}
    for node in root.iter():
        if _local(node.tag) == "graphics":
            ident = node.get("{http://www.w3.org/XML/1998/namespace}id") or ""
            name = node.get("graphic") or ""
            if ident and name:
                found[ident] = figures.find(project, name, node.get("candidates") or "")
    return found


def _count_unread(reader: _Reader, body: Node) -> None:
    """Count what no rule read and no entry of `SKIP` covers: the words (a formula's as its
    TeX), the pictures no figure was made of, and the first `UNREAD_START_WORDS` words."""
    out = reader.out
    first: list[str] = []
    boxes: set[int] = set()

    def words(text: str | None) -> None:
        found = (text or "").split()
        out.unread_words += len(found)
        first.extend(found[: UNREAD_START_WORDS - len(first)])

    def visit(item: Node, depth: int, unseen: bool = False) -> None:
        if depth > MAX_DEPTH or _skipped(item):
            return
        drawing = _local(item.tag) != "img" and (unseen or id(item) in reader.opened)
        if _is_picture(item) and not drawing:
            if unseen or id(item) not in reader.done:
                out.unread_pictures += 1
                return
            for box in _boxes(item):  # a figure, whose picture leaves out a drawing's boxes
                if id(box) not in boxes:
                    visit(box, depth + 1, unseen=True)
            return
        if unseen and _local(item.tag) == "foreignObject":
            boxes.add(id(item))
        mine = unseen or id(item) not in reader.read
        if _local(item.tag) == "math":
            if mine:
                words(item.get("alttext") or _itertext(item))
            return
        if mine:
            words(item.text)
        for child in _children(item):
            visit(child, depth + 1, unseen)
            if mine:
                words(child.tail)

    visit(body, 0)
    out.unread_start = clean(" ".join(first))


def link_internal(
    elements: list[Element],
    ids: dict[str, str],
    refs: list[tuple[Element, int, int, str]],
    cell_refs: Sequence[tuple[str, int, int, int, int, str]] = (),
    fixes: dict[str, Fix] | None = None,
    *,
    caption_refs: Sequence[tuple[str, int, int, str]] = (),
) -> None:
    """The links a source file makes to a place in itself (`\\ref`, `\\eqref`, `\\cite`,
    `\\autoref`, a contents entry; a Word link to a bookmark) as internal links. `refs`: where
    each one is (element, start, end) and the id it names, which `ids` maps to the element
    that place became; `cell_refs`: the same for the words of a table's cell (the table's
    element id, the cell's row and column, start, end, the id); `caption_refs`: the same for the
    words of a figure's or table's caption (its element id, start, end, the id). An id that
    became no element,
    a link inside the element it points to and one that overlaps another link make none: the
    words stay as text."""
    made = {e.id for e in elements}
    for element, start, end, name in refs:
        target = ids.get(name)
        if target is None or target not in made or target == element.id:
            continue
        if any(k.start < end and start < k.end for k in element.links):
            continue
        inline.add(element, Link(kind="internal", start=start, end=end, target_id=target))
    by_id = {e.id: e for e in elements}
    for owner_id, start, end, name in caption_refs:
        target = ids.get(name)
        owner = by_id.get(owner_id)
        if target is None or target not in made or target == owner_id or owner is None:
            continue
        fix = (fixes or {}).get(owner_id)
        # a table's grid is in the element and in its fix; a figure holds its own links
        grids = [g for g in (owner.table, fix.table.grid if fix and fix.table else None) if g]
        for holder in {id(h): h for h in (grids or [owner])}.values():
            if not any(k.start < end and start < k.end for k in holder.caption_links):
                holder.caption_links.append(
                    Link(kind="internal", start=start, end=end, target_id=target)
                )
    for table_id, row, col, start, end, name in cell_refs:
        target = ids.get(name)
        table = by_id.get(table_id)
        if target is None or target not in made or target == table_id or table is None:
            continue
        # the grid is in the element and in its fix: the same cells, or copies of them
        fix = (fixes or {}).get(table_id)
        grids = [g for g in (table.table, fix.table.grid if fix and fix.table else None) if g]
        for grid in {id(g): g for g in grids}.values():
            cell = next((c for c in grid.cells if (c.row, c.col) == (row, col)), None)
            if cell is None or any(k.start < end and start < k.end for k in cell.links):
                continue
            cell.links.append(Link(kind="internal", start=start, end=end, target_id=target))


_OWN_LABEL = re.compile(r"\[[^\[\]]*\]|\W*\d+\w?\W*")


def _number_references(body: Node) -> None:
    """Give each entry of a reference list the number the text cites it by. LaTeXML 0.8.8 labels
    the entries of a compiled list "Agrawal et al. [2023]" in natbib's numbered styles too (its
    binding compares the style with a misspelt name) while the text cites "[27]", and nothing
    on the page said which entry that is. A list is numbered when most of the numbers it is
    cited by are the entry's place in it; in an author-year style they are years. A label that
    is one bracket or one number ("[5]", "[2b]") is the author's own and stays."""
    cited: dict[str, list[str]] = {}
    for cite in body.iter():
        if "ltx_cite" in _classes(cite):
            for link in cite.iter():
                if (words := _squash(_itertext(link))).isdigit():
                    cited.setdefault((link.get("href") or "").removeprefix("#"), []).append(words)
    for references in body.iter():
        if "ltx_biblist" not in _classes(references):
            continue
        entries = [n for n in _children(references) if "ltx_bibitem" in _classes(n)]
        at_place = [
            words == str(place)
            for place, entry in enumerate(entries, 1)
            for words in cited.get(entry.get("id") or "", ())
        ]
        if 2 * sum(at_place) <= len(at_place):
            continue
        for place, entry in enumerate(entries, 1):
            label = next((n for n in _children(entry) if "ltx_tag" in _classes(n)), None)
            if label is not None and not _OWN_LABEL.fullmatch(_squash(_itertext(label))):
                for part in list(label):
                    label.remove(part)
                label.text = f"[{place}]"


def read(xhtml: bytes, project: Path, graphics: dict[str, str] | None = None) -> Reading:
    """The document in LaTeXML's `xhtml` (no DOCTYPE; `ReadError` when it is not usable).
    `graphics`: `graphics_of` the XML of the same run."""
    if len(xhtml) > MAX_XHTML_BYTES:
        raise ReadError("too large")
    try:
        root = SafeET.fromstring(xhtml, forbid_dtd=True, forbid_entities=True)
    except Exception:
        raise ReadError("not well formed") from None
    reader = _Reader(project, graphics)
    reader.out.lang = (
        root.get("lang") or root.get("{http://www.w3.org/XML/1998/namespace}lang") or "en"
    )[:35]
    body = next((c for c in root if _local(c.tag) == "body"), None)
    if body is None:
        raise ReadError("no body")
    in_formula = {id(n) for m in body.iter() if _local(m.tag) == "math" for n in m.iter()}
    error_nodes = [n for n in body.iter() if "ltx_ERROR" in _classes(n)]
    _number_references(body)
    reader.walk(body)
    link_internal(
        reader.out.elements, reader.ids, reader.refs, reader.cell_refs, reader.out.fixes,
        caption_refs=reader.caption_refs,
    )  # fmt: skip
    out = reader.out
    out.errors = reader.errors
    out.error_nodes = len(error_nodes)
    if not out.elements:
        raise ReadError("no content")
    # A formula LaTeX could not read is a decision where it is shown: on its own equation
    # element, or on the table that holds it (`FORMULA_UNREAD`).
    by_id = {e.id: e for e in out.elements}
    decided: set[int] = set()
    for n in error_nodes:
        element = by_id.get(reader.marked.get(id(n)) or "")
        if id(n) in in_formula and element is not None:
            if element.kind is Kind.TABLE:
                reader.unread_formulas.add(element.id)
            if element.kind in (Kind.EQUATION, Kind.TABLE):
                decided.add(id(n))
    for table in reader.unread_formulas & out.fixes.keys():
        reader.errors += 1
        out.fixes[table] = needs_decision(out.fixes[table], FORMULA_UNREAD)
    out.errors = reader.errors
    out.marks = [
        SourceMark(
            name=clean(_squash(_itertext(n))),
            element_id=reader.marked.get(id(n)),
            in_formula=id(n) in in_formula,
            decided=id(n) in decided,
        )
        for n in error_nodes
    ]
    _count_unread(reader, body)
    if out.unread_words or out.unread_pictures:
        # required: the instructor sees what is missing before the document is shared
        out.notices.append(make(SOURCE_UNREAD_NOTICE, count=out.unread_words + out.unread_pictures))
    if reader.errors:
        # required: a formula LaTeX could not read is shown as written and is a decision
        out.notices.append(make(SOURCE_ERROR_NOTICE, count=reader.errors))
    if reader.tables_flattened:
        out.notices.append(make(FLATTENED_NOTICE, count=reader.tables_flattened))
    if reader.coloured:  # optional: the converted file does not keep colour
        out.notices.append(make(COLOUR_NOTICE, count=reader.coloured))
    return out


__all__ = [
    "ReadError", "Reading", "add_words", "figure_caption", "link_internal", "read", "said",
    "table_caption",
]  # fmt: skip

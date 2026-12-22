"""LaTeXML's XHTML (with Presentation MathML) as the pipeline's document model.

`read(xhtml, project)` returns a `Reading`: elements in reading order, the fixes that are
settled without a model (equations and tables), the pictures of the figures (read from the
project's own files, `source.figures`) and the notices. The figure step, assembly, review, the
record and the exports take it from there like a PDF's.

What each part becomes:

- headings (`h1`..`h6`, abstract, theorem titles), paragraphs, lists (one `list_item` per item,
  with its marker and nesting), descriptions (a glossary entry), listings (preformatted text);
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
  or in a caption is kept: `caption` stays plain text and the links of a caption are beside it
  (`Element.caption_links` for a figure, `TableGrid.caption_links` for a table), as offsets
  into it;
- a table (`tabular`): a grid with its header rows and spans, an accepted fix;
- a figure: one element per picture; the picture is the project's image file as a PNG; with
  no usable picture the figure is a required decision (`source_figure_missing`). A picture
  outside a float (centered, in a sentence, a list item or a table cell) is a figure of its own
  straight after the block that holds it (the words it cut stay two words); a table that loses
  a picture from a cell this way is a required decision (`source_table_picture`). The words
  and blocks of a float beside its caption and pictures are read in order after them;
- an error node in running text stays in the text as written; the conversion stops such a
  source (`source.report.stop`), so raw code never reaches a student. Every error counted here
  adds the required notice `source_error`. A formula LaTeX could not read in a place that has
  no equation element of its own (a table cell, a caption, a heading) is written as its TeX
  and makes that item a required decision (`source_formula_unread`).

Every error node (`ltx_ERROR`) is counted once, wherever it is, and each is tied to the element
that holds it where the reader can (`Reading.marks`, for `source.report`): inline, inside a
formula, or in a block the reader took whole (a figure, a table, loose text).

Nothing is left out without a word: after the walk, every text and picture in LaTeXML's body
that no rule read and that is not under an entry of `SKIP` is counted (`Reading.unread_words`,
`unread_pictures`, the first words in `unread_start`), and a count above 0 is the required
notice `source_unread`.

Nothing here runs TeX or opens a file outside the project folder.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal
from xml.etree.ElementTree import Element as Node

import defusedxml.ElementTree as SafeET

from readablestem.core import inline, triage
from readablestem.core.page_checks import make
from readablestem.core.types import (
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
# A failed check that makes an item a required decision because the reader could not write
# all of it faithfully: a formula LaTeX could not read, shown as its TeX in a table, heading or
# caption; a picture taken out of a table cell. A check, not a reason: review shows a table's
# checks, and hides its reason once its grid is in the document.
SOURCE_READ_CHECK = "source.read"
FORMULA_UNREAD = "source_formula_unread"
TABLE_PICTURE = "source_table_picture"
UNREAD_START_WORDS = 12
# Written in a sentence where a picture stood: the picture is a figure of its own straight after
# the block (`_Reader.loose`).
PICTURE_MARK = " (picture below) "
_SPACE = re.compile("[ \\t\\r\\n\\u00a0]+")
_LEVEL = re.compile(r"^h([1-6])$")
# What a step of a frame does not show (`\\pause`, `\\only`, `\\visible`).
HIDDEN = frozenset({"ltx_covered", "ltx_invisible"})
# What the reader leaves out on purpose, by tag or class, and why. Every other text and
# picture in LaTeXML's body is read by a rule or counted as not read (`_count_unread`).
SKIP: dict[str, str] = {
    "head": "the page's head: LaTeXML's title and links, not the document",
    "script": "code in the page, never shown",
    "style": "styling in the page, never shown",
    "nav": "LaTeXML's navigation and contents list, made again from the headings",
    "ltx_page_footer": "LaTeXML's footer: the program's name and the time of the run",
    "ltx_covered": "a Beamer step that does not show it (\\pause, \\only)",
    "ltx_invisible": "a Beamer step that does not show it (\\visible)",
    "ltx_tag": "a number LaTeX made: an item's marker and an equation's number are read from "
    "it, a heading's and a caption's are left out",
    "ltx_note_mark": "a footnote's mark: the note is written where the mark is",
    "ltx_note_type": 'the word LaTeXML writes before a note\'s text ("thanks:")',
    "earlier step": "a step of a Beamer frame whose every block is also on its last step "
    "(`_Reader._frame`)",
}
_SKIP_TAGS = frozenset(k for k in SKIP if " " not in k and not k.startswith("ltx_"))
_SKIP_CLASSES = frozenset(k for k in SKIP if k.startswith("ltx_"))
# Struck text (ulem's `\\sout` and `\\xout`): kept and marked as deleted (`core.types.Run`).
STRUCK = frozenset({"ltx_ulem_sout", "ltx_ulem_xout"})
_SECTION_TITLES = {
    "ltx_title_section",
    "ltx_title_subsection",
    "ltx_title_subsubsection",
}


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


def squashed(
    raw: str, spans: list[tuple[str, int, int, object]]
) -> tuple[str, list[tuple[str, int, int, object]]]:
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


def style_runs(text: str, spans: list[tuple[str, int, int, object]]) -> list[Run]:
    """The runs (`strong`, `emphasis`, `code`, `highlight`) of the style spans in `spans`,
    offsets into `text`: what the PDF path writes for the same words. Spans of one kind are
    joined where they touch or overlap; a style that covers `STYLE_SHARE` of the block's
    letters and digits or more is the block's own (a theorem set in italic, a bold line) and
    makes no run, except a highlight and an `\\emph` that stands upright in italic text; a run
    never holds an inline-equation marker; a piece is kept only when it has a letter or a
    digit, and one italic letter is no run (the PDF path's rule: a variable typed in the text)."""
    from readablestem.core.types import INLINE_MARKER_RE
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


def _picture_link_label(link: Node) -> str | None:
    """For a link that holds only a picture: the words to give it, which are the picture's
    alt text, else the address it goes to (a person who hears the link read has nothing else
    to go by); "" when it goes to a place in the document, which has no words to give. None
    when the link holds words or no picture."""
    pictures = [n for n in link.iter() if _is_picture(n)]
    if not pictures or _has_words(link):
        return None
    if alt := next((a for p in pictures if (a := _squash(p.get("alt") or ""))), ""):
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
    # Element id -> the number LaTeX printed before its heading or caption ("1.2 ", "Figure 3: "),
    # which the element's own text leaves out: what a reference "Section 1.2" names
    # (`text_pass.source_links`).
    printed: dict[str, str] = field(default_factory=dict)
    # Figures (and tables, headings) that show a formula LaTeX could not read as its TeX: their
    # fix is a required decision (`needs_decision`, also applied to a figure step's fix).
    unread_formulas: set[str] = field(default_factory=set)
    # What no rule read and no entry of `SKIP` covers: words, pictures, and the first words.
    unread_words: int = 0
    unread_pictures: int = 0
    unread_start: str = ""


class _Reader:
    def __init__(
        self, project: Path, graphics: dict[str, str] | None = None, beamer: bool = False
    ) -> None:
        self.project = project
        self.beamer = beamer
        self.section_level = 0  # the depth of the section a frame sits in (beamer)
        self.deferred: list[Node] = []  # `span` list items found inside a paragraph (beamer)
        self.graphics = graphics or {}
        self.out = Reading()
        self.chars = 0
        self.counter = 0
        self.errors = 0
        self.marked: dict[int, str | None] = {}  # id of an error node -> its element's id
        self.pending: list[Node] = []  # error nodes met before their element was made
        # What the rules read, for the count of what they did not (`_count_unread`): nodes whose
        # text and children's tails were written, nodes taken whole (a picture, a table read
        # inside a float), steps of a frame left out (`SKIP["earlier step"]`), and the pictures
        # met in running text that wait for their block's element (`_flush_pictures`).
        self.read: set[int] = set()
        self.done: set[int] = set()
        self.skipped: set[int] = set()
        self.loose: list[Node] = []
        self.in_verse = False  # inside `\\begin{verse}`: its line ends are kept (a "break" run)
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
        self.counter += 1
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

    def _pictures_in(self, node: Node) -> list[Node]:
        """The pictures under `node` (outermost ones: an `svg` inside an `ltx_picture` is one
        picture) that no rule has made a figure of yet, in document order."""
        found: list[Node] = []

        def visit(item: Node, depth: int) -> None:
            if depth > MAX_DEPTH or _skipped(item) or id(item) in self.skipped:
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
        if _skipped(node) or id(node) in self.done or id(node) in self.skipped:
            return False  # left out on purpose (`SKIP`), or already read by its float
        if tag == "p" and any(_local(n.tag) == "foreignObject" for n in node.iter()):
            # beamer draws a title page inside an svg: the blocks in it are the content
            self.read.add(id(node))
            self.done.update(id(n) for n in node.iter() if _local(n.tag) == "svg")
            for box in (n for n in node.iter() if _local(n.tag) == "foreignObject"):
                self._walk_children(box, depth + 1)
            return True
        if _is_picture(node):  # a picture on its own, outside any float
            self._picture_element(node, None)
            return True
        if "ltx_dates" in classes:  # \date: a line of its own
            text = _squash(self._take(node))
            if text.startswith("(") and text.endswith(")"):
                text = text[1:-1].strip()  # LaTeXML's brackets, not the source's
            if text:
                self._new(Kind.PARAGRAPH, text=text)
                self.chars += len(text)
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
            self._list(node, 1)
            return True
        if tag == "dl" or "ltx_description" in classes:
            self._description(node)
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
            kept, self.in_verse = self.in_verse, verse or self.in_verse
            try:
                self._walk_children(node, depth)
            finally:
                self.in_verse = kept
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
        if tag == "div" and (node.text or "").strip() and not _blocks_below(node):
            # a block holding its text with no `p` (beamer's \framesubtitle): a paragraph,
            # not children only, which would leave that text unread
            self._paragraph(node)
            return True
        self._walk_children(node, depth)
        return False

    # ------------------------------------------------------------------ slides (beamer)

    def _walk_children(self, node: Node, depth: int) -> None:
        """The children in order; the steps of one frame (`ltx_slide` divs that share a frame
        id) are handled together."""
        children = _children(node)
        index = 0
        while index < len(children):
            child = children[index]
            if "ltx_slide" in _classes(child):
                key = _frame_key(child)
                group = [child]
                while (
                    index + 1 < len(children)
                    and "ltx_slide" in _classes(children[index + 1])
                    and _frame_key(children[index + 1]) == key
                ):
                    index += 1
                    group.append(children[index])
                self._frame(group, depth)
            else:
                self.walk(child, depth + 1)
            index += 1

    def _frame(self, steps: list[Node], depth: int) -> None:
        """One frame: its last step, and any earlier step that shows something the last one
        does not (an `\\only` step), headed "(step 1 of 2)". An earlier step whose every block
        is also on the last one is left out: it is the same slide still being built."""
        signatures = [_visible_blocks(step) for step in steps]
        last = len(steps) - 1
        for number, step in enumerate(steps):
            if number != last and _contained(signatures[number], signatures[last]):
                self.skipped.add(id(step))  # SKIP["earlier step"]
                continue
            note = f" (step {number + 1} of {len(steps)})" if number != last else ""
            self._slide(step, note, depth)

    def _slide(self, step: Node, note: str, depth: int) -> None:
        for child in _children(step):
            classes = _classes(child)
            if "ltx_frame_title" in classes:
                text, spans = self._inline_text(child, skip_tags=True, marks=False)
                if text:
                    level = self.section_level + 1 if self.section_level >= 1 else 2
                    heading = self._new(Kind.HEADING, text=text + note, bold=True)
                    self._apply_spans(heading, spans, links_only=True)
                    self._heading_fix(heading, min(level, 6), text + note)
                    self.chars += len(heading.text or "")
            else:
                self.walk(child, depth + 1)

    def _authors(self, node: Node) -> None:
        """The author block: one paragraph for each author, the lines under the name (where
        they work, an address, an email) after it, and what `\\thanks` says about that author
        on the same line as " (note: ...)", never in the name (SW18.3). A block with no
        author in it is read as one paragraph."""
        creators = [c for c in node.iter() if "ltx_creator" in _classes(c)]
        self._take(node)
        for creator in creators or [node]:
            notes = [
                _squash(_text_without_tag(n))
                for n in creator.iter()
                if "ltx_author_notes" in _classes(n)
            ]
            lines = _lines(creator, drop=frozenset({"ltx_author_notes"}))
            text = ", ".join(lines) + "".join(f" (note: {n})" for n in notes if n)
            if text:
                self._new(Kind.PARAGRAPH, text=text)
                self.chars += len(text)

    def _section_heading(self, node: Node, level: int, classes: set[str]) -> None:
        if "ltx_runin" in classes:  # a theorem's "Theorem 1." title: handled with its body
            return
        if "ltx_title_abstract" in classes:
            level = 2
        if self.beamer and classes & _SECTION_TITLES:
            level = max(level - 1, 1)  # a deck's sections are its top level; frames sit below
            self.section_level = level
        titled = bool(classes & {"ltx_title_document", "ltx_title_titlepage"})
        notes: list[str] = []  # `\thanks` on the title: a line of its own, not in the title
        text, spans = self._inline_text(
            node, skip_tags=True, notes=notes if titled else None, marks=False
        )
        if not text:
            self._flush_pictures()  # a heading of only a picture: the picture alone
            return
        element = self._new(Kind.HEADING, text=text, bold=True)
        self._apply_spans(element, spans, links_only=True)
        if number := _printed_tag(node):
            self.out.printed[element.id] = number
        self._heading_fix(element, level, text)
        self.chars += len(text)
        if titled and self.out.title is None:
            self.out.title = text
        for note in notes:
            self._new(Kind.PARAGRAPH, text=f"(note: {note})")
            self.chars += len(note)

    def _theorem(self, node: Node, depth: int) -> None:
        title = ""
        for child in _children(node):
            if _local(child.tag).startswith("h") and "ltx_runin" in _classes(child):
                title = _squash(self._plain(child))
        self._lead = title  # the next paragraph starts with it ("Theorem 1.")
        for child in _children(node):
            if _local(child.tag).startswith("h") and "ltx_runin" in _classes(child):
                continue
            self.walk(child, depth + 1)
        if self._lead:  # no paragraph took it (a theorem that is only a display formula)
            self._new(Kind.PARAGRAPH, text=self._lead)
            self.chars += len(self._lead)
        self._lead = ""

    _lead = ""

    # ------------------------------------------------------------------ text

    def _paragraph(self, node: Node) -> None:
        lead, self._lead = self._lead, ""
        element = self._new(Kind.PARAGRAPH, text="")
        text, spans = self._inline_text(node, owner=element)
        if not text:  # nothing to write (only a picture, or what this step hides)
            self.out.elements.remove(element)
            self.counter -= 1
            self._lead = lead  # for the next paragraph
            self._flush_pictures()
            return
        if lead:
            text = f"{lead} {text}".strip()
            shift = len(lead) + 1
            spans = [(kind, a + shift, b + shift, extra) for kind, a, b, extra in spans]
        element.text = text
        self._apply_spans(element, spans)
        self.chars += len(text)
        self._flush_pictures()

    def _inline_text(
        self,
        node: Node,
        *,
        owner: Element | None = None,
        skip_tags: bool = False,
        notes: list[str] | None = None,
        marks: bool = True,
    ) -> tuple[str, list[tuple[str, int, int, object]]]:
        """The text of `node` with an inline marker where each formula is (formulas become
        equation elements whose parent is `owner`; without an owner their TeX is written in
        the text, and an error node in one is tied to the next element made), and the spans
        (links, raised and lowered runs, struck text) as (kind, start, end, data). A picture
        met here is left for the caller's block (`self.loose`, `_flush_pictures`). A note is
        written where it stands as " (note: ...)", or, with `notes`, handed to the caller. A
        picture in a sentence leaves `PICTURE_MARK` where it stood, except with `marks` off (a
        heading's text is the heading: the picture follows it as a figure of its own)."""
        parts: list[str] = []
        spans: list[tuple[str, int, int, object]] = []
        length = [0]
        self.read.add(id(node))

        # a picture here stood in a sentence, not on its own
        beside_words = marks and _has_words(node)
        in_link = [False]  # inside a link that holds only a picture (its words are `label`)
        after_break = [False]  # a kept line end was just written: no space follows it
        gap = [False]  # a picture stood between two letters: the words it cut are two words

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

        def line_end() -> None:
            """The end of a line LaTeX broke (`\\\\`): a space, which in a verse is also a kept line
            end (`Run` "break", as the PDF reader's), never beside another space."""
            if not self.in_verse:
                emit(" ")
                return
            while parts and not parts[-1].strip(" "):
                length[0] -= len(parts.pop())
            if parts and parts[-1].endswith(" "):
                trimmed = parts[-1].rstrip(" ")
                length[0] -= len(parts[-1]) - len(trimmed)
                parts[-1] = trimmed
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
            if id(item) in self.done:
                return
            if skip_tags and "ltx_tag" in classes:
                return
            if classes & HIDDEN or tag in ("script", "style"):  # SKIP
                return
            if tag == "span" and "ltx_item" in classes:
                self.deferred.append(item)  # a list item the frame reveals later: its own item
                return
            if _is_picture(item):
                self.loose.append(item)  # a figure of its own after this block
                if beside_words:
                    # where it stood, so its absence from the sentence is said (a picture
                    # link's words are written after it instead)
                    if not in_link[0]:
                        emit(PICTURE_MARK)
                else:
                    gap[0] = bool(parts) and parts[-1][-1:].isalnum()
                return
            self.read.add(id(item))
            if tag == "math":
                self._take(item)
                if owner is not None:
                    eq = self._inline_math(item, owner)
                    emit(inline_marker(eq.id))
                else:
                    emit(item.get("alttext") or _squash(_itertext(item)))
                    for inner in item.iter():  # the element made next shows it as written
                        if "ltx_ERROR" in _classes(inner):
                            self._mark(inner)
            elif tag == "br":
                line_end()
            elif "ltx_ERROR" in classes:
                self.errors += 1
                self._mark(item, owner)
                emit(_squash(self._take(item)))
            elif classes & {"ltx_note"}:
                self._take(item)
                contents = [c for c in item.iter() if "ltx_note_content" in _classes(c)]
                note = _squash("".join(_text_without_tag(c) for c in contents))
                if note and notes is not None:
                    notes.append(note)
                elif note:
                    emit(" (note: ")
                    start = length[0]
                    emit(f"{note})")
                    for kind, a, b, extra in self._note_links(contents, note):
                        spans.append((kind, start + a, start + b, extra))
            else:
                start = length[0]
                if item.text:
                    emit(_SPACE.sub(" ", item.text))
                label = _picture_link_label(item) if beside_words and tag == "a" else None
                if label is not None:
                    in_link[0] = True
                for child in _children(item):
                    visit(child, depth + 1)
                    if child.tail:
                        emit(_SPACE.sub(" ", child.tail))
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

        if node.text:
            emit(_SPACE.sub(" ", node.text))
        for child in _children(node):
            visit(child, 0)
            if child.tail:
                emit(_SPACE.sub(" ", child.tail))
        raw = "".join(parts)
        text = _squash(raw)
        # `_squash` may drop leading space: shift spans by what was removed from the front
        lead = len(raw) - len(raw.lstrip(" \u00a0\t\r\n"))
        shifted = []
        for kind, a, b, extra in spans:
            a, b = max(0, a - lead), max(0, b - lead)
            if b > a and b <= len(text):
                shifted.append((kind, a, b, extra))
        return text, shifted

    def _apply_spans(
        self,
        element: Element,
        spans: list[tuple[str, int, int, object]],
        *,
        links_only: bool = False,
    ) -> None:
        """The runs and links of `spans` on `element`'s text; with `links_only`, the links
        alone (a heading's words are bold already)."""
        text = element.text or ""
        if not element.preformatted and not links_only:
            for run in style_runs(text, spans):
                inline.add(element, run)
        for kind, start, end, extra in spans:
            if start >= end or end > len(text) or (links_only and kind not in ("uri", "ref")):
                continue
            # a span may not start or end inside an inline marker
            if any(
                m.start() < start < m.end() or m.start() < end < m.end() for m in _markers(text)
            ):
                continue
            try:
                if kind == "uri":
                    inline.add(element, Link(kind="uri", start=start, end=end, href=str(extra)))
                elif kind == "ref":
                    self.refs.append((element, start, end, str(extra)))
                elif kind in ("sup", "sub"):
                    inline.add(element, ScriptRun(start=start, end=end, kind=kind))
                elif kind == "deleted":
                    inline.add(element, Run(start=start, end=end, kind="deleted"))
                elif kind == "break":
                    inline.add(element, Run(start=start, end=end, kind="break"))
                elif kind == "colour" and _coloured_passage(element, start, end, extra):
                    self.coloured += 1
            except ValueError:
                continue

    def _note_links(self, contents: list[Node], note: str) -> list[tuple[str, int, int, object]]:
        """The links in a note's words as spans of `note` (the text written after "(note: "),
        read the way the words around the note are. None when the note holds no link, or when
        its words read differently here: the note's text is never changed by its links."""
        if len(contents) != 1 or not any(
            _local(a.tag) == "a" and (a.get("href") or "").startswith(("http", "mailto:", "#"))
            for a in contents[0].iter()
        ):
            return []
        loose, errors, done = list(self.loose), self.errors, set(self.done)
        text, spans = self._inline_text(contents[0], skip_tags=True)
        self.loose, self.errors, self.done = loose, errors, done  # a note makes no figure here
        lead = len(text) - len(note)  # the note's own mark (`SKIP`) stands before its words
        if lead < 0 or not text.endswith(note):
            return []
        return [
            (kind, a - lead, b - lead, extra)
            for kind, a, b, extra in spans
            if kind in ("uri", "ref") and a >= lead
        ]

    # ------------------------------------------------------------------ lists

    def _list(self, node: Node, level: int) -> None:
        ordered = _local(node.tag) == "ol" or "ltx_enumerate" in _classes(node)
        for item in _children(node):
            if _local(item.tag) != "li":
                continue
            marker = ""
            body: list[Node] = []
            for child in _children(item):
                if "ltx_tag" in _classes(child):
                    marker = _squash(self._plain(child))
                else:
                    body.append(child)
            element = self._new(
                Kind.LIST_ITEM, text="", list_marker=marker or None, list_ordered=ordered,
                list_level=level,
            )  # fmt: skip
            texts: list[str] = []
            spans: list[tuple[str, int, int, object]] = []
            rest: list[Node] = []
            taken = False
            for child in body:
                for sub in _paragraph_nodes(child):
                    if not taken:
                        text, spans = self._inline_text(sub, owner=element)
                        texts.append(text)
                        taken = True
                    else:
                        rest.append(sub)
                for sub in _non_paragraph_nodes(child):
                    rest.append(sub)
            if not taken:
                # An item with no paragraph (a bibliography entry, a contents entry): its own
                # text, without the list nested in it, which is read as items of its own.
                holder = Node("span")
                holder.extend(c for c in body if not _is_list(c))
                text, spans = self._inline_text(holder, owner=element, skip_tags=True)
                texts.append(text)
                rest = [r for r in rest if _is_list(r)]
            element.text = texts[0] if texts else ""
            self._apply_spans(element, spans)
            self._tie(item, element)
            self.chars += len(element.text or "")
            self._flush_pictures()  # a picture in the item follows it
            self._deferred_items(ordered, level)
            for sub in rest:
                if _is_list(sub):
                    self._list(sub, level + 1)
                else:
                    self.walk(sub, 1)

    def _deferred_items(self, ordered: bool, level: int) -> None:
        """List items a frame reveals later arrive as `span` items inside the paragraph of the
        one before (`\\pause` in an itemize): each is an item of its own, in order."""
        while self.deferred:
            span = self.deferred.pop(0)
            self.read.add(id(span))
            marker = ""
            body: list[Node] = []
            for child in _children(span):
                if "ltx_tag" in _classes(child):
                    marker = _squash(self._plain(child))
                else:
                    body.append(child)
            element = self._new(
                Kind.LIST_ITEM, text="", list_marker=marker or None, list_ordered=ordered,
                list_level=level,
            )  # fmt: skip
            holder = Node("span")
            holder.extend(body)
            text, spans = self._inline_text(holder, owner=element, skip_tags=True)
            element.text = text
            self._apply_spans(element, spans)
            self.chars += len(text)
            self._flush_pictures()
            self._deferred_items(ordered, level)  # items found inside this one

    def _description(self, node: Node) -> None:
        term = ""
        for child in _children(node):
            tag = _local(child.tag)
            if tag == "dt" or ("ltx_item" in _classes(child) and not term):
                term = _squash(self._plain(child)).rstrip(":")
            elif tag == "dd" or (term and "ltx_item" in _classes(child)):
                body = _squash(self._plain(child))
                text = f"{term} {body}".strip() if term else body
                element = self._new(Kind.PARAGRAPH, text=text)
                self._tie(child, element)
                if term:
                    element.term_end = len(term)
                self.chars += len(text)
                term = ""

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

    def _math_parts(self, math: Node, display: Display) -> tuple[str, str, bool]:
        """(latex, mathml, has_error) of one `<math>`."""
        self._take(math)
        latex = (math.get("alttext") or "").strip()
        failed = any(_local(n.tag) == "merror" or "ltx_ERROR" in _classes(n) for n in math.iter())
        for node in math.iter():
            if "ltx_ERROR" in _classes(node):
                self._mark(node)  # the equation element made next holds it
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
        latex, mathml, failed = self._math_parts(math, "inline")
        element = self._new(Kind.EQUATION, display="inline", parent_id=owner.id)
        self._exact(element, latex, mathml, failed, "inline")
        return element

    def _display_math(self, maths: list[Node], label: str | None) -> None:
        latexes, parts, failed = [], [], False
        for math in maths:
            latex, mathml, bad = self._math_parts(math, "block")
            latexes.append(re.sub(r"^\\displaystyle\s*", "", latex).strip())
            parts.append(mathml)
            failed = failed or bad
        if len(maths) == 1:
            latex, mathml = latexes[0], parts[0]
        else:
            latex = " ".join(x for x in latexes if x)
            mathml = _join_math(maths)
        if not latex and not mathml:
            return
        element = self._new(Kind.EQUATION, display="block", equation_label=label)
        self._exact(element, latex, mathml, failed, "block")
        self.chars += len(latex)

    def _equation_table(self, node: Node) -> None:
        rows = [r for r in node.iter() if _local(r.tag) == "tr"]
        parents = {id(child): item for item in node.iter() for child in item}
        for row in rows:
            maths = [m for m in row.iter() if _local(m.tag) == "math"]
            if not maths or _squash(_text_without_tag(row, maths=False)):
                # words between the rows (\intertext, with or without a formula in them): a
                # paragraph between the equations
                self._paragraph(row)
                continue
            label = ""
            for cell in row.iter():
                if "ltx_tag_equation" in _classes(cell):
                    label = _squash(self._plain(cell))
            before = len(self.out.elements)
            self._display_math(maths, label or None)
            if len(self.out.elements) > before:  # the row's own number is what `\eqref` names
                self._tie(row, self.out.elements[before])
                if (holder := parents.get(id(row))) is not None:
                    self._tie(holder, self.out.elements[before], below=False)

    # ------------------------------------------------------------------ tables

    def _table(
        self,
        node: Node,
        caption: str | None,
        spans: list[tuple[str, int, int, object]] | None = None,
    ) -> Element | None:
        """A grid (one table element), or one list item per row when it is too large; the
        pictures in its cells follow it as figures (`self.loose`). The table element."""
        cell_refs: list[tuple[int, int, int, int, str]] = []
        grid = _grid(node, caption, cell_refs)
        pictures = self._pictures_in(node)
        self.loose.extend(pictures)
        element = self._new(Kind.TABLE, text=None)
        if grid is None:
            self._flatten_table(node, element)
            return None
        self._take(node)  # every cell's text and formulas are in the grid
        for inner in node.iter():
            if "ltx_ERROR" in _classes(inner):
                self._mark(inner, element)
        element.table = grid
        self.cell_refs += [(element.id, *ref) for ref in cell_refs]
        if grid.caption:
            caption_links(element.id, grid.caption_links, self.caption_refs, spans or [])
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

    def _flatten_table(self, node: Node, element: Element) -> None:
        """A table too large for a grid: one list item per row, its cells joined by " | ", each
        read as running text (a formula is an equation of the item; links and bold, italic and
        code runs are kept)."""
        self.out.elements.remove(element)
        self.counter -= 1
        for row in (r for r in node.iter() if _local(r.tag) == "tr"):
            cells = [c for c in _children(row) if _squash(self._plain(c))]
            if not cells:
                continue
            item = self._new(Kind.LIST_ITEM, text="", list_ordered=False, list_level=1)
            pieces: list[str] = []
            spans: list[tuple[str, int, int, object]] = []
            shown = 0
            for cell in cells:
                # the pictures of the table follow it already (`_table`): not again here
                loose, errors = list(self.loose), self.errors
                text, found = self._inline_text(cell, owner=item)
                self.loose, self.errors = loose, errors
                if not text:
                    continue
                shift = shown + 3 if pieces else 0
                spans += [(kind, a + shift, b + shift, extra) for kind, a, b, extra in found]
                pieces.append(text)
                shown = shift + len(text)
            item.text = " | ".join(pieces)
            self._apply_spans(item, spans)
            self.chars += len(item.text)
            for inner in row.iter():
                if "ltx_ERROR" in _classes(inner):
                    self._mark(inner, item)

    # ------------------------------------------------------------------ figures

    def _figure(self, node: Node, depth: int) -> None:
        """A float: its tables (a table float) or pictures, the first with the caption, then
        everything else in it in order (words beside the picture, a note under the table,
        subfigures). A float with neither, and no subfigure, is a figure with no picture."""
        captions = [
            c for c in _children(node)
            if _local(c.tag) == "figcaption" or "ltx_caption" in _classes(c)
        ]  # fmt: skip
        caption = _squash(_text_without_tag(captions[-1])) if captions else ""
        spans = _caption_spans(captions[-1], caption) if captions else []
        for cap in captions:
            self._take(cap)
        nested = self._outermost(node, _is_figure)
        inside = {id(n) for sub in nested for n in sub.iter()}
        holders: list[Element] = []
        if "ltx_table" in _classes(node):
            tables = self._outermost(
                node, lambda n: _local(n.tag) == "table" and "ltx_tabular" in _classes(n)
            )
            for table in (t for t in tables if id(t) not in inside):
                element = self._table(
                    table, None if holders else caption or None, None if holders else spans
                )
                self.done.update(id(n) for n in table.iter())
                if element is not None:
                    holders.append(element)
                self._flush_pictures()  # a picture in a cell follows its table
        for picture in self._pictures_in(node):
            if id(picture) not in inside:
                holders.append(self._picture_element(picture, None if holders else caption, spans))
        previous = self.out.elements[-1] if self.out.elements else None
        if holders and captions and (number := _printed_tag(captions[-1])):
            self.out.printed[holders[0].id] = number  # the caption went to the first
        if (
            not holders
            and not nested
            and caption
            and all(c in captions for c in _children(node))
            and previous is not None
            and previous.id in self.pictured
            and previous.caption is None
        ):
            # `\captionof` after a picture: a float that is only a caption, the picture's own
            previous.caption = caption
            caption_links(previous.id, previous.caption_links, self.caption_refs, spans)
            holders.append(previous)
        if not holders and not nested and not _float_words(node, captions):
            # a float with nothing in it but its caption (a drawing LaTeX could not make): a
            # figure with no picture. One with words of its own is read as those words.
            holders.append(self._picture_element(None, caption, spans))
        if holders:
            # an error in the caption, or one in the float's text that is not a formula, is
            # the float's own (`_mark` keeps the first tie)
            in_formula = {id(n) for m in node.iter() if _local(m.tag) == "math" for n in m.iter()}
            in_caption = {id(n) for cap in captions for n in cap.iter()}
            for inner in node.iter():
                if "ltx_ERROR" not in _classes(inner) or id(inner) in inside:
                    continue
                if id(inner) not in in_formula or id(inner) in in_caption:
                    self._mark(inner, holders[0])
        for child in _children(node):
            if child not in captions:
                self.walk(child, depth + 1)
        if not holders and caption:
            # subfigures, or words, with no picture of the float's own: its caption follows
            words = self._new(Kind.PARAGRAPH, text=caption)
            self._apply_spans(words, spans, links_only=True)
            self.chars += len(caption)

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

    def _picture_element(
        self,
        picture: Node | None,
        caption: str | None,
        spans: list[tuple[str, int, int, object]] | None = None,
    ) -> Element:
        """A figure element for `picture` (None: a float with no picture at all). A picture
        that cannot be read is a required decision (`UNKNOWN_FIGURE_REASON`) naming its file."""
        element = self._new(Kind.FIGURE, caption=caption or None)
        if caption:
            caption_links(element.id, element.caption_links, self.caption_refs, spans or [])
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
        self.chars += max(len(caption or ""), CHARS_PER_PAGE // 3)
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


def _frame_key(slide: Node) -> str:
    """The frame a step belongs to: its id without the trailing `.slideN`."""
    ident = slide.get("id") or ""
    return ident.rsplit(".slide", 1)[0] if ".slide" in ident else ident


def _visible_maths(node: Node) -> list[str]:
    """The `alttext` of each formula under `node` that is not covered on this step."""
    found: list[str] = []
    for child in _children(node):
        if _classes(child) & HIDDEN:
            continue
        if _local(child.tag) == "math":
            found.append(child.get("alttext") or "")
        else:
            found.extend(_visible_maths(child))
    return found


def _contained(step: set[str], last: set[str]) -> bool:
    """Whether everything on a step is also on the last one: a formula or picture equal to one
    there, a paragraph or heading that is the text of one there or a part of it (a paragraph
    that a pause is still writing)."""
    texts = [s[2:] for s in last if s[:2] in ("p:", "h:")]
    for block in step:
        if block in last:
            continue
        if block[:2] in ("p:", "h:") and any(_within(block[2:], text) for text in texts):
            continue
        return False
    return True


def _within(part: str, whole: str) -> bool:
    """Whether the words of `part` appear in `whole` in the same order (not necessarily next to
    each other: a paragraph a pause is still writing has the later sentences missing in the
    middle of what the last step shows)."""
    words = iter(whole.split())
    return all(word in words for word in part.split())


def _visible_blocks(node: Node) -> set[str]:
    """What a step of a frame shows, as one string per block (paragraph, formula, picture,
    heading): what is covered on that step is not in it."""
    found: set[str] = set()

    def visit(item: Node, depth: int) -> None:
        if depth > MAX_DEPTH or _classes(item) & HIDDEN:
            return
        tag = _local(item.tag)
        if tag == "math":
            found.add("m:" + (item.get("alttext") or ""))
            return
        if tag == "span" and "ltx_item" in _classes(item):
            for child in _children(item):
                visit(child, depth + 1)
            return
        if tag == "img":
            found.add("i:" + (item.get("id") or item.get("src") or ""))
            return
        if tag == "p" or "ltx_p" in _classes(item):
            text = _squash(_text_without_tag(item))
            if text:
                found.add("p:" + text)
            for alt in _visible_maths(item):
                found.add("m:" + alt)
            return
        if _LEVEL.match(tag):
            text = _squash(_text_without_tag(item))
            if text:
                found.add("h:" + text)
            return
        for child in _children(item):
            visit(child, depth + 1)

    visit(node, 0)
    return found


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


def _markers(text: str):
    from readablestem.core.types import INLINE_MARKER_RE

    return INLINE_MARKER_RE.finditer(text)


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


def _paragraph_nodes(node: Node) -> list[Node]:
    if _local(node.tag) == "p":
        return [node]
    if "ltx_para" in _classes(node) or _local(node.tag) == "div":
        return [c for c in _children(node) if _local(c.tag) == "p"]
    return []


def _non_paragraph_nodes(node: Node) -> list[Node]:
    if _local(node.tag) == "p":
        return []
    if "ltx_para" in _classes(node) or _local(node.tag) == "div":
        return [c for c in _children(node) if _local(c.tag) != "p"]
    return [node]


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
    rule: `text_pass.is_run_colour`), with a letter, a digit or a formula in it once trimmed
    of spaces? Such passages are counted (`COLOUR_NOTICE`), not kept."""
    from readablestem.pipeline.text_pass import is_run_colour

    rgb = extra
    if not (isinstance(rgb, tuple) and len(rgb) == 3) or not is_run_colour(rgb, None):
        return False
    text = element.text or ""
    while start < end and text[start].isspace():
        start += 1
    while end > start and text[end - 1].isspace():
        end -= 1
    piece = text[start:end]
    return any(c.isalnum() for c in piece) or any(True for _ in _markers(piece))


def _lines(node: Node, drop: frozenset[str] = frozenset()) -> list[str]:
    """The lines of `node`: its text split where LaTeX broke the line (`\\\\`), each line
    squashed, empty ones left out; a node with a class in `drop` or in `SKIP` is left out."""
    lines = [""]

    def visit(item: Node) -> None:
        if item.text:
            lines[-1] += item.text
        for child in _children(item):
            if _local(child.tag) == "br":
                lines.append("")
            elif _classes(child) & (drop | _SKIP_CLASSES):
                pass
            elif _local(child.tag) == "math":
                lines[-1] += child.get("alttext") or ""
            else:
                visit(child)
            if child.tail:
                lines[-1] += child.tail

    visit(node)
    return [line for line in (_squash(x) for x in lines) if line]


def _printed_tag(node: Node) -> str:
    """The number LaTeX printed in front of a heading or caption ("1.2 ", "Figure 3: "), with
    one space after it, "" when there is none."""
    for child in _children(node):
        if "ltx_tag" in _classes(child):
            return _squash(_itertext(child)).rstrip(":.") + " "
    return ""


def _text_without_tag(node: Node, *, maths: bool = True) -> str:
    """The text of `node` without what `SKIP` leaves out by class; each formula as its TeX
    (`maths`), or left out."""
    parts: list[str] = []

    def visit(item: Node) -> None:
        if _classes(item) & _SKIP_CLASSES:
            return
        if item.text:
            parts.append(item.text)
        for child in _children(item):
            if _local(child.tag) == "math":
                parts.append(child.get("alttext") or "" if maths else "")
            else:
                visit(child)
            if child.tail:
                parts.append(child.tail)

    visit(node)
    return "".join(parts)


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


def _join_math(maths: list[Node]) -> str:
    """One `<math>` holding the children of several, in order (an aligned equation's cells)."""
    from xml.etree.ElementTree import tostring

    inner = []
    for math in maths:
        _drop_empty_tokens(math)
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


def _grid(
    table: Node, caption: str | None, refs: list[tuple[int, int, int, int, str]] | None = None
) -> TableGrid | None:
    """The grid of `table`. `refs` takes the links of its cells to a place in the document as
    (row, col, start, end, id): they are made once every element exists (`link_internal`)."""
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
            text, styled = squashed(*_cell_text(cell))
            links: list[Link] = []
            for kind, a, b, extra in styled:
                if kind == "ref" and refs is not None:
                    refs.append((r, col, a, b, str(extra)))
                elif kind == "uri" and not any(k.start < b and a < k.end for k in links):
                    try:
                        links.append(Link(kind="uri", start=a, end=b, href=str(extra)))
                    except ValueError:
                        continue
            latex = mathml = None
            maths = [m for m in cell.iter() if _local(m.tag) == "math"]
            if len(maths) == 1 and not _squash(_text_without_math(cell)):
                latex = author_factorials((maths[0].get("alttext") or "").strip()) or None
                mathml = _serialise_math(maths[0]) or None
            elif maths and not any("ltx_ERROR" in _classes(n) for n in cell.iter()):
                latex, mathml = _mixed_cell(cell)  # words and formulas: the whole cell as maths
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
    if not cells or n_rows < 1 or n_cols < 1 or n_rows > 300 or n_cols > 60 or len(cells) > 5000:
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
        caption=caption, is_data=True, source="local", header_source="source" if marked else "none",
    )  # fmt: skip
    from readablestem.core.types import grid_problems

    if grid_problems(grid) and header_cols:
        grid = grid.model_copy(update={"header_cols": 0})
    return grid if not grid_problems(grid) else _lenient(grid)


def caption_links(
    owner: str,
    links: list[Link],
    refs: list[tuple[str, int, int, str]],
    spans: Sequence[tuple[str, int, int, object]],
) -> None:
    """The links of a caption's words (`spans`, offsets into the caption) on `links` (a figure's
    or a table's `caption_links`): a web address now, a reference to a place in the document
    in `refs` for `link_internal`, with the id of `owner`, the element that holds the caption."""
    for kind, start, end, extra in spans:
        if kind == "ref":
            refs.append((owner, start, end, str(extra)))
        elif kind == "uri" and not any(k.start < end and start < k.end for k in links):
            try:
                links.append(Link(kind="uri", start=start, end=end, href=str(extra)))
            except ValueError:
                continue


def _caption_spans(node: Node, caption: str) -> list[tuple[str, int, int, object]]:
    """The links in a caption's words as spans of `caption` (the text `_text_without_tag` gives,
    squashed). Empty when the caption holds no link, or when its words read differently here:
    the caption's text is never changed by its links."""
    if not caption or not any(_local(a.tag) == "a" for a in node.iter()):
        return []
    text, spans = squashed(*_cell_text(node, _SKIP_CLASSES))
    if text != caption:
        return []
    return [span for span in spans if span[0] in ("uri", "ref")]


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


def _cell_text(
    cell: Node, skip: frozenset[str] = frozenset()
) -> tuple[str, list[tuple[str, int, int, object]]]:
    """The text of a cell as written and the spans of its styled words and links (offsets into
    it). With `skip`, what has one of those classes is left out and a picture leaves no mark
    (a caption's words, `_caption_spans`)."""
    parts: list[str] = []
    spans: list[tuple[str, int, int, object]] = []
    length = 0
    beside_words = not skip and _has_words(cell)  # a picture in a cell of words leaves a mark
    in_link = False  # inside a link that holds only a picture (`_picture_link_label`)

    def visit(item: Node) -> None:
        nonlocal length, in_link
        if item.text:
            parts.append(item.text)
            length += len(item.text)
        for child in _children(item):
            start = length
            if skip and _classes(child) & skip:
                pass
            elif _is_picture(child):  # a figure of its own after the table (`_table`)
                if beside_words and not in_link:
                    parts.append(PICTURE_MARK)
                    length += len(PICTURE_MARK)
            elif _local(child.tag) == "math":
                shown = child.get("alttext") or "".join(child.itertext())
                parts.append(shown)
                length += len(shown)
            else:
                is_link = _local(child.tag) == "a"
                label = _picture_link_label(child) if beside_words and is_link else None
                if label is not None:
                    in_link = True
                visit(child)
                if label is not None:
                    in_link = False
                    if label and parts and parts[-1][-1:].isalnum():
                        parts.append(" ")
                        length += 1
                    text = label or PICTURE_MARK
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


_LATEX_TEXT = {
    "\\": "\\textbackslash{}", "{": "\\{", "}": "\\}", "%": "\\%", "$": "\\$", "&": "\\&",
    "#": "\\#", "_": "\\_", "^": "\\^{}", "~": "\\~{}",
}  # fmt: skip


def _mixed_cell(cell: Node) -> tuple[str | None, str | None]:
    """A cell of words and formulas as one formula (SW18.3): the cell in LaTeX, the words in
    `\\text{}`, and the MathML of it, LaTeXML's own for each formula and `<mtext>` for the words,
    through the sanitiser every source equation goes through. (None, None) when it does not
    pass: the cell is then its text, as before."""
    from html import escape
    from xml.etree.ElementTree import tostring

    from readablestem.pipeline.validate import author_factorials

    parts: list[str | Node] = []  # words, and each formula's node

    def visit(item: Node) -> None:
        if item.text:
            parts.append(item.text)
        for child in _children(item):
            if _local(child.tag) == "math":
                parts.append(child)
            else:
                visit(child)
            if child.tail:
                parts.append(child.tail)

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
                latex.append("\\text{" + "".join(_LATEX_TEXT.get(c, c) for c in words) + "}")
                inner.append(f"<mtext>{escape(words.replace(' ', chr(160)), quote=False)}</mtext>")
            continue
        _drop_empty_tokens(part)
        latex.append(author_factorials((part.get("alttext") or "").strip()))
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
    parts = [cell.text or ""]
    for child in _children(cell):
        if _local(child.tag) != "math":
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

    def words(text: str | None) -> None:
        found = (text or "").split()
        out.unread_words += len(found)
        first.extend(found[: UNREAD_START_WORDS - len(first)])

    def visit(item: Node, depth: int) -> None:
        if depth > MAX_DEPTH or _skipped(item) or id(item) in reader.skipped:
            return
        if id(item) in reader.done:
            return  # taken whole: a picture made a figure of, a table read in its float
        if _is_picture(item):
            out.unread_pictures += 1
            return
        mine = id(item) not in reader.read
        if _local(item.tag) == "math":
            if mine:
                words(item.get("alttext") or _itertext(item))
            return
        if mine:
            words(item.text)
        for child in _children(item):
            visit(child, depth + 1)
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


def read(
    xhtml: bytes, project: Path, graphics: dict[str, str] | None = None, *, beamer: bool = False
) -> Reading:
    """The document in LaTeXML's `xhtml` (no DOCTYPE; `ReadError` when it is not usable).
    `graphics`: `graphics_of` the XML of the same run."""
    if len(xhtml) > MAX_XHTML_BYTES:
        raise ReadError("too large")
    try:
        root = SafeET.fromstring(xhtml, forbid_dtd=True, forbid_entities=True)
    except Exception:
        raise ReadError("not well formed") from None
    reader = _Reader(project, graphics, beamer)
    reader.out.lang = (
        root.get("lang") or root.get("{http://www.w3.org/XML/1998/namespace}lang") or "en"
    )[:35]
    body = next((c for c in root if _local(c.tag) == "body"), None)
    if body is None:
        raise ReadError("no body")
    in_formula = {id(n) for m in body.iter() if _local(m.tag) == "math" for n in m.iter()}
    error_nodes = [n for n in body.iter() if "ltx_ERROR" in _classes(n)]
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
    # element, or on the table, heading or figure that shows it as written (`FORMULA_UNREAD`).
    # Anywhere else (a description, the authors) nothing can hold the decision.
    by_id = {e.id: e for e in out.elements}
    decided: set[int] = set()
    for n in error_nodes:
        element = by_id.get(reader.marked.get(id(n)) or "")
        if id(n) not in in_formula or element is None:
            continue
        if element.kind is Kind.EQUATION:
            decided.add(id(n))
        elif element.kind in (Kind.TABLE, Kind.HEADING, Kind.FIGURE):
            decided.add(id(n))
            if element.id not in out.unread_formulas:
                out.unread_formulas.add(element.id)
                reader.errors += 1
                if element.id in out.fixes:
                    out.fixes[element.id] = needs_decision(out.fixes[element.id], FORMULA_UNREAD)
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
    if reader.coloured:  # optional: the converted file does not keep colour
        out.notices.append(make(COLOUR_NOTICE, count=reader.coloured))
    return out


__all__ = ["ReadError", "Reading", "caption_links", "link_internal", "read"]

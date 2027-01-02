"""A Word file as the pipeline's document model: pandoc's tree of the working copy
(`source.pandoc`, `source.docx_package`) read into the same `ltx_reader.Reading` a LaTeX source
gives, so the figure step, assembly, review, the record and the exports take it from there.

What each part of the file becomes (WS18.15; "exact" means the file says it, no guess):

- Heading 1 to 6 are headings at that level; a paragraph in the Title style is the document's
  title and a level 1 heading; Subtitle, Author and Date are paragraphs. A generated table of
  contents (the `toc N` styles and the TOC heading) is left out and is made again from
  the headings.
- A list is one `list_item` per item with its level, and its marker and start for a numbered
  one. A paragraph typed with "1." by hand is a paragraph (a list is a proposal there, not here).
- A table is a grid with spans. Its header rows are exact only when the rows are marked "repeat as
  header row"; a table with only the style's first-row flag gets one header row as a proposal
  (a warning check, `source.header_unmarked`), and a table whose rows are all headers gets one.
  The grid's `header_source` is "source" for those and "none" for a table with no header row at all,
  which is the required choice a PDF table with no header has (`ltx_reader.headers_to_choose`).
  A table too large for a grid is a list, one item a row; a formula in it is an equation of the
  item like any other, and the table is a required notice (`word_table_flattened`).
- A footnote or endnote is written where its mark is, as the LaTeX path writes a note. A link is
  a link when it is a web or mail address (in a note too: the working copy keeps the address a
  note's own relationships hold, `docx_package`); a link to a bookmark on a heading is an
  internal link to that heading (pandoc keeps a bookmark only on a heading, and the words of a
  `REF` field are plain text), and a link to any other bookmark is its words. A link in a table
  cell is kept (`TableCell.links`), and so is one in a caption (`Element.caption_links`,
  `TableGrid.caption_links`). Struck text is kept and
  marked deleted, whether the run, its character style or its paragraph style strikes it
  (`docx_package._keep_strikes`); superscripts and subscripts are runs. A picture in a sentence
  leaves `(picture below)` where it stood.
- An equation typed in Word (`m:oMath`) is the LaTeX pandoc reads from it, checked by the same
  `check_latex` as any LaTeX the product accepts and written to MathML by the pipeline's one
  `safe_latex_to_mathml`; no model is asked. `ltx_reader.equation_fix` makes the fix, so a source
  equation is judged by one set of checks. An equation that does not convert is shown as written
  and is a required decision (the LaTeX path's rule). An equation typed flat ("a2 + b2 = c2": a
  letter then a digit in a formula with no script) gets a warning check, `source.flat_equation`:
  the author's own content, flagged by form.
- A picture is a figure. The picture is the package's own member (`Prepared.picture`) through the
  same checks a LaTeX project's figures get (`source.figures`). Its alt text is the author's when
  `tagged.usable_alt` says it says something (Word's own "Description automatically generated" is
  not the author's): the figure then has an accepted fix with those words and no model reads it.
  Without such alt text it goes to the figure step with the picture's own bytes. A picture that
  cannot be read (a format the product has no reader for) is a required decision.
  A paragraph in the Caption style next to a figure is its caption.
- Hidden text was taken out of the working copy and counted (`docx_package`); tracked changes are
  read as accepted (pandoc's `--track-changes=accept`) and comments are left out, each counted by
  the census (`web.office_census`); headers, footers, text boxes, SmartArt, charts and embedded
  objects are counted from the package. The language is a proposal: the language most letters are
  written in, else Word's default, else English.

After reading, the words the file holds (`Facts.words`) are set against the words that were read:
each one the reading does not carry is counted (`Reading.unread_words`), and any is the required
notice `source_unread`. Nothing is dropped without a number.

Nothing here runs a program, opens a file, or asks a model.
"""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Iterator
from typing import Any, Literal

from readablestem.core import triage
from readablestem.core.page_checks import make
from readablestem.core.types import (
    MAX_TABLE_CELLS,
    MAX_TABLE_COLS,
    MAX_TABLE_ROWS,
    Check,
    Element,
    FigureFix,
    Fix,
    HeadingFix,
    Kind,
    Link,
    Run,
    Status,
    TableCell,
    TableFix,
    TableGrid,
    inline_marker,
    is_safe_href,
)
from readablestem.pipeline.table_cells import words_latex
from readablestem.source import docx_package, figures
from readablestem.source.ltx_reader import (
    BOX,
    CHARS_PER_PAGE,
    COLOUR_NOTICE,
    FLATTENED_NOTICE,
    FORMULA_UNREAD,
    MAX_DEPTH,
    MAX_ELEMENTS,
    MAX_MATH_CHARS,
    PICTURE_MARK,
    SOURCE_UNREAD_NOTICE,
    TABLE_PICTURE,
    UNKNOWN_FIGURE_REASON,
    ReadError,
    Reading,
    Span,
    add_words,
    equation_fix,
    figure_caption,
    headers_to_choose,
    link_internal,
    needs_decision,
    place_of,
    said,
    style_runs,
    table_caption,
)

Display = Literal["block", "inline"]
HIDDEN_NOTICE = "word_hidden_text"  # optional: hidden text left out
BOXES_NOTICE = "word_text_boxes"  # optional: text boxes read where they are anchored
HEADERS_NOTICE = "word_headers_footers"  # optional: running heads left out
OBJECTS_NOTICE = "word_objects"  # required: SmartArt, charts, embedded objects: not in the file
CHANGES_NOTICE = "word_tracked_changes"  # required: changes were read as accepted
RTL_NOTICE = "word_rtl_text"  # optional: right-to-left paragraphs, in reading order, shown as LTR
FLAT_CHECK = "source.flat_equation"
HEADER_CHECK = "source.header_unmarked"
_FLAT = re.compile(r"[A-Za-z]\d")
_QUOTES = {"SingleQuote": ("\u2018", "\u2019"), "DoubleQuote": ("“", "”")}
_TOC = re.compile(
    r"^(?:toc\s*\d*|toc heading|table of (?:contents|figures)|contents heading)$", re.I
)
_CAPTION = "caption"


class _Reader:
    def __init__(self, prepared: docx_package.Prepared) -> None:
        self.prepared = prepared
        self.out = Reading()
        self.math_failed = 0  # equations and table cells that failed the checks
        self.tables_flattened = 0  # too large for a grid, written as one list item per row
        self.counter = 0
        self.chars = 0
        self.loose: list[dict[str, Any]] = []  # pictures met in the block being read
        # id of a caption paragraph -> its inlines and the spans of its words
        self.captions: dict[str, tuple[list[Any], list[Span]]] = {}
        self.title_set = False
        # The nodes of the tree whose words are in the reading (`_tree_words`), by `id`.
        self.read: set[int] = set()
        # table node -> its place among the tables of the tree (pandoc 3.1 gives no style id back)
        self.table_place: dict[int, int] = {}
        # A bookmark's name (a heading's id, or a span's) -> the element it is in, and the
        # links to such a name: element, start, end, name (`ltx_reader.link_internal`).
        self.ids: dict[str, str] = {}
        self.refs: list[tuple[Element, int, int, str]] = []
        # the same for words in a table's cells: the table's element id, row, column, start,
        # end, name (`staged` holds those of the grid being made, without the element's id)
        self.cell_refs: list[tuple[str, int, int, int, int, str]] = []
        self.staged: list[tuple[int, int, int, int, str]] = []
        # and for a figure's or table's caption: element id, start, end, name
        self.caption_refs: list[tuple[str, int, int, str]] = []

    # ------------------------------------------------------------------ elements

    def _new(self, kind: Kind, **fields: Any) -> Element:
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
        return element

    def _drop(self, element: Element) -> None:
        del self.out.elements[place_of(element, self.out.elements)]
        self.counter -= 1

    # ------------------------------------------------------------------ blocks

    def blocks(self, blocks: list[Any], depth: int = 0) -> None:
        if depth > MAX_DEPTH:
            raise ReadError("too deep")
        for block in blocks:
            self.block(block, depth)

    def block(self, block: dict[str, Any], depth: int) -> None:
        kind = block.get("t")
        content: Any = block.get("c")
        if kind in ("Para", "Plain"):
            self._paragraph(content)
        elif kind == "Header":
            self._heading(int(content[0]), content[2], str(content[1][0]))
        elif kind == "Div":
            self._div(content[0], content[1], depth)
        elif kind == "BlockQuote":  # Word's "Quote" and "Block Text" styles
            first = len(self.out.elements)
            self.blocks(content, depth + 1)
            for element in self.out.elements[first:]:
                if element.kind is Kind.PARAGRAPH and not element.preformatted:
                    element.role = "quote"
        elif kind in ("BulletList", "OrderedList"):
            self._list(kind, content, 1, depth)
        elif kind == "Table":
            self._table(content)
        elif kind == "Figure":
            self._figure(content, depth)
        elif kind == "CodeBlock":
            self.read.add(id(block))
            text = str(content[1]).strip("\n")
            if text.strip():
                element = self._new(Kind.PARAGRAPH, text=text)
                element.preformatted = True
                self.chars += len(text)
        elif kind == "LineBlock":
            for line in content:
                self._paragraph(line)
        elif kind == "DefinitionList":
            self._definitions(content, depth)
        # RawBlock and HorizontalRule hold nothing a student reads

    def _div(self, attr: list[Any], blocks: list[Any], depth: int) -> None:
        style = dict(attr[2]).get("custom-style", "")
        name = style.lower()
        if _TOC.match(name):  # the headings say it: its words count as read
            self.read.update(id(node) for node in _nodes(blocks))
            return
        if name == "title" and self._title(_joined_inlines(blocks)):
            return
        if name == _CAPTION:
            self._caption(blocks)
            return
        self.blocks(blocks, depth + 1)

    def _title(self, inlines: list[Any]) -> bool:
        """The document's title: a level 1 heading, once. False when there is none to make."""
        if self.title_set or (element := self._heading(1, inlines)) is None:
            return False
        self.out.title = element.text
        self.title_set = True
        return True

    def meta(self, meta: dict[str, Any]) -> None:
        """What pandoc moves out of the body into its metadata: the Title, Subtitle, Author, Date
        and Abstract paragraphs. The title is the title, the rest are paragraphs before the
        body, in the file's own order of those five."""
        for key in META_KEYS:
            value = meta.get(key)
            if value is None:
                continue
            if key == "title" and self._title(_meta_inlines(value)):
                continue
            self.blocks(_meta_blocks(value), 1)

    def _heading_fix(self, element: Element, level: int, text: str) -> None:
        self.out.fixes[element.id] = Fix(
            element_id=element.id,
            kind=Kind.HEADING,
            status=Status.ACCEPTED,
            confidence=1.0,
            heading=HeadingFix(level=min(max(level, 1), 6), text=text),
            checks=[Check(name="source.exact", passed=True)],
        )

    def _heading(self, level: int, inlines: list[Any], name: str = "") -> Element | None:
        element = self._new(Kind.HEADING, text="", bold=True)
        text, spans = self._inline_text(inlines, owner=element)
        if text:
            self._add_words(element, text, spans, links_only=True)
            if name:  # pandoc names a heading's bookmark by the heading's id
                self.ids.setdefault(name, element.id)
            self._heading_fix(element, level, text)
        else:
            self._drop(element)
        self._flush_pictures()
        return element if text else None

    # ------------------------------------------------------------------ paragraphs

    def _paragraph(
        self, inlines: list[Any], *, element_kind: Kind = Kind.PARAGRAPH
    ) -> Element | None:
        """A paragraph, or the blocks it holds: a display formula is an equation element of its
        own, the words around it paragraphs, a picture a figure straight after."""
        made: Element | None = None
        run: list[Any] = []
        for item in [*inlines, None]:
            if item is not None and not _is_display(item):
                run.append(item)
                continue
            if run:
                made = self._text_block(run, element_kind) or made
                run = []
            if item is not None:
                self._display_math(item["c"][1])
        return made

    def _text_block(self, inlines: list[Any], kind: Kind) -> Element | None:
        element = self._new(kind, text="")
        text, spans = self._inline_text(inlines, owner=element)
        made: Element | None = None
        if text:
            self._add_words(element, text, spans)
            made = element
        else:
            self._drop(element)
        self._flush_pictures()
        return made

    def _display_math(self, latex: str) -> None:
        element = self._new(Kind.EQUATION, display="block")
        self._equation(element, latex, "block")
        self.chars += len(latex)

    def _definitions(self, items: list[Any], depth: int) -> None:
        """Each term and what is said of it: a glossary entry (`Element.term_end`) when words
        follow the term, then the other blocks in order."""
        for term, definitions in items:
            for blocks in definitions:
                inlines, rest = _lead_of(blocks)
                shown = next((i for i, x in enumerate(inlines) if _is_display(x)), len(inlines))
                element = self._new(Kind.PARAGRAPH, text="")
                self._add_words(element, *self._inline_text(term, owner=element))
                opened = len(element.text or "")
                words, spans = self._inline_text(inlines[:shown], owner=element)
                self._add_words(element, words, spans)
                if opened and words:
                    element.term_end = opened
                if not element.text:
                    self._drop(element)
                self._flush_pictures()
                if inlines[shown:]:
                    self._paragraph(inlines[shown:])
                self.blocks(rest, depth + 1)

    def _flush_pictures(self) -> None:
        """A figure for each picture met in the block just read, straight after it."""
        pictures, self.loose = self.loose, []
        for picture in pictures:
            self._picture(picture)

    # ------------------------------------------------------------------ inline text

    def _inline_text(
        self, inlines: list[Any], *, owner: Element | None, depth: int = 0, tex: bool = False
    ) -> tuple[str, list[Span]]:
        """The text of `inlines` with an inline marker where each formula is (an equation
        element whose parent is `owner`; without an owner the formula is written as it is read
        aloud, or as its TeX with `tex`, and a "maths" span holds the TeX), and the spans:
        links, raised and lowered text, struck text."""
        parts: list[str] = []
        spans: list[Span] = []
        length = 0
        # a picture here stood in a sentence, or in a table's cell (`tex`), never empty then
        beside_words = tex or bool(_plain(inlines))

        def emit(text: str) -> None:
            nonlocal length
            parts.append(text)
            length += len(text)

        def visit(items: list[Any], level: int) -> None:
            if level > MAX_DEPTH:
                raise ReadError("too deep")
            for item in items:
                kind, content = item.get("t"), item.get("c")
                self.read.add(id(item))
                if kind == "Str":
                    emit(content)
                elif kind in ("Space", "SoftBreak", "LineBreak"):
                    emit(" ")
                elif kind == "Math":
                    latex = content[1]
                    if owner is not None:
                        eq = self._new(Kind.EQUATION, display="inline", parent_id=owner.id)
                        self._equation(eq, latex, "inline")
                        emit(inline_marker(eq.id))
                    else:
                        start = length
                        emit(latex if tex else self._said(latex))
                        spans.append(("maths", start, length, latex))
                elif kind == "Image":
                    self.loose.append(item)  # a figure of its own after this block
                    if beside_words:
                        emit(PICTURE_MARK)  # where it stood, so its absence is said
                elif kind == "Note":
                    note, note_spans = self._inline_text(
                        _joined_inlines(content), owner=owner, depth=level + 1, tex=tex
                    )
                    if note:
                        emit(" (note: ")
                        spans.extend((k, length + a, length + b, x) for k, a, b, x in note_spans)
                        emit(f"{note})")
                elif kind in ("Code", "CodeBlock"):
                    start = length
                    emit(content[1])
                    if length > start:
                        spans.append(("code", start, length, None))
                elif kind == "Quoted":
                    left, right = _QUOTES.get(content[0].get("t", ""), ("", ""))
                    emit(left)
                    visit(content[1], level + 1)
                    emit(right)
                elif kind in ("Link", "Span", "Emph", "Strong", "Underline", "SmallCaps",
                              "Strikeout", "Superscript", "Subscript", "Cite"):  # fmt: skip
                    start = length
                    if kind == "Span" and content[0][0] and owner is not None:
                        self.ids.setdefault(str(content[0][0]), owner.id)  # a bookmark
                    inner = content[1] if kind in ("Link", "Span") else content
                    inner = content[1] if kind == "Cite" else inner
                    visit(inner, level + 1)
                    if length > start:
                        if kind == "Link" and is_safe_href(content[2][0]):
                            spans.append(("uri", start, length, content[2][0]))
                        elif kind == "Link" and content[2][0].startswith("#"):
                            spans.append(("ref", start, length, content[2][0][1:]))
                        elif kind == "Superscript":
                            spans.append(("sup", start, length, None))
                        elif kind == "Subscript":
                            spans.append(("sub", start, length, None))
                        elif kind == "Strikeout":
                            spans.append(("deleted", start, length, None))
                        elif kind == "Strong":
                            spans.append(("strong", start, length, None))
                        elif kind == "Emph":
                            spans.append(("emphasis", start, length, None))
                        elif kind == "Span" and "mark" in content[0][1]:
                            spans.append(("highlight", start, length, None))

        visit(inlines, depth)
        raw = "".join(parts)
        text = re.sub(r"[ \t\r\n\u00a0]+", " ", raw)
        lead = len(text) - len(text.lstrip(" "))
        text = text.strip()
        # the squash changed the length only where whitespace ran together: spans are kept by
        # re-finding them on the squashed text through a map of offsets
        offsets = _offsets(raw)
        shifted = []
        for kind, a, b, extra in spans:
            a2, b2 = max(0, offsets[a] - lead), max(0, offsets[b] - lead)
            if b2 > a2 and b2 <= len(text):
                shifted.append((kind, a2, b2, extra))
        return text, shifted

    def _add_words(
        self, element: Element, words: str, spans: list[Span], *, links_only: bool = False
    ) -> None:
        add_words(element, words, spans, self.refs, links_only=links_only)
        self.chars += len(words)

    # ------------------------------------------------------------------ equations

    def _equation(self, element: Element, latex: str, display: Display) -> None:
        cleaned, mathml, failed = self._convert(latex, display)
        fix, failed = equation_fix(element, cleaned, mathml, failed, display)
        if failed:
            self.math_failed += 1
        elif _is_flat(cleaned):
            fix = fix.model_copy(
                update={
                    "checks": [
                        *fix.checks,
                        Check(name=FLAT_CHECK, passed=False, severity="warning", code="flat"),
                    ],
                    "review": "optional",
                }
            )
        self.out.fixes[element.id] = fix

    def _said(self, latex: str) -> str:
        scratch = Element(id="said", kind=Kind.EQUATION, page=0, bbox=BOX, order=0)
        cleaned, mathml, failed = self._convert(latex, "inline")
        fix, failed = equation_fix(scratch, cleaned, mathml, failed, "inline")
        self.math_failed += failed
        return said(fix, cleaned)

    def _convert(self, latex: str, display: Display) -> tuple[str, str, bool]:
        """(LaTeX as the product stores it, MathML, failed) of pandoc's LaTeX for one equation,
        through the checks every LaTeX reading passes (`validate.check_latex`)."""
        from readablestem.pipeline.equation_step import read_latex
        from readablestem.pipeline.validate import (
            LatexConversionError,
            author_factorials,
            check_latex,
            has_errors,
            safe_latex_to_mathml,
            tex_white_space,
        )

        if len(latex) > MAX_MATH_CHARS:
            return latex[:MAX_MATH_CHARS], "", True
        cleaned = read_latex(author_factorials(tex_white_space(latex)))
        if has_errors(check_latex(cleaned)):
            return cleaned, "", True
        try:
            return cleaned, safe_latex_to_mathml(cleaned, display), False
        except LatexConversionError:
            return cleaned, "", True

    # ------------------------------------------------------------------ lists

    def _list(self, kind: str, content: Any, level: int, depth: int) -> None:
        if depth > MAX_DEPTH:
            raise ReadError("too deep")
        ordered = kind == "OrderedList"
        number, style, delim = (
            (content[0][0], content[0][1].get("t", ""), content[0][2].get("t", ""))
            if ordered
            else (1, "", "")
        )
        items = content[1] if ordered else content
        for index, blocks in enumerate(items):
            marker = _marker(number + index, style, delim) if ordered else None
            element = self._new(
                Kind.LIST_ITEM, text="", list_marker=marker, list_ordered=ordered, list_level=level
            )
            inlines, rest = _lead_of(blocks)
            text, spans = self._inline_text(inlines, owner=element)
            self._add_words(element, text, spans)
            self._flush_pictures()
            for block in rest:
                if block.get("t") in ("BulletList", "OrderedList"):
                    self._list(block["t"], block["c"], level + 1, depth + 1)
                else:
                    self.block(block, depth + 1)
            if not text.strip() and self.out.elements[-1] is element:
                self._drop(element)  # an empty item holds no word and no child: a blank line

    # ------------------------------------------------------------------ tables

    def _table(self, content: list[Any]) -> None:
        attr, caption, _, head, _, _ = content
        style = dict(attr[2]).get("custom-style", "")
        count = style.removeprefix(docx_package.HEADER_STYLE)
        if style.startswith(docx_package.HEADER_STYLE) and count.isdecimal():
            marked = int(count)
        else:  # an older pandoc: the file's own list, when it lines up with the tree's tables
            marks = self.prepared.facts.header_marks
            place = self.table_place.get(id(content))
            marked = (
                marks[place] if place is not None and len(marks) == len(self.table_place) else 0
            )
        rows = _table_rows(content)
        element = self._new(Kind.TABLE, text=None)
        failed_before = self.math_failed
        waiting = len(self.loose)
        grid = self._grid(rows)
        if grid is None:
            # `_flatten` reads every cell again: its pictures and failed formulas count once
            del self.loose[waiting:]
            self.math_failed = failed_before
            self._drop(element)
            self._paragraph(_joined_inlines(caption[1]))
            self._flatten(rows)
            return
        self.cell_refs += [(element.id, *ref) for ref in self.staged]
        proposal = False
        if marked:
            header_rows = min(marked, grid.rows - 1)
        elif head[1]:
            header_rows, proposal = (1 if grid.rows > 1 else 0), True
        else:
            header_rows = 0
        if header_rows:
            cells = [
                c.model_copy(update={"header": "col"}) if c.row < header_rows else c
                for c in grid.cells
            ]
            grid = grid.model_copy(
                update={"cells": cells, "header_rows": header_rows, "header_source": "source"}
            )
        else:
            grid = grid.model_copy(update={"header_source": "none"})
        element.table = grid
        words = self._inline_text(_joined_inlines(caption[1]), owner=None)
        table_caption(element, *words, self.caption_refs)
        fix = Fix(
            element_id=element.id,
            kind=Kind.TABLE,
            status=Status.ACCEPTED,
            confidence=1.0,
            table=TableFix(grid=grid),
            checks=[Check(name="source.exact", passed=True)],
        )
        if proposal:
            fix = fix.model_copy(
                update={
                    "checks": [
                        *fix.checks,
                        Check(name=HEADER_CHECK, passed=False, severity="warning", code="default"),
                    ],
                    "review": "optional",
                }
            )
        fix = headers_to_choose(fix, grid)
        pictures, self.loose = self.loose, []
        if pictures:
            fix = needs_decision(fix, TABLE_PICTURE)
        if self.math_failed > failed_before:  # in a cell or the caption
            fix = needs_decision(fix, FORMULA_UNREAD)
        self.out.fixes[element.id] = fix
        self.chars += sum(len(c.text) for c in grid.cells)
        for picture in pictures:
            self._picture(picture)

    def _grid(self, rows: list[Any]) -> TableGrid | None:
        self.staged = []
        taken: set[tuple[int, int]] = set()
        cells: list[TableCell] = []
        width = 0
        for r, row in enumerate(rows):
            c = 0
            for cell in row[1]:
                while (r, c) in taken:
                    c += 1
                row_span, col_span = max(int(cell[2]), 1), max(int(cell[3]), 1)
                for dr in range(row_span):
                    for dc in range(col_span):
                        taken.add((r + dr, c + dc))
                text, latex, mathml, runs, links, refs = self._cell(cell[4])
                self.staged += [(r, c, a, b, name) for a, b, name in refs]
                cells.append(
                    TableCell(
                        row=r, col=c, row_span=row_span, col_span=col_span,
                        text=text, latex=latex, mathml=mathml, runs=runs, links=links,
                    )
                )  # fmt: skip
                c += col_span
                width = max(width, c)
        height = len(rows)
        if height < 1 or width < 1 or height > MAX_TABLE_ROWS or width > MAX_TABLE_COLS:
            return None
        if len(cells) > MAX_TABLE_CELLS:
            return None
        # spans may reach past the last row or column in a damaged file: cut them to the grid
        bounded = []
        for cell in cells:
            bounded.append(
                cell.model_copy(
                    update={
                        "row_span": min(cell.row_span, height - cell.row),
                        "col_span": min(cell.col_span, width - cell.col),
                    }
                )
            )
        occupied: set[tuple[int, int]] = set()
        for cell in bounded:
            occupied.update(
                (cell.row + dr, cell.col + dc)
                for dr in range(cell.row_span)
                for dc in range(cell.col_span)
            )
        for r in range(height):  # a slot no cell covers: an empty cell
            for c in range(width):
                if (r, c) not in occupied:
                    bounded.append(TableCell(row=r, col=c))
        return TableGrid(rows=height, cols=width, cells=bounded, source="local")

    def _cell(
        self, blocks: list[Any]
    ) -> tuple[str, str | None, str | None, list[Run], list[Link], list[tuple[int, int, str]]]:
        """(text, latex, mathml, runs, links, refs) of a cell: its paragraphs joined by a space.
        `refs`: its links to a bookmark (start, end, name), made once every element exists. A
        cell that holds maths is also written as LaTeX with its words in `\\text{}`, when that
        converts, and has no runs or links."""
        from readablestem.pipeline.table_step import to_mathml

        words: list[str] = []
        styled: list[Span] = []
        shown = 0
        for inlines in _paragraph_inlines(blocks):
            text, spans = self._inline_text(inlines, owner=None, tex=True)
            if text:
                shift = shown + 1 if shown else 0
                styled += [(k, a + shift, b + shift, e) for k, a, b, e in spans]
                shown = shift + len(text)
            words.append(text)
        text = " ".join(w for w in words if w)
        formulas = [(a, b, str(latex)) for kind, a, b, latex in styled if kind == "maths"]
        if not formulas:
            links: list[Link] = []
            refs: list[tuple[int, int, str]] = []
            for kind, a, b, extra in styled:
                if kind == "ref":
                    refs.append((a, b, str(extra)))
                elif kind == "uri" and not any(k.start < b and a < k.end for k in links):
                    try:
                        links.append(Link(kind="uri", start=a, end=b, href=str(extra)))
                    except ValueError:
                        continue
            return text, None, None, style_runs(text, styled), links, refs
        line: list[str] = []
        at = 0
        unread = False
        for start, end, latex in formulas:
            cleaned, _, failed = self._convert(latex, "inline")
            unread = unread or failed
            line += [words_latex(text[at:start]), cleaned]
            at = end
        whole = " ".join(piece for piece in (*line, words_latex(text[at:])) if piece)
        mathml = None if unread else to_mathml(whole)
        if mathml is None:
            self.math_failed += 1
            return text, None, None, [], [], []
        return text, whole, mathml, [], [], []

    def _flatten(self, rows: list[Any]) -> None:
        """A table too large for a grid: one list item per row, its cells joined by " | ". A
        formula in a cell is an equation of the item, read and checked as any other formula, so
        a student is never read TeX source; the table itself is a required notice
        (`FLATTENED_NOTICE`), as it is no longer a table."""
        self.tables_flattened += 1
        bar: list[Any] = [{"t": "Space"}, {"t": "Str", "c": "|"}, {"t": "Space"}]
        for row in rows:
            cells: list[list[Any]] = []
            for cell in row[1]:
                inlines: list[Any] = []
                for paragraph in _paragraph_inlines(cell[4]):
                    inlines += [{"t": "Space"}, *paragraph] if inlines else paragraph
                if _plain(inlines) or any(i.get("t") == "Image" for i in _flat(inlines)):
                    cells.append(inlines)
            if not cells:
                continue
            joined = [*cells[0]]
            for inlines in cells[1:]:
                joined += [*bar, *inlines]
            element = self._new(
                Kind.LIST_ITEM, text="", list_marker=None, list_ordered=False, list_level=1
            )
            text, spans = self._inline_text(joined, owner=element)
            self._add_words(element, text, spans)
            if not text.strip() and self.out.elements[-1] is element:
                self._drop(element)
            self._flush_pictures()

    # ------------------------------------------------------------------ figures

    def _figure(self, content: list[Any], depth: int) -> None:
        """pandoc's `Figure` block: its blocks, then its caption as the caption of the picture
        it made (or a paragraph when it made none)."""
        before = len(self.out.elements)
        self.blocks(content[2], depth + 1)
        inlines = _joined_inlines(content[1][1])
        pictured = [e for e in self.out.elements[before:] if e.kind is Kind.FIGURE]
        if pictured and not pictured[-1].caption:
            words = self._inline_text(inlines, owner=pictured[-1])
            figure_caption(self.out, pictured[-1], *words, self.caption_refs)
            self._flush_pictures()
        else:
            self._paragraph(inlines)

    def _picture(self, image: dict[str, Any]) -> None:
        _, alt, target = image["c"]
        src = str(target[0])
        author = None
        words, _ = self._inline_text(alt, owner=None)
        from readablestem.pipeline.tagged import usable_alt

        author = usable_alt(words) if words else None
        element = self._new(Kind.FIGURE)
        png = None
        if not src.startswith(("http:", "https:", "data:", "//")):
            raw = self.prepared.picture(src)
            png = figures.png_of(raw) if raw is not None else None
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
            if author is not None:
                self.out.fixes[element.id] = Fix(
                    element_id=element.id,
                    kind=Kind.FIGURE,
                    status=Status.ACCEPTED,
                    confidence=1.0,
                    figure=FigureFix(figure_type="other", alt=author),
                    checks=[Check(name="source.author_alt", passed=True)],
                )
        self.chars += CHARS_PER_PAGE // 3

    def _caption(self, blocks: list[Any]) -> None:
        inlines = _joined_inlines(blocks)
        element = self._new(Kind.PARAGRAPH, text="")
        words, spans = self._inline_text(inlines, owner=element)
        if words:
            self._add_words(element, words, spans)
            self.captions[element.id] = inlines, spans
        else:
            self._drop(element)
        self._flush_pictures()

    def attach_captions(self) -> None:
        """A caption paragraph straight after a picture or a table, or straight before one, is
        that picture's or table's caption (pandoc 3.7 gives a table its caption itself, an older
        one leaves the paragraph); any other stays a paragraph."""
        for element in [e for e in self.out.elements if e.id in self.captions]:
            formulas = [e for e in self.out.elements if e.parent_id == element.id]
            elements = [e for e in self.out.elements if e.parent_id != element.id]
            at = place_of(element, elements)
            after = elements[at - 1] if at > 0 else None
            before = elements[at + 1] if at + 1 < len(elements) else None
            for target in (after, before):
                if target is None or not self._captioned(target, element, formulas):
                    continue
                del self.out.elements[place_of(element, self.out.elements)]
                break

    def _captioned(self, target: Element, paragraph: Element, formulas: list[Element]) -> bool:
        inlines, spans = self.captions[paragraph.id]
        if target.kind is Kind.FIGURE and not target.caption:
            for formula in formulas:
                formula.parent_id = target.id
            words = paragraph.text or ""
            figure_caption(self.out, target, words, spans, self.caption_refs)
            return True
        fix = self.out.fixes.get(target.id)
        if (
            target.kind is Kind.TABLE
            and target.table is not None
            and not target.table.caption
            and fix is not None
            and fix.table is not None
        ):
            failed_before = self.math_failed
            words = self._inline_text(inlines, owner=None)
            table_caption(target, *words, self.caption_refs)
            fix.table = fix.table.model_copy(update={"grid": target.table})
            if self.math_failed > failed_before:
                self.out.fixes[target.id] = needs_decision(fix, FORMULA_UNREAD)
            for formula in formulas:  # the caption's own line holds them
                del self.out.elements[place_of(formula, self.out.elements)]
                self.math_failed -= self.out.fixes.pop(formula.id).status is not Status.ACCEPTED
            return True
        return False


# ---------------------------------------------------------------------------- helpers


META_KEYS = ("title", "subtitle", "author", "date", "abstract")


def _lead_of(blocks: list[Any]) -> tuple[list[Any], list[Any]]:
    """The words that open a list item or a definition, and the blocks after them. With `+styles`
    a paragraph is wrapped in a Div carrying its style name ("List Paragraph")."""
    if blocks and blocks[0].get("t") == "Div":
        blocks = [*blocks[0]["c"][1], *blocks[1:]]
    if blocks and blocks[0].get("t") in ("Para", "Plain"):
        return blocks[0]["c"], blocks[1:]
    return [], blocks


def _nodes(value: Any) -> Iterator[dict[str, Any]]:
    """Every node of the tree in `value`, in the order of the file (a table inside a cell after
    the cell's table)."""
    stack: list[Any] = [value]
    while stack:
        node = stack.pop()
        if isinstance(node, list):
            stack.extend(reversed(node))
        elif isinstance(node, dict):
            yield node
            stack.append(node.get("c"))


def _meta_blocks(value: dict[str, Any]) -> list[Any]:
    kind = value.get("t")
    content: Any = value.get("c") or []
    if kind == "MetaInlines":
        return [{"t": "Para", "c": content}]
    if kind == "MetaString":
        return [{"t": "Para", "c": [{"t": "Str", "c": str(value.get("c") or "")}]}]
    if kind == "MetaBlocks":
        return list(content)
    if kind == "MetaList":
        return [block for item in content for block in _meta_blocks(item)]
    return []


def _meta_inlines(value: dict[str, Any]) -> list[Any]:
    blocks = _meta_blocks(value)
    return _joined_inlines(blocks) if blocks else []


def _is_display(item: dict[str, Any]) -> bool:
    return item.get("t") == "Math" and item["c"][0].get("t") == "DisplayMath"


def _paragraph_inlines(blocks: list[Any]) -> list[list[Any]]:
    """The words of `blocks` where only words can stand (a cell, a note, a caption), as the
    inlines of each paragraph, whatever block they are in."""
    out: list[list[Any]] = []
    for block in blocks:
        kind, content = block.get("t"), block.get("c")
        if kind in ("Para", "Plain"):
            out.append(content)
        elif kind == "Header":
            out.append(content[2])
        elif kind == "LineBlock":
            out.extend(content)
        elif kind == "CodeBlock":
            out.append([block])
        elif kind == "Div":
            out.extend(_paragraph_inlines(content[1]))
        elif kind == "BlockQuote":
            out.extend(_paragraph_inlines(content))
        elif kind in ("BulletList", "OrderedList"):
            for item in content[1] if kind == "OrderedList" else content:
                out.extend(_paragraph_inlines(item))
        elif kind == "DefinitionList":
            for term, definitions in content:
                out.append(term)
                for definition in definitions:
                    out.extend(_paragraph_inlines(definition))
        elif kind == "Figure":
            out.extend(_paragraph_inlines([*content[2], *content[1][1]]))
        elif kind == "Table":
            out.extend(_paragraph_inlines(content[1][1]))
            for row in _table_rows(content):
                for cell in row[1]:
                    out.extend(_paragraph_inlines(cell[4]))
    return out


def _table_rows(content: list[Any]) -> list[Any]:
    """The rows of a `Table`: its head, its bodies (their own head rows first), its foot."""
    _, _, _, head, bodies, foot = content
    return [*head[1], *(row for body in bodies for row in (*body[2], *body[3])), *foot[1]]


def _joined_inlines(blocks: list[Any]) -> list[Any]:
    """The words of `blocks` as one line."""
    out: list[Any] = []
    for inlines in _paragraph_inlines(blocks):
        if out:
            out.append({"t": "Space"})
        out.extend(inlines)
    return out


def _flat(inlines: list[Any]) -> list[dict[str, Any]]:
    """Every inline of `inlines`, nested ones and a note's included."""
    found: list[dict[str, Any]] = []
    stack = list(reversed(inlines))
    while stack:
        item = stack.pop()
        found.append(item)
        content = item.get("c")
        kind = item.get("t")
        if kind in (
            "Emph",
            "Strong",
            "Underline",
            "SmallCaps",
            "Strikeout",
            "Superscript",
            "Subscript",
        ):
            stack.extend(reversed(content))
        elif kind in ("Link", "Span", "Quoted", "Cite"):
            stack.extend(reversed(content[1]))
        elif kind == "Note":
            stack.extend(reversed(_joined_inlines(content)))
    return found


def _plain(inlines: list[Any]) -> str:
    out: list[str] = []
    for item in _flat(inlines):
        kind = item.get("t")
        if kind == "Str":
            out.append(item["c"])
        elif kind in ("Space", "SoftBreak", "LineBreak"):
            out.append(" ")
        elif kind in ("Math", "Code", "CodeBlock"):
            out.append(item["c"][1])
    return re.sub(r"\s+", " ", "".join(out)).strip()


def _offsets(raw: str) -> list[int]:
    """For each offset in `raw`, the offset in `raw` with runs of whitespace squashed to one
    space (so a span's ends can be moved to the squashed text)."""
    out = [0] * (len(raw) + 1)
    position = 0
    previous_space = False
    for i, ch in enumerate(raw):
        out[i] = position
        space = ch in " \t\r\n\u00a0"
        if not (space and previous_space):
            position += 1
        previous_space = space
    out[len(raw)] = position
    return out


def _is_flat(latex: str) -> bool:
    """An equation typed with no structure: a letter followed by a digit and no script at all."""
    return bool(_FLAT.search(latex)) and "^" not in latex and "_" not in latex


def _marker(number: int, style: str, delim: str) -> str:
    if style in ("LowerAlpha", "UpperAlpha"):
        letter = chr(ord("a") + (number - 1) % 26)
        label = letter.upper() if style == "UpperAlpha" else letter
    elif style in ("LowerRoman", "UpperRoman"):
        label = _roman(number)
        label = label.upper() if style == "UpperRoman" else label
    else:
        label = str(number)
    if delim == "OneParen":
        return f"{label})"
    if delim == "TwoParens":
        return f"({label})"
    return f"{label}."


_ROMAN = (
    (1000, "m"), (900, "cm"), (500, "d"), (400, "cd"), (100, "c"), (90, "xc"), (50, "l"),
    (40, "xl"), (10, "x"), (9, "ix"), (5, "v"), (4, "iv"), (1, "i"),
)  # fmt: skip


def _roman(number: int) -> str:
    out = ""
    for value, symbol in _ROMAN:
        while number >= value:
            out += symbol
            number -= value
    return out or "i"


def _tree_words(tree: dict[str, Any], read: set[int]) -> Counter[str]:
    """The words of pandoc's tree that are in the reading (`read`: `_Reader.read`), the way the
    file's own pass counts the file's (`Facts.words`): text and breaks, no formulas, no alt text;
    a block's end is a space."""
    out: list[str] = []
    stack: list[Any] = [tree.get("blocks", [])]
    meta = tree.get("meta", {})
    for key in reversed(META_KEYS):
        if key in meta:
            stack.extend([" ", meta[key]])
    while stack:
        node = stack.pop()
        if isinstance(node, list):
            stack.extend(reversed(node))
        elif isinstance(node, dict):
            kind = node.get("t")
            if kind in ("Str", "Code", "CodeBlock") and id(node) not in read:
                out.append(" ")
            elif kind in ("Str", "MetaString"):
                out.append(str(node["c"]))
            elif kind in ("Space", "SoftBreak", "LineBreak"):
                out.append(" ")
            elif kind == "Code":
                out.append(node["c"][1])
            elif kind == "CodeBlock":
                out.extend((node["c"][1], " "))
            elif kind in ("Math", "Image", "RawInline", "RawBlock"):
                continue
            elif kind == "DefinitionList":  # a term is no block: a space ends it
                stack.append([[term, {"t": "Space"}, said] for term, said in node["c"]])
            else:
                if kind == "Note":  # the note's words are apart from the words around the mark
                    out.append(" ")
                    stack.append(" ")
                if kind in ("Para", "Plain", "Header", "CodeBlock", "LineBlock"):
                    stack.append(" ")
                if "c" in node:
                    stack.append(node["c"])
        elif isinstance(node, str) and node == " ":
            out.append(" ")
    return Counter("".join(out).split())


def _language(facts: docx_package.Facts) -> str:
    """The document's language as a proposal: where most letters are written, else Word's own
    default, else English; the primary subtag, lower case."""
    tag = facts.language_chars.most_common(1)[0][0] if facts.language_chars else ""
    tag = tag or facts.default_language
    primary = tag.split("-", 1)[0].lower()
    return primary if re.fullmatch(r"[a-z]{2,3}", primary) else "en"


def read(prepared: docx_package.Prepared, tree: dict[str, Any]) -> Reading:
    """The reading of pandoc's `tree` of `prepared`'s working copy. `ReadError` for a tree
    that is too large or too deep."""
    reader = _Reader(prepared)
    facts = prepared.facts
    tables = (node["c"] for node in _nodes(tree.get("blocks", [])) if node.get("t") == "Table")
    reader.table_place = {id(table): n for n, table in enumerate(tables)}
    reader.meta(tree.get("meta", {}))
    reader.blocks(tree.get("blocks", []))
    reader.attach_captions()
    link_internal(
        reader.out.elements, reader.ids, reader.refs, reader.cell_refs, reader.out.fixes,
        caption_refs=reader.caption_refs,
    )  # fmt: skip
    out = reader.out
    out.lang = _language(facts)
    # the coverage rule: every word of the file is in the reading or counted here
    out.unread_words = sum((facts.words - _tree_words(tree, reader.read)).values())
    census = prepared.census
    changes = census.tracked_insertions + census.tracked_deletions
    if changes:
        out.notices.append(make(CHANGES_NOTICE, count=changes))
    if facts.hidden_runs:
        out.notices.append(make(HIDDEN_NOTICE, count=facts.hidden_runs))
    if facts.coloured:  # pandoc keeps no colour, so the file's is counted from its package
        out.notices.append(make(COLOUR_NOTICE, count=facts.coloured))
    if facts.text_boxes:
        out.notices.append(make(BOXES_NOTICE, count=facts.text_boxes))
    if facts.headers_footers:
        out.notices.append(make(HEADERS_NOTICE, count=facts.headers_footers))
    if reader.tables_flattened:
        out.notices.append(make(FLATTENED_NOTICE, count=reader.tables_flattened))
    if facts.rtl_paragraphs:
        out.notices.append(make(RTL_NOTICE, count=facts.rtl_paragraphs))
    objects = facts.smartart + facts.charts + facts.embedded
    if objects:
        out.notices.append(make(OBJECTS_NOTICE, count=objects))
    if out.unread_words:
        out.notices.append(make(SOURCE_UNREAD_NOTICE, count=out.unread_words))
    return out


__all__ = ["ReadError", "read"]

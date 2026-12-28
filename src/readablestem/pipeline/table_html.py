"""`TableGrid` -> one accessible HTML `<table>`. Shared by tables and figure data tables.

Follows the W3C WAI tables tutorial (https://www.w3.org/WAI/tutorials/tables/):

- `<caption>` only when the grid has one (a "Table N" caption found in the PDF; never
  invented). It gets the id `{id_prefix}-caption` so a wrapper can be named by it. A caption
  with maths (`TableGrid.caption_latex`, the page reader's) is written as its words and a
  `<math>` for each formula, as a cell's are; the `<table>` then also gets the caption's
  words, said, as its `aria-label` (and so does the scroll wrapper, `assemble_tables`),
  because browsers do not dependably name a table from MathML.
- The first `header_rows` rows go in `<thead>`, the rest in `<tbody>`.
- Maths in a cell is written as maths in the text is (`assemble.converted_mathml`): the
  sanitized `<math display="inline">`. A header with maths in it also gets the formula's reading
  as its `aria-label` (a cell stores none, so it is made the way `speech.reading_for` makes one
  for a stored equation with no current reading): browsers name a `<th>` from its text,
  never from MathML, and screen readers announce a cell's headers by name. The MathML stays
  in the tree, so a braille display gets the maths. Where no reading can be made the header
  has no name, and the table check `html.table_header_text` says so.
- Header cells are `<th>`: a column header ("col") gets `scope="col"`, or
  `scope="colgroup"` when it is in the first row and spans several columns (the column
  groups are then written as `<colgroup>` elements, which that scope needs); a row
  header ("row") gets `scope="row"`, which also covers every row it spans. A row header
  across the full width of the body is a section heading: the body is split into one
  `<tbody>` per section and it gets `scope="rowgroup"` (the tutorial's irregular
  headers). An empty header cell (the top-left corner) is written as an empty `<td>`.
- `headers`/`id` only when scope cannot say it: a row header after
  data cells in its row (two tables side by side), a column header below the header
  rows, or multi-level column headers whose spans do not nest inside the top row's
  groups. Then every header cell gets an id (`{id_prefix}-r{row}c{col}`) and every
  non-empty data cell lists its headers: its section heading, its column headers (the
  nearest block above it, top to bottom) and its row headers (the nearest block to its
  left, left to right).

A blank or a printed checkbox in a cell or the caption (`inline_text.token_runs_in`, three
underscores or a ballot box) is written as in a page's text, the printed marks hidden from a screen
reader; in a cell the words are "answer blank", since an empty cell is read as "blank".

Untrusted content: cell text and the caption are escaped (`safe_html.escape_text`) and
never read as markup; a maths cell's MathML is written only after `safe_html
.sanitize_mathml` rebuilt it from an allowlisted tree, else the cell's text is shown.
Model HTML is never passed through.

Best effort: a grid with `grid_problems` still renders, and nothing here raises on one.
Cells are placed in reading order (row, then column); a cell whose first slot is taken
is dropped, spans are cut at the grid's edge, at the header rows and at slots already
taken, and a slot no cell covers becomes an empty `<td>`.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass, field
from html import unescape

from readablestem.core.types import (
    EquationFix,
    Link,
    Run,
    ScriptRun,
    TableCell,
    TableGrid,
    inline_marker,
)
from readablestem.pipeline.equation_step import read_latex
from readablestem.pipeline.safe_html import Display, escape_text, sanitize_mathml
from readablestem.pipeline.speech import reading_for
from readablestem.pipeline.table_cells import cell_pieces, part_pieces
from readablestem.pipeline.validate import (
    LatexConversionError,
    check_latex,
    has_errors,
    safe_latex_to_mathml,
)

# The class of the tool's own words (`assemble.AUTHORED_CLASS`: `lang="en"` in a document
# in another language).
AUTHORED_CLASS = "readablestem"
# An id prefix must itself be a plain id, so every id made from it is one too.
_ID_PREFIX = re.compile(r"[A-Za-z][A-Za-z0-9_.:\-]{0,63}")
_TAG = re.compile(r"<[^>]*>")


@dataclass
class _Placed:
    """A cell as it is written: anchored at (row, col), with its spans after clipping."""

    cell: TableCell
    row: int
    col: int
    rows: int
    cols: int

    @property
    def is_header(self) -> bool:
        return self.cell.header is not None and not self.cell.is_empty

    @property
    def is_data(self) -> bool:
        return not self.is_header and not self.cell.is_empty

    def columns(self) -> range:
        return range(self.col, self.col + self.cols)


@dataclass
class _Layout:
    """Every slot of the grid mapped to the cell written there."""

    rows: int
    cols: int
    header_rows: int
    placed: list[_Placed] = field(default_factory=list)
    owner: dict[tuple[int, int], _Placed] = field(default_factory=dict)

    @classmethod
    def of(cls, grid: TableGrid) -> _Layout:
        # Header rows that leave no body row are ignored (a grid problem, rendered flat).
        header_rows = grid.header_rows if grid.header_rows < grid.rows else 0
        layout = cls(grid.rows, grid.cols, header_rows)
        order = sorted(
            range(len(grid.cells)), key=lambda i: (grid.cells[i].row, grid.cells[i].col, i)
        )
        for index in order:
            layout._place(grid.cells[index])
        return layout

    def _place(self, cell: TableCell) -> None:
        row, col = cell.row, cell.col
        if row >= self.rows or col >= self.cols or (row, col) in self.owner:
            return
        rows = min(cell.row_span, self.rows - row)
        if row < self.header_rows < row + rows:
            rows = self.header_rows - row  # a header cell never spans into the body
        cols = min(cell.col_span, self.cols - col)
        cols = next((k for k in range(1, cols) if (row, col + k) in self.owner), cols)
        for r in range(row + 1, row + rows):
            if any((r, c) in self.owner for c in range(col, col + cols)):
                rows = r - row
                break
        placed = _Placed(cell, row, col, rows, cols)
        self.placed.append(placed)
        for r in range(row, row + rows):
            for c in range(col, col + cols):
                self.owner[(r, c)] = placed

    def at(self, row: int, col: int) -> _Placed | None:
        return self.owner.get((row, col))

    def anchored(self, row: int, col: int) -> _Placed | None:
        placed = self.owner.get((row, col))
        return placed if placed is not None and (placed.row, placed.col) == (row, col) else None

    # ----- structure

    def is_section(self, placed: _Placed) -> bool:
        """A row header across the whole body width: a heading for the rows below it."""
        return (
            placed.is_header
            and placed.cell.header == "row"
            and placed.row >= self.header_rows
            and placed.col == 0
            and placed.cols == self.cols
            and self.cols > 1
        )

    def section_rows(self) -> list[int]:
        return sorted(p.row for p in self.placed if self.is_section(p))

    def top_groups(self) -> list[range]:
        """The column ranges the first row's cells cover, left to right (a slot no
        cell covers is a group of its own)."""
        groups: list[range] = []
        col = 0
        while col < self.cols:
            placed = self.at(0, col)
            width = placed.cols - (col - placed.col) if placed is not None else 1
            groups.append(range(col, col + width))
            col += width
        return groups

    def colgroup_headers(self) -> bool:
        """The first header row has a column header spanning several columns."""
        return self.header_rows > 0 and any(
            p.row == 0 and p.cols > 1 and p.is_header and p.cell.header == "col"
            for p in self.placed
        )


def _needs_ids(layout: _Layout) -> bool:
    """True when `scope` cannot express which headers apply to which cells (see the
    module docstring), so the table is written with `headers`/`id` instead."""
    boundaries = {g.start for g in layout.top_groups()} if layout.header_rows > 1 else set()
    for placed in layout.placed:
        if not placed.is_header:
            continue
        if placed.cell.header == "col":
            if placed.row >= layout.header_rows:
                return True  # a column header below the header rows
            if placed.row > 0 and any(b in boundaries for b in placed.columns()[1:]):
                return True  # crosses a group of the first header row
        elif not layout.is_section(placed):
            left = (layout.at(placed.row, c) for c in range(placed.col))
            if any(other is not None and other.is_data for other in left):
                return True  # a row header after data cells in its row
    return False


def render_table(
    grid: TableGrid,
    *,
    id_prefix: str,
    math_display: Display = "inline",
    marked: frozenset[tuple[int, int]] = frozenset(),
    name: str | None = None,
) -> str:
    """The grid as one `<table>` element (see the module docstring). `id_prefix` must be
    unique in the document (e.g. the element id); every id written starts with it.
    `name`: what a table with no caption is called (`assemble_tables.table_names`), said.
    `marked` is for the review card only: the (row, column) of
    cells that get `class="cell-differs"`; no output of the document passes it."""
    if not _ID_PREFIX.fullmatch(id_prefix):
        raise ValueError("id_prefix must be a plain id (a letter, then letters, digits, -_.:)")
    layout = _Layout.of(grid)
    if not grid.is_data:
        return _layout_table(layout, math_display)
    writer = _Writer(layout, id_prefix, math_display, ids=_needs_ids(layout), marked=marked)
    caption = _caption_html(grid, writer) if grid.caption and grid.caption.strip() else None
    named = caption is not None and "<math" in caption
    label = f' aria-label="{escape_text(" ".join((grid.caption or "").split()))}"' if named else ""
    if caption is None and name:
        label = f' aria-label="{escape_text(name)}"'
    parts = [f"<table{label}>"]
    if caption is not None:
        parts.append(f'<caption id="{id_prefix}-caption">{caption}</caption>')
    if layout.colgroup_headers():
        for group in layout.top_groups():
            span = f' span="{len(group)}"' if len(group) > 1 else ""
            parts.append(f"<colgroup{span}></colgroup>")
    if layout.header_rows:
        parts.append(f"<thead>{writer.rows(range(layout.header_rows))}</thead>")
    starts = [layout.header_rows, *(r for r in layout.section_rows() if r > layout.header_rows)]
    for start, end in zip(starts, [*starts[1:], layout.rows], strict=True):
        if end > start:
            parts.append(f"<tbody>{writer.rows(range(start, end))}</tbody>")
    parts.append("</table>")
    return "".join(parts)


def text_latex(piece: str) -> str | None:
    """Words of a caption as LaTeX (`\\text{}`), or None when they print a character
    `\\text{}` cannot carry (`~ { } ^ \\`)."""
    if re.search(r"[\\{}^~]", piece):
        return None
    words = re.sub(r"([%#&_$])", r"\\\1", " ".join(piece.split()))
    lead = " " if piece[:1].isspace() else ""
    trail = " " if piece[-1:].isspace() else ""
    return f"\\text{{{lead}{words}{trail}}}"


def caption_has_maths(grid: TableGrid) -> bool:
    """Is the caption written with MathML (`render_table`)? Then the table and its scroll box
    are named by the caption's words, said (`assemble_tables._scroll_attrs`)."""
    if not grid.caption_latex or not (grid.caption and grid.caption.strip()):
        return False
    writer = _Writer(_Layout.of(grid), "", "inline", ids=False)
    return _caption_with_maths(grid, writer) is not None


def _caption_with_maths(grid: TableGrid, writer: _Writer) -> str | None:
    """The caption's words and a `<math>` for each formula; None when it holds none, or one of
    its formulas or links has no place there."""
    links = grid.caption_links
    mixed = writer.words_and_maths_of(grid.caption_latex, grid.caption or "", links)
    return mixed if mixed is not None and "<math" in mixed else None


def _caption_html(grid: TableGrid, writer: _Writer) -> str:
    """The table's caption as HTML: with maths (`TableGrid.caption_latex`), its words and a
    `<math>` for each formula; otherwise its words on one line, with the links of a Word or
    LaTeX source's caption (offsets into `caption`, so only while the words are as the reader
    made them). A caption whose formulas do not all convert is written as its words, said."""
    if (mixed := _caption_with_maths(grid, writer)) is not None:
        return mixed
    from readablestem.pipeline.inline_text import render_words  # it imports us

    words = " ".join((grid.caption or "").split())
    return render_words(words, grid.caption_links if words == grid.caption else ())


def _layout_table(layout: _Layout, math_display: Display) -> str:
    """A layout table (`is_data` False): cells only, no headers, marked presentational."""
    writer = _Writer(layout, "", math_display, ids=False, plain=True)
    return f'<table role="presentation">{writer.rows(range(layout.rows))}</table>'


@dataclass
class _Writer:
    layout: _Layout
    id_prefix: str
    math_display: Display
    ids: bool  # write headers/id (irregular table)
    plain: bool = False  # layout table: every cell a <td>, no scope
    marked: frozenset[tuple[int, int]] = frozenset()  # cells to mark (the review card)

    def rows(self, rows: range) -> str:
        return "".join(f"<tr>{self.row(r)}</tr>" for r in rows)

    def row(self, row: int) -> str:
        cells = []
        for col in range(self.layout.cols):
            placed = self.layout.at(row, col)
            if placed is None:
                cells.append("<td></td>")  # a hole: no cell covers this slot
            elif (placed.row, placed.col) == (row, col):
                cells.append(self.cell(placed))
        return "".join(cells)

    def cell(self, placed: _Placed) -> str:
        attrs = ""
        header = placed.is_header and not self.plain
        if header and self.ids:
            attrs += f' id="{self.header_id(placed)}"'
        if header:
            attrs += f' scope="{self.scope(placed)}"'
        if placed.rows > 1:
            attrs += f' rowspan="{placed.rows}"'
        if placed.cols > 1:
            attrs += f' colspan="{placed.cols}"'
        if self.ids and placed.is_data and not self.plain:
            headers = self.headers_of(placed)
            if headers:
                attrs += f' headers="{" ".join(headers)}"'
        if (placed.row, placed.col) in self.marked:
            attrs += ' class="cell-differs"'
        tag = "th" if header else "td"
        content = self.content(placed.cell)
        if header and "<math" in content:
            # Browsers give a header cell no name from MathML, and screen readers announce a
            # column's or a row's header by its name as they move through the cells. The
            # name is the cell's reading; the MathML itself stays exposed (a braille display
            # needs it).
            name = self.marked_parts(placed.cell, said=True) or self.reading(
                placed.cell.mathml or ""
            )
            if name:
                attrs += f' aria-label="{escape_text(name)}"'
        return f"<{tag}{attrs}>{content}</{tag}>"

    def reading(self, mathml: str) -> str:
        """The words for a formula: what `speech.reading_for` says for an equation with no
        current stored reading, which is the way the text's equations are read where theirs
        is old. "" when none can be made."""
        said = reading_for(EquationFix(latex="", mathml=mathml, speech=""))
        return " ".join(said.split())

    def math(self, mathml: str) -> str | None:
        """One formula as the text writes an equation (`assemble.converted_mathml`), or None
        when it cannot be shown."""
        return sanitize_mathml(mathml, display=self.math_display)

    def scope(self, placed: _Placed) -> str:
        if placed.cell.header == "col":
            if placed.row == 0 and placed.cols > 1 and self.layout.colgroup_headers():
                return "colgroup"
            return "col"
        return "rowgroup" if self.layout.is_section(placed) else "row"

    def content(self, cell: TableCell) -> str:
        """What a cell holds: its words, formula, or both, with the footnote marks at its end,
        then the transcriber's notes the student's page shows (`inline_text.student_notes`),
        inside the words of a text cell and after a cell of maths."""
        from readablestem.pipeline import inline_text  # it imports us

        notes = inline_text.student_notes(cell.notes)
        if cell.mathml:
            written = self.words_and_maths(cell) or self.math(cell.mathml)
            if written is not None:
                marks = "" if cell.marks_at is None else f" {self.words(cell, cell.marks_at)}"
                return written + marks + "".join(inline_text.note_block(n) for n in notes)
        return self.words(cell)

    def words(self, cell: TableCell, first: int = 0) -> str:
        """A cell's text from offset `first` on, its bold, italic, code, links, notes, raised
        marks, blanks and checkboxes written as a page's are."""
        from readablestem.pipeline import inline_text  # it imports us

        text = cell.text[first:]

        def here[S: (Link, Run, ScriptRun)](spans: Sequence[S]) -> list[S]:
            return [
                s.model_copy(update={"start": s.start - first, "end": s.end - first})
                for s in spans
                if s.start >= first
            ]

        links, runs, scripts = here(cell.links), here(cell.runs), here(cell.script_runs)
        notes = [] if first else cell.notes
        shown = inline_text.student_notes(notes)
        if not (links or runs or scripts or shown or inline_text.TOKEN_RE.search(text)):
            return escape_text(text)
        holder = inline_text.words_holder(
            text, links, runs, scripts, blank=inline_text.CELL_BLANK_WORDS
        ).model_copy(update={"notes": notes})
        return inline_text.render_inline_text(text, element=holder, equation=lambda _id: None)

    def words_and_maths(self, cell: TableCell) -> str | None:
        """A cell of words with formulas in it as its words and a `<math>` for each formula
        (`table_cells.cell_pieces`), or None: a cell that is only maths, or only words, or one
        of whose formulas does not convert, is written whole."""
        from readablestem.pipeline import inline_text  # it imports us

        if (marked := self.marked_parts(cell)) is not None:
            return marked
        return self.words_and_maths_of(cell.latex, blank=inline_text.CELL_BLANK_WORDS)

    def marked_parts(self, cell: TableCell, *, said: bool = False) -> str | None:
        """A maths cell of which something is struck, handwritten, bold, italic or highlighted
        (`TableCell.parts`), written as a paragraph with formulas in it is; None for any other,
        or when a formula in it does not convert. `said`: as plain words, its formulas read."""
        from readablestem.pipeline import inline_text  # it imports us

        if not cell.parts or read_latex(" ".join(p.latex for p in cell.parts)) != cell.latex:
            return None
        text = ""
        runs: list[Run] = []
        maths: dict[str, str] = {}
        for part in cell.parts:
            start = len(text)
            for piece in part_pieces(part.latex):
                if piece.kind == "text":
                    text += piece.value
                    continue
                if (mathml := self.formula(piece.value)) is None:
                    return None
                name = f"m{len(maths)}"
                maths[name] = escape_text(self.reading(mathml)) if said else mathml
                text += inline_marker(name)
            runs += [Run(kind=mark, start=start, end=len(text)) for mark in part.marks]
        runs += [Run(kind="break", start=i, end=i + 1) for i, c in enumerate(text) if c == "\n"]
        holder = inline_text.words_holder(text, (), runs, blank=inline_text.CELL_BLANK_WORDS)
        written = inline_text.render_inline_text(text, element=holder, equation=maths.get)
        return " ".join(unescape(_TAG.sub("", written)).split()) if said else written

    def formula(self, latex: str) -> str | None:
        """One formula of a cell as `<math>`, or None when it does not convert."""
        latex = read_latex(latex)
        if has_errors(check_latex(latex)):
            return None  # e.g. a `\\ce` outside the subset: never a half-read formula
        try:
            return self.math(safe_latex_to_mathml(latex, "inline"))
        except LatexConversionError:
            return None

    def words_and_maths_of(
        self, latex: str | None, said: str = "", links: Sequence[Link] = (), *, blank: str = ""
    ) -> str | None:
        """`words_and_maths` for one line of LaTeX with its words in `\\text{}` (a cell's, or a
        caption's: `TableGrid.caption_latex`). `links` are offsets into `said`, the same line with
        its formulas in words: each is written on its words, and None when one covers a formula.
        `blank`: what a blank in it is called (`inline_text.words_holder`)."""
        from readablestem.pipeline import inline_text  # it imports us

        pieces = cell_pieces(latex)
        if pieces is None:
            return None
        parts: list[str] = []
        at = placed = 0
        for piece in pieces:
            if piece.kind == "text":
                start = said.find(piece.value, at) if links else 0
                if start < 0:
                    return None
                at = start + len(piece.value)
                here = [
                    k.model_copy(update={"start": k.start - start, "end": k.end - start})
                    for k in links
                    if start <= k.start and k.end <= at
                ]
                placed += len(here)
                parts.append(inline_text.render_words(piece.value, here, blank=blank))
                continue
            if (mathml := self.formula(piece.value)) is None:
                return None
            parts.append(mathml)
        return "".join(parts) if placed == len(links) else None

    def header_id(self, placed: _Placed) -> str:
        return f"{self.id_prefix}-r{placed.row}c{placed.col}"

    # ----- headers/id for irregular tables

    def headers_of(self, data: _Placed) -> list[str]:
        found: list[_Placed] = []
        section = self.section_above(data)
        if section is not None:
            found.append(section)
        column = [h for col in data.columns() for h in self.scan(data, col, up=True)]
        found += sorted(column, key=lambda h: (h.row, h.col))
        row = [h for r in range(data.row, data.row + data.rows) for h in self.scan(data, r)]
        found += sorted(row, key=lambda h: (h.col, h.row))
        ids: list[str] = []
        for header in found:
            header_id = self.header_id(header)
            if header_id not in ids:
                ids.append(header_id)
        return ids

    def section_above(self, data: _Placed) -> _Placed | None:
        for row in range(data.row - 1, self.layout.header_rows - 1, -1):
            placed = self.layout.anchored(row, 0)
            if placed is not None and self.layout.is_section(placed):
                return placed
        return None

    def scan(self, data: _Placed, line: int, *, up: bool = False) -> list[_Placed]:
        """The nearest block of headers above (`up`, in column `line`) or to the left (in
        row `line`) of a data cell: data cells before the block are passed over, the
        first data cell after it ends the scan. Headers of the other direction and
        section headings are passed over."""
        wanted = "col" if up else "row"
        start = data.row - 1 if up else data.col - 1
        found: list[_Placed] = []
        for i in range(start, -1, -1):
            placed = self.layout.at(i, line) if up else self.layout.at(line, i)
            if placed is None or placed is data:
                continue
            if placed.is_header:
                wanted_here = placed.cell.header == wanted and not self.layout.is_section(placed)
                if wanted_here and placed not in found:
                    found.append(placed)
            elif placed.is_data and found:
                break
        return found

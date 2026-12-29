"""How `assemble` writes a TABLE element (owned by the tables-step builder).

`render_table_element` is the one place a table element becomes HTML, so table work
lands here and not in `assemble.py`. It writes:

- a rebuilt table, when the fix has a usable one (`Fix.table`, its status not in
  `KEPT_ORIGINAL_STATUSES`, a data table): `table_html.render_table` inside a wrapper
  that scrolls sideways on a narrow screen (WCAG 1.4.10 lets a data table keep its two
  dimensions). Whether a table is wider than the screen is only known in the reader's
  browser, and the file works without scripts, so every rebuilt table gets the wrapper:
  a narrow one simply does not scroll. A table that may be too wide for a 320 px screen
  (`estimate_min_width_em`) also takes focus, so keyboard users can scroll it, and is a
  named group (the caption, else "Untitled table"), so the extra tab stop says what it is. A
  table with no caption of its own gets the element's "Table N" caption, which layout
  took out of the text, so the caption is never lost;
- a grid that is not a table of data (`TableGrid.is_data` False: the model said so,
  `table_step.text_grid`), its cells' text in reading order (`text_grid`,
  `render_text`): a list when every cell is a short term, a description list when it is
  two columns of a term and its text, else one paragraph per cell; no table, no image;
- otherwise the image of the table, kept and flagged like a figure or an equation that
  was not converted: a fixed alt text, the caption, a border and a "Not converted."
  note (never colour alone). `data-reason` says why (a step's reason, or
  "no_fix" / "no_output" from assembly).

A table that goes on from the page before (`REASON_CONTINUED`) is written with the header rows
of the part before it, when it has none of its own and the columns are the same
(`carry_headers`), so a screen reader names the columns of every part. The stored grids are
not changed: the header rows are added when the page is written.

A table's caption (`Element.caption`, copied to `TableGrid.caption`) and its cells are
plain text: layout puts no inline-equation markers in them (maths in a cell is
`TableCell.latex`/`mathml`), so both are written escaped. The page reader's captions keep their
formulas (`TableGrid.caption_latex`): they are written as MathML, as a cell's are, and the
table and its scroll box are named by the caption's words, said (`aria-label`), not by the
caption element.

Rendering depends on the stored element and fix only, never on `ConversionOptions`: the
review screen re-renders a stored result without them (web/review.py `rerender_html`).
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterable, Mapping
from typing import Protocol

from readablestem.core.types import (
    KEPT_ORIGINAL_STATUSES,
    MAX_TABLE_ROWS,
    Element,
    Fix,
    Kind,
    TableCell,
    TableGrid,
    grid_problems,
)
from readablestem.pipeline import inline_text, student_sheet
from readablestem.pipeline.layout.shared import REASON_CONTINUED
from readablestem.pipeline.safe_html import escape_text
from readablestem.pipeline.table_html import caption_has_maths, render_table

_NOT_ID = re.compile(r"[^A-Za-z0-9_.:\-]")

TABLE_NOT_CONVERTED_ALT = "Table not converted"
TABLE_NOTE = "Shown as an image of the original."
TABLE_FLAG_LABEL = "Not converted."
# A table estimated at least this wide (em of the body text) may not fit a 320 CSS px
# screen: the column is then 288 px, 16 em of the 18 px body text. The estimate counts
# 0.6 em a character (system-ui averages about 0.5, bold header text a little more) and
# 1.4 em of padding and borders a cell, so it errs wide: one more tab stop is cheap, a
# table that overflows without one cannot be scrolled from the keyboard.
WIDE_TABLE_EM = 13.0
_CHAR_EM = 0.6
_CELL_EDGES_EM = 1.4  # 0.6 em padding either side, and the borders
_MATH_SCALE = 1.1  # maths is set at 1.1 em (student_sheet.EQUATION)


class RenderContext(Protocol):
    """What `assemble`'s renderer offers a feature module (it implements all of it)."""

    def id_attr(self, element_id: str) -> str:
        """' id="..."' the first time an element id is used, else ""."""
        ...

    def image_alt(self, element: Element, default: str) -> str:
        """The alt text of an item shown as an image: the instructor's description in
        words when there is one, else `default`."""
        ...

    def original(self, element: Element, alt: str) -> str:
        """The element's crop as an <img alt> (or its text when there is no crop)."""
        ...

    def kept_figure(self, image: str, caption: str = "") -> str:
        """The `<figure>` of a flagged block."""
        ...

    def flag_block(self, element: Element, reason: str, body: str, label: str, note: str) -> str:
        """`body` outlined and labelled as not converted, with a note (role="note")."""
        ...

    def add_style(self, name: str, css: str) -> None:
        """Add CSS to this document's stylesheet (once per name)."""
        ...


# Spacing accents a text layer may give for maths accents (as tables._ACCENTS).
_SPACING_ACCENTS = frozenset("\u02c6\u02dc\u00af\u02d9\u00a8\u02c7\u02d8")
# A superscript character with a baseline digit right after it: the numerator of a
# stacked fraction, raised, before its denominator (K = ¹2mv² for K = ½mv²).
_STACKED_DIGITS = re.compile("[\u00b9\u00b2\u00b3\u2070\u2074-\u2079][0-9]")


def flattened_maths(cell: TableCell) -> bool:
    """Does this cell of the grid read from the PDF hold maths its text gives flat, so it
    must not be shown as it is: an arrow over a symbol (U+20D0-U+20FF), another accent (a
    combining mark or a spacing accent, as TeX draws a hat) on a word of at most three
    letters (a maths symbol, "mv" with its arrow; an accented word such as "Mu\u00a8ller"
    from an OT1 font is text), a stacked fraction (a raised digit before a baseline one),
    or a raised run written "^(...)". A maths cell (`latex`) and a superscript on its own
    ("m/s\u00b2", "10\u2075") read fine. Pure: the text is all it looks at."""
    if cell.latex is not None or not cell.text:
        return False
    text = cell.text
    if "^(" in text or _STACKED_DIGITS.search(text):
        return True
    for word in text.split():
        if any("\u20d0" <= ch <= "\u20ff" for ch in word):
            return True
        accented = any(unicodedata.category(ch) == "Mn" or ch in _SPACING_ACCENTS for ch in word)
        if accented and sum(ch.isalpha() for ch in word) <= 3:
            return True
    return False


def flattened_cells(grid: TableGrid) -> list[TableCell]:
    """The cells of a grid read from the PDF (source "local") that hold flattened maths;
    none for a model's grid, whose maths cells are LaTeX."""
    if grid.source != "local":
        return []
    return [c for c in grid.cells if flattened_maths(c)]


def rebuilt_grid(fix: Fix | None) -> TableGrid | None:
    """The grid to write as a table, or None when the image is kept. A grid read from the
    PDF with flattened maths in it is never written (`flattened_cells`): "K = 12mv2"
    for K = ½mv² would read as something else; the image is kept until a
    reviewer writes those cells as LaTeX."""
    if fix is None or fix.status in KEPT_ORIGINAL_STATUSES or fix.table is None:
        return None
    grid = fix.table.grid
    if flattened_cells(grid):
        return None
    return grid if grid.is_data and grid.cells else None


def text_grid(fix: Fix | None) -> TableGrid | None:
    """The grid to write as text (not a table of data), or None. Never one with flattened
    maths (it would read as something else) or with no text."""
    if fix is None or fix.status in KEPT_ORIGINAL_STATUSES or fix.table is None:
        return None
    grid = fix.table.grid
    if grid.is_data or flattened_cells(grid) or not any(_said(c) for c in grid.cells):
        return None
    return grid


# A cell of a grid written as text is a term (a list item) when it is this many words or
# fewer (as `tables.TERM_GRID_WORDS`).
TERM_WORDS = 4


def _said(cell: TableCell) -> str:
    return " ".join(cell.text.split())


def text_html(grid: TableGrid, caption: str | None = None) -> str:
    """A grid that is not a table of data, as what its cells say in reading order (row
    by row, left to right), keeping their meaning: two columns whose every row is a short
    term and its text -> a description list (a term and what goes with it stay
    together); every cell a short term -> a list; anything else -> one paragraph per
    cell. The caption ("Table 3 ...", taken out of the text by layout) comes first, as a
    paragraph. All text is escaped, its blanks and checkboxes written as a page's
    (`inline_text.render_words`)."""
    words = inline_text.render_words
    order = sorted(grid.cells, key=lambda c: (c.row, c.col))
    said = [(c, _said(c)) for c in order if _said(c)]
    parts = [f"<p>{words(' '.join(caption.split()))}</p>"] if caption else []
    rows: dict[int, list[str]] = {}
    for cell, text in said:
        rows.setdefault(cell.row, []).append(text)
    pairs = list(rows.values())
    if grid.cols == 2 and all(len(t) == 2 and len(t[0].split()) <= TERM_WORDS for t in pairs):
        items = "".join(f"<dt>{words(term)}</dt><dd>{words(text)}</dd>" for term, text in pairs)
        parts.append(f"<dl>{items}</dl>")
    elif all(len(text.split()) <= TERM_WORDS for _, text in said):
        parts.append("<ul>" + "".join(f"<li>{words(t)}</li>" for _, t in said) + "</ul>")
    else:
        parts.extend(f"<p>{words(text)}</p>" for _, text in said)
    return "".join(parts)


def id_prefix(element_id: str) -> str:
    """The element id as a prefix `render_table` accepts (ids are "p1-e3" already)."""
    prefix = _NOT_ID.sub("-", element_id)[:64]
    return prefix if prefix[:1].isalpha() else f"t{prefix}"[:64]


def _text_width_em(text: str) -> float:
    """Width of the longest word of `text` (a table cell wraps between words only)."""
    return max((len(word) for word in text.split()), default=0) * _CHAR_EM


def estimate_min_width_em(grid: TableGrid) -> float:
    """Approximate narrowest width of the rendered table, in em of the body text: per
    column its widest unbreakable content (the longest word, or the whole of a maths
    cell), plus each cell's padding and borders. A spanning cell wider than the columns
    it covers widens them. Errs wide on purpose (see `WIDE_TABLE_EM`)."""
    from readablestem.pipeline.assemble import estimate_width_em  # assemble imports this module

    def content_em(cell: TableCell) -> float:
        if cell.mathml:
            return estimate_width_em(cell.mathml) * _MATH_SCALE
        return _text_width_em(cell.text)

    columns = [0.0] * grid.cols
    spanning = []
    for cell in grid.cells:
        if cell.col >= grid.cols:
            continue
        if cell.col_span == 1:
            columns[cell.col] = max(columns[cell.col], content_em(cell))
        else:
            spanning.append(cell)
    for cell in spanning:
        covered = range(cell.col, min(cell.col + cell.col_span, grid.cols))
        room = sum(columns[c] for c in covered) + _CELL_EDGES_EM * (len(covered) - 1)
        extra = content_em(cell) - room
        for c in covered if extra > 0 else ():
            columns[c] += extra / len(covered)
    return sum(columns) + _CELL_EDGES_EM * grid.cols


def _scroll_attrs(grid: TableGrid, prefix: str, name: str | None = None) -> str:
    """Attributes that make a wide table's box a named tab stop ("" if not wide).

    `.table-scroll` scrolls sideways when the table is wider than the screen (WCAG
    1.4.10: the table scrolls, not the page). Keyboard users can only scroll a box that
    can take focus (axe `scrollable-region-focusable`), but a tab stop on every small
    table would make a long document tedious to tab through, so only tables that may be
    too wide for a phone get one, named by the caption (else `name`, `table_names`), as
    equations do.
    """
    if estimate_min_width_em(grid) < WIDE_TABLE_EM:
        return ""
    if grid.caption and grid.caption.strip():
        label = (
            f'aria-label="{escape_text(" ".join(grid.caption.split()))}"'
            if caption_has_maths(grid)
            else f'aria-labelledby="{prefix}-caption"'
        )
    else:
        label = f'aria-label="{escape_text(name or "Untitled table")}"'
    return f' role="group" {label} tabindex="0"'


def _row_said(grid: TableGrid, row: int) -> list[str]:
    cells = sorted((c for c in grid.cells if c.row == row), key=lambda c: c.col)
    return [" ".join(c.text.split()) for c in cells]


def repeats_header(before: TableGrid, grid: TableGrid) -> bool:
    """Do the first rows of `grid` say what the header rows of `before` say?"""
    rows = range(min(before.header_rows, grid.rows))
    return all(_row_said(before, r) == _row_said(grid, r) for r in rows)


def _under_header(before: TableGrid, grid: TableGrid) -> TableGrid | None:
    """`grid` with the header rows of `before` above it, all of them; None when that would
    not make a valid grid of the same columns (a different number of columns, a header that
    `grid` already repeats without marking it, a table too tall)."""
    rows = before.header_rows
    top = [c for c in before.cells if c.row < rows]
    if before.cols != grid.cols or grid.rows + rows > MAX_TABLE_ROWS:
        return None
    if any(c.row + c.row_span > rows for c in top):
        return None  # a header cell that reaches into the body: all of it or none
    if repeats_header(before, grid):
        return None  # its own header again, not marked as one: a second would repeat it
    # What is carried is the text and meaning of the cells: not where they stood on the other
    # page, and not the equation element that reads one (it stays with the first part).
    carried = [c.model_copy(update={"bbox": None, "equation_id": None}) for c in top]
    cells = [*carried, *(c.model_copy(update={"row": c.row + rows}) for c in grid.cells)]
    out = grid.model_copy(
        update={
            "rows": grid.rows + rows,
            "cells": cells,
            "header_rows": rows,
            "header_source": before.header_source,
        }
    )
    return None if grid_problems(out) else out


def carry_headers(
    elements: Iterable[Element], fixes: Mapping[str, Fix]
) -> tuple[dict[str, TableGrid], list[Element]]:
    """The header rows of a table carried into the parts that go on from it: (the grid each
    part is written with, by element id; the parts that have no header and could not be
    given one). A part is a table element marked `REASON_CONTINUED`, written as a table, with
    no header row of its own. The table it goes on from is the last table of the page before,
    as written, so a table of three pages carries its header to the third from the second.
    Where the part before has no header row nothing is carried and nothing is said: the whole
    table has none. `elements` in reading order."""
    last_on_page: dict[int, TableGrid | None] = {}
    carried: dict[str, TableGrid] = {}
    refused: list[Element] = []
    for element in elements:
        if element.kind is not Kind.TABLE:
            continue
        grid = rebuilt_grid(fixes.get(element.id))
        before = last_on_page.get(element.page - 1)
        if (
            grid is not None
            and REASON_CONTINUED in element.reasons
            and before is not None
            and before.header_rows
            and not grid.header_rows
        ):
            joined = _under_header(before, grid)
            if joined is None:
                refused.append(element)
            else:
                carried[element.id] = grid = joined
        last_on_page[element.page] = grid
    return carried, refused


def table_names(elements: Iterable[Element], fixes: Mapping[str, Fix]) -> dict[str, str]:
    """The name of each table written as a table that has no caption, by element id, so a
    screen reader's list of tables and regions tells them apart: a part that goes on from a
    captioned table on the page before (`REASON_CONTINUED`) is "<that caption>, continued";
    any other is "Untitled table 1 of 2", counted over the tables with no name of their own
    ("Untitled table" when there is one), never "Table 2": that is another table's printed
    number. A caption is never invented: the name is said, not shown.
    `elements` in reading order."""
    written = [
        (element, grid)
        for element in elements
        if element.kind is Kind.TABLE
        and text_grid(fix := fixes.get(element.id)) is None
        and (grid := rebuilt_grid(fix)) is not None
    ]
    names: dict[str, str] = {}
    untitled: list[str] = []
    named_on_page: dict[int, str] = {}  # the caption of the last table of a page, if it has one
    for element, grid in written:
        caption = " ".join((grid.caption or element.caption or "").split())
        before = named_on_page.get(element.page - 1)
        if not caption and before and REASON_CONTINUED in element.reasons:
            names[element.id] = f"{before}, continued"
            caption = before
        elif not caption:
            untitled.append(element.id)
        if caption:
            named_on_page[element.page] = caption
        else:
            named_on_page.pop(element.page, None)
    for number, element_id in enumerate(untitled, 1):
        count = f" {number} of {len(untitled)}" if len(untitled) > 1 else ""
        names[element_id] = f"Untitled table{count}"
    return names


def render_table_element(
    element: Element,
    fix: Fix | None,
    ctx: RenderContext,
    carried: TableGrid | None = None,
    name: str | None = None,
) -> str:
    """`carried`: the grid with the header rows of the part before it (`carry_headers`).
    `name`: what the table is called when it has no caption (`table_names`)."""
    written = text_grid(fix)
    if written is not None:
        caption = written.caption or element.caption
        return f"<div{ctx.id_attr(element.id)}>{text_html(written, caption)}</div>"
    grid = carried or rebuilt_grid(fix)
    if grid is not None:
        ctx.add_style("table", student_sheet.TABLE)
        if any(inline_text.student_notes(c.notes) for c in grid.cells):
            ctx.add_style(inline_text.NOTE_CLASS, student_sheet.NOTE)
        prefix = id_prefix(element.id)
        if not (grid.caption and grid.caption.strip()) and element.caption:
            # Layout took the "Table N" caption out of the text, so a proposal without it
            # (an edited grid) would lose it: it is the table's caption either way.
            grid = grid.model_copy(update={"caption": element.caption})
        table = render_table(grid, id_prefix=prefix, name=name)
        attrs = ctx.id_attr(element.id) + _scroll_attrs(grid, prefix, name)
        return f'<div class="table-scroll"{attrs}>{table}</div>'
    if fix is None:
        reason = "no_fix"
    elif fix.status in KEPT_ORIGINAL_STATUSES:
        reason = fix.reason or ""
    elif fix.table is not None and flattened_cells(fix.table.grid):
        reason = "flattened_maths"
    else:
        reason = "no_output"
    caption = (
        f"<figcaption>{inline_text.render_words(' '.join(element.caption.split()))}</figcaption>"
        if element.caption and element.caption.strip()
        else ""
    )
    alt = ctx.image_alt(element, TABLE_NOT_CONVERTED_ALT)
    body = ctx.kept_figure(ctx.original(element, alt), caption)
    return ctx.flag_block(element, reason, body, TABLE_FLAG_LABEL, TABLE_NOTE)

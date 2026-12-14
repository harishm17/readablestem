"""Table step: a detected data table -> a rebuilt grid, checked against the PDF's words.

`pipeline.run` calls it like the other steps, on a pool thread with the table's crop:
`rebuild(element, png, *, client, settings, context_text) -> Fix` with `kind=Kind.TABLE`,
the proposal on `Fix.table` and every model call on `Fix.calls`. The options in force
(`pipeline.options.current()`) say whether rebuilding is on (`ConversionOptions.tables`,
FEATURE_TABLES). When it is off the table is kept as an image of the table with a
required decision, FAILED "table_not_rebuilt", decided before any model work.

Routing (the equation step's shape): the main model reads the crop, first and once,
through `models.router.call_with_fallback`, so an outage on the main model falls back to the
cheap one. A reading by the cheap model alone is never accepted, and two readings by the same
cheap model are no independent check, so a table is not started on the cheap model; the cheap
answer that stands after an outage (or for a table the main model's output room cannot hold,
below) carries the check `fallback_not_reread` and asks, "not a data table" verdicts included.
Every attempt's `ModelCall` is on the fix. `BudgetExceeded` propagates: the orchestrator
decides what happens to the rest of the document.

The model sees the crop, the "Table N" caption and the neighbouring text
(`context_text`), which the client fences as untrusted data. It is not sent the PDF's own
words for the table (`Element.table`, the local grid): they are what its answer is
checked against, as the equation step keeps an equation's text layer from the model. A
model that copied them could pass the checks with a flattened exponent (10⁵ is "105" in
most text layers).

With `TABLE_FILE_FACTS` (`Settings.table_file_facts`, off) the request is another one: it also
carries the words the PDF prints inside the table's box with their places (`words`, from
`layout.table_words`: left, top, right and bottom edge in pixels of the crop, a raised digit
written raised), fenced with the rest, under the prompt `table_facts` (`FACTS_PROMPT_NAME`).
The words are what the file states, so they are for which characters, digits and exponents a
cell holds. They are not the grid: the grid layout drew from them (`Element.table`, the local
grid) is wrong on about half of the tables, and a reader that is shown a draft may copy it, so
it is still not sent. The cell text of the answer is checked against the words by a plain
comparison of words and numbers both ways (`printed_words_code`). Without words (a page with
no text layer), the request is the crop and its context and the check is against the local
grid. A table whose answer is known to pass the output limit (`too_long`) is not asked of the
main model, which would return nothing: it is read by the cheap model alone, and that answer
asks (`fallback_not_reread`); one that is no usable data table is as one that could not be read
(status rule 3: the local grid for a person).

A row a page break split (`tables.join_split_row`) is read the way layout joined it:
each crop shows one page, so on the table whose last row goes on (`REASON_ROW_SPLIT`) a
last-row cell the model read as the start of the PDF's cell gets the PDF's whole text,
and on the table that holds the row's end (`REASON_ROW_CONTINUED`) the model's row of
it, right after the header rows, is left out (`with_split_rows`). The checks then run as
usual, so a model answer that differs anywhere else is still caught.

The answer becomes a grid (`grid_from_output`): each row's cells placed from the left,
skipping slots a cell above spans into (as HTML places them), slots no cell covers filled
with empty cells, whitespace collapsed, and LaTeX kept only for real maths (a cell such as
`5.2\\ \\text{m/s}` is plain text). Then the header policy (`_header_policy`):

- the column header rows are the top rows whose cells are all headers (in `<thead>`);
- row headers only for a column whose body cells the model marks as row headers and
  that are non-empty, not numbers, and all different (planets, quantities); otherwise
  they are data cells, so a numeric first column is never a row header. A label/value
  table therefore gets row headers and no header row. The leading such columns are the
  row headers (two levels when a row-spanning group label comes first); one after data
  cells is the second of two tables side by side, written with headers/id. When a
  column marked so after data cells is not labels, the row headers to its left would
  label its half of each row, so they are dropped too, with a note
  (`row_headers_dropped`);
- a header cell across the full width of the body is a section heading;
- the caption is the "Table N" caption layout found beside the table (`Element.caption`),
  never the model's: a caption is never invented.

Checks (content-free codes; docs/tables.md):

- `table.grid`: the grid itself (`core.types.grid_problems`): cells that overlap, leave a
  gap or reach outside it (`grid_invalid`);
- `table.headers`: header sanity: a header below the body, a data cell among the
  headers, a header spanning into the body, headers covering the table
  (`header_problem`), or no header cell at all (`no_headers`);
- `table.grid_agreement` (with a local grid): the model's rows x columns and merged
  cells agree with the grid layout built from the PDF (`grid_size_differs`,
  `spans_differ`): two independent readings that agree;
- `table.cell_text`: the cell-text bijection. The words and numbers of the model's
  non-maths cells, as a multiset, equal the PDF's words for the table, and with a local
  grid of the same size each cell's words are those of the local cell in its place
  (`text_mismatch`: a word or number dropped, duplicated, invented or changed;
  `row_mismatch`: one in the wrong row; `cell_mismatch`: one in the wrong column of its
  row, such as an empty cell the model left out or two values swapped). When only the
  spacing within each cell differs ("12 345" for "12345", a word broken at the end of a
  line), it is a note (`whitespace_differs`). With no PDF words to compare:
  `no_pdf_text`;
- `table.edge_text` (only when layout left text at the table's edge, `REASON_EDGE_TEXT`:
  a line of the table's size right under its box, starting where a column starts): the grid
  and the crop both lack it, so no reading can agree or differ about it: a person decides
  (`text_at_edge`);
- `table.math` (error): in a grid read from the PDF, no cell holds maths its text gives
  flat (`flattened_maths`: an accent, a stacked fraction; `assemble_tables.flattened_cells`);
  every maths cell's LaTeX passes `validate.check_latex`,
  `safe_latex_to_mathml` and `check_mathml` (`invalid_latex`; that cell then shows its
  text);
- `table.math_symbols`, `table.math_signs`, `table.math_style`: each maths cell against
  the PDF's glyphs in that cell, with the equation step's own rules (letters, digits and
  Greek letters; signs and relations; a meaning-level letter style, or a cosmetic one
  as a note). Only when the grids agree, so the PDF cell is known.

Status rules, in order:
1. rebuilding off -> FAILED "table_not_rebuilt" (required; the image is kept). Layout
   only makes a table element of a grid its local check calls data (`tables.find`: a
   grid of terms becomes a list, prose grids stay paragraphs), so this is a data table;
2. the answer says it is not a data table (a verdict only the fallback model gave asks,
   `fallback_not_reread`, above) -> its cells' text in
   reading order (`text_grid`: the grid read from the PDF, `is_data` False), ACCEPTED
   with the note `written_as_text` (review "optional": the local check called it data,
   so a person may look, but no decision is asked: no words are lost); without a grid
   read from the PDF that can be written (none, no text, or maths its text gives flat)
   ABSTAINED "not_data_table" (required; the image is kept). A grid of numbers
   (`numeric_grid`) is not written as text: its values would lose their columns. The
   grid read from the PDF with the header rows it found itself is proposed instead, NEEDS_REVIEW
   (check `table.kind`, code `numbers_not_a_table`);
3. no usable answer from any attempt (the API unavailable, or answers that cannot be a
   grid) -> the local grid with the header rows it found itself, NEEDS_REVIEW (check `table.source`,
   code `local_grid`); without a local grid FAILED "model_<outcome>" or "invalid_table";
4. every check passed -> ACCEPTED, review "none";
5. only notes failed (`core.triage.REASONS`: spacing, a cosmetic maths style, row headers
   dropped) -> ACCEPTED, review "optional";
6. otherwise (a failed bijection, grid agreement, maths or header check)
   -> NEEDS_REVIEW with the proposal (review "required").
The model gives no confidence: the checks decide, so `Fix.confidence` is None.
"""

from __future__ import annotations

import re
import unicodedata
from collections import Counter, defaultdict
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from typing import Any, Literal

import defusedxml.ElementTree as DET
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from readablestem.config import Settings
from readablestem.core import triage
from readablestem.core.images import png_size
from readablestem.core.types import (
    MAX_TABLE_CELLS,
    MAX_TABLE_COLS,
    MAX_TABLE_ROWS,
    Check,
    Element,
    Fix,
    Kind,
    ModelCall,
    Status,
    TableCell,
    TableFix,
    TableGrid,
    grid_problems,
)
from readablestem.models import router
from readablestem.models.base import T, VisionClient, VisionRequest
from readablestem.models.prompts import load_prompt
from readablestem.pipeline import options
from readablestem.pipeline.assemble_tables import flattened_cells

# The equation step's comparison rules, imported rather than copied so a maths cell and
# an equation are judged alike (as web/compare.py does for the review screen).
from readablestem.pipeline.equation_step import (
    _DOTLESS,
    TEXT_LAYER_MISMATCH_BELOW,
    _mathml_symbols,
    _symbol_bag,
    not_compared,
    read_latex,
    restyle_bold_italic,
    text_layer_similarity,
    text_layer_style,
    text_layer_symbols_differ,
)
from readablestem.pipeline.signs import compare_signs
from readablestem.pipeline.tables import (
    REASON_EDGE_TEXT,
    REASON_ROW_CONTINUED,
    REASON_ROW_SPLIT,
    PrintedWord,
)
from readablestem.pipeline.validate import (
    LatexConversionError,
    check_latex,
    check_mathml,
    has_control_character,
    has_errors,
    safe_latex_to_mathml,
)

PROMPT_NAME = "table"
# "<name>-<sha8 of the prompt text>": changes whenever the prompt file changes.
PROMPT_VERSION = load_prompt(PROMPT_NAME).version
# The prompt of a request that carries the printed words (`TABLE_FILE_FACTS`): `table` with
# the words described and a table of sentences no longer called a non-table.
FACTS_PROMPT_NAME = "table_facts"
FACTS_PROMPT_VERSION = load_prompt(FACTS_PROMPT_NAME).version

# Output tokens: about 30 per cell plus reasoning (measured on 59 table crops: at most
# 4,294 for 126 cells on gpt-6-luna). Sized from the local grid, so a small table does
# not reserve a large table's worst case.
BASE_OUTPUT_TOKENS = 2048
OUTPUT_TOKENS_PER_SLOT = 40
MIN_OUTPUT_TOKENS = 4096
MAX_OUTPUT_TOKENS = 16384
# Passed check: the table's maths cells were held against nothing (`_math_not_compared`).
# Which failed checks are only notes (the fix is still ACCEPTED, review "optional") is the closed
# list `core.triage.REASONS`: spacing, a cosmetic maths style, row headers dropped.
MATH_NOT_COMPARED = "table.math_not_compared"
# The cheap model's answer stands for a table the main model did not (or could not) read.
FALLBACK_CHECK = "table.fallback_reading"
FALLBACK_CODE = "fallback_not_reread"
# The same check on a table too long for the main model (`too_long`): the main model was not
# asked, so the sentence says that and not that it failed.
TOO_LONG_CHECK = "table.too_long"
# `grid_problems` codes about the grid itself; the others are about its headers.
STRUCTURE_PROBLEMS = frozenset({"no_cells", "cell_out_of_bounds", "cells_overlap", "grid_hole"})
# Placing cells marks each slot it covers; a well-formed grid marks each slot once, so
# far more marks than slots can only be a broken (or hostile) answer.
_MAX_SLOT_MARKS = 2 * MAX_TABLE_ROWS * MAX_TABLE_COLS


class CellOutput(BaseModel):
    """One printed cell, as the model reads it (strict: no coercion, no extra keys)."""

    model_config = ConfigDict(strict=True, extra="forbid")

    text: str = Field(description="The cell's text exactly as printed; empty for an empty cell.")
    latex: str = Field(
        description="Math-mode LaTeX for the whole cell when it holds mathematics; else empty."
    )
    header: Literal["col", "row", "none"] = Field(
        description="col: labels the cells below; row: labels the cells to its right."
    )
    row_span: int = Field(ge=1, description="Rows the cell covers (1 for an ordinary cell).")
    col_span: int = Field(ge=1, description="Columns the cell covers (1 for an ordinary cell).")


class RowOutput(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")

    cells: list[CellOutput] = Field(description="The row's cells, left to right.")


class TableOutput(BaseModel):
    """Structured output the model must return (strict: no coercion, no extra keys)."""

    model_config = ConfigDict(strict=True, extra="forbid")

    is_data_table: bool = Field(
        description="True for a table of data read against row or column labels."
    )
    caption: str = Field(description="The caption printed in the image, else empty.")
    rows: list[RowOutput] = Field(description="Every row, top to bottom, header rows included.")


# ----------------------------------------------------------------- model calls


def _call(
    client: VisionClient, request: VisionRequest, schema: type[T], settings: Settings
) -> tuple[T | None, list[ModelCall]]:
    """One routed call (model, then its fallback). Looked up on the module at call time
    so tests can substitute the router."""
    return router.call_with_fallback(client, request, schema, settings=settings)


def _wanted_tokens(element: Element) -> int:
    """What the answer for this table is expected to need, from the size of the local grid."""
    slots = element.table.rows * element.table.cols if element.table is not None else 0
    return BASE_OUTPUT_TOKENS + OUTPUT_TOKENS_PER_SLOT * slots


def output_tokens(element: Element) -> int:
    """The output budget of one request, from the size of the local grid (if any)."""
    return max(MIN_OUTPUT_TOKENS, min(MAX_OUTPUT_TOKENS, _wanted_tokens(element)))


def too_long(element: Element) -> bool:
    """Is the answer for this table known to pass the output limit? The main model reasons
    before it answers, and a table this size ran into the limit and returned nothing (2 of
    33 main reads): with `TABLE_FILE_FACTS` it is not sent to the main model."""
    return _wanted_tokens(element) > MAX_OUTPUT_TOKENS


def caption_of(element: Element) -> str | None:
    """The "Table N" caption layout found beside the table, if any."""
    for caption in (element.caption, element.table.caption if element.table else None):
        if caption and caption.strip():
            return " ".join(caption.split())
    return None


# `models.base.defang_context` keeps this many characters of a request's context; the fence
# is told the same limit so the words are not cut by its smaller default.
CONTEXT_CHARS = 8000
# The share of it the words may use, after the caption and the nearby text.
_WORDS_SHARE = 0.75
# Our tag's name, in any case and spelling, is taken out of every untrusted text we put near it.
_WORDS_TAG = re.compile(r"table[\s_\-]*words", re.IGNORECASE)


def words_block(words: Sequence[PrintedWord], size: tuple[int, int], room: int) -> str:
    """The words printed in the table's box as data for the request: one line a word, its
    left, top, right and bottom edge in pixels of the image (as the model is sent it), then
    the word, a raised digit written as a superscript character. As many as fit in `room`
    characters; the block says how many it leaves out."""
    lines: list[str] = []
    used = 0
    listed = 0
    for word in words:
        line = f"{round(word.x0)} {round(word.y0)} {round(word.x1)} {round(word.y1)} "
        line += _WORDS_TAG.sub("", word.text)
        if used + len(line) + 1 > room:
            break
        lines.append(line)
        used += len(line) + 1
        listed += 1
    if listed < len(words):
        lines.append(f"({len(words) - listed} more words are not listed)")
    width, height = size
    body = "\n".join(lines)
    return f'<table_words image_width="{width}" image_height="{height}">\n{body}\n</table_words>'


def table_context(
    element: Element,
    context_text: str | None,
    words: Sequence[PrintedWord] | None = None,
    size: tuple[int, int] | None = None,
) -> str | None:
    """Caption plus nearby text, for `VisionRequest.context_text` (fenced by the client);
    with `words` (`TABLE_FILE_FACTS`), then the words printed in the table's box. Never the
    grid layout read from those words (see the module docstring)."""
    caption = caption_of(element)
    nearby = (context_text or "").strip()
    parts = []
    if caption:
        parts.append(f"Caption: {_WORDS_TAG.sub('', caption) if words else caption}")
    if nearby:
        parts.append(f"Nearby text: {_WORDS_TAG.sub('', nearby) if words else nearby}")
    if words and size:
        room = int(_WORDS_SHARE * CONTEXT_CHARS) - sum(len(p) for p in parts)
        parts.append(words_block(words, size, max(room, 0)))
    return "\n\n".join(parts) or None


# ------------------------------------------------------------------ words


# Characters folded before comparing: dashes and minus signs into "-" (U+2212 and an
# ASCII hyphen are one minus sign), TeX's capital Delta (U+2206 INCREMENT in pdfTeX text)
# into the Greek letter, the dot operators into one middle dot, the tilde operator into "~".
_DASHES = (
    "\N{HYPHEN}\N{NON-BREAKING HYPHEN}\N{FIGURE DASH}\N{EN DASH}\N{EM DASH}"
    "\N{HORIZONTAL BAR}\N{MINUS SIGN}\N{SMALL HYPHEN-MINUS}\N{FULLWIDTH HYPHEN-MINUS}"
)
_FOLD = str.maketrans(
    {
        **dict.fromkeys(_DASHES, "-"),
        "\N{INCREMENT}": "\N{GREEK CAPITAL LETTER DELTA}",
        "\N{DOT OPERATOR}": "\N{MIDDLE DOT}",
        "\N{BULLET OPERATOR}": "\N{MIDDLE DOT}",
        "\N{TILDE OPERATOR}": "~",
    }
)
# Symbols that carry meaning in a cell: m/s is not m s, 5 % is not 5, and 10^5 (an
# exponent: "^" or superscript characters, which the local grid writes for raised
# glyphs) is not 105.
_SYMBOLS = (
    "/*%+=<>~^\N{MULTIPLICATION SIGN}\N{MIDDLE DOT}\N{PER MILLE SIGN}\N{PLUS-MINUS SIGN}"
    "\N{MINUS-OR-PLUS SIGN}\N{NOT EQUAL TO}\N{LESS-THAN OR EQUAL TO}"
    "\N{GREATER-THAN OR EQUAL TO}\N{ALMOST EQUAL TO}\N{DEGREE SIGN}\N{SQUARE ROOT}"
    "\N{INFINITY}\N{PROPORTIONAL TO}"
)
# What the bijection compares: a number (a minus sign glued to it at the start, or when a
# space, an opening bracket, a colon, a semicolon, a comma or one of the symbols above
# comes just before, so "a-5" and "1-3" keep their hyphen apart while "10 times -5", the
# point "(3,-5)" and the exponent "10^-18" keep their sign; U+2212 is always a minus
# sign, so a flattened "10−18" keeps it too), a run of letters, or one of the symbols.
# Letters and digits split ("9.8m" is "9.8" and "m"); brackets, quotes, commas, full
# stops and hyphens are not compared.
_SIGN_AFTER = r"\s(\[{:;," + re.escape(_SYMBOLS)
_WORD = re.compile(rf"(?:(?<![^{_SIGN_AFTER}])-)?\d+(?:[.,]\d+)*|[^\W\d_]+|[{re.escape(_SYMBOLS)}]")
# A hyphen that breaks a word at the end of a line ("tempera- ture").
_LINE_BREAK_HYPHEN = re.compile(r"(?<=[^\W\d_])-\s+(?=[^\W\d_])")
# Superscript characters: NFKC would make 10⁵ "105", so a run of them becomes "^"
# and its plain form first ("10^5"), as a raised exponent typed with a caret reads.
_SUPERSCRIPT_RUN = re.compile("[\u00b2\u00b3\u00b9\u2070\u2071\u2074-\u207f]+")


def _folded(text: str, *, minus: str = "-") -> str:
    """Superscripts marked (above), NFKC (ligatures, full-width forms), invisible format
    characters dropped, U+2212 written as `minus`, then the folds above."""
    text = _SUPERSCRIPT_RUN.sub(lambda m: "^" + unicodedata.normalize("NFKC", m[0]), text)
    text = unicodedata.normalize("NFKC", text).replace("\N{MINUS SIGN}", minus)
    return "".join(ch for ch in text if unicodedata.category(ch) != "Cf").translate(_FOLD)


def words(text: str | None) -> list[str]:
    """The words, numbers and meaningful symbols of `text` in order, as the bijection
    compares them. Case is kept (mW is not MW); spacing never matters."""
    return _WORD.findall(_folded(text, minus=" -")) if text else []


def squeezed(text: str | None) -> str:
    """`text` with all spacing removed (and a word joined again across a line-break
    hyphen): texts that differ only in spacing are equal here, while "1/2" and "12"
    still differ."""
    if not text:
        return ""
    return "".join(_LINE_BREAK_HYPHEN.sub("", _folded(text)).split())


# ------------------------------------------------------------------ the grid


# LaTeX that is only text: \text{...}, spacing and an escaped percent sign.
_TEXT_ONLY = re.compile(r"\\text\{[^{}]*\}|\\[%,;:! ]")


# A sign that makes a line of LaTeX a statement or a sum, so a cell `< 0.17` or `a = b` is maths
# without a command: a relation, a plus or a times. Not `-`, `/` or `%` (`6.0e-4`, `10-20`,
# `1/2 s` and `12\%` are printed as they stand).
_MATHS_SIGN = "<>=\u2264\u2265\u2248\u00b1\u00d7+*"
# A run of `*` or `+` that ends the cell right after a number or a letter is a mark, not an
# operator: a footnote or significance star (`0.03*`, `p*`), a grade (`A+`), "or more" (`10+`).
_TRAILING_MARK = re.compile(r"(?<=[0-9A-Za-z])[*+]+\s*$")
# A plus that is a number's sign, printed as a minus is: one that opens the cell before a number
# or stands alone (`+0.3`, `+`), and an exponent's (`1.2e+03`).
_SIGN_PLUS = re.compile(r"^\s*\+(?=\s*[0-9.]|\s*$)|(?<=[0-9][eE])\+(?=[0-9])")


def is_maths(latex: str) -> bool:
    r"""Does this LaTeX need maths markup (a command, a script, a relation or an operator sign)
    rather than plain text? A control character is a command's lost backslash (a form feed and
    `rac` was `\frac`): maths, so the cell is refused as maths is (`to_mathml`), never kept as
    words."""
    if has_control_character(latex):
        return True
    left = _SIGN_PLUS.sub("", _TRAILING_MARK.sub("", _TEXT_ONLY.sub("", latex)))
    return bool(re.search(r"[\\^_]", left)) or any(sign in left for sign in _MATHS_SIGN)


_TEXT_COMMAND = re.compile(r"\\text\{([^{}]*)\}")
_SPACING = re.compile(r"\\[,;:! ]")
_ESCAPED = re.compile(r"\\([%#&_$])")
_GROUPING = re.compile(r"(?<!\\)[{}]")


def plain_text(latex: str) -> str:
    r"""The printed characters of LaTeX that is only text (`is_maths` is false): `\text{}` is
    unwrapped, `\% \# \& \_ \$` are unescaped, spacing commands and `~` become one space and
    grouping braces go (`1{,}000` prints `1,000`). A cell whose model text is missing part of
    them takes this as its text, so a number or a printed percent sign (`0.5`, `12\%`,
    `\text{n/a}`, `\text{about } 0.5`) is never lost."""
    words = _TEXT_COMMAND.sub(r"\1", latex)
    spaced = _SPACING.sub(" ", words).replace("~", " ")
    return " ".join(_ESCAPED.sub(r"\1", _GROUPING.sub("", spaced)).split())


# Minus sign, en dash, figure dash, small and fullwidth hyphen-minus: one character to LaTeX.
_AS_HYPHEN = str.maketrans(dict.fromkeys("\u2212\u2013\u2012\ufe63\uff0d", "-"))


def _misses_part(own: str, plain: str) -> bool:
    """`own` (the model's text of a cell) is empty or a strict part of `plain` (its LaTeX's
    printed text), leaving spacing and the kind of dash aside: LaTeX writes a printed minus as
    `-`. A part is a run of its characters, or whole words of it in order: the words of a cell
    whose LaTeX has a word between them are a part too (`w w` of `\\text{w } a \\text{ w}`), while
    a number missing a character is not (`12` of `1.2`). Text that prints differently
    (`H\u2082O` for `H2O`, `about 0.5 g` for `0.5`) is the model's reading of the cell, and is
    kept."""
    mine = own.translate(_AS_HYPHEN).split()
    theirs = plain.translate(_AS_HYPHEN).split()
    if "".join(mine) == "".join(theirs):
        return False
    rest = iter(theirs)
    return "".join(mine) in "".join(theirs) or all(word in rest for word in mine)


def to_mathml(latex: str) -> str | None:
    """Validated inline MathML for one cell's LaTeX, or None when it fails a check."""
    if has_errors(check_latex(latex)):
        return None
    try:
        mathml = safe_latex_to_mathml(latex, "inline")
    except LatexConversionError:
        return None
    return None if has_errors(check_mathml(mathml, latex)) else mathml


def cell_from_output(
    out: CellOutput, row: int, col: int, row_span: int, col_span: int
) -> TableCell:
    """One model cell as a `TableCell`: its LaTeX read and converted to MathML (`mathml` is None
    when it does not convert), its words the cell's text."""
    # `\ce` (mhchem) is written out as plain LaTeX, as for equations: the table prompt does not
    # ask for it, but a model that reads a chemical formula in a cell may use it, and the
    # converter does not know it (a `\ce` outside the converted subset stays and fails the check).
    latex = read_latex(out.latex) if out.latex.strip() else ""
    maths = bool(latex) and is_maths(latex)
    # LaTeX that is not maths is only text: all of its printed characters are the cell's text
    # when `out.text` holds only a part of them, or none (the reader's words-and-number cell is
    # `\text{about } 0.5` with the words alone as its text). Otherwise `out.text` is kept, as
    # before 0.5.29: it has the printed minus sign, the subscripts and the units.
    own = " ".join(out.text.split())
    plain = plain_text(latex) if latex and not maths else ""
    text = plain if plain and _misses_part(own, plain) else own
    return TableCell(
        row=row,
        col=col,
        row_span=row_span,
        col_span=col_span,
        text=text,
        latex=latex if maths else None,
        mathml=to_mathml(latex) if maths else None,
        header=None if out.header == "none" else out.header,
    )


def grid_from_output(output: TableOutput, *, caption: str | None) -> TableGrid | None:
    """The model's rows as a `TableGrid` (source "model", header policy applied), or
    None when they cannot be one: no rows, or past the size limits."""
    placed = _grid_with_policy(output, caption=caption)
    return placed[0] if placed is not None else None


def _grid_with_policy(output: TableOutput, *, caption: str | None) -> tuple[TableGrid, bool] | None:
    """`grid_from_output`, and whether the header policy dropped row headers."""
    rows = len(output.rows)
    if not 0 < rows <= MAX_TABLE_ROWS:
        return None
    taken: set[tuple[int, int]] = set()
    marks = 0
    cells: list[TableCell] = []
    for r, row in enumerate(output.rows):
        col = 0
        for out in row.cells:
            while (r, col) in taken:
                col += 1
            row_span = min(out.row_span, rows - r)  # HTML cuts a span at the last row
            if col + out.col_span > MAX_TABLE_COLS or len(cells) >= MAX_TABLE_CELLS:
                return None
            marks += row_span * out.col_span
            if marks > _MAX_SLOT_MARKS:
                return None
            taken.update(
                (rr, cc) for rr in range(r, r + row_span) for cc in range(col, col + out.col_span)
            )
            cells.append(cell_from_output(out, r, col, row_span, out.col_span))
            col += out.col_span
    cols = max((c.col + c.col_span for c in cells), default=0)
    if cols == 0:
        return None
    # A slot no cell covers is an empty printed cell the model left out.
    holes = [(r, c) for r in range(rows) for c in range(cols) if (r, c) not in taken]
    if len(cells) + len(holes) > MAX_TABLE_CELLS:
        return None
    cells += [TableCell(row=r, col=c) for r, c in holes]
    cells.sort(key=lambda c: (c.row, c.col))
    try:
        grid = TableGrid(
            rows=rows,
            cols=cols,
            cells=cells,
            caption=caption,
            is_data=output.is_data_table,
            source="model",
        )
    except ValidationError:
        return None
    return _header_policy(grid)


def _plain(cell: TableCell) -> str:
    return " ".join((cell.text or cell.latex or "").split())


def is_label_column(texts: list[str]) -> bool:
    """The filled cells of a column (`texts`, empty ones left out) are row-header labels: at
    least one, all different words, none a number or a measurement ("2019", "-3.5",
    "1.5 x 10^5", "2 kg": a first letter or digit that is a digit). The one test of a label
    column, for the header policy and for the spans of a picture of a table
    (`figure_step._merged`)."""
    labels = [" ".join(text.split()) for text in texts if text.strip()]
    firsts = (
        next((ch for ch in unicodedata.normalize("NFKC", label) if ch.isalnum()), "")
        for label in labels
    )
    return (
        bool(labels)
        and not any(first.isdigit() for first in firsts)
        and len({label.casefold() for label in labels}) == len(labels)
    )


def _row_header_columns(cells: list[TableCell], is_body: Any) -> tuple[set[int], bool]:
    """The columns whose body cells the model marked as row headers and that are labels
    (non-empty, not numbers, all different), and whether a marked label column had to
    be dropped.

    Every column is looked at, not only the first: the leading ones are the row headers
    proper (two levels when a row-spanning group label comes first), and a column of
    labels after data cells is the second table of two side by side, which `table_html`
    writes with headers/id (its last row may be empty). A column marked so after data
    cells whose cells are not labels would leave the row headers to its left labelling
    its half of each row (`scope="row"` covers the whole row), so those are dropped too:
    `dropped` says so."""
    columns: defaultdict[int, list[TableCell]] = defaultdict(list)
    for cell in cells:
        if is_body(cell):
            columns[cell.col].append(cell)
    kept: set[int] = set()
    dropped = False
    after_data = False
    for col in sorted(columns):
        filled = [c for c in columns[col] if not c.is_empty]
        # Leading columns must be complete; after data cells, at most half empty.
        enough = len(filled) * (2 if after_data else 1) >= len(columns[col])
        marked = bool(filled) and enough and all(c.header == "row" for c in filled)
        if marked and is_label_column([_plain(c) for c in filled]):
            kept.add(col)
            continue
        if marked and after_data and kept:
            dropped = True
            kept.clear()
        after_data = True
    return kept, dropped


def _header_policy(grid: TableGrid) -> tuple[TableGrid, bool]:
    """The header policy, and whether a column the model marked as row-header labels
    was made data (`row_headers_dropped`, a note)."""
    cells = [c.model_copy(update={"header": None}) if c.is_empty else c for c in grid.cells]
    anchored: defaultdict[int, list[TableCell]] = defaultdict(list)
    for cell in cells:
        anchored[cell.row].append(cell)

    def full_width(cell: TableCell) -> bool:
        return cell.col == 0 and cell.col_span >= grid.cols > 1

    header_rows = 0
    labelled = False  # a header row with column labels has been seen
    for row in range(grid.rows):
        filled = [c for c in anchored[row] if not c.is_empty]
        headers = bool(filled) and all(c.header for c in filled)
        if not (headers and any(c.header == "col" for c in filled)):
            break
        section = len(filled) == 1 and full_width(filled[0])
        if section and labelled:
            break
        labelled = labelled or not section
        header_rows += 1

    row_columns, dropped = _row_header_columns(
        cells, lambda c: c.row >= header_rows and not full_width(c)
    )
    header_cols = 0
    while header_cols in row_columns:
        header_cols += 1
    out = []
    for cell in cells:
        header = cell.header
        if cell.row < header_rows:
            header = "col" if header else None  # a "row" corner cell is a column header
        elif full_width(cell) and header:
            header = "row"  # a section heading
        elif header == "row" and cell.col not in row_columns:
            header = None
        out.append(cell if header == cell.header else cell.model_copy(update={"header": header}))
    marked = any(c.header for c in out)
    policy = grid.model_copy(
        update={
            "cells": out,
            "header_rows": header_rows,
            "header_cols": header_cols,
            "header_source": "model" if marked else "none",
        }
    )
    return policy, dropped


def text_grid(element: Element) -> TableGrid | None:
    """The grid read from the PDF, to be written as its cells' text in reading order
    (`is_data` False: `assemble_tables` writes a list or paragraphs, not a table), when
    the model says the crop is not a table of data. None when there is no such grid, it
    has no text, or it holds maths its text gives flat (written out, that would read as
    something else: the image is kept)."""
    local = _local(element)
    if local is None or not any(c.text.strip() for c in local.cells):
        return None
    grid = local.model_copy(
        update={"is_data": False, "caption": caption_of(element), "source": "local"}
    )
    return None if flattened_cells(grid) else grid


NUMERIC_SHARE = 0.5  # cells below the first row holding a digit, for a grid of numbers


def numeric_grid(local: TableGrid) -> bool:
    """A grid of numbers: at least two filled cells below the first row, and at least
    NUMERIC_SHARE of them with a digit. Written as loose items, its values would lose
    their column (which time goes with which speed)."""
    body = [c.text for c in local.cells if c.row > 0 and c.text.strip()]
    if len(body) < 2:
        return False
    return sum(any(ch.isdigit() for ch in text) for text in body) >= NUMERIC_SHARE * len(body)


def layout_headers(local: TableGrid, *, caption: str | None) -> TableGrid:
    """The local grid as a proposal when no model answer is usable: the header rows the
    reader of the PDF found itself (`header_source` "layout": a ruled line under the row, a
    gap, a header the table reader marked), no row headers. Where it found none the grid has
    no header cell (`header_source` "none") and a person chooses: a first row is never made
    a header only because it is first."""
    header_rows = local.header_rows if local.rows > local.header_rows else 0
    cells = [
        c.model_copy(update={"header": "col" if c.row < header_rows and not c.is_empty else None})
        for c in local.cells
    ]
    found = any(c.header for c in cells)
    return local.model_copy(
        update={
            "cells": cells,
            "header_rows": header_rows if found else 0,
            "header_cols": 0,
            "caption": caption,
            "is_data": True,
            "source": "local",
            "header_source": "layout" if found else "none",
        }
    )


# ------------------------------------------------------------------ checks


def _owners(grid: TableGrid) -> dict[tuple[int, int], int]:
    """Slot -> index of the first cell (reading order) that covers it."""
    owner: dict[tuple[int, int], int] = {}
    order = sorted(range(len(grid.cells)), key=lambda i: (grid.cells[i].row, grid.cells[i].col))
    for index in order:
        cell = grid.cells[index]
        for r in range(cell.row, min(cell.row + cell.row_span, grid.rows)):
            for c in range(cell.col, min(cell.col + cell.col_span, grid.cols)):
                owner.setdefault((r, c), index)
    return owner


def _counterparts(cell: TableCell, owner: dict[tuple[int, int], int]) -> list[int]:
    """The local cells covering any slot of a model cell (the grids have the same size)."""
    found = {
        owner[(r, c)]
        for r in range(cell.row, cell.row + cell.row_span)
        for c in range(cell.col, cell.col + cell.col_span)
        if (r, c) in owner
    }
    return sorted(found)


def _local(element: Element) -> TableGrid | None:
    """The local grid, when it has cells to compare with."""
    grid = element.table
    return grid if grid is not None and grid.cells else None


def _aligned(grid: TableGrid, local: TableGrid | None) -> bool:
    return local is not None and (grid.rows, grid.cols) == (local.rows, local.cols)


def _spans(grid: TableGrid) -> set[tuple[int, int, int, int]]:
    return {
        (c.row, c.col, c.row_span, c.col_span)
        for c in grid.cells
        if c.row_span > 1 or c.col_span > 1
    }


def grid_agreement_code(grid: TableGrid, local: TableGrid) -> str | None:
    """Do the model's grid and the local one have the same rows x columns and merged
    cells? None when they agree."""
    if (grid.rows, grid.cols) != (local.rows, local.cols):
        return "grid_size_differs"
    if _spans(grid) != _spans(local):
        return "spans_differ"
    return None


def _joined(cells: Iterable[TableCell]) -> str:
    """The text of cells in reading order, run together with no spacing at all."""
    return "".join(squeezed(c.text) for c in sorted(cells, key=lambda c: (c.row, c.col)))


def _maths_symbols(cells: Iterable[TableCell]) -> Counter[str]:
    bag: Counter[str] = Counter()
    for cell in cells:
        bag += _mathml_symbols(cell.mathml) if cell.mathml else _symbol_bag(cell.text)
    return bag


def _text_cells(
    grid: TableGrid, local: TableGrid, owner: dict[tuple[int, int], int], maths: set[int]
) -> list[tuple[TableCell, list[TableCell]]]:
    """Each text cell of the model's grid with the PDF cells in its place, leaving out the
    ones that stand where the model put maths (those are compared by the maths checks)."""
    return [
        (cell, [local.cells[i] for i in _counterparts(cell, owner) if i not in maths])
        for cell in grid.cells
        if not cell.latex
    ]


def _rows_code(grid: TableGrid, local: TableGrid) -> str | None:
    """The bijection row by row, for grids of the same size: the PDF words of the local
    cells that stand where the model put maths are compared by the maths checks instead."""
    owner = _owners(local)
    maths = {i for c in grid.cells if c.latex for i in _counterparts(c, owner)}
    model_rows: list[list[TableCell]] = [[] for _ in range(grid.rows)]
    pdf_rows: list[list[TableCell]] = [[] for _ in range(grid.rows)]
    for cell in grid.cells:
        if not cell.latex and cell.row < grid.rows:
            model_rows[cell.row].append(cell)
    for index, cell in enumerate(local.cells):
        if index not in maths and cell.row < grid.rows:
            pdf_rows[cell.row].append(cell)

    def bag(cells: list[TableCell]) -> Counter[str]:
        return Counter(w for c in cells for w in words(c.text))

    pairs = list(zip(model_rows, pdf_rows, strict=True))
    if _spans(grid) == _spans(local):
        # Each text cell against the PDF cell in its place: a value in the wrong column
        # (a blank cell the model left out, two values swapped) keeps its row's words.
        cells = [([cell], under) for cell, under in _text_cells(grid, local, owner, maths)]
    else:  # merged cells differ (spans_differ): rows are the finest pairing
        cells = pairs
    if all(bag(m) == bag(p) for m, p in cells):
        return None
    if all(_joined(m) == _joined(p) for m, p in cells):
        return "whitespace_differs"
    if all(bag(m) == bag(p) for m, p in pairs):
        return "cell_mismatch"
    if sum((bag(m) for m, _ in pairs), Counter()) == sum((bag(p) for _, p in pairs), Counter()):
        return "row_mismatch"
    return "text_mismatch"


@dataclass(frozen=True)
class CellDifference:
    """A cell of the model's grid and the PDF's text where it stands. Not stored: the review
    card works it out from the two grids when it is shown."""

    cell: TableCell
    pdf: str


def text_differences(grid: TableGrid, element: Element) -> list[CellDifference]:
    """The text cells whose words differ from the PDF's in their place: what
    `cell_text_code` compares, so a difference in spacing, or in the spelling of a symbol
    that it folds, or in nothing but spacing ("1 0" for "10": `whitespace_differs`), is not
    one. Empty when the grids cannot be compared cell by cell: no PDF words, another number
    of rows or columns, or merged cells that differ."""
    local = _local(element)
    if (
        local is None
        or not any(words(c.text) for c in local.cells)
        or not _aligned(grid, local)
        or _spans(grid) != _spans(local)
    ):
        return []
    owner = _owners(local)
    maths = {i for c in grid.cells if c.latex for i in _counterparts(c, owner)}
    out = []
    for cell, under in _text_cells(grid, local, owner, maths):
        if Counter(words(cell.text)) != Counter(
            w for c in under for w in words(c.text)
        ) and _joined([cell]) != _joined(under):
            pdf = " ".join(t for t in (c.text.strip() for c in under) if t)
            out.append(CellDifference(cell, pdf))
    return out


def _made_of(word: str, pool: Counter[str], pieces: int = 4) -> list[str] | None:
    """`word` as the run of at most `pieces` words of `pool` that it is made of, or None."""
    if not word:
        return []
    if pieces == 0:
        return None
    for piece in [p for p in pool if pool[p] > 0 and word.startswith(p)]:
        pool[piece] -= 1
        rest = _made_of(word[len(piece) :], pool, pieces - 1)
        pool[piece] += 1
        if rest is not None:
            return [piece, *rest]
    return None


def _spacing_only(added: Counter[str], lacking: Counter[str]) -> bool:
    """Do the words the answer adds and the words it lacks differ only in where the spaces
    are: "12345" for "12" and "345", "prelab" for "pre-" at the end of a line and "lab", or
    the other way round? Each piece is used once."""
    added, lacking = +added, +lacking
    for word in sorted(added.elements(), key=len, reverse=True):
        if (parts := _made_of(word, lacking)) is not None:
            lacking.subtract(parts)
            added[word] -= 1
    for word in sorted((+lacking).elements(), key=len, reverse=True):
        if (parts := _made_of(word, added)) is not None:
            added.subtract(parts)
            lacking[word] -= 1
    return not +added and not +lacking


def printed_words_code(grid: TableGrid, printed: Sequence[PrintedWord]) -> str | None:
    """The plain comparison: the words and numbers of the model's non-maths cells, as a
    multiset, against the words the PDF prints in the table's box, both ways (a word the
    answer lacks, one it adds or changes). Where the answer has maths cells, the PDF words
    no text cell accounts for must be those cells' letters and digits. When only the spacing
    differs ("12 345" for "12345", a word broken at the end of a line), `whitespace_differs`."""
    pdf = Counter(w for p in printed for w in words(p.text))
    maths = [c for c in grid.cells if c.latex]
    model = Counter(w for c in grid.cells if not c.latex for w in words(c.text))
    added, lacking = model - pdf, pdf - model
    if not added and not lacking:
        return None
    if not added and maths and _symbol_bag(" ".join(lacking.elements())) == _maths_symbols(maths):
        return None
    if not maths and _spacing_only(added, lacking):
        return "whitespace_differs"
    return "text_mismatch"


def facts_were_sent(calls: Sequence[ModelCall]) -> bool:
    """Whether a table was rebuilt with its printed words (`TABLE_FILE_FACTS`): a call of the
    `table_facts` prompt."""
    return any(call.prompt_version == FACTS_PROMPT_VERSION for call in calls)


def stored_words(element: Element) -> tuple[PrintedWord, ...]:
    """The words the PDF printed in a table's box as the stored element has them, for a
    check made after the run (a reviewer's edit), when the PDF is no longer there to read:
    the words of the grid read from the PDF, else of the element's text. The places are not
    kept (the checks compare words only), so every box is empty."""
    local = _local(element)
    texts = [c.text for c in local.cells] if local is not None else [element.text or ""]
    return tuple(PrintedWord(w, 0.0, 0.0, 0.0, 0.0) for text in texts for w in text.split())


def cell_text_code(
    grid: TableGrid, element: Element, printed: Sequence[PrintedWord] | None = None
) -> str | None:
    """The cell-text bijection (see the module docstring). None when it holds.

    PDF words: the words printed in the table's box when they are known (`printed`: what the
    model was given), else the local grid's cells, else the element's text (no rows then).
    With the printed words the whole table is compared at once; where the answer has the local
    grid's size, each cell is then also compared with the local cell in its place (the
    structure check against the local grid stays until a positional one replaces it). With a
    local grid of the same size and no printed words the comparison is row by row; otherwise
    the whole table at once, where the PDF words no text cell accounts for must be the maths
    cells' letters and digits (a maths cell's text layer is flattened: 10^5 reads "105")."""
    local = _local(element)
    if local is not None and not any(words(c.text) for c in local.cells):
        local = None
    if printed:
        code = printed_words_code(grid, printed)
        if code == "text_mismatch" or local is None or not _aligned(grid, local):
            return code
        return _rows_code(grid, local) or code
    if local is None and not words(element.text):
        return "no_pdf_text"
    if local is not None and _aligned(grid, local):
        return _rows_code(grid, local)
    pdf = (
        Counter(w for c in local.cells for w in words(c.text))
        if local is not None
        else Counter(words(element.text))
    )
    maths = [c for c in grid.cells if c.latex]
    text_cells = [c for c in grid.cells if not c.latex]
    model = Counter(w for c in text_cells for w in words(c.text))
    leftover = pdf - model
    if not model - pdf:
        if not maths and not leftover:
            return None
        if maths and _symbol_bag(" ".join(leftover.elements())) == _maths_symbols(maths):
            return None
    if not maths:
        pdf_joined = _joined(local.cells) if local is not None else squeezed(element.text)
        if _joined(text_cells) == pdf_joined:
            return "whitespace_differs"
    return "text_mismatch"


@dataclass
class _MathsVerdict:
    compared: int = 0
    symbols: bool = False  # a letter, digit or Greek letter differs
    signs: bool = False  # a sign or relation differs
    style: str | None = None  # "meaning" or "cosmetic" (the worst seen)
    # The cells behind each flag, by flag ("symbols", "signs", "style": a meaning-level one).
    cells: dict[str, list[CellDifference]] = field(default_factory=dict)

    def add(self, flag: str, cell: TableCell, layer: str) -> None:
        self.cells.setdefault(flag, []).append(CellDifference(cell, layer))


# MathML layouts whose digits a text layer may run together or reorder (a fraction's
# numerator and denominator, a root's index, scripts above and below): numbers are not
# compared one by one there.
_STACKED = frozenset({"mfrac", "msqrt", "mroot", "msubsup", "munder", "mover", "munderover"})
_NUMBER = re.compile(r"\d+(?:\.\d+)*")
# An en dash between digits in a cell the model wrote as maths is a minus sign whose
# raise the text layer lost (the gold print's 10^-18 reads "10", an en dash, "18"), not a
# range.
_DIGIT_DASH = re.compile(r"(?<=\d)\u2013(?=\d)")


def _mathml_tags(mathml: str) -> tuple[set[str], str]:
    root = DET.fromstring(mathml, forbid_dtd=True)
    tags = {element.tag.rsplit("}", 1)[-1] for element in root.iter()}
    return tags, " ".join(root.itertext())


def _cased(text: str) -> Counter[str]:
    """Letters with their case (math italic glyphs as ASCII; dotless i and j as i, j)."""
    folded = unicodedata.normalize("NFKC", text).translate(_DOTLESS)
    return Counter(ch for ch in folded if ch.isalpha() and unicodedata.category(ch) != "Lm")


def cell_text_layer(grid: TableGrid, cell: TableCell, element: Element | None) -> str | None:
    """The PDF's text where `cell` stands, for checking a reviewer's LaTeX in it
    (`web.edit_check.check_cell_edit`): the cell's own text in the grid read from the PDF
    (its text stays when the cell is written as LaTeX), else the text of the cells of
    that grid in its place, when the two grids line up. None when it is not known."""
    if grid.source == "local":
        return cell.text.strip() or None
    local = _local(element) if element is not None else None
    if local is None or not _aligned(grid, local):
        return None
    owner = _owners(local)
    text = " ".join(local.cells[i].text for i in _counterparts(cell, owner)).strip()
    return text or None


def maths_numbers_or_case_differ(layer: str, mathml: str) -> bool:
    """Stricter than the equation step's case-folded bag of letters and digits, for a
    maths cell (a value with its unit): the letters with their case (5 mW is not 5 MW),
    and, unless the MathML stacks digits (a fraction, a root, scripts above and below),
    the numbers as written (6.67 is not 66.7; 10^-31 is not 10^-13)."""
    try:
        tags, text = _mathml_tags(mathml)
    except DET.ParseError:
        return False
    if _cased(layer) != _cased(text):
        return True
    if tags & _STACKED:
        return False
    return not _numbers_agree(_NUMBER.findall(_folded(layer)), _NUMBER.findall(_folded(text)))


def _numbers_agree(layer: list[str], maths: list[str]) -> bool:
    """The same numbers, in any order; or, in order, each PDF number the MathML's next
    numbers run together (a text layer that flattened an exponent: "1024" for 10^{24})."""
    if Counter(layer) == Counter(maths):
        return True
    at = 0
    for number in layer:
        joined = ""
        while at < len(maths) and len(joined) < len(number):
            joined += maths[at]
            at += 1
        if joined != number:
            return False
    return at == len(maths)


def maths_verdict(grid: TableGrid, local: TableGrid) -> _MathsVerdict:
    """Each maths cell against the text of the local cells in its place (the equation
    step's rules: `text_layer_symbols_differ`, `compare_signs` when the letters mostly
    agree, `text_layer_style`). The grids have the same size.

    Unlike an equation, a maths cell is compared even where the PDF has no letters or
    digits: the rest of the table has a text layer, so maths read into an empty cell
    was invented."""
    owner = _owners(local)
    verdict = _MathsVerdict()
    for cell in grid.cells:
        if not cell.mathml:
            continue
        layer = " ".join(local.cells[i].text for i in _counterparts(cell, owner)).strip()
        differ = text_layer_symbols_differ(layer, cell.mathml)
        if differ is None:
            if _mathml_symbols(cell.mathml):
                verdict.compared += 1
                verdict.symbols = True
                verdict.add("symbols", cell, layer)
            continue
        verdict.compared += 1
        differ = differ or maths_numbers_or_case_differ(layer, cell.mathml)
        verdict.symbols = verdict.symbols or differ
        if differ:
            verdict.add("symbols", cell, layer)
        similarity = text_layer_similarity(layer, cell.mathml)
        if similarity is None or similarity >= TEXT_LAYER_MISMATCH_BELOW:
            signs = compare_signs(_DIGIT_DASH.sub("\N{MINUS SIGN}", layer), cell.mathml)
            verdict.signs = verdict.signs or (signs is not None and signs.mismatch)
            if signs is not None and signs.mismatch:
                verdict.add("signs", cell, layer)
        style = text_layer_style(layer, cell.mathml)
        if style == "meaning" or (style == "cosmetic" and verdict.style is None):
            verdict.style = style
        if style == "meaning":
            verdict.add("style", cell, layer)
    return verdict


def maths_differences(grid: TableGrid, element: Element) -> dict[str, list[CellDifference]]:
    """The maths cells behind each failed maths check, by check: "symbols"
    (`table.math_symbols`), "signs" (`table.math_signs`) and "style" (`table.math_style`,
    a style that changes the meaning). Empty when the grids cannot be compared cell by cell."""
    local = _local(element)
    if local is None or not _aligned(grid, local):
        return {}
    return maths_verdict(grid, local).cells


def structure_checks(grid: TableGrid) -> list[Check]:
    """The grid itself and its headers (`grid_problems`, plus a data table without any
    header cell): nothing here looks at the PDF."""
    problems = set(grid_problems(grid))
    grid_code = "grid_invalid" if problems & STRUCTURE_PROBLEMS else None
    has_header = any(c.header and not c.is_empty for c in grid.cells)
    header_code = (
        "header_problem"
        if problems - STRUCTURE_PROBLEMS
        else (None if has_header else "no_headers")
    )
    return [
        Check(name="table.grid", passed=grid_code is None, severity="warning", code=grid_code),
        Check(
            name="table.headers", passed=header_code is None, severity="warning", code=header_code
        ),
    ]


def flattened_check(grid: TableGrid) -> list[Check]:
    """A grid read from the PDF whose cells hold maths its text gives flat (an accent, a
    stacked fraction: `assemble_tables.flattened_cells`): an error, so it cannot be
    accepted as it is and is not written into the document until those cells are LaTeX."""
    if not flattened_cells(grid):
        return []
    return [Check(name="table.math", passed=False, severity="error", code="flattened_maths")]


def _math_not_compared(cause: str | None) -> Check:
    """The passed check for a table whose maths cells were held against nothing, with why:
    the equation step's causes (`equation_step.not_compared`), `no_local_grid` (the PDF
    gave no grid of its own) or `grid_not_aligned` (its rows and columns differ from the
    model's, so no cell stands in another's place). No card is made: it is a record, like
    an equation's."""
    return Check(name=MATH_NOT_COMPARED, passed=True, severity="warning", code=cause)


def table_checks(
    grid: TableGrid, element: Element, printed: Sequence[PrintedWord] | None = None
) -> list[Check]:
    """Every check of a data table proposal against the PDF (see the module docstring).
    `printed`: the words the reader was given, when it was given any."""
    checks = structure_checks(grid) + flattened_check(grid)
    local = _local(element)
    if local is not None:
        agreement = grid_agreement_code(grid, local)
        checks.append(
            Check(
                name="table.grid_agreement",
                passed=agreement is None,
                severity="warning",
                code=agreement,
            )
        )
    text_code = cell_text_code(grid, element, printed)
    checks.append(
        Check(name="table.cell_text", passed=text_code is None, severity="warning", code=text_code)
    )
    if REASON_EDGE_TEXT in element.reasons:
        checks.append(
            Check(name="table.edge_text", passed=False, severity="warning", code="text_at_edge")
        )
    maths = [c for c in grid.cells if c.latex]
    if not maths:
        return checks
    invalid = any(c.mathml is None for c in maths)
    checks.append(
        Check(
            name="table.math",
            passed=not invalid,
            severity="error",
            code="invalid_latex" if invalid else None,
        )
    )
    if local is None or not _aligned(grid, local):
        checks.append(_math_not_compared("no_local_grid" if local is None else "grid_not_aligned"))
        return checks
    verdict = maths_verdict(grid, local)
    if not verdict.compared:
        # Every maths cell stands where the PDF has nothing to compare it with: say why.
        owner = _owners(local)
        first = next((c for c in grid.cells if c.mathml), None)
        if first is not None:  # none: every cell is invalid, which `table.math` already says
            layer = " ".join(local.cells[i].text for i in _counterparts(first, owner)).strip()
            checks.append(_math_not_compared(not_compared(layer).code))
        return checks
    checks.append(
        Check(
            name="table.math_symbols",
            passed=not verdict.symbols,
            severity="warning",
            code="symbol_mismatch" if verdict.symbols else None,
        )
    )
    checks.append(
        Check(
            name="table.math_signs",
            passed=not verdict.signs,
            severity="warning",
            code="sign_mismatch" if verdict.signs else None,
        )
    )
    if verdict.style is not None:
        style_code = "style_mismatch" if verdict.style == "meaning" else "style_cosmetic"
        checks.append(
            Check(name="table.math_style", passed=False, severity="warning", code=style_code)
        )
    return checks


# ----------------------------------------------------------------- candidates


@dataclass
class _Candidate:
    """One model attempt (with its fallback) and what the checks made of it."""

    output: TableOutput | None
    calls: list[ModelCall]
    grid: TableGrid | None = None
    checks: list[Check] = field(default_factory=list)

    @property
    def usable(self) -> bool:
        """The answer is a grid with cells (whatever the checks say)."""
        return self.grid is not None and bool(self.grid.cells)

    @property
    def data(self) -> bool:
        return self.output is not None and self.output.is_data_table

    @property
    def problems(self) -> bool:
        """Anything that keeps it from being accepted: no usable data table, or a failed
        check other than a note."""
        if not (self.usable and self.data):
            return True
        return any(triage.asks_check(Kind.TABLE, c) for c in self.checks)


def _without_row(grid: TableGrid, row: int) -> TableGrid | None:
    """`grid` without `row` (1 x 1 cells only there, no span through it), else None."""
    if any(c.row == row and (c.row_span, c.col_span) != (1, 1) for c in grid.cells):
        return None
    if any(c.row < row < c.row + c.row_span for c in grid.cells):
        return None
    cells = [
        c.model_copy(update={"row": c.row - 1}) if c.row > row else c
        for c in grid.cells
        if c.row != row
    ]
    out = grid.model_copy(update={"rows": grid.rows - 1, "cells": cells})
    return out if out.rows and not grid_problems(out) else None


def with_split_rows(grid: TableGrid, element: Element) -> TableGrid:
    """The model's grid read the way layout joined a row a page break split (module
    docstring). Only where the element says so, and only where the answer fits the
    pattern; otherwise the grid is returned as it is, and the checks judge it."""
    local = _local(element)
    if local is None:
        return grid
    if REASON_ROW_CONTINUED in element.reasons and grid.rows == local.rows + 1:
        row = grid.header_rows
        first = next((c for c in grid.cells if c.row == row and c.col == 0), None)
        if first is not None and first.is_empty:
            grid = _without_row(grid, row) or grid
    if REASON_ROW_SPLIT in element.reasons and _aligned(grid, local):
        owner = _owners(local)
        last = grid.rows - 1
        cells = []
        for cell in grid.cells:
            whole = [local.cells[i] for i in _counterparts(cell, owner)]
            if cell.row == last and not cell.latex and cell.text and len(whole) == 1:
                started, pdf = squeezed(cell.text), squeezed(whole[0].text)
                if len(pdf) > len(started) and pdf.startswith(started):
                    cell = cell.model_copy(update={"text": whole[0].text})
            cells.append(cell)
        grid = grid.model_copy(update={"cells": cells})
    return grid


def restyle_cells(grid: TableGrid, element: Element) -> TableGrid:
    r"""`grid` with each maths cell's `\mathbf{x}` written `\boldsymbol{x}` where the PDF cell it
    stands on draws that letter in a bold italic face: the equation step's `restyle_bold_italic`,
    which the crop path has always applied and a table's maths cells never did (`\bm g` in a cell
    came out `\mathbf{g}`). Only for a grid of the PDF's own size; a cell is changed only when its
    new LaTeX converts."""
    local = _local(element)
    if local is None or not _aligned(grid, local):
        return grid
    owner = _owners(local)
    cells = []
    for cell in grid.cells:
        if cell.latex and "\\mathbf" in cell.latex:
            layer = " ".join(local.cells[i].text for i in _counterparts(cell, owner))
            latex = restyle_bold_italic(cell.latex, layer)
            mathml = to_mathml(latex) if latex != cell.latex else None
            if mathml is not None:
                cell = cell.model_copy(update={"latex": latex, "mathml": mathml})
        cells.append(cell)
    return grid.model_copy(update={"cells": cells})


def _evaluate(
    output: TableOutput | None,
    calls: list[ModelCall],
    element: Element,
    *,
    printed: Sequence[PrintedWord] | None = None,
) -> _Candidate:
    if output is None:
        return _Candidate(output, calls)
    placed = _grid_with_policy(output, caption=caption_of(element))
    if placed is not None and output.is_data_table:
        placed = (with_split_rows(placed[0], element), placed[1])
        placed = (restyle_cells(placed[0], element), placed[1])
    candidate = _Candidate(output, calls, placed[0] if placed is not None else None)
    if candidate.grid is not None and output.is_data_table:
        candidate.checks = table_checks(candidate.grid, element, printed)
        if placed is not None and placed[1]:
            candidate.checks.append(
                Check(
                    name="table.row_headers",
                    passed=False,
                    severity="warning",
                    code="row_headers_dropped",
                )
            )
    return candidate


# ----------------------------------------------------------------------- status


def _fix(element: Element, candidate: _Candidate, calls: list[ModelCall]) -> Fix:
    def make(
        status: Status,
        reason: str | None = None,
        grid: TableGrid | None = None,
        checks: list[Check] | None = None,
        review: Any = None,
    ) -> Fix:
        return Fix(
            element_id=element.id,
            kind=Kind.TABLE,
            status=status,
            table=TableFix(grid=grid) if grid is not None else None,
            checks=candidate.checks if checks is None else checks,
            calls=calls,
            reason=reason,
            review=review,  # None: from the status (waiting -> required)
        )

    if candidate.output is not None and not candidate.output.is_data_table:
        local = _local(element)
        if local is not None and numeric_grid(local):
            # Numbers written as loose items lose which value is in which column, and the
            # local check called the grid data: the verdict is doubted. The PDF's own grid
            # is proposed as a table, for a person to check against the image.
            grid = layout_headers(local, caption=caption_of(element))
            doubt = Check(
                name="table.kind", passed=False, severity="warning", code="numbers_not_a_table"
            )
            checks = [doubt, *candidate.checks, *structure_checks(grid), *flattened_check(grid)]
            return make(Status.NEEDS_REVIEW, grid=grid, checks=checks)
        text = text_grid(element)
        if text is None:
            return make(Status.ABSTAINED, "not_data_table", checks=[])
        note = Check(name="table.kind", passed=False, severity="warning", code="written_as_text")
        if any(c.code == FALLBACK_CODE for c in candidate.checks):
            # Only the cheap model said it is no data table, and nobody read it again: a person
            # decides whether the table is written as text.
            return make(Status.NEEDS_REVIEW, grid=text, checks=[*candidate.checks, note])
        return make(Status.ACCEPTED, grid=text, checks=[note], review="optional")
    if candidate.grid is None or not candidate.usable:
        local = _local(element)
        if local is not None:
            # No model could read it: the PDF's own grid, for a person to check. Its words
            # are the PDF's, so only its structure is checked.
            grid = layout_headers(local, caption=caption_of(element))
            source = Check(name="table.source", passed=False, severity="warning", code="local_grid")
            checks = [source, *structure_checks(grid), *flattened_check(grid)]
            return make(Status.NEEDS_REVIEW, grid=grid, checks=checks)
        if candidate.output is None:
            outcome = calls[-1].outcome if calls else "skipped"
            return make(Status.FAILED, f"model_{outcome}", checks=[])
        return make(Status.FAILED, "invalid_table", checks=[])
    failed = [c for c in candidate.checks if not c.passed]
    if not any(triage.asks_check(Kind.TABLE, c, element_id=element.id) for c in failed):
        review = "optional" if failed else "none"
        return make(Status.ACCEPTED, grid=candidate.grid, review=review)
    return make(Status.NEEDS_REVIEW, grid=candidate.grid)


def rebuild(
    element: Element,
    png: bytes,
    *,
    client: VisionClient,
    settings: Settings,
    context_text: str | None = None,
    words: Sequence[PrintedWord] | None = None,
) -> Fix:
    """Rebuild one table from its crop. Never raises for model or validation problems
    (they become NEEDS_REVIEW, ABSTAINED or FAILED fixes); raises BudgetExceeded when
    spend is refused. `words`: what the PDF prints in the table's box, in pixels of `png`
    (`layout.table_words`); only with `TABLE_FILE_FACTS` on do the request carry them and the
    cell text get checked against them."""
    if not options.current().tables:
        return Fix(
            element_id=element.id,
            kind=Kind.TABLE,
            status=Status.FAILED,
            reason="table_not_rebuilt",
        )
    facts = settings.table_file_facts
    prompt = load_prompt(FACTS_PROMPT_NAME if facts else PROMPT_NAME)
    words = (words or None) if facts else None
    context = (
        table_context(element, context_text, words, png_size(png) if words else None)
        if facts
        else table_context(element, context_text)
    )

    def attempt(model: str) -> _Candidate:
        request = VisionRequest(
            step="table",
            model=model,
            prompt_version=prompt.version,
            instructions=prompt.text,
            images=[png],
            context_text=context,
            max_output_tokens=output_tokens(element),
            image_detail="high",
            context_limit=CONTEXT_CHARS if words else None,
        )
        output, calls = _call(client, request, TableOutput, settings)
        return _evaluate(output, calls, element, printed=words)

    # The main model reads first. Only a table whose answer would not fit its output room
    # (`too_long`) goes to the cheap model alone: asked of the main model it returns nothing.
    cheap_alone = facts and too_long(element)
    candidate = attempt(settings.cheap_model if cheap_alone else settings.main_model)
    calls = list(candidate.calls)
    if cheap_alone and not (candidate.usable and candidate.data):
        # No reading of it stands: a cheap answer that is no data table is no answer.
        candidate = _Candidate(None, candidate.calls)
    if candidate.output is not None and calls[-1].served_model != settings.main_model:
        # The cheap model's reading is the only one (the main model failed or was not asked), and
        # nothing on the list can hold structure against the file: it asks.
        candidate.checks.append(
            Check(
                name=TOO_LONG_CHECK if cheap_alone else FALLBACK_CHECK,
                passed=False,
                severity="warning",
                code=FALLBACK_CODE,
            )
        )
    return _fix(element, candidate, calls)

"""Long descriptions and chart data tables of complex figures (owned by the figures work).

With long descriptions on (`ConversionOptions.long_descriptions`), the figure step asks
for more than short alt text (prompt `figure_long.md`): a long description for charts,
diagrams and complex illustrations, the values of a chart as a data table, and whether
the figure tells things apart by colour alone. This module holds the deterministic parts
that do not depend on the model call, so the step, the assembler and the review screen
share them:

- `clean_long_description` / `long_description_ok`: what is stored is what was checked
  (format characters removed, spaces collapsed, one paragraph per line), and a model's long
  description that is markup, a URL, a placeholder or too short is dropped rather than
  shown (the figure then has a notice, `long_description_missing`, never a decision of
  its own). There is no upper bound: a long description is as long as the figure needs;
- `transcription_ok`: the same for a picture of writing (`text_image`), whose long description
  is the transcription: it keeps a web address, a tag or a LaTeX command as the picture's own
  content, and is dropped, whole, only when empty, over `TRANSCRIPTION_MAX_CHARS` or a list of
  thousands of formulas (a picture of writing that was asked for and has none is then the
  decision `picture_writing_lost`, `figure_step._writing_lost`);
- `data_grid`: the model's header and rows -> a `TableGrid` (source "model"; one header
  row with units, the first column as row headers), or None when the answer is not a
  usable table of a chart's values (ragged rows, too big, no number in it). A picture of a
  table is not made here: it has the table step's own cell format and grid
  (`figure_step`, `table_step.grid_from_output`), so merged cells and maths are kept;
- `values_in_text`: True only when every number in the table appears in the PDF's own
  text inside the figure region (`Element.text` of a figure: the labels layout found in
  and beside it). Minus signs, thousands separators and trailing zeros are normalised
  the same way on both sides;
- `value_basis`: the one place that says whether a table's values are "printed" (see the
  next point). The model says it transcribed them from print (`values_printed`); where the
  region's own text holds numbers of its own (several, as axis ticks do: `layer_covers`) that
  claim is held against it (`values_in_text`: every number of the table must be in it, for a
  picture of a table as often as the table has it; `layer_covers` says which text is a layer for
  a picture and for any other figure), and
  where it holds none or one (a raster picture has no text layer; a stray panel number is no
  layer) the model's claim stands, as the words of a scanned page do, and a chart's table then
  carries the note `values_printed_unchecked`;
- `data_table_shown` / `values_offered`: one rule for every value in a figure
  (`FigureFix.data_basis`, `Fact.basis`): a value transcribed from print in the picture is
  content and is written; an estimated one (read off gridlines, positions or bar heights) is
  an optional extra, kept on the fix and offered on the review screen, and written only once
  a reviewer adds it ("reviewed"). Additive extras never add a required decision;
- `render_details`: the `<details>` written after a figure in the output: the long
  description (paragraphs, lists, maths as MathML), the facts as a list, then the data
  table, when shown, through `table_html.render_table`.

Everything here is pure and bounded, and never reads `ConversionOptions`: rendering
depends on the stored fix only.
"""

from __future__ import annotations

import re
import unicodedata
from collections import Counter
from collections.abc import Sequence
from decimal import Decimal, InvalidOperation
from functools import lru_cache

from readablestem.core.types import Check, Fact, FigureFix, TableGrid, ValueBasis
from readablestem.pipeline import cell_intake, table_step
from readablestem.pipeline.maths_marks import formulas
from readablestem.pipeline.safe_html import alttext_from_speech, escape_text, sanitize_mathml
from readablestem.pipeline.table_html import render_table
from readablestem.pipeline.validate import check_alt, clean_alt, strip_invisible

# A model's long description shorter than this is not a description (it is dropped).
LONG_MIN_CHARS = 40
# The longest transcription of a picture of writing (role `text-image`) that is kept. An answer
# cut off at the output limit is already caught (`figure_step`: asked again with more room, then
# the short prompt), so this only stops a runaway. It is above what the 6,144-token answer can
# hold (about 9,000 characters of LaTeX inside JSON; the longest of 84 measured transcriptions
# was 2,853 characters) but below what the 18,432-token retry can: a complete transcription over
# it is dropped, not cut (a transcription that stops half way reads as if it were complete), and
# the picture is then the decision `picture_writing_lost` (it fails closed).
TRANSCRIPTION_MAX_CHARS = 20_000
# A reviewer's long description: a cap that only stops a pasted file, far above any
# description (nothing the model or the reader writes is cut by it).
LONG_REVIEW_MAX_CHARS = 20_000
# The formulas in a figure's long description, or in all its facts, whoever wrote them (the
# model, the reader, a reviewer): each is converted to MathML and speech every time the page
# is drawn, so thousands of short formulas (a pasted file, or text an upload talked a model
# into writing) would hold a web worker for seconds each time (reviews 160, 161). Far above any
# figure's description. A model's or the reader's text over it is dropped; a reviewer's is
# refused.
MAX_FORMULAS = 200
# The reader's word that a description cannot give what the student's task needs: the check
# and the code of the decision it leaves (`description_not_enough`).
NOT_ENOUGH_CHECK = "page_reader.not_enough"
NOT_ENOUGH_CODE = "description_not_enough"
# A list item's marker in the stored text, and an ordered list's ("1. ", "2. ").
LIST_MARK = "\u2022 "
# Program code in a transcription: the lines between two lines of three backticks, kept as
# printed (the spaces that start each line included) and written as `<pre><code>`.
CODE_FENCE = "```"
# A line that opens a block: the fence alone, or with the language's name ("```python").
# A line with code between fences on it ("```print(1)```") is a block of that one line.
_FENCE_LINE = re.compile(r"```[\w+#.-]*")
_ONE_LINE_CODE = re.compile(r"```(?P<code>[^`]*[^`\s][^`]*)```")
CODE_WIDE_CHARS = 24  # a code line this long makes the block a tab stop (`assemble` shares it)
# Alt-text checks that also disqualify a long description (length is judged above, a
# leading "Image of" or a caption copy only waste words).
_LONG_ERROR_CODES = frozenset({"empty", "filename", "url_or_markup", "placeholder", "bidi_control"})

# A chart's data table: small enough to read, and far inside `TableGrid`'s own limits.
MAX_DATA_ROWS = 60  # body rows
MAX_DATA_COLS = 12
MAX_CELL_CHARS = 120

# Thin space, narrow no-break space and no-break space.
_GROUP_SPACES = "".join(map(chr, (0x2009, 0x202F, 0x00A0)))
# Minus sign, en dash, figure dash, small and fullwidth hyphen-minus.
_MINUS_SIGNS = "".join(map(chr, (0x2212, 0x2013, 0x2012, 0xFE63, 0xFF0D)))
_EN_DASH = chr(0x2013)
# A number as printed: an optional sign (only where it cannot be a dash between two
# numbers or words: "1-3" is 1 and 3), digits with optional thousands groups ("1,000",
# "1 000" with a thin or no-break space), and an optional decimal part (".5" too). ASCII
# digits only: subscripts never count, and a run of superscripts is read as a number of
# its own first (`_SUPERSCRIPT_RUN`), so 10²⁴ is 10 and 24 and its exponent is
# compared too (6.42 x 10²³ is not printed where the text says 10²⁴).
_NUMBER = re.compile(
    r"(?<![0-9A-Za-z.])(?P<sign>-)?"
    rf"(?P<int>[0-9]{{1,3}}(?:[,{_GROUP_SPACES}][0-9]{{3}})+(?![0-9])|[0-9]+)?"
    r"(?:\.(?P<frac>[0-9]+))?"
)
# Superscript digits and signs: a run becomes " ^" and its plain form ("10^24", as a model
# types an exponent), so it is read as a number apart from its base.
_SUPERSCRIPT_RUN = re.compile("[\u00b2\u00b3\u00b9\u2070\u2074-\u207b]+")
# Minus signs, as PDFs and models write them, become "-" before numbers are read.
_MINUS = str.maketrans(dict.fromkeys(_MINUS_SIGNS, "-"))
_GROUP_SEPARATORS = str.maketrans("", "", "," + _GROUP_SPACES)
# "Figure 2.3", "Fig. 4", "FIGURE 1-2" at the start of a caption.
_FIGURE_LABEL = re.compile(
    rf"^\s*(?:Figure|FIGURE|Fig\.|FIG\.)\s*(\d+[A-Za-z]?(?:[.\-{_EN_DASH}]\d+[A-Za-z]?)*)"
)


# --------------------------------------------------------------------------- text


def clean_long_description(text: str) -> str:
    """One paragraph per line, each as `validate.clean_alt` stores alt text (invisible
    format characters and bidi controls removed, spaces collapsed); blank lines dropped.
    Lines between two fence lines (`CODE_FENCE`) are program code and are kept as written, the
    spaces that start a line included (invisible characters removed, tabs as four spaces, no
    trailing space); a fence left open is closed, and an empty one is dropped. A line with
    its code between fences on it is a block of that one line; any other line holding backticks
    is words."""
    out: list[str] = []
    code: list[str] | None = None
    for raw in text.replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        line = strip_invisible(raw)
        if code is None:
            if _FENCE_LINE.fullmatch(line.strip()):
                code = []
            elif one := _ONE_LINE_CODE.fullmatch(line.strip()):
                out += _code_lines([one["code"].strip()])
            elif cleaned := clean_alt(line):
                out.append(cleaned)
        elif line.strip() == CODE_FENCE:
            out += _code_lines(code)
            code = None
        else:
            code.append(line.expandtabs(4).rstrip())
    if code is not None:
        out += _code_lines(code)
    return "\n".join(out)


def _code_lines(lines: list[str]) -> list[str]:
    """A block of code between its fences, blank lines at its ends dropped; nothing for none."""
    while lines and not lines[0]:
        lines = lines[1:]
    while lines and not lines[-1]:
        lines = lines[:-1]
    return [CODE_FENCE, *lines, CODE_FENCE] if lines else []


def long_description_ok(text: str) -> bool:
    """A cleaned long description worth showing: long enough, and passing the alt-text
    checks that say it is a description at all (no markup, URL, file name or
    placeholder). Never dropped for being long."""
    lines = text.split("\n") if text else []
    if len(text) < LONG_MIN_CHARS or too_many_formulas(text):
        return False
    failed = {c.code for c in check_alt(" ".join(lines), decorative=False) if not c.passed}
    return not failed & _LONG_ERROR_CODES


def transcription_ok(text: str) -> bool:
    """A cleaned transcription of a picture of writing worth keeping: some letter or digit in
    it, not over `TRANSCRIPTION_MAX_CHARS`, not thousands of formulas. A web address, a
    `<tag>` or a LaTeX command is the picture's own content here, not markup (the page writes
    every line escaped, its maths rebuilt from an allowlist), so `long_description_ok`'s
    markup and length rules do not apply."""
    if not text or len(text) > TRANSCRIPTION_MAX_CHARS or too_many_formulas(text):
        return False
    return any(ch.isalnum() for ch in text)


def paragraphs(text: str | None) -> list[str]:
    return [line for line in (text or "").split("\n") if line.strip()]


# --------------------------------------------------------------------------- numbers


def numbers_in(text: str | None) -> list[Decimal]:
    """Every number printed in `text`, normalised ("−0.50" and "-0.5" are equal, "1,000"
    is 1000). Read the same way from a table cell and from the PDF's text."""
    found: list[Decimal] = []
    plain = _SUPERSCRIPT_RUN.sub(lambda m: " ^" + unicodedata.normalize("NFKC", m[0]), text or "")
    for match in _NUMBER.finditer(plain.translate(_MINUS)):
        whole, frac = match["int"], match["frac"]
        if whole is None and frac is None:
            continue
        literal = f"{match['sign'] or ''}{(whole or '0').translate(_GROUP_SEPARATORS)}"
        if frac is not None:
            literal += f".{frac}"
        try:
            value = Decimal(literal)
        except InvalidOperation:  # pragma: no cover - the pattern only matches numbers
            continue
        found.append(value.normalize() if value else Decimal(0))
    return found


def table_numbers(grid: TableGrid) -> list[Decimal]:
    return [n for cell in grid.cells for n in numbers_in(cell.text)]


def values_in_text(grid: TableGrid, region_text: str | None, *, counted: bool = False) -> bool:
    """True when the table has numbers and every one of them appears in `region_text`
    (the PDF's text inside the figure region). `counted` (a picture of a table or of writing,
    whose text layer is its own print): each as often as the table has it, so a repeated value
    misread as another value the text holds is caught (a 0/1 column, review 212 M2). Two values
    exchanged pass: the text has no positions to tell."""
    wanted = table_numbers(grid)
    printed = numbers_in(region_text)
    if not wanted:
        return False
    if counted:
        return not Counter(wanted) - Counter(printed)
    have = set(printed)
    return all(n in have for n in wanted)


# How many numbers the PDF's text in a figure's region must hold for it to be a layer that the
# table is held against (`layer_covers`): "several", as the tick labels of an axis are.
LAYER_MIN_NUMBERS = 2


def layer_covers(grid: TableGrid, region_text: str | None, *, picture: bool) -> bool:
    """The PDF's text inside the figure region is a layer of numbers that the table is held
    against. A table with no numbers has nothing to check. Two cases:
    - a picture of a table or of writing (`picture`): its cells are print, so the text is its
      layer when it holds at least `LAYER_MIN_NUMBERS` distinct numbers of the table, or when its
      numbers, counted as written (a repeated value each time), are at least as many as the
      table's distinct numbers and `LAYER_MIN_NUMBERS`: a table whose numbers disagree with the
      text is held against it whether or not it matches any, a repeated value or an extra row
      included (reviews 210 H1, 211 M1, 212 M1). A stray "Page 12" beside a table of three
      numbers is no layer, nor is a text of one number;
    - a chart or any other figure: its values may be read off the drawing, which no text holds,
      so a region with at least `LAYER_MIN_NUMBERS` distinct numbers of its own (its axis ticks)
      is a layer, whether or not they are the table's (review 207 H2)."""
    in_table, in_text = table_numbers(grid), numbers_in(region_text)
    wanted, printed = set(in_table), set(in_text)
    if not wanted:
        return False
    if picture:
        return len(wanted & printed) >= LAYER_MIN_NUMBERS or len(in_text) >= max(
            LAYER_MIN_NUMBERS, len(wanted)
        )
    return len(printed) >= LAYER_MIN_NUMBERS


def value_basis(
    grid: TableGrid, region_text: str | None, *, claims_printed: bool, picture: bool = False
) -> ValueBasis:
    """ "printed" or "estimated" for a table the model gave for a figure. `claims_printed`:
    the model says it copied every value from print in the picture (data labels, labelled
    points, the cells of a picture of a table, `picture`). Where the PDF's text in the figure's
    region is a layer (`layer_covers`, which says which text is one for a picture and for any
    other figure) the claim must also hold against it: every number of the table must be in the
    layer (for a picture, as often as the table has it: `values_in_text`), or a value is read off
    the drawing or misread. Where there is no layer (a raster picture has no
    text layer to be held against) the claim stands, as the words of a scanned page do."""
    if not claims_printed:
        return "estimated"
    if layer_covers(grid, region_text, picture=picture):
        return "printed" if values_in_text(grid, region_text, counted=picture) else "estimated"
    return "printed"


# --------------------------------------------------------------------------- tables


def data_grid(header: list[str], rows: list[list[str]]) -> TableGrid | None:
    """The model's table as a `TableGrid` (source "model"): the header row as column
    headers, the first column (the horizontal axis or the category) as row headers when
    there is more than one column. None when it is not a usable table of a chart's
    values: no rows, rows of different lengths, too big, a cell too long, no number in the
    body at all, or a cell that is unreadable (`cell_intake`: its maths is MathML, as in any
    model table)."""
    cols = len(header)
    if not 1 <= cols <= MAX_DATA_COLS or not 1 <= len(rows) <= MAX_DATA_ROWS:
        return None
    if any(len(row) != cols for row in rows):
        return None
    texts = [[clean_alt(text) for text in row] for row in [header, *rows]]
    if any(len(text) > MAX_CELL_CHARS for row in texts for text in row):
        return None
    if not any(numbers_in(text) for row in texts[1:] for text in row):
        return None
    cells = []
    for r, row in enumerate(texts):
        for c, text in enumerate(row):
            if r == 0:
                kind = "col"
            elif c == 0 and cols > 1:
                kind = "row"
            else:
                kind = "none"
            ready = cell_intake.intake(text)
            if ready is None:
                return None  # a cell that is unreadable: the caller reads the table out instead
            out = cell_intake.cell_output(ready, kind)
            cells.append(table_step.cell_from_output(out, r, c, 1, 1))
    return TableGrid(
        rows=len(texts),
        cols=cols,
        cells=cells,
        header_rows=1,
        header_cols=1 if cols > 1 else 0,
        source="model",
    )


# --------------------------------------------------------------------------- output


def figure_label(caption: str | None) -> str | None:
    """ "Figure 2.3" from a caption that starts with a figure number, else None."""
    match = _FIGURE_LABEL.match(caption or "")
    return f"Figure {match.group(1)}" if match else None


def figure_name(caption: str | None, name: str | None = None) -> str:
    """Which figure: "Figure 2.3" from its caption; without one `name`, the place the page
    gives it among the figures with no number ("figure 2 of 5", so a screen reader's list of
    buttons tells their summaries apart), else "the figure". Never the alt text: the summary
    and the table caption sit next to a picture that already has it (F-118), and a screen
    reader read it twice."""
    return figure_label(caption) or name or "the figure"


def data_table_shown(figure: FigureFix | None) -> bool:
    """The figure's data table goes into the student file: every value is printed on the
    page, or a reviewer added a table read from the image."""
    return (
        figure is not None
        and figure.data_table is not None
        and figure.data_basis in {"printed", "reviewed"}
    )


def facts_shown(figure: FigureFix) -> list[Fact]:
    """The facts the student file lists: those whose values are not still waiting for a
    reviewer (an estimated value is not written until someone adds it)."""
    return [f for f in figure.facts if not f.waits and f.text.strip()]


TRANSCRIPTION_CHECK = "figure.transcription"
WRITING_LOST_CODE = "picture_writing_lost"


def writing_lost_open(checks: Sequence[Check]) -> bool:
    """The figure's decision `picture_writing_lost` is still open: what it holds of the
    picture's content is lost or unreliable (no copy, the model's uncorrected rows of a table, a
    formula that does not convert, an `[unclear]` mark). Whatever long description the figure
    has is a proposal for a person to correct and is written to no draft and no student file
    (`assemble`), and the fix is not acceptable as it is (`web.review.can_accept`): the reviewer's
    "Save and accept" validates the text again and closes the decision; "Save, decide later"
    does not."""
    return any(
        check.name == TRANSCRIPTION_CHECK and check.code == WRITING_LOST_CODE and not check.passed
        for check in checks
    )


def copy_kept(figure: FigureFix | None) -> bool:
    """A copy of the picture's content was kept: its table is shown, or its long description is
    its text (`FigureFix.transcribed`). The one test the figure step uses to keep a copy whose
    confidence is low, to ask a person for a picture with none, and to word the notice for a
    picture of writing that was not transcribed."""
    return figure is not None and (
        data_table_shown(figure)
        or (figure.transcribed and bool(paragraphs(figure.long_description)))
    )


def data_table_offered(figure: FigureFix | None) -> bool:
    """A data table read from the image that nobody has added: an optional extra the
    review screen offers ("Add the data table"), never written as it is."""
    return (
        figure is not None
        and not figure.decorative
        and figure.data_table is not None
        and not data_table_shown(figure)
    )


def values_offered(figure: FigureFix | None) -> bool:
    """Values read from the image that nobody has added, a table or facts: the one optional
    extra the review screen offers, never written as they are."""
    return (
        figure is not None
        and not figure.decorative
        and (data_table_offered(figure) or any(f.waits for f in figure.facts))
    )


def summary_text(figure: FigureFix, caption: str | None, name: str | None = None) -> str:
    """The `<summary>` of the details after a figure: says what is inside and which
    figure it belongs to ("Description of Figure 2.3"; "Text of Figure 2.3" when the
    figure is a picture of writing and the text is what it says, `FigureFix.transcribed`).
    `name`: an unnumbered figure's (`figure_name`)."""
    name = figure_name(caption, name)
    if paragraphs(figure.long_description):
        return f"Text of {name}" if figure.transcribed else f"Description of {name}"
    return f"Description of {name}" if facts_shown(figure) else f"Data for {name}"


def table_caption(figure: FigureFix, caption: str | None, name: str | None = None) -> str:
    """The data table's caption: says when the values were read from the image. A picture of a
    table is its cells as printed (a reviewer who adds the table only chooses to write it), so
    its caption never says the values are approximate. `name`: an unnumbered figure's."""
    name = figure_name(caption, name)
    if figure.data_basis == "printed" or figure.role == "table-image":
        return f"Data shown in {name}"
    return f"Data read from {name}; the values are approximate"


def has_details(figure: FigureFix | None) -> bool:
    """A non-decorative figure with a long description, facts or a data table to show."""
    return (
        figure is not None
        and not figure.decorative
        and (
            bool(paragraphs(figure.long_description))
            or bool(facts_shown(figure))
            or data_table_shown(figure)
        )
    )


# --------------------------------------------------------------------------- words and maths

# Maths inside a description: `\( ... \)` or `\[ ... \]` (the reader's own marks), written
# as MathML. LaTeX that does not convert stays as its words, escaped.
_NUMBERED = re.compile(r"(\d{1,3})\. ")


def maths_in(text: str | None) -> list[str]:
    """The LaTeX of every formula in a description or a fact, program code left out (a `\\(`
    in code is code)."""
    if CODE_FENCE in (text or ""):
        text = "\n".join(line for is_code, line in _lines_and_code(text) if not is_code)
    return [found.latex for found in formulas(text or "")]


def too_many_formulas(*texts: str | None) -> bool:
    """More than `MAX_FORMULAS` formulas in `texts` together (a description, or every fact)."""
    return sum(len(maths_in(text)) for text in texts) > MAX_FORMULAS


@lru_cache(maxsize=2048)
def _maths_html(latex: str, alttext: bool) -> str | None:
    from readablestem.pipeline import equation_step

    reading = equation_step.inline_reading(latex)
    if reading is None:
        return None
    _, mathml, speech = reading
    return sanitize_mathml(
        mathml, display="inline", alttext=alttext_from_speech(speech) if alttext else None
    )


def unconverted_maths(text: str | None) -> int:
    """How many formulas in `text` cannot be written as maths (they stay as LaTeX words)."""
    return sum(_maths_html(latex, False) is None for latex in maths_in(text))


def rich_text(text: str, *, math_alttext: bool = False) -> str:
    """A description's words as HTML: escaped, with each formula as MathML."""
    out: list[str] = []
    at = 0
    for found in formulas(text):
        out.append(escape_text(text[at : found.start]))
        mark = text[found.start : found.end]
        out.append(_maths_html(found.latex, math_alttext) or escape_text(mark))
        at = found.end
    out.append(escape_text(text[at:]))
    return "".join(out)


def _lines_and_code(text: str | None) -> list[tuple[bool, str]]:
    """The stored text's lines as (is code, line): the lines between two fence lines are code
    (blank ones kept), the fences themselves are not lines; outside code, blank lines go."""
    out: list[tuple[bool, str]] = []
    in_code = False
    for line in (text or "").split("\n"):
        if (line.strip() == CODE_FENCE) if in_code else _FENCE_LINE.fullmatch(line.strip()):
            in_code = not in_code
        elif in_code:
            out.append((True, line))
        elif line.strip():
            out.append((False, line))
    return out


def has_code(text: str | None) -> bool:
    return any(is_code for is_code, _ in _lines_and_code(text))


def _blocks(text: str | None) -> list[tuple[str, list[str]]]:
    """A long description as blocks, in order: ("p", [line]), ("ul", items), ("ol", items) and
    ("code", lines). A line starting "• " is a list item; two or more lines numbered "1. ",
    "2. " in a row are an ordered list; lines between two fence lines (`CODE_FENCE`) are one
    code block; any other line is a paragraph."""
    blocks: list[tuple[str, list[str]]] = []
    for is_code, line in _lines_and_code(text):
        last = blocks[-1] if blocks else None
        if is_code:
            if last is not None and last[0] == "code":
                last[1].append(line)
            else:
                blocks.append(("code", [line]))
            continue
        number = _NUMBERED.match(line)
        if line.startswith(LIST_MARK):
            item = line[len(LIST_MARK) :].strip()
            if last is not None and last[0] == "ul":
                last[1].append(item)
            else:
                blocks.append(("ul", [item]))
        elif number and int(number[1]) == (len(last[1]) + 1 if last and last[0] == "ol" else 1):
            item = line[number.end() :].strip()
            if last is not None and last[0] == "ol":
                last[1].append(item)
            else:
                blocks.append(("ol", [item]))
        else:
            blocks.append(("p", [line]))
    # a lone "1. " line is a paragraph, not a list of one
    return [
        ("p", [f"1. {items[0]}"]) if kind == "ol" and len(items) < 2 else (kind, items)
        for kind, items in blocks
    ]


def long_description_html(text: str | None, *, math_alttext: bool = False) -> str:
    """The long description: paragraphs and lists, each line's maths as MathML."""

    def words(line: str) -> str:
        return rich_text(line, math_alttext=math_alttext)

    parts: list[str] = []
    for kind, items in _blocks(text):
        if kind == "code":
            wide = max(len(line) for line in items) > CODE_WIDE_CHARS
            stop = ' tabindex="0" role="group" aria-label="Program code"' if wide else ""
            parts.append(f"<pre{stop}><code>{escape_text(chr(10).join(items))}</code></pre>")
        elif kind == "p":
            parts.append(f"<p>{words(items[0])}</p>")
        else:
            parts.append(f"<{kind}>{''.join(f'<li>{words(i)}</li>' for i in items)}</{kind}>")
    return "".join(parts)


def facts_html(figure: FigureFix, *, math_alttext: bool = False) -> str:
    """The facts the student file lists, as a list (none waiting for a reviewer)."""
    facts = facts_shown(figure)
    items = "".join(f"<li>{rich_text(f.text, math_alttext=math_alttext)}</li>" for f in facts)
    return f'<ul class="figure-facts">{items}</ul>' if facts else ""


def description_html(figure: FigureFix, *, math_alttext: bool = False) -> str:
    """What follows the figure's summary: the long description, then the facts as a list."""
    return long_description_html(figure.long_description, math_alttext=math_alttext) + facts_html(
        figure, math_alttext=math_alttext
    )


def render_details(
    figure: FigureFix,
    caption: str | None,
    *,
    table_id: str | None,
    authored_class: str,
    math_alttext: bool = False,
    name: str | None = None,
) -> str:
    """The `<details>` written right after a figure (`name`: an unnumbered figure's,
    `figure_name`): the long description as paragraphs and
    lists with its maths as maths, then the facts as a list, then the data table when it is
    shown (`data_table_shown`) and `table_id`, a unique id prefix for it, is given, in a
    box that scrolls sideways and takes focus, named by its caption. Everything the model
    wrote is escaped (maths rebuilt from an allowlist); the summary and the table caption
    are the tool's own words. The picture stays in the figure before it."""
    summary = escape_text(summary_text(figure, caption, name))
    parts = [
        f'<details class="figure-description"><summary class="{authored_class}">{summary}</summary>'
    ]
    parts.append(description_html(figure, math_alttext=math_alttext))
    grid = figure.data_table if data_table_shown(figure) else None
    if grid is not None and table_id is not None:
        grid = grid.model_copy(update={"caption": table_caption(figure, caption, name)})
        table = render_table(grid, id_prefix=table_id, math_alttext=math_alttext)
        parts.append(
            f'<div class="table-scroll" role="group" aria-labelledby="{table_id}-caption" '
            f'tabindex="0">{table}</div>'
        )
    parts.append("</details>")
    return "".join(parts)

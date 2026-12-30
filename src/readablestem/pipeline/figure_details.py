"""Long descriptions and chart data tables of complex figures (owned by the figures work).

The figure step asks for more than short alt text (prompt `figure.md`): a long description, the
table of a picture or of a chart, and whether the figure tells things apart by colour alone.
This module holds the deterministic parts that do not depend on the model call, so the step,
the assembler and the review screen share them:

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
- `missing_from_text`: the numbers of a table that the PDF's own text in the figure's region
  (`Element.text` of a figure) lacks, minus signs, thousands separators and trailing zeros
  normalised the same way on both sides. The one comparison behind every table of a figure;
- `value_basis`: the one place that says whether a table's values are "printed": the model says
  so, and the region's text lacks none of them or has no numbers to hold them against (a raster
  picture: its claim stands, as the words of a scanned page do);
- `table_caption` / `fact_text`: one rule for every value in a figure
  (`FigureFix.data_basis`, `Fact.basis`): it is written, and the words say how sure it is. A
  value read off gridlines, positions or bar heights is said to be approximate, in the table's
  caption or after the fact;
- `render_details`: the `<details>` written after a figure in the output: the long
  description (paragraphs, lists, maths as MathML), the facts as a list, then the data
  table through `table_html.render_table`.

Everything here is pure and bounded, and never reads `ConversionOptions`: rendering
depends on the stored fix only.
"""

from __future__ import annotations

import re
import unicodedata
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from functools import lru_cache

from readablestem.core.types import Check, Fact, FigureFix, TableGrid, ValueBasis
from readablestem.pipeline import cell_intake, table_step
from readablestem.pipeline.maths_marks import formulas
from readablestem.pipeline.safe_html import escape_text, sanitize_mathml
from readablestem.pipeline.table_html import render_table, text_latex
from readablestem.pipeline.validate import check_alt, clean_alt, strip_invisible

# A model's long description shorter than this is not a description (it is dropped).
LONG_MIN_CHARS = 40
# The longest transcription of a picture of writing (role `text-image`) that is kept. An answer
# cut off at the output limit is already caught (`figure_step`: asked again with more room, then
# for the alt text alone), so this only stops a runaway. It is above what the 6,144-token answer can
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
DEEPER = "  "  # before the mark of an item inside an item, once for each depth
# Program code in a transcription: the lines between two lines of three backticks, kept as
# printed (the spaces that start each line included) and written as `<pre><code>`.
CODE_FENCE = "```"
# A line that opens a block: the fence alone, or with the language's name ("```python").
# A line with code between fences on it ("```print(1)```") is a block of that one line.
_FENCE_LINE = re.compile(r"```[\w+#.-]*")
_ONE_LINE_CODE = re.compile(r"```(?P<code>(?=\s*+[^`\s])[^`]*+)```")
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
    The spaces before a list item say what it stands in (`nested`) and are kept, two a depth.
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
                item = _LIST_LINE.match(line.expandtabs(2))
                out.append(DEEPER * (len(item["deep"]) // len(DEEPER) if item else 0) + cleaned)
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
    written = [number for number, line in enumerate(lines) if line]
    if not written:
        return []
    return [CODE_FENCE, *lines[written[0] : written[-1] + 1], CODE_FENCE]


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


def missing_from_text(grid: TableGrid, region_text: str | None) -> list[Decimal] | None:
    """The numbers of the table that `region_text`, the PDF's text inside the figure region,
    lacks, one for each time the table has it more often than the text (a 72 read as the 85 two
    rows up). None when that text holds no number, so there is nothing to hold the table
    against."""
    printed = Counter(numbers_in(region_text))
    if not printed:
        return None
    return list((Counter(table_numbers(grid)) - printed).elements())


def value_basis(grid: TableGrid, region_text: str | None, *, claims_printed: bool) -> ValueBasis:
    """ "printed" or "estimated" for a table the model gave for a figure. `claims_printed`: the
    model says it copied every value from print in the picture. A number the region's text lacks
    was read off the drawing or misread, or that text is not the table's: it is never called
    printed on the model's word."""
    if claims_printed and not missing_from_text(grid, region_text):
        return "printed"
    return "estimated"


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
    gives it among the figures with no number ("picture 2 of 5", so a screen reader's list of
    buttons tells their summaries apart), else "the figure". Never the alt text: the summary
    and the table caption sit next to a picture that already has it (F-118), and a screen
    reader read it twice."""
    return figure_label(caption) or name or "the figure"


# Words of a fact that already say its value is an estimate ("about 3", "\\(x \\approx 3\\)").
_SAID_ROUGHLY = re.compile(r"\b(?:about|approx\w*|roughly|estimat\w*)\b|\u2248", re.IGNORECASE)


def fact_text(fact: Fact) -> str:
    """A fact's words as students get them: a value read off the picture says that it is
    estimated, once. Labels, entities and relations whose basis is "estimated" are where the
    drawing puts things, said roughly in their own words; a fact with no kind counts as a
    value."""
    text = fact.text.strip()
    if fact.basis != "estimated" or fact.kind not in (None, "value") or _SAID_ROUGHLY.search(text):
        return text
    return f"{text[:-1]} (estimated)." if text.endswith(".") else f"{text} (estimated)"


TRANSCRIPTION_CHECK = "figure.transcription"
WRITING_LOST_CODE = "picture_writing_lost"


def writing_lost_open(checks: Sequence[Check]) -> bool:
    """The figure's decision `picture_writing_lost` is still open: what it holds of the
    picture's content is lost or unreliable (no copy, the model's uncorrected rows of a table, a
    formula that does not convert, an `[unclear]` mark). Whatever long description the figure
    has is a proposal for a person to correct and is written to no draft and no student file
    (`assemble`), and the fix is not acceptable as it is (`web.review.can_accept`): the reviewer's
    "Save changes" validates the text again and closes the decision; "Save for later" does
    not."""
    return any(
        check.name == TRANSCRIPTION_CHECK and check.code == WRITING_LOST_CODE and not check.passed
        for check in checks
    )


def copy_kept(figure: FigureFix | None) -> bool:
    """A copy of the picture's content was kept: a table of what is printed in it (values read
    off a drawing are no copy), or a long description that is its text
    (`FigureFix.transcribed`). The one test the figure step uses to keep a copy whose
    confidence is low, to ask a person for a picture with none, and to word the notice for a
    picture of writing that was not transcribed."""
    return figure is not None and (
        (figure.data_table is not None and figure.data_basis in {"printed", "reviewed"})
        or (figure.transcribed and bool(paragraphs(figure.long_description)))
    )


def summary_text(figure: FigureFix, caption: str | None, name: str | None = None) -> str:
    """The `<summary>` of the details after a figure: says what is inside and which
    figure it belongs to ("Description of Figure 2.3"; "Text of Figure 2.3" when the
    figure is a picture of writing and the text is what it says, `FigureFix.transcribed`).
    `name`: an unnumbered figure's (`figure_name`)."""
    name = figure_name(caption, name)
    if paragraphs(figure.long_description):
        return f"Text of {name}" if figure.transcribed else f"Description of {name}"
    return f"Description of {name}" if facts_html(figure) else f"Data for {name}"


def table_caption(figure: FigureFix, caption: str | None, own: str | None = None) -> str:
    """The data table's caption: says when the values were read from the image. A picture of a
    table is its cells as printed, so its caption never says the values are approximate. A
    figure with no number is "the figure": the table stands inside its details, whose summary
    names it. `own`: the caption the table was written with (which panel it is of)."""
    name = figure_name(caption)
    printed = figure.data_basis == "printed" or figure.role == "table-image"
    said = (
        f"Data shown in {name}" if printed else f"Data read from {name}; the values are approximate"
    )
    return f"{said}. {own}" if own else said


def has_details(figure: FigureFix | None) -> bool:
    """A non-decorative figure with a long description, facts or a data table to show."""
    return (
        figure is not None
        and not figure.decorative
        and (
            bool(paragraphs(figure.long_description))
            or bool(facts_html(figure))
            or figure.data_table is not None
        )
    )


# --------------------------------------------------------------------------- words and maths

# Maths inside a description: `\( ... \)` or `\[ ... \]` (the reader's own marks), written
# as MathML. LaTeX that does not convert stays as its words, escaped.
_LIST_LINE = re.compile(rf"(?P<deep> *)(?:{LIST_MARK}|(?P<number>\d{{1,3}})\. )")


def nested(line: str) -> str:
    """A line of a list as it stands inside an item: two spaces deeper, and an item itself."""
    return DEEPER + (line if _LIST_LINE.match(line) else f"{LIST_MARK}{line}")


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
def _maths_html(latex: str) -> str | None:
    from readablestem.pipeline import equation_step
    from readablestem.pipeline.assemble import print_fit, scroller_attrs

    reading = equation_step.inline_reading(latex)
    if reading is None:
        return None
    _, mathml, _ = reading
    written = sanitize_mathml(mathml, display="inline")
    # (a description's maths mostly stands in a list item; one as deep as it may be is rare)
    scroller = scroller_attrs(written, None, indents=1) if written else ""
    if not written or not scroller:
        return written
    return (
        f'<span class="equation-scroll{print_fit(written, indents=1)}"{scroller}>{written}</span>'
    )


def unconverted_maths(text: str | None) -> int:
    """How many formulas in `text` cannot be written as maths (they stay as LaTeX words)."""
    return sum(_maths_html(latex) is None for latex in maths_in(text))


def rich_text(text: str) -> str:
    """A description's words as HTML: escaped, with each formula as MathML."""
    out: list[str] = []
    at = 0
    for found in formulas(text):
        out.append(escape_text(text[at : found.start]))
        mark = text[found.start : found.end]
        out.append(_maths_html(found.latex) or escape_text(mark))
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


@dataclass
class _Item:
    """A list item: its words, and the lists that stand inside it."""

    text: str
    lists: list[_List] = field(default_factory=list)


@dataclass
class _List:
    ordered: bool
    items: list[_Item] = field(default_factory=list)


def _blocks(text: str | None) -> list[tuple[str, list[str]] | _List]:
    """A long description as blocks, in order: ("p", [line]), ("code", lines) and lists. A
    line starting "• " is a list item, and so are two or more lines numbered "1. ", "2. " in a
    row; two spaces before an item (`nested`) put it inside the item above it, so a tree is
    read as a tree. Lines between two fence lines (`CODE_FENCE`) are one code block; any other
    line is a paragraph."""
    blocks: list[tuple[str, list[str]] | _List] = []
    path: list[_List] = []  # the list open at each depth
    for is_code, line in _lines_and_code(text):
        found = None if is_code else _LIST_LINE.match(line)
        if found is not None:
            number = int(found["number"] or 0)
            path = path[: len(found["deep"]) // len(DEEPER) + 1]
            depth = min(len(found["deep"]) // len(DEEPER), len(path))
            goes_on = (
                depth < len(path)
                and path[depth].ordered == bool(number)
                and number in (0, len(path[depth].items) + 1)
            )
            if goes_on or number in (0, 1):
                if not goes_on:
                    path = [*path[:depth], _List(ordered=bool(number))]
                    if depth:
                        path[depth - 1].items[-1].lists.append(path[depth])
                    else:
                        blocks.append(path[0])
                path[depth].items.append(_Item(line[found.end() :].strip()))
                continue
        path = []
        last = blocks[-1] if blocks else None
        if not is_code:
            blocks.append(("p", [line.strip()]))
        elif isinstance(last, tuple) and last[0] == "code":
            last[1].append(line)
        else:
            blocks.append(("code", [line]))
    return blocks


def _list_html(block: _List) -> str:
    """A list and the lists inside its items. A lone "1. " numbers nothing: it is a bullet's
    words inside a list, a paragraph on its own (`long_description_html`)."""
    alone = block.ordered and len(block.items) == 1
    kind = "ol" if block.ordered and not alone else "ul"
    items = "".join(
        f"<li>{'1. ' if alone else ''}{rich_text(item.text)}"
        f"{''.join(_list_html(inner) for inner in item.lists)}</li>"
        for item in block.items
    )
    return f"<{kind}>{items}</{kind}>"


def long_description_html(text: str | None) -> str:
    """The long description: paragraphs and lists, each line's maths as MathML."""
    parts: list[str] = []
    for block in _blocks(text):
        if isinstance(block, _List):
            first = block.items[0]
            if block.ordered and len(block.items) == 1 and not first.lists:
                parts.append(f"<p>1. {rich_text(first.text)}</p>")
            else:
                parts.append(_list_html(block))
            continue
        kind, lines = block
        if kind == "code":
            wide = max(len(line) for line in lines) > CODE_WIDE_CHARS
            stop = ' tabindex="0" role="group" aria-label="Program code"' if wide else ""
            parts.append(f"<pre{stop}><code>{escape_text(chr(10).join(lines))}</code></pre>")
        else:
            parts.append(f"<p>{rich_text(lines[0])}</p>")
    return "".join(parts)


def facts_html(figure: FigureFix) -> str:
    """The facts as a list, each as students get it (`fact_text`)."""
    items = "".join(f"<li>{rich_text(fact_text(f))}</li>" for f in figure.facts if f.text.strip())
    return f'<ul class="figure-facts">{items}</ul>' if items else ""


def description_html(figure: FigureFix) -> str:
    """What follows the figure's summary: the long description, then the facts as a list."""
    return long_description_html(figure.long_description) + facts_html(figure)


def tables_html(
    figure: FigureFix,
    caption: str | None,
    *,
    table_id: str,
    classes: str = "table-scroll",
) -> str:
    """The figure's tables of values, each in a box that scrolls sideways and takes focus,
    named by its caption. `table_id`: a unique id prefix for them."""
    parts = []
    for number, grid in enumerate(figure.tables, start=1):
        prefix = table_id if number == 1 else f"{table_id}-{number}"
        said = {"caption": table_caption(figure, caption, grid.caption)}
        if grid.caption_latex:
            lead = text_latex(f"{table_caption(figure, caption)}. ")
            said["caption_latex"] = f"{lead} {grid.caption_latex}"
        table = render_table(grid.model_copy(update=said), id_prefix=prefix)
        parts.append(
            f'<div class="{classes}" role="group" aria-labelledby="{prefix}-caption" '
            f'tabindex="0">{table}</div>'
        )
    return "".join(parts)


def render_details(
    figure: FigureFix,
    caption: str | None,
    *,
    table_id: str | None,
    authored_class: str,
    name: str | None = None,
) -> str:
    """The `<details>` written right after a figure (`name`: an unnumbered figure's,
    `figure_name`): the long description as paragraphs and lists with its maths as maths, then
    the facts as a list, then its tables of values when `table_id` is given (`tables_html`).
    Everything the model wrote is escaped (maths rebuilt from an allowlist); the summary and the
    table caption are the tool's own words. The picture stays in the figure before it."""
    summary = escape_text(summary_text(figure, caption, name))
    parts = [
        f'<details class="figure-description"><summary class="{authored_class}">{summary}</summary>'
    ]
    parts.append(description_html(figure))
    if table_id is not None:
        parts.append(tables_html(figure, caption, table_id=table_id))
    parts.append("</details>")
    return "".join(parts)

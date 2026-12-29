# Tables

How a data table becomes an accessible HTML table: the rows of the page reader's answer, or of a Word
or LaTeX file, become a grid (`pipeline/table_step.py`), the checks hold it, and
`pipeline/table_html.py` (`render_table`, the one serialiser) writes it inside
`pipeline/assemble_tables.py`.

The review card is in [web.md](web.md) ("The table card"). Results stored before 2026-12-29 may hold
tables found and rebuilt from the PDF's own words and lines, with no model. That code is deleted.

A table is read with its page: the page reader gives its rows, cells, spans, header marks and math
([page-reader.md](page-reader.md)). `pipeline/table_step.py` asks no model. It makes the grid
(`grid_from_output`, `cell_from_output`) for the page reader and for a table in a picture
(`figure_step`), and holds the checks. A new table has its structure and its flat math checked
(`structure_checks`, `flattened_check`); a person's edit of a stored table that carries the grid
layout read from the PDF (`Element.table`) is also held to the PDF's words (`table_checks`).

## From the rows to a grid

`grid_from_output` places the cells as HTML does: each row's cells from the left, skipping
slots a cell above spans into; a span is cut at the last row; slots no cell covers become
empty cells (models often leave empty cells out). Whitespace in a cell is collapsed.
LaTeX is kept only for real math: `5.2\ \text{m/s}` is plain text, `10^{-11}` is math,
converted to inline MathML through `validate.check_latex`, `safe_latex_to_mathml` and
`check_mathml`; a cell whose LaTeX fails keeps its text, with the formula in it as `[LaTeX]`, as a
sentence does. A footnote's mark at the end of a cell is no part of its LaTeX (a power would be read:
"x² a" as x to the 2a): it stands after it, raised, and links to the note
(`TableCell.script_runs`, `marks_at`). A blank to fill in is "answer blank" in a cell, where an empty
cell is "blank". An answer with no rows, more than
60 columns, more than 300 rows or 5,000 cells is unusable.

## Header policy (`table_step._header_policy`)

OpenStax marks only column headers, while the models also mark an identifying first column as
row headers. Both are valid; the rules are:

- **Column headers:** the top rows whose non-empty cells are all headers, at least one
  of them a column header, are the header rows (`<thead>`, `scope="col"` or
  `"colgroup"`). A "row" flag in a header row (the corner cell) is a column header. A row
  of one full-width header cell counts as a header row only above the column labels (a
  group label over every column); below them it is a section.
- **Row headers** only for a column whose body cells the model marks as row headers
  **and** that are non-empty, not numbers (a cell whose first letter or digit is a
  digit: "2019", "-3.5", "2 kg") and all different (planets, substances, quantities).
  Otherwise they are data cells. The leading such columns are the row headers (`header_cols`;
  two when a row-spanning group label such as "Metal" comes before "Aluminium",
  "Copper"). A label column after data cells is the second of two tables printed side
  by side ("Planet | Mass | Planet | Mass"): it is kept, and `table_html` then writes
  headers/id, so 1898 is labeled Jupiter, not Mercury. A column marked so after data
  cells whose cells are not labels would leave the row headers to its left labeling
  its half of each row (`scope="row"` covers the whole row), so those are dropped too,
  with the note `row_headers_dropped`. Partial row flags are dropped.
- **Label/value tables** ("Mass | 2 kg") therefore get row headers and no `<thead>`.
- **Sections:** a header cell across the full width of the body is a section heading
  (`scope="rowgroup"`, its own `<tbody>`).
- **More header rows (a table of the page reader's, `page_reader_build._parts_of_table`):** a row of
  only header cells right under the header rows is one of them, also with no `<thead>`; further down
  it starts a second set of column headers, and the table is written as one table for each set, so no
  value is read out under a name that is not above it. A row whose cells after the first are numbers
  (a "Total" row set in bold) is a row of values.
- **Caption:** the "Table N" caption printed beside the table (`Element.caption`): a caption is
  never invented. No caption, no `<caption>`.

## A table that goes on over a page break

The part on the later page is marked once both pages are read (`page_joins._table_goes_on`): the report of the first page says that it goes on and that of
the second that it began before, the last block of the one and the first of the other are tables
with the same number of columns, and the second has no header row, or the first one's again. A
caption of its own ("Table 2 ...") makes it another table, unless it repeats the first one's
label or starts with "continued". A caption with no label is another table's too.

**The header of a continued table.** A part that goes on from the page before is written
with the header rows of the part before it when it has none of its own and the table
step's grid has the same number of columns (`assemble_tables.carry_headers`, at the time
the page is written: the stored grids are not changed). All
the header rows are carried, merged cells included, or none; a table of three pages carries
its header to the third from the second. A part that printed its header again keeps it and
gets no second one. Where the columns do not agree, or the part's first rows repeat the
header without being marked as one, nothing is carried and the notice
`table_header_missing` ("Worth a look") says the part has no header row. A table whose
first part has no header row gets neither. A part that is given the header gets the notice
`table_header_carried` ("Worth a look"): the review card shows the grid stored for the
part, which has no header row, so the notice is where a reviewer learns what students get
and can check that the two parts are one table.

## Where the header meaning came from (`TableGrid.header_source`)

A first row is never made a header only because it is first. Each table says where its
header rows and columns came from, and a table with no evidence for one is a choice for a
person:

| `header_source` | Set by | Meaning |
|---|---|---|
| `model` | `table_step` (the header policy) | the model marked the header cells; the policy kept them |
| `layout` | the `use_local` change (and older results) | the reader of the PDF found the header rows itself (a ruled line under the row, a gap, a header the table reader marked: `TableGrid.header_rows` of the grid read from the PDF) |
| `source` | `source/ltx_reader`, `source/docx_reader` | the Word or LaTeX file marks them (a `thead` or `th`, a header row Word repeats, or the table style's first-row flag, which also has the warning check) |
| `reviewer` | the card's header choice, "Save headers" | a person chose them; Undo puts the earlier grid back whole |
| `none` | all of the above | no header cell and no evidence for one |

A grid read from the PDF with no header row found (`none`) has no header cell, so
`table.headers` `no_headers` fails and the table is required: the card offers **Use the first
row as headers**, **Use the first column as headers**, **Use the first row and column as headers**
and **It is not a table**, and no accept. The first three are the same `headers` edit "Change the table" makes.
The field is left out of the stored JSON when it is None. A Word or LaTeX table with no header
mark (`none`) is the same required choice, with no model call (`ltx_reader.headers_to_choose`);
a one-row table and a table that is not data are excepted.

## Checks

All codes are content-free (`Check.name`, `Check.code`); each has a sentence in
`web/messages.py`.

| Check | Code | What it means | Tier |
|---|---|---|---|
| `table.grid` | `grid_invalid` | cells overlap or reach outside the table (`grid_problems`) | required |
| `table.headers` | `header_problem` | a column header among the values, or headers covering a table of several rows and columns: a value would be read out under a name that is not its own | required |
| `table.headers` | `header_irregular` | a data cell among the headers, a header that goes on beside the values, or a row of headers alone (a blank form): every value keeps its own names | optional |
| `table.headers` | `no_headers` | a data table with no header cell at all | required |
| `table.headers` | `none_printed` | the same for a table read from the picture of its page: the page prints none | note |
| `table.grid_agreement` | `grid_size_differs`, `spans_differ` | words that share a row, a column or a merged cell in the PDF's grid do not in the model's (only with a local grid that holds words). A row or column with nothing written in it, or a merge of empty cells, that only one of the two grids has is no difference (`table_step._facing`) | required |
| `table.cell_text` | `text_mismatch` | a word, number or meaningful symbol dropped, added twice, invented or changed | required |
| `table.cell_text` | `row_mismatch` | every word is there, one is in another row than in the PDF | required |
| `table.cell_text` | `cell_mismatch` | every row's words are there, one is in another column of its row (an empty cell left out, two values swapped) | required |
| `table.cell_text` | `whitespace_differs` | each cell equal to the PDF cell in its place once spacing is ignored ("12 345" and "12345", "tempera- ture") | optional note |
| `table.cell_text` | `no_pdf_text` | no PDF words to compare (no local grid with text, no element text) | required |
| `table.math` | `flattened_maths` | a grid read from the PDF ("Use the grid read from the PDF") has a cell whose math its text gives flat: an arrow over a symbol, another accent (a combining mark or spacing accent) on a word of at most three letters (an accented word such as an OT1 font's "Mu¨ller" is text), a stacked fraction (a raised digit before a baseline one), a raised run written `^(...)` (`assemble_tables.flattened_cells`). Error severity: no Accept, and `rebuilt_grid` keeps the image until those cells are LaTeX | required |
| `table.edge_text` | `text_at_edge` | older results only: a line of the table's own text size stands right under its box, starting where a column starts (`REASON_EDGE_TEXT`): probably the rest of a wrapped cell the box ended a line early. The grid and the crop both lack it, so no second reading can differ | required |
| `table.math` | `invalid_latex` | a math cell's LaTeX fails a validator (error severity; the cell shows its text) | required |
| `table.math_symbols` | `symbol_mismatch` | a math cell's letters, digits or Greek letters differ from the PDF glyphs in its place; unlike an equation, with their case (5 mW is not 5 MW) and, unless the MathML stacks digits (a fraction, a root, scripts above and below), its numbers as written (6.67 is not 66.7, 10^-31 is not 10^-13; a text layer that runs a flattened exponent into its base, "1024" for 10^{24}, still agrees) | required |
| `table.math_signs` | `sign_mismatch` | a sign or relation in a math cell differs (the equation step's `compare_signs`; an en dash between digits in the PDF cell counts as a minus sign, the raise of 10^-18 lost) | required |
| `table.math_style` | `style_mismatch` / `style_cosmetic` | a meaning-level letter style (a bold vector read as plain) / a cosmetic one | optional note / optional note (a style is a heuristic about a font, as an equation's) |

Older results also carry these codes, which no conversion gives now and the review screen still
explains: `table.source` `local_grid`, `table.fallback_reading` `fallback_not_reread`, `table.kind`
`numbers_not_a_table` (all required), `table.kind` `written_as_text` and `table.row_headers`
`row_headers_dropped` (optional), and the reasons `table_not_rebuilt`, `not_data_table`,
`invalid_table` and `model_<outcome>` of a table kept as its image.

**The cell-text bijection.** The words compared are numbers (with a minus sign glued to
them at the start, or after a space, an opening bracket, a colon, a semicolon, a comma or
one of the symbols below, so "10 × -5", "(3,-5)" and "10^-18" keep their signs while
"1-3" is a range and "C-14" a hyphen; U+2212 is always a minus sign, so "10−18" keeps
it), runs of letters, and symbols that carry meaning in a cell
(`/ × · * % ‰ + ± ∓ = ≠ < > ≤ ≥ ≈ ~ ^ ° √ ∞ ∝`): m/s is not "m s", 5 % is not 5, and
10^5 is not 105. A run of superscript characters is first written as `^` and its plain
form (`10⁻¹⁸` is "10^-18", as the model types it), then the text is NFKC normalised
(ligatures, full-width forms), invisible format characters dropped, dashes folded into
one, pdfTeX's U+2206 into Δ; case is kept (mW is not MW); brackets, quotes, commas and
full stops are not compared. The
non-math cells of the answer, as a multiset, must equal the PDF's words:

- with a local grid of the same rows and columns (empty ones aside), **cell by cell**: each answer cell against the
  local cell in its place (row by row when the merged cells differ, which is
  `spans_differ` anyway), leaving out the local cells where the answer has math (the
  math checks compare those). A failure whose row totals still match is
  `cell_mismatch` (a value moved to another column: the blank cells the model left out
  of "Male | ___ | ___ | 14 | 55" put 14 under the wrong heading); one whose table totals
  match is `row_mismatch`; one where each cell holds once all spacing is removed is
  `whitespace_differs` (a cell boundary moved, "1.5 | 23" read as "1.52 | 3", is not);
- otherwise (the grids disagree, or only `Element.text` is there) over the **whole
  table**: no word may be added, and the PDF words no text cell accounts for must be
  exactly the math cells' letters and digits (a math cell's text layer is flattened,
  so it is compared as a bag of symbols, like an equation).

This catches dropped, duplicated and invented numbers that a substring test cannot (a
wrong "1" when a "1" appears elsewhere in the table).

**Math cells** are compared with the PDF glyphs of the local cell in the same place
(only when the grids stand on each other, `_facing`): `equation_step.text_layer_symbols_differ`,
`signs.compare_signs` when the letters mostly agree, and `text_layer_style`, the same
rules and thresholds as an equation. Unlike an equation, a math cell where the PDF has
no letters or digits at all is a `symbol_mismatch`: the rest of the table has a text
layer, so math read into an empty cell was invented.

## Status and review tier

Every check passed: ACCEPTED, no review. Only notes failed (`core.triage.REASONS`:
`whitespace_differs`, `style_cosmetic`): ACCEPTED, optional. Otherwise NEEDS_REVIEW, required: the
proposal is written as it is, like an equation waiting for review, and rejecting it keeps the image.
The review screen names the failing checks beside the picture.

## Output

A grid that is not a table of data (`is_data` False) is written as its cells' text in reading
order (`assemble_tables.text_html`), keeping what goes together: two columns whose every
row is a short term and its text as a description list (`<dl>`), cells that are all
short terms as a list, anything else one paragraph per cell; its "Table N" caption comes
first as a paragraph, and nothing is flagged.

`assemble_tables.render_table_element` writes a usable proposal with `render_table`
inside `<div class="table-scroll">`, which scrolls sideways on a narrow screen (WCAG
1.4.10: the table scrolls, not the page). Only a table that may be wider than a 320 CSS px
screen is a tab stop, named by its caption with `role="group"`: a
keyboard user can only scroll a box that takes focus, and a tab stop on every small
table would make a long document tedious. A table with no caption is named on the table
and on its box (`assemble_tables.table_names`), never with an invented caption: a part
that goes on from a captioned table on the page before is "<caption>, continued", any
other is "Untitled table 1 of 2", counted over the tables with no name of their own ("Untitled
table" when there is one), so a screen reader's list of tables and regions tells them apart
and no name is taken for a table's printed number. The width estimate (`estimate_min_width_em`:
per column the longest word at 0.6 em a character, or a math cell's estimated width,
plus 1.4 em of padding and borders a cell; tab stop from 13 em of the 16 em available)
errs wide, so that no table overflows without being a tab stop. A proposal without a
caption gets the element's "Table N" caption, so it is never lost. Table CSS is added only to documents with a rebuilt table.

`html_checks.static_checks` adds five rules to documents that contain a `<table>` (none
otherwise): `html.table_headers` (a data table has a `<th>`), `html.table_header_scope`
(every `<th>` has `scope`, or an id in a table that uses `headers`),
`html.table_header_text` (no empty `<th>`), `html.table_caption` (a warning: a "Table N
..." paragraph right beside a table without `<caption>`, by the shared caption pattern
(`core/captions.py`, Roman numerals included), so "Table 2 shows that ..." is not one) and `html.table_layout` (no `role="presentation"`
table: the output never uses tables for layout). axe-core covers `th-has-data-cells`,
`td-headers-attr` and `scope-attr-valid`; the browser suite runs it on tables of every
shape the step writes.

## Known limits

- A math cell is compared as a bag of letters (with their case) and of numbers: two
  whole numbers swapped inside one math cell are missed, and so are digits in a
  fraction or a root (only their bag is compared, as for an equation). Plain numbers
  are text cells (LaTeX without commands or scripts is treated as text), so the word
  check covers them.
- The checks are only as good as the local grid: a grid that splits a wrapped cell into
  two rows, or misses a merged cell, sends a correct answer to review.
- A text layer that differs from the print (small caps given as lower case, a ligature
  NFKC does not fold) makes a correct answer a `text_mismatch`.
- An em dash for "no value" folds into the dash that is not compared: an answer that
  leaves that cell empty passes.
- No speech text for math cells (the review screen reads the MathML).

## Tests

| File | What it covers |
|---|---|
| `tests/test_steps_table.py` | rows to a grid (placement, math cells, the header policy), the checks against the PDF's words (moved, dropped and changed words, grid agreement, spacing), recorded real answers, HTML and script in cells escaped |
| `tests/test_assemble_tables.py` | the scroll box and tab stop, the width estimate, the caption kept, the HTML table rules, axe and 320 px reflow in Chromium (`browser`) |
| `tests/test_table_html.py` | the serialiser (contracts work) |

## Review: clean tables, a grid that is not a table, a math cell read

Three actions of the table card, in `web/review.py` and `routes/edits.py` (the card itself is
described in docs/web.md "The table card" and "Rough edges"):

- **Accept all clean tables.** A table that waits although nothing was found wrong with it
  (a data table with a proposal, no failed check of any kind, no structural problem, no math the
  PDF gives flat; `review.is_clean_table`) is accepted with every other such table in one write.
  A table with a finding, kept as an image or written as text is never swept in.
- **This grid is not a table.** The
  grid read from the PDF's own words (else the proposal's) is written as text, one cell after
  another (`assemble_tables.text_html`). Refused for a grid with no text or flattened math.
- **A math cell read by the model.** The equation step reads the cell's crop (its box, or the
  box of the cell of the grid read from the PDF in its place) and the answer goes through the
  cell's edit checks (`web.edit_check.check_cell_edit`, against the PDF's text in that cell). It
  is a model call from the review, so it is spend capped like the conversion's (docs/web.md,
  "What the model costs here").

## Math cells from glyphs

In an older result of a TeX paper, a cell whose glyphs say it is math has a reading of its own:

1. **Marking.** The cell is an inline equation element of the table (`parent_id` = the table, reason
   `table cell maths`) with its crop, and `TableCell.equation_id` names it. No conversion makes such
   cells now: the page reader writes a cell's math into the cell.
2. **The equation step** reads the cell's crop like any inline equation (its glyph checks, its flags, its place in the
   review).
3. **One source per cell** (`pipeline/table_math.py`). A glyph belongs to one cell (the cell boxes of a detected grid overlap
   by a few points: the one it overlaps most), and a cell becomes an equation only when the letters and digits of the glyphs
   equal the cell's own text. When the page is written
   (`assemble.render_html` and every re-render of the review screen) the cell shows its equation's current LaTeX and MathML,
   also when the equation is flagged for review (it has its own decision, as an inline formula of a paragraph has), so a
   reviewer's edit or accept of the equation is the cell's in the HTML, Word, EPUB, Canvas and the record, which are made
   from it. A failed, abstained or rejected equation leaves the cell as its table has it; the cell's text, header and
   span never change, and the equation elements of cells are not written on their own.
   **A cell and its equation are edited as one**: LaTeX typed into the cell on the table card is written to the equation
   with the same checks (`web.review._written_through`), and an edit of the equation is written to the cell; each is its own
   recorded change of the same write, so Undo takes both back, and the page, every re-render of the review screen and the
   files made from the page show the person's reading. The card marks such a cell "(also an equation)" and says so in its form.

Revised uploads carry the equation like any inline equation (by its element), which moves when the table's cells do.

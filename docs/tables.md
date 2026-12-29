# Tables

How a data table in a PDF becomes an accessible HTML table. Two parts:

- **Detection** (`pipeline/tables.py`, below): finds tables on every analyzed page,
  builds the grid from the PDF's own words and lines (`Element.table`, source "local")
  and claims the rows and the "Table N" caption from the text flow. No model call.
- **The table step** (`pipeline/table_step.py`, further below): a vision model reads the
  table from its crop, deterministic checks compare the answer with the PDF's words, and
  the result is written by `pipeline/table_html.py` (`render_table`, the one serialiser)
  inside `pipeline/assemble_tables.py`.

The review card is in [web.md](web.md) ("The table card") and the evaluation in
[history.md](history.md). Flags and review tiers are in [web.md](web.md).

## Detection (`pipeline/tables.py`)

Layout calls `tables.find(page, lines, paths)` for every analyzed page, before columns,
rows, headings and equations are worked out ([layout.md](layout.md), "How a page is
read", step 0). No model call; the same PDF always gives the same tables.

### Which pages are looked at

Layout runs the detector below only on a page that could hold a table
(`tables.may_hold_table`), because the detector is most of a page's analysis time. `judge`
keeps a box only with a grid (step 2),
so a page is left out when it has no rule pieces enough for a ruled table (three row or
three column rules, or two of each, counted per position, every drawn rule, stroked
rectangle and thin image included), nothing for aligned text (no x position at which three
visual lines have a gap wider than half the font size, or a rule between two glyphs), and
no ruled grid with a line of text in two columns. The thresholds are looser than the
arbitration's (a gap counts from 0.5 of the font size, not 0.8), so a glyph the box leaves
out cannot decide it: the test only ever passes too many pages. It cannot be made much tighter
and still skip only pages `find` would return nothing on: most pages it passes for nothing pass
on aligned gaps (two text columns, the space round a relation sign, a list marker), and `judge`
drops those only for boxes it makes itself.

Three more rules keep a page of pen strokes from costing minutes. The detector's time depends on
what is drawn on the page, not on its tables:

- a page kept as its image beside its text (`text_kept`, [layout.md](layout.md)
  "Page cap") is not given to it;
- a page with more than `tables.MAX_DETECTOR_ITEMS` (30,000) path items has no table
  proposed, and its lines are read as text;
- a document has a time budget for slow detections (`tables.DetectorBudget`), counted in
  the CPU time of the thread that searches (`time.thread_time`), so waiting for a core on a
  busy machine costs it nothing. A search longer than `DETECTOR_FREE_S` (3 s; a page with a
  table takes under 1 s) draws the time beyond that from `DETECTOR_EXCESS_S` (360 s) for
  the whole document. When that is used up, the document's remaining pages get no
  proposals from the layout model and no continued table (`find_continued`); their own
  rules and aligned text still propose. Nothing countable on a page before the search
  predicts its cost, which is why the limit is time and not a count of work.

  A stop is said, not silent: the conversion writes the "not finished" fact `table_search`
  with reason `time_limit` for each page cut short (`job_not_finished`, operations.md), each
  such page carries the notice `tables_not_searched` ("Not handled in this file"), and the job is
  not "Ready" with nothing to add until the owner has seen it. A document within the budget
  reads exactly as it would without one. A search that cannot be made at all (the layout
  add-on is not installed, a page of more than `MAX_DETECTOR_ITEMS` drawn items, a search that
  raises, a table found whose grid cannot be read) is counted by `DetectorBudget.missed`, once a
  page, and carries the same notice, but writes no "not
  finished" fact: no limit stopped it, and a replay with a time-limit fact of this step is
  counted as failed (`measure.TABLE_SEARCH_STOPPED`). Evals and replays run without it
  (`TABLE_SEARCH_UNLIMITED`, eval.md "The same file gives the same document"), so no score
  depends on the machine; a measure run refuses to start on a machine where the add-on cannot
  be loaded (`measure.NoTableDetector`).

  With 360 s, none of 161 recorded arXiv papers is stopped even when every search takes four
  times its recorded time, which is the share of a core a small hosting plan gives a job. The
  papers are not course material, and the CPU time onnxruntime spends on its own threads is not
  counted.

### How a page's tables are found

1. **Propose.** PyMuPDF Layout (`pymupdf-layout`, ONNX layout models in the wheel) with
   `page.find_tables(union=True, refine=True)`, under layout's PyMuPDF lock, with its own reads
   of the page's text made without the pictures (`glyph_boxes.text_without_pictures`). It returns
   boxes in display coordinates (on a page with `/Rotate` too) and PyMuPDF's own refined
   grid for each box. Boxes made from the page's own lines and rules (`own_proposals`) go
   through the same arbitration: *rule frames* (the span between two rules of one extent, a
   booktabs table's top, header and bottom rules, or the double rules round a table of text) and
   *text blocks* (runs of lines with text in aligned cells: an unruled list of symbols and their
   meanings, a table set without rules). They exist for what the layout model does not propose:
   unruled lists, fragments of a table ruled only above and below whose cells are justified
   paragraphs, and every page with more than `MAX_DETECTOR_ITEMS` drawn items, where the model
   is not run. A page whose text reads sideways (a landscape table on a portrait page with no
   `/Rotate`: `_page_turn`) is analyzed turned upright and the results turned back
   (`TableGrid.turned` says how far the table's picture must be turned to read it; `layout.crop`
   does).
2. **Arbitrate** (`judge`). The detector also boxes vector figures, tables of contents,
   equations and bullet lists.
   Each box is first trimmed of a `"Table N"` caption the detector boxed with it, then
   grown to the rules drawn just around it (`_snap`) and, for a blank worksheet table the
   detector cut to its header row, along its column rules and a stack of full-width row
   rules (`_extend`, `_stack`; never across running text, a caption, or the gap to
   another ruled table). Then it is kept only with a grid:
   - *ruled*: three or more row rules (or column rules), or two of each; or
   - *aligned text*: text in two or more columns on at least three lines, with at least
     75 % of the cells lining up (left, right or center) in their column.

   It is dropped as a table of contents (dot leaders, or titles each ending in an
   ascending page number), a list (most cells start with a bullet), diagram labels (no
   cell longer than two letters or digits, unless a "Table N" line stands over a grid that lines
   up: a truth table), a picture, or "no grid". A box is a picture (`_picture`) when it holds
   ink that is neither a rule, nor the shade behind text or a picture, nor what one drawn cell
   holds (`_cell_ink`). A drawn cell lies between two row lines that cross half the box: rules, or
   the edges of cells painted side by side, most of them with text. A fill from one line to the
   next is a cell's shade, blank or not; a bar ends where its value is. Other marks inside one
   cell (a formula drawn as outlines) are its content in a grid of text, where the cells with
   text alone cover most of the grid: a chart's panels and the squares between its gridlines do
   not. The formula stays outside the grid: its cell is blank, and it is an equation or a picture
   of its own beside the table.
   For a box made here that is four drawn shapes (plotted lines, dots, bars, arrows),
   those within 30 pt round it included (a legend beside its plot), or curves and images over 5 % of it. For a box the detector
   proposed it is four shapes in the box or 20 %; when its text grid covers half the lines,
   the pictures and marks stand in the table's cells, and only twelve shapes make it a chart.
   Rules that run through words (graph paper) are not evidence. When two kept boxes overlap, the larger stays; the
   detector's boxes first, so a box made here never replaces one (but a box made here that
   holds a smaller table of its own is a callout's outline and yields to it).
   One rule covers captions. A "Table N" line just above or below a box (Roman numerals too:
   "TABLE II.") makes it a table whatever its columns look like, when the box is ruled or, for
   the detector's, has three lines with text in two columns; a ruled two-column box of prose
   under a caption is data (`is_layout_grid` is decided after the captions are attached);
   columns of justified text, whose padding is narrower than a
   cell gap, come from the strips no word crosses (`_word_gutters`); a numbered equation or
   reaction at the top or bottom of a box is cut off it, and a line that opens with an item
   number left of all the rows above it ("8. Explain ...  (4 points)" under the three rows of
   question 7) ends a text block (`_text_blocks`); and a box made here is dropped as lettering
   smaller than the page's (a diagram), page text (two
   prose columns, or one gutter in the middle of the page), references, numbered or bulleted
   lines, algorithm lines, equations (lines of relations, equation numbers), authors and
   addresses, a block of bare numbers (a matrix), bold terms with their descriptions
   (`_bold_terms`, a LaTeX `description` list) or running text in a box (`_text_block_dropped`).
   Lines of relations whose last cells open with "if", "when", "where" or the like are a list of
   definitions, not equations (`_conditions`). Groups of rows between far-apart rules are one
   table when the spans follow each other with no space between and the detector's box covers
   part of the stack (`_joined_frames`). A detector's box without column rules that holds a
   "Table N" line of its own between its rows is two tables, cut there (`_cut_at_captions`).
   A stack of three rules (top, under the header, bottom) whose header row names two or more
   columns and whose body keeps to them in two lines or more (every cell in one column, lined
   up with a header cell by left edge, right edge or center) is a table even with text in only
   one column (`_sparse_stack`); a note framed by the same rules, with a title and running
   text, is not.
   One rule keeps an unruled table whose cells do not line up as one column each: a
   white strip that a few lines cross is still a gap between columns when at least five other
   lines have cells on both sides of it, four for each line that crosses it, and every line
   over the strip runs past it on both sides (`_gap_in_spite_of_labels`: a group's name or a
   "Total" set across some columns; the ragged end of a column, where only its longest entry
   reaches into the strip, is not a gap). Such a strip only adds tables: a box whose plain
   grid is strong is read on the plain grid, and a box the strip does not make a table is
   judged again as if the strip were not a gap (`judge`'s `tolerant` off), so what the plain
   reading judged, a numbered system of equations and a ruled table under its caption with
   long panel titles across it among them, stays as it was. A box it rescued that is no table
   by rules, caption or a stack of rules is asked the page-text, numbered-line and word tests
   of the boxes made here (`_text_block_dropped`), and two columns with no rule and no
   "Table N" line are no table (labeled questions with a "Part B" line among them). Two
   things differ for a box read this way, because the strip is weaker evidence than a gap no
   cell crosses. A "Table N" line only names it when it stands
   over the box (a line under a box may be the next table's: an algorithm's frame with the
   caption of the table that follows it is not a table). And the label of a numbered item is
   the cell that opens its line, not only the first column: a strip that a few cells cross
   is often an indent, so the "i." to "v." of a nested list, with blanks to write on after the
   items, are list lines (`_numbered`). And a box it made that holds two lines of running
   text across its columns (`_running_text`) is a table with the paragraph under it taken in,
   not a table.
   Two text columns (a body and its sidebar, paired at their
   sentence ends) are not a table: two columns, prose in one of them, and fewer than half the
   lines with a cell in each (`TEXT_COLUMN_SHARE`; a line or two that stand level are no rows).
   A "Table N" line under it still makes it one, and so do short labels that each stand level
   with a line of the other column and open a run (a schedule: "Week 1" and its description
   over three lines: the line above the label ends a sentence or is a paragraph's space
   away, or no other label stands on the line before or after it, since a schedule's labels
   stand a description apart; or a label does stand on the line before or after it, a week of
   one line such as "Week 6 Midterm", two or more labels head a description of several
   lines and all labels but one in five start with a capital or hold a digit): a body beside a
   sidebar has lines of its own in both columns that stand level with nothing, and a sidebar's
   lines follow one another in blocks and run on in lower case, so that more than one label in
   five has neither a capital at its start nor a digit
   (`_text_block_dropped`, `_labels_open_runs`). A sidebar whose labels all but one in five
   start with a capital or hold a digit ("see fig. 3") is still made a table, and a schedule
   with two lower-case labels in seven ("fall break", "exam week") is not one (its order is
   kept). A sidebar of two or more blocks whose lines
   start with capitals (a margin list of key terms) is still taken for a schedule and made a
   table, as before.
3. **Structure.** Up to three grids compete: the **drawn cell grid** (the lattice of the
   rules, cells merged where a rule is missing; only for a table ruled on all four
   sides), **SLANet-plus** (PaddlePaddle's table-structure model, run as RapidTable does,
   on a 144 dpi crop of the detector's box, or of the extended box) and **PyMuPDF's
   refined grid** (not for an extended box: it stops where the detector did). The one
   that fits the glyphs best wins (`misfit`: text with no wide gap in it that a grid
   splits between cells, or puts side by side in one cell); on a tie, the drawn grid,
   then SLANet-plus, then PyMuPDF. A fourth, the
   **text cell grid** (`_text_slots`: columns between the gutters, a row for each line with text
   in the first column, the wrapped end of a cell stays in its row), is the structure of a box found from the text, where on a tie it beats a
   model's reading (SLANet-plus joins neighboring rows of a list), and of last resort for any
   box that no other structure fits.
   Without the model file (a fallback for environments without SLANet-plus: the production image
   installs it, `TABLE_MODEL_DIR=/app/models`, so production grids are unchanged) the text cell grid also competes against PyMuPDF's grid when
   that has more columns than it and no drawn cell grid exists (a booktabs table: rules
   between rows, none between columns), and wins only by a strictly better fit: PyMuPDF puts
   a column more wherever a cell has a wide gap in it ("1.675 x 10^-27", "p = mv"). Only for
   a table of three columns or more with no running text in its cells: a justified cell has
   gaps of its own, and with the model SLANet-plus reads a narrow gutter better.
4. **Fill.** Each cell's text is the PDF's own words, never OCR: a word goes to the cell
   its box falls in (by the medians of the cells' edges, so one badly placed cell box
   does not matter). A subscript stays in its word, an accent drawn above a letter
   (TeX's vector arrow) goes right after it, and a word hyphenated across lines in a cell
   is joined. A glyph smaller than the one before it with its baseline raised by a
   fifth of that glyph's size is a superscript, written in superscript characters
   (`10⁵`, `10⁻¹⁸`, `m/s²`; `^(...)` when a character has no superscript form), so a
   flattened exponent never reads as other digits. Other math in a cell is flattened
   to its characters (`K = ¹2mv²` for `K = ½mv²`); the table step's model gives LaTeX
   for math cells.
5. **Headers.** The rows above the first rule that runs the table's width between two rows
   are column headers, years and other numbers among them (`_rows_over_rule`), unless a rule
   runs between every two rows. Else the top rows are when SLANet-plus or PyMuPDF marks them,
   except when a header cell starts with a number ("Mass | 2 kg" is a label and its
   value). A header cell never spans into the body. Empty cells are never headers.
6. **Data or layout** (the local data-vs-layout check). Without a "Table N" caption, a
   **grid of terms** (`is_term_grid`: at least three columns and at most six rows, no
   digit, every term at most four words with a word of three letters or more, no term
   twice, empty cells only at the end, less than a row of them) is claimed but marked
   not data (`TableGrid.is_data` False, reason `"grid of terms"`): layout writes its
   terms as list items in reading order, in the grid's place (`layout._term_items`), so
   a screen reader hears a list, with no table, image or decision. These are the ruled "Key
   Terms" boxes OpenStax prints (displacement | distance | kinematics | magnitude). A grid of
   one column, or two columns whose
   second is prose (cells longer than 60 characters on average) and neither numeric, or
   two columns of single words (`is_word_grid`), is not claimed and keeps the paragraph
   path (equations and headings in it are found as usual). Everything else is a data
   table.
7. **Caption.** A `"Table N ..."` line just above or below the table and its continuation
   lines become `Element.caption` and `TableGrid.caption`. N is Arabic or Roman ("Table IV");
   "Table 2 shows that ..." is not a caption. The gap, 36 pt (the reach of figure captions), is
   measured from the caption block's nearest edge: over the table, from the block's last line
   (a caption of up to eight lines), not from its first; under it, from its first line (a caption
   of up to eight lines there too, `CAPTION_LINES_BELOW`), but a next line that starts with a capital after a
   step more than 1 pt wider than the caption's own line step (or, for a caption of one line, the
   next line's own) ends it: the paragraph under the table. Within the first four lines
   (`CAPTION_LINES_CUT`) the caption's line must also end a sentence
   or end three font sizes or more short of the next line's right edge (a caption's short last
   line over a paragraph that runs full, `CAPTION_LAST_LINE_SHORT`), so a full line pushed down
   by a tall formula does not cut a caption mid-sentence (a ragged caption's short line over
   such a line does, and so does a short title line set more than 1 pt apart from its
   description; the rest follows as a paragraph); past them any
   line may end it. Steps
   are measured baseline to baseline (`_baseline`), so a subscript or a raised mark on a line does
   not change them. Where
   two tables are stacked, a caption goes to the nearer table. The pattern is
   `core/captions.py`, shared with the HTML check below and with figure captions. A caption is
   never invented.
8. **Continued tables.** A table split across pages stays two tables. The second gets the
   reason `"continued from previous page"` when it has the same columns (left edges within
   3 % of the page width, 6 % when the part before has a header and this part has none: a
   header printed once is wider than the figures, so the first part's columns are cut further
   out than the rows that go on) as the last table of the page before, nothing but a
   running header above it, and nothing but a running footer under that table on its own page
   in its part of the width (`_at_foot`: a table with text under it has ended, and the next
   page's table would be given its header; a footnote under a table that does go on stops
   the mark too, and that part is then read as a table of its own).
   When the page break split a row (Word and browsers break a tall row;
   the gold's orders-of-magnitude table ends "... the edges of the known" on one page
   and "universe" on the next), `join_split_row` joins the end back: the first row after
   any header rows repeated from the table before is the end of that table's last row
   when its first cell is empty where the last row's is not, and each cell with text
   goes on a cell of the last row (it starts in lower case or with a bracket, or the
   cell before ends with a hyphen). Its text is joined to the last row
   (`"last row continues on the next page"`), the row leaves the second table
   (`"first row ends the last row of the page before"`), and a second table left with
   only its repeated header is dropped (its caption goes to the first). The table step
   reads the model's answers the same way (`table_step.with_split_rows`).
   A continued table with no rules is found on its own (`find_continued`, called by
   layout when the detector found nothing at the top of a page that goes on from a table):
   the table before has header rows and reaches below the middle of its page, the page's
   first lines (under a running header at most) repeat those header rows cell for cell, and
   the lines under them keep to the header's columns at the table's own leading and stop at
   a caption or a line of running text. A "Table N" line above the repeated header (not saying
   "continued") makes it a new table, and `continues` likewise does not mark a table whose own
   caption is a new "Table N". The page is only analyzed when a line of it holds the first header
   cell, and the work counts against the document's detector budget. (The one row left under a
   repeated header is too few lines for the aligned-text test.)
   On pages the page reader reads, the part is marked once both pages are read
   (`page_joins._table_goes_on`): the report of the first page says that it goes on and that of
   the second that it began before, the last block of the one and the first of the other are tables
   with the same number of columns, and the second has no header row, or the first one's again. A
   caption of its own ("Table 2 ...") makes it another table, unless it repeats the first one's
   label or starts with "continued". A caption with no label is another table's too.
   **The header of a continued table.** A part that goes on from the page before is written
   with the header rows of the part before it when it has none of its own and the table
   step's grid has the same number of columns (`assemble_tables.carry_headers`, at the time
   the page is written: the stored grids and the table step's request are not changed). All
   the header rows are carried, merged cells included, or none; a table of three pages carries
   its header to the third from the second. A part that printed its header again keeps it and
   gets no second one. Where the columns do not agree, or the part's first rows repeat the
   header without being marked as one, nothing is carried and the notice
   `table_header_missing` ("Worth a look") says the part has no header row. A table whose
   first part has no header row gets neither. A part that is given the header gets the notice
   `table_header_carried` ("Worth a look"): the review card shows the grid stored for the
   part, which has no header row, so the notice is where a reviewer learns what students get
   and can check that the two parts are one table.

What layout does with the result: the table's lines, rules and caption lines leave the
page, and a TABLE element is placed in reading order like a figure (a grid of terms:
its list items), so a numeric table is not read as equations nor a blank one as a figure.

### Where it runs, and what it costs

- **Only on probed pages.** `find_tables` renders the page for its layout model, where
  MuPDF's known aborts are. Layout only calls it on pages its probe child has rendered
  ([layout.md](layout.md), "Untrusted PDFs").
- **Only where its reading has been tried.** Among the first things `find_tables` does is
  read the page's text with MuPDF's table hunt on, and on one page of a public paper (arXiv
  2501.02633, page 22, a tagged PDF) that reading ends the process in MuPDF 1.28.2 although
  the probe passes the page. Layout has a second child make the same reading on every page
  first (`access.hunt_failures`) and tells `find` what it found (`detector`, a
  `DetectorSource`): `"page"`, the detector reads the page as always; `"none"`, MuPDF faults there
  or the time to try the page ran out, and the detector is not run: the page gets the tables its
  own lines and rules show and is said as a page whose search was not made
  (`DetectorBudget.refused`, the notice `tables_not_searched`). The fault found on that page needs
  the document's structure tree, which no page run has any more (`core/structure_move.py`), so it
  does not happen. Cost: one child for a document, 35 ms a page.
- **The file's own `Table` elements.** MuPDF's hunt does not use them. They are read directly
  (`layout/stated_tables.py`, [layout.md](layout.md), "Tables the file states"): a table whose
  statement the page bears out is built from it, one that does not goes to the detector on its
  own region.
  [layout.md](layout.md), "A page the table detector cannot read", has the measured cause,
  the bounds and what is not covered.
- **Threads.** pymupdf.layout builds its onnxruntime sessions with default options, which
  size the thread pools from the host's cores: much slower on a 1-CPU container. Before the
  add-on is imported (lazily, on first use), the session class is
  replaced by one that sets `intra_op_num_threads` to the CPUs this process may use
  (`cpu_allowance`: the CPU affinity, capped by a cgroup v2 or v1 quota, so a container's CPU limit,
  Docker's `--cpus` for one, counts), `inter_op_num_threads` to 1 and turns spinning
  off. Only sessions made from PyMuPDF's own model files are changed.
- **Messages.** `find_tables` reports problems with `pymupdf.message` and the add-on uses
  `print`; both can quote the PDF, and stdout goes to the service logs. While it runs,
  PyMuPDF's message stream and this thread's stdout go to a sink that only counts
  writes; the log gets the count.
- **Cost.** About a third of a second a page on one desktop CPU, more on a small hosted
  container: measure on the host before promising times. Loading the add-on takes about 0.6 s
  once per process.

### The model file

SLANet-plus is the 7.5 MB ONNX file RapidTable 3.0.2 ships (`slanet-plus.onnx`,
7,758,305 bytes). It is not in the repository.

| | |
|---|---|
| Source | `https://www.modelscope.cn/models/RapidAI/RapidTable/resolve/v2.0.0/slanet-plus.onnx` (RapidTable 3.0.2's `default_models.yaml`, entry `slanet_plus`) |
| SHA-256 | `d57a942af6a2f57d6a4a0372573c696a2379bf5857c45e2ac69993f3b334514b` (the same file) |
| Where | `$TABLE_MODEL_DIR/slanet-plus.onnx`; default `~/.cache/readablestem/models` (or under `$XDG_CACHE_HOME`); the image sets `TABLE_MODEL_DIR=/app/models` |
| Fetch | the Docker build (`python -m readablestem.pipeline.table_model --dir /app/models`); for development `make table-model`; `--from FILE` installs a copy you already have |

A download whose checksum differs is refused and nothing is installed; a file on disk
with the wrong checksum is not loaded. **Without the file nothing breaks**: tables are
still found and claimed, their grid comes from the drawn rules or PyMuPDF, and the log
gets one content-free warning. The offline tests run without it (as CI does); the tests
that need it skip.

The code around the model (resize and normalisation, decoding the structure tokens and
cell boxes) is RapidTable's, vendored with its Apache-2.0 license and a notice in
`pipeline/vendor/` (`rapid_table.py` lists what changed: Pillow instead of OpenCV, cell
boxes kept in order, bounded span parsing).

### Known misses

- **Left as text:** lists of relations in aligned columns with no "if", "when" or "where" in the
  last cell and no "Table N" caption, an unruled table of bare numbers with no caption (a matrix
  looks the same), label-value pairs joined by leader lines, and a bold "term, description" list
  (a glossary, LaTeX `description`) with no caption. An unruled table whose number columns do not
  line up, a monospace print-out, a striped table with no rules and a two-line table are refused:
  no rule separates them from prose.
- **Read as a figure:** a table whose cells hold four or more vector drawings (check marks,
  ticks and stars) and whose text does not line up on half its lines, or whose rotated
  first-column labels are drawn as paths.
- **A chart read as a table:** a bar chart with values printed on its bars, or a plot drawn
  as a ruled grid, when the detector's model boxes it.
- **A caption in small capitals** that layout splits into one row per word is not attached, so a
  table of words under it can be written as a list (a grid of terms).
- **A table with an empty first column** on most lines (grouped rows), found from text, is read as
  a table of wrapped cells: `_text_slots` joins a line with no first-column text to the row above.
- **A sideways table** on a page that also has upright paragraphs is not turned: 60% of the page's
  characters must be sideways (`TURN_SHARE`).
- **A sparse table** with text in one column is kept when it has three rules and a header
  that names two columns (see "How a page's tables are found"). One with only a top and a
  bottom rule, a header-less one, or one whose only filled column lines up with no header
  cell is still dropped.
- **Two tables in one box** are not split: a detector's box that holds two stays one table.
- **Math in cells** is flattened to characters in the local grid (only superscripts are
  kept, as superscript characters). The table step writes them as math, and a TeX paper's cells
  have a second reader ("Math cells from glyphs").
- **Without the model file**, a booktabs table whose cell has a wide gap in it (a spanning
  header, "p = mv") gets no extra column when the text's own cells have fewer
  (three columns or more, no running text). Tables of two columns, with running text in a
  cell, or whose rows wrap onto several lines keep PyMuPDF's grid, which can still read a
  wrapped cell as more rows than it has.
- **Prose layout grids** (one column, or a term and its definition in two columns) keep
  the paragraph path, which can still read two columns as text columns. A key-terms
  grid printed so that a term wraps onto a row of its own (one print of the gold's
  1-3 page) is not a grid of terms and stays a data table. So does a form set out as two
  columns of a label and a value with digits in it (the authored contact grid:
  Instructor | Dr. Alex Rivera, Office | Science Building 2.104): the local check cannot tell it from a
  two-column table of data.
- **A row split by a page break in an unruled table** is joined when the next page's part
  repeats the table's header rows (see "Continued tables"). A table with no header rows, a
  repeated header that is not word for word the same, a second page with text above the
  repeated header, and a page break that leaves only a part of a row with no header repeated
  are not joined.

### Upgrade check

`make fuzz-tables` (`tests/test_tables_fuzz.py`, marked `slow`): byte mutants of the
repo's own fixtures (MIT, no instructor content) go through `layout.analyze` in a child
process each, as a job would; a child that the probe let in and that then dies or hangs
fails the check. `TABLE_FUZZ_MUTANTS` (default 300) and `TABLE_FUZZ_JOBS` set the size.
Run it, with the extraction tests and the thread-pin test,
before any bump of `pymupdf`, `pymupdf-layout` or `onnxruntime`. With a bump of
`pymupdf` or `pymupdf-layout` (the fault below is MuPDF's, the flags are the add-on's): read the flags the add-on's
`extract_base_elements` passes to `get_textpage` again and set `access.HUNT_FLAGS` to them
(the child must make the detector's own reading); and read page 22 of arXiv 2501.02633
where it is, in a process of its own (`page.get_textpage(flags=access.HUNT_FLAGS)`; the
file is not in the repository: `~/.cache/readablestem/realworld/papers/2501.02633/paper.pdf`
on the build machine, sha256
`5e1b995b3887e212f3442341b8510fcb30f3224addf1284100624ff239753332`, since arXiv may serve
another version). If the page is read, the fault is gone upstream and the second child can
go. PyMuPDF 2.0 moves the
layout add-on into `pymupdf` itself; see the 2026-10-09 amendment of
[ADR 0003](decisions/0003-pdf-library-agpl.md).

### Privacy

Cell text and captions are document content: they only leave `tables.py` inside the
grid. Logs carry codes and counts (a verdict, the number of PyMuPDF messages dropped, an
exception's class name), never text. MuPDF's own messages are counted and dropped.

### Tests and fixtures

- `tests/test_tables_detect.py`: the thread pin and quiet stdout, the CPU allowance,
  rotated pages, each arbitration verdict on generated pages, extension along rules,
  `fill`, `misfit`, the drawn grid's spans, layout grids, the missing or wrong model
  file, and how layout claims tables (reading order, captions above and below, headers
  that are not headings, continued tables, the probe in front, no text in logs).
- `tests/test_tables_fixtures.py`: `tests/fixtures/layout/latex/tables.tex` (Tectonic;
  rebuild with `make_pdfs.py --tectonic PATH tables`) and the Word-style
  `tests/fixtures/tables/word_tables.html`, exported by LibreOffice Writer
  (`uv run python tests/fixtures/tables/make_word_pdf.py`), plus an end-to-end run where
  the detected tables are kept as images with a required decision.
- `tests/test_tables_model.py`: the checked download, the command, the Docker step, the
  license files and the vendored pre- and post-processing.
- `tests/test_tables_structure.py`: generated pages: the split row of an
  unruled table joined across the page break and its negatives, a sparse booktabs table with its
  one filled column first, in the middle and last, and the booktabs cell with a gap in it that gets no extra column without the model file.
- `tests/test_tables_recall.py`: the real-document misses one by one (pages of `data/real-tables`),
  unruled lists and what must stay text (page columns, numbered equations, references, algorithm
  lines, matrices), a table set sideways, Roman-numeral captions, a caption over a ruled box, a
  numbered reaction above a table.

## The table step

### When it runs

`pipeline.run` sends every TABLE element to `table_step.rebuild` with its crop, like an
equation or a figure. (Until 2026-12-22 a setting, `FEATURE_TABLES`, could turn this off; it was on
in production since the owner's decision of 2026-10-21.)

The worst-case reservation of a table call is $0.53, so `ops launch-check` (`ops/limits.py`) asks
for a `MAX_USD_PER_PAGE` of at least $0.53 and warns about a `MAX_USD_PER_JOB` that cannot hold
eight calls at once beside the pages' own cost ([deploy-railway.md](deploy-railway.md)). A table costs about one
cent: $0.0123 on the table gold ($2.26 in all), and $0.008 a call on the corpus
(`data/eval/cost-corpus.json`, 44 calls).

### What the model is asked

The prompt is `models/prompts/table.md` (versioned like the others, `table-<sha8>`). The
answer is strict structured output (`TableOutput`, `extra="forbid"`):

| Field | What it holds |
|---|---|
| `is_data_table` | true for values read against row or column labels; false for text in boxes, a list of terms, a form, a figure, a table of contents, an equation or a matrix |
| `caption` | a caption printed inside the image, else empty (never used: see below) |
| `rows[].cells[]` | each printed cell once, left to right, top to bottom: `text` exactly as printed, `latex` for a math cell (words in `\text{}`), `header` (`col`, `row` or `none`), `row_span`, `col_span` |

Rows of cells rather than (row, column) numbers: models list an HTML-like table far more
reliably than they count positions.

The model sees the crop, the "Table N" caption and the neighboring text, fenced as
untrusted data by the client. It is **not** sent the PDF's own words for the table:
those are what its answer is checked against, as the equation step keeps an equation's
text layer from the model. A model that had copied them could pass the checks with a
flattened exponent (10⁵ is "105" in most text layers).

### Routing

| Step | First model | When the answer comes from the fallback model |
|---|---|---|
| Table | `main_model`, through `router.call_with_fallback` (an outage falls back to the cheap model) | the check `table.fallback_reading` with `fallback_not_reread` asks a person, a "not a data table" verdict included. Only an outage of the main model gives this case |

Nothing asks the cheap model to start, and there is no escalation. Every attempt is a
`ModelCall` on the fix. The output budget is sized from the local grid
(2,048 tokens plus 40 a slot, between 4,096 and 16,384), so a small table does not reserve
a large one's worst case. Spend goes through the client's `JobBudget` reservations;
`BudgetExceeded` propagates to the run.

### From the answer to a grid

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

### Header policy (`table_step._header_policy`)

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
- **Caption:** the "Table N" caption layout found beside the table (`Element.caption`),
  never the model's: a caption is never invented. No caption, no `<caption>`.

### Where the header meaning came from (`TableGrid.header_source`)

A first row is never made a header only because it is first. Each table says where its
header rows and columns came from, and a table with no evidence for one is a choice for a
person:

| `header_source` | Set by | Meaning |
|---|---|---|
| `model` | `table_step` (the header policy) | the model marked the header cells; the policy kept them |
| `layout` | `table_step.layout_headers`, the `use_local` change | the reader of the PDF found the header rows itself (a ruled line under the row, a gap, a header the table reader marked: `TableGrid.header_rows` of the grid read from the PDF) |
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

### Checks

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
| `table.math` | `flattened_maths` | a grid read from the PDF (the local-grid fallback, or "Use the grid read from the PDF") has a cell whose math its text gives flat: an arrow over a symbol, another accent (a combining mark or spacing accent) on a word of at most three letters (an accented word such as an OT1 font's "Mu¨ller" is text), a stacked fraction (a raised digit before a baseline one), a raised run written `^(...)` (`assemble_tables.flattened_cells`). Error severity: no Accept, and `rebuilt_grid` keeps the image until those cells are LaTeX | required |
| `table.edge_text` | `text_at_edge` | layout left a line of the table's own text size right under its box, starting where a column starts (`REASON_EDGE_TEXT`, `tables._edge_text`): probably the rest of a wrapped cell the box ended a line early. The grid and the crop both lack it, so no second reading can differ | required |
| `table.math` | `invalid_latex` | a math cell's LaTeX fails a validator (error severity; the cell shows its text) | required |
| `table.math_symbols` | `symbol_mismatch` | a math cell's letters, digits or Greek letters differ from the PDF glyphs in its place; unlike an equation, with their case (5 mW is not 5 MW) and, unless the MathML stacks digits (a fraction, a root, scripts above and below), its numbers as written (6.67 is not 66.7, 10^-31 is not 10^-13; a text layer that runs a flattened exponent into its base, "1024" for 10^{24}, still agrees) | required |
| `table.math_signs` | `sign_mismatch` | a sign or relation in a math cell differs (the equation step's `compare_signs`; an en dash between digits in the PDF cell counts as a minus sign, the raise of 10^-18 lost) | required |
| `table.math_style` | `style_mismatch` / `style_cosmetic` | a meaning-level letter style (a bold vector read as plain) / a cosmetic one | optional note / optional note (a style is a heuristic about a font, as an equation's) |
| `table.source` | `local_grid` | no model answer was usable: the proposal is the local grid | required |
| `table.row_headers` | `row_headers_dropped` | the model marked a column after data cells as row headers that are not labels, so the row headers to its left were dropped too | optional note |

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

### Status and review tier

First matching rule wins:

| # | Condition | Status | `reason` | Tier |
|---|---|---|---|---|
| 1 | rebuilding off | FAILED | `table_not_rebuilt` | required (image kept) |
| 2a | the answer kept says it is not a data table, but the grid read from the PDF is a grid of numbers (`numeric_grid`: half its cells below the first row hold a digit; the number a cell opens with as a list item, "3. ____", is a label and is not counted) | NEEDS_REVIEW, the local grid with the header rows layout found | (check `table.kind` `numbers_not_a_table`) | required |
| 2 | the answer kept says it is not a data table | ACCEPTED, the grid read from the PDF (`is_data` False) written as its text in reading order | (check `table.kind` `written_as_text`) | optional |
| 2b | ... and there is no grid read from the PDF to write (none, no text, flattened math) | ABSTAINED | `not_data_table` | required (image kept) |
| 3 | no usable answer, a local grid exists | NEEDS_REVIEW, the local grid with the header rows layout found | (check `local_grid`) | required |
| 3b | no usable answer, no local grid | FAILED | `model_<outcome>` or `invalid_table` | required (image kept) |
| 4 | every check passed | ACCEPTED | | none |
| 5 | only notes failed (`whitespace_differs`, `style_cosmetic`, `row_headers_dropped`, `written_as_text`) | ACCEPTED | | optional |
| 6 | otherwise | NEEDS_REVIEW, the model's grid | | required |

The model gives no confidence: the checks decide, so `Fix.confidence` is None. A table
waiting for review is written as rebuilt (like an equation waiting for review);
rejecting it keeps the image. The review screen shows the proposal beside the crop and
the local grid (`Element.table`), with the failing checks named (tables-review work).

### Output

A grid that is not a table of data (rule 2) is written as its cells' text in reading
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
caption gets the element's "Table N" caption, which layout took out of the text, so it
is never lost. Table CSS is added only to documents with a rebuilt table.

`html_checks.static_checks` adds five rules to documents that contain a `<table>` (none
otherwise): `html.table_headers` (a data table has a `<th>`), `html.table_header_scope`
(every `<th>` has `scope`, or an id in a table that uses `headers`),
`html.table_header_text` (no empty `<th>`), `html.table_caption` (a warning: a "Table N
..." paragraph right beside a table without `<caption>`, by the shared caption pattern
(`core/captions.py`, Roman numerals included), so "Table 2 shows that ..." is not one) and `html.table_layout` (no `role="presentation"`
table: the output never uses tables for layout). axe-core covers `th-has-data-cells`,
`td-headers-attr` and `scope-attr-valid`; the browser suite runs it on tables of every
shape the step writes.

### Known limits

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
- A table whose borders are drawn as filled boxes thicker than 1.6 pt (`THIN_IMAGE`, and
  `RULE_THICKNESS` in `layout/drawings.py`) is found, and its borders are also a figure. The cap
  is not raised: at 2 or 3 pt the thick axes of a plot and the section rules of a form become
  tables.
- Labeled lines with no rule and no caption. A column of item numbers before sentences ("Q1" to
  "Q6" of a worksheet, "Step 1") is a table when the detector or the text grid proposes it, and a
  schedule's "Week 1" lines are a table too; the two differ only in the label's word. A schedule
  with two or more lower-case labels in seven is no table, and a sidebar of labels that start with
  a capital or hold a digit is one (`_labels_open_runs`).
- A caption under a table is cut where a line starts a sentence after a step of more than 1 pt
  wider than its own, so a short title line set 1.2 pt or more from its description, and a line
  pushed down by a formula in the fifth line or later of a caption, end it there. A line pushed
  down and the first line of a paragraph at the same step are the same shape on the page.

### Tests

| File | What it covers |
|---|---|
| `tests/test_steps_table.py` | every route and tier with recorded JSON answers (`FakeVisionClient`), the bijection (misread, dropped, duplicated, invented, moved, signs, symbols, case, spacing), grid agreement, math cells (MathML, symbols, signs, style, invalid LaTeX), the header policy, placement, the local-grid fallback, budget, the request (no table words, fenced context), model HTML and script in cells escaped, the recorded real answers and a misread in each, a whole conversion, axe on every shape (`browser`) |
| `tests/test_assemble_tables.py` | the scroll box and tab stop, the width estimate, the caption kept, the HTML table rules, axe and 320 px reflow in Chromium (`browser`) |
| `tests/test_table_html.py` | the serialiser (contracts work) |

## Review: clean tables, a grid that is not a table, a math cell read

Three actions of the table card, in `web/review.py` and `routes/edits.py` (the card itself is
described in docs/web.md "The table card" and "Rough edges"):

- **Accept all clean tables.** A table that waits although nothing was found wrong with it
  (a data table with a proposal, no failed check of any kind, no structural problem, no math the
  PDF gives flat; `review.is_clean_table`) is accepted with every other such table in one write.
  A table with a finding, kept as an image or written as text is never swept in.
- **This grid is not a table.** The reviewer's version of the table step's `written_as_text`: the
  grid read from the PDF's own words (else the proposal's) is written as text, one cell after
  another (`assemble_tables.text_html`). Refused for a grid with no text or flattened math.
- **A math cell read by the model.** The equation step reads the cell's crop (its box, or the
  box of the cell of the grid read from the PDF in its place) and the answer goes through the
  cell's edit checks (`web.edit_check.check_cell_edit`, against the PDF's text in that cell). It
  is a model call from the review, so it is spend capped like the conversion's (docs/web.md,
  "What the model costs here").

## Math cells from glyphs

The table step's model reads a table once and writes a cell's math as LaTeX when it sees it. A
table of a TeX paper has a second reader for the cells whose glyphs say they are math:

1. **Layout** (`layout._cell_maths`, TeX-made PDFs only, not a rotated table). The glyphs of a cell are read as a row of
   their own by the rules that find inline math in a line of prose (`_inline_runs`: a math font, an italic variable with an
   operator, a script, a relation with operands). A cell counts when one run covers everything in it (a cell with words and
   a formula, a bare number, a cell of several lines such as a stacked fraction, a table with more than 60 such cells are
   left to the table step), a lone italic letter alone in a cell is a variable, and a cell of only math-symbol glyphs (up to
   four, in a font of `layout._MATH_SYMBOL_FONT`: a `\checkmark` or `\times`, which has no run because a symbol needs an
   operand beside it) is one formula (its marks must equal the cell's text; a bullet of the plain Symbol face and the Dingbats
   fonts are not math, and nothing outside a table is taken this way). The cell becomes an inline equation
   element of the table (`parent_id` = the table, reason `table cell maths`) with its crop; `TableCell.equation_id` names
   it. Layout does not read the tables flag: `run.py` drops these elements (`table_math.without_cell_equations`) when
   tables are off, because the table stays a picture and nothing would write them.
2. **The equation step** reads the cell's crop like any inline equation (its glyph checks, its flags, its place in the
   review). The line shown around the cell and the glyphs beside it are cut to the cell's own column
   (`layout.line_across`). Nothing is guessed in layout: a cell is only marked.
3. **One source per cell** (`pipeline/table_math.py`). A glyph belongs to one cell (the cell boxes of a detected grid overlap
   by a few points: the one it overlaps most), and a cell becomes an equation only when the letters and digits of the glyphs
   equal the cell's own text. After the steps, `settle` (called by `run.py`) drops the equation of a table that is not written
   as a table (kept as a picture, abstained, a grid of another size: no review item for something nothing shows) and, where
   the table step's LaTeX for a cell differs from the equation's reading (canonical comparison), makes the equation a required
   decision with a failed check `table.cell_reading`, so neither reading is kept silently. When the page is written
   (`assemble.render_html` and every re-render of the review screen) the cell shows its equation's current LaTeX and MathML,
   also when the equation is flagged for review (it has its own decision, as an inline formula of a paragraph has), so a
   reviewer's edit or accept of the equation is the cell's in the HTML, Word, EPUB, Canvas and the record, which are made
   from it. A failed, abstained or rejected equation leaves the cell as the table step wrote it; the cell's text, header and
   span never change, and the equation elements of cells are not written on their own. After the steps the stored grid
   holds each equation's reading (`table_math.adopt`), so the table card, an edit and the page start from the same cell.
   **A cell and its equation are edited as one**: LaTeX typed into the cell on the table card is written to the equation
   with the same checks (`web.review._written_through`), and an edit of the equation is written to the cell; each is its own
   recorded change of the same write, so Undo takes both back, and the page, every re-render of the review screen and the
   files made from the page show the person's reading. The card marks such a cell "(also an equation)" and says so in its form.

What the glyphs cannot see: a number set in math mode in a text font (`0.50` in `0.50 kg`, `1.57 s`) has no glyph that says
so. Revised uploads carry the equation like any inline equation (by its element), which moves when the table's cells do.

## Recall on real documents

Detection alone, with no model, on sets of openly licensed documents whose tables were labeled
by eye. `data/real-tables/` (25 tables) and `data/real-tables-heldout/` (39 tables) are
development sets: the detector was changed on both.

### Second held-out measurement

`data/real-tables-heldout2/` is ten CC BY 4.0 arXiv documents, 100 pages, 58 labeled tables. Its
rule, labels and floors were registered before detection ran on it, and it was run once, on
2026-10-22:

| | Result | 95% interval (Wilson) | Floor |
|---|---|---|---|
| precision | 1.000 (55 of 55) | 0.93 to 1.00 | 0.95, met |
| full-extent recall | 0.948 (55 of 58) | 0.86 to 0.98 | 0.85, met |

The first held-out set, run once on 2026-10-21, had missed both floors: precision 0.914 (32 of
35) and recall 0.744 (29 of 39). The second set is mostly surveys and research articles. It has
no lecture notes, no biology and no mathematics, and one person checked its labels.

To repeat (free), at the tag `evals-component-2026-12`:

```
uv run readablestem eval pipeline --task tables --mode local --real-dir data/real-tables --out dev.json
uv run readablestem eval pipeline --task tables --mode local --real-dir data/real-tables-heldout2 --out held2.json
uv run python scripts/tables_heldout2.py pool|select|build --cache DIR   # how the set was made
```

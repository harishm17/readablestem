# What is read from a PDF (`pipeline/pdf_pages/`)

What a page says, the page reader reads from its picture ([page-reader.md](page-reader.md)). This
page is about everything the converter takes from the file itself: what kind of page each one is, its
text lines and glyphs, its links, language, colors and marks, the headings its tags name, the
pictures cut from it, and how a file nobody can trust is opened. No model is asked for any of it, and
the same PDF always gives the same answer.

Results stored before 2026-12-29 may hold elements an analysis of the page's layout made. That
analysis is deleted ([decisions/0010](decisions/0010-reading-order-rules-first.md)); the names it
left in stored results are explained where they are still read.

## Contract

| Function | What it returns |
|---|---|
| `page_facts.read(pdf_bytes, *, pages=None, max_pages=None, on_page=None) -> DocumentFacts` | what the converter needs to know before a page is read: the page count, the selected pages and their sizes, each page's type, the pages kept as pictures, which pages the page reader takes and why, the file's title and language, the notices the file itself gives, the deck each slide is in, and how two lines of a paragraph are joined |
| `crop(pdf_bytes, element, *, dpi=200, tag_dpi=False) -> bytes` | PNG of the element box grown by `CROP_PAD` (2) points, clipped to the page, long side at most `CROP_MAX_SIDE_PX` (2048); `tag_dpi` writes the resolution into the PNG header (equation crops for the student file, `pipeline/equation_scale.py`) |
| `clear_region(pdf_bytes, element, others) -> BBox \| None` | the region of a figure's picture with its edges moved clear of the lines of text beside it (`crop_edges`) |
| `release(pdf_bytes=None)` | drops one cached document (or all); call it in a `finally` when a job finishes |
| `heading_levels(elements) -> dict[id, level]` | raw outline level per heading (before repair) |
| `page_glyphs(page) -> list[Glyph]` | every visible character of an open page with its box (display space), span color and size, and its face's weight, slant and pitch, for the text pass |
| `page_paint(page, drawn=True) -> (list[Strike], list[Highlight])` | thin horizontal rules and bars, and StrikeOut annotation quads, of an open page, with its Highlight annotation quads and filled rectangles within 36 × 600 pt (display space), from one read of its drawings, for the text pass (`drawn=False`, for a page with no character: the annotations only) |
| `check_page(pdf_bytes, page) -> CheckPage \| None` | the text lines and glyphs a page's reading is held against (`page_reader_layer_check`) |
| `heading_step.heading_fixes(elements) -> list[Fix]` | one `HeadingFix` per heading, outline repaired, with checks and confidence |
| `text_pass.apply(pdf_bytes, elements, *, pages, layout_lang, chosen_lang) -> TextPassResult` | the elements with links, struck runs and passage languages, the count of colored passages, the document language and its source, and the pass's notices (see "The text pass") |

- **Boxes** are PDF points in display space: the page's `/Rotate` is applied (and the turn of
  a page saved sideways with none, "A page saved sideways" below), so a
  landscape page reports `(792, 612)` in `page_sizes` and `crop` uses the boxes as they are.
  The origin is the top-left of the CropBox; content outside it is ignored.
- **Text** is copied from the PDF with whitespace collapsed and invisible characters
  (zero-width and control characters) removed. The inline-marker brackets `⟦` `⟧` (U+27E6/U+27E7) are
  replaced by the look-alikes `〚` `〛` (U+301A/U+301B) in every piece of document text, so a PDF
  cannot fake a marker: every marker in an element's `text` is a real inline child of it.
- A `"Table N ..."` or `"Figure N ..."` line is a caption by one pattern, `core/captions.py`
  (N Arabic or Roman; "Table 2 shows that ..." is not one), shared by the table step, the
  figure step and the HTML check.
- **Reasons** (`Element.reasons`) are short content-free evidence strings. They never contain document
  text.

## Where the code is

A module imports only from the ones above it in this list. `pipeline/pdf_pages/__init__.py`
re-exports the names that code outside the package uses.

| Module | What it holds |
|---|---|
| `context` | `_Document`, what is known of the document being read; `PdfRefused`; the page guard that keeps one failing page from stopping a document; the times of the page trace |
| `glyphs` | `_Char`, the styles read from font names, text cleaning |
| `shared` | the types the readers hand to each other (`_Row`, `_Path`, `_Display`) |
| `access` | opening the PDF under the one lock, the document cache, the probe process (see "Untrusted PDFs"), the content budget, `crop`, the page pictures, `page_blocks`, `release` |
| `crop_edges` | the edges of a figure's picture |
| `page_text` | the text lines of a page, form fields, ligatures and right-to-left pairs; `page_glyphs`, `page_paint`, `check_page` |
| `drawings`, `figures`, `furniture` | the vector paths of a page, its raster pictures and their budget, and its margins, page numbers and backgrounds |
| `line_joins` | how two lines of a paragraph are joined, and whether a paragraph goes on over a page break |
| `lists` | the number a list marker reads as |
| `headings` | the number a heading starts with, heading levels, contents links |
| `stated` | the file's own structure tree and marked content |
| `notices` | what was left out or could not be read |
| `page_facts` | `read`, with one visit to each page (`page_visit`) |

What is known about the document being read is one `_Document`, passed as `document=` to the
functions that need it. Nothing about a document is kept in a module, so two documents read at once
cannot change each other. `_LOCK` guards PyMuPDF, its warning store and the caches, nothing else.

## Characters

- **Ligatures.** MuPDF gives the "ff" of "Stiffness" the whole glyph box and the
  second f a box of no width at its end, so anything that sorts characters by x would put it after
  the next letter ("Stifnf ess"). `_text_blocks` shares the glyph box among its characters
  (`_spread_ligatures`). Text running down the page is shared along y; other angles are left as
  MuPDF has them.
- **Glyph names** (`pipeline/glyph_names.py`, `data/glyph-names.tsv`; every file). The text layer
  decodes a glyph through the font's table to Unicode, or through its name when Adobe's list has
  it. TeX's extension fonts (CMEX10, CMEX9, txex, LMMathExtension10) have neither for their sum and
  integral signs, radicals, big brackets and the pieces of built-up ones, so MuPDF gives U+FFFD or
  one of Adobe's private-use codes. The file still names each glyph inside the embedded font
  program. `_text_blocks` runs a ladder over the page's raw text: (1) the file's own table
  (MuPDF); (2) `glyph_names.recover`: the glyph's name, read with MuPDF (`fz_get_glyph_name`,
  through PyMuPDF, so no font parser is added), looked up in one table kept as data (the names of
  TeX's extension fonts; a sized variant such as `summationdisplay` is its base character, a
  built-up piece the Unicode piece character: `⎧ ⎨ ⎩ ⎪ ⎮ ⎯ ⏐`); (3) `font_codes.remap`, by font
  name; (4) `glyph_names.mark_gaps`: a glyph still undecoded becomes `output_chars.GAP` (U+2BD1), not
  U+FFFD and not dropped. A raw character becomes a glyph by font and origin
  (`page.get_texttrace()` lists the glyph ids MuPDF drew), and by the character the text layer gave
  it, because TeX draws an overlay (the slash of `\l`) at the origin of the letter it crosses; a
  glyph two names would fit is left alone. A glyph's name is read once per font and page, and only
  on a page that holds an undecoded glyph. The gap mark is not a private-use character: the output
  filter (`output_chars.NOT_TEXT`) turns it into "[unreadable character]" on the student page, the
  lint (`html_checks`) fails on it as it does on U+FFFD, and the sign check reads it as an
  unnamed glyph that may be any sign (`signs._unnamed`). To rebuild the table:
  `scripts/make_glyph_names.py` (source and license: `pipeline/data/README.md`).
- **Font code tables** (`pipeline/font_codes.py`; every file). A font with
  no usable ToUnicode gives its codes as control characters, private-use code points or plain
  letters that are not what is printed. `_text_blocks` rewrites them, before rows, markers, math
  detection or any output read the page, so this module is the one place a code is mapped. Tables,
  keyed on the font's base name (subset prefix removed): the Symbol family (Symbol, SymbolMT,
  SymbolPS, Standard Symbols; OpenSymbol for its private-use codes), for private-use codes
  (U+F061 is alpha) and Latin letters (SymbolMT's "h" is eta); Wingdings (not 2 or 3), the five
  codes Word uses for bullets and an arrow (U+F0A7 `▪`, U+F0D8 `➢`, U+F0FC `✓`, U+F076 `❖`,
  U+F0E0 `→`, or the Latin-1 letters a font with no ToUnicode gives); MT-Extra (U+F06C `ℓ`); the
  APS math font AdvP4C4E74 (thorn is "+",
  one-quarter "=", eth and capital thorn the parentheses); and the MathTime Pro 2 fonts (MT2MIT,
  MT2MIS, MT2MIF, MT2BMIT, MT2SYT, MT2SYS, MT2SYF, MT2SYAT, MT2EXA: their parentheses read as "."
  and "/", "+" and "=" as "C" and "D", their big delimiters, sums and bracket pieces as digits
  and capitals). A MathTime row is keyed on the font and on what its glyph is read as, which is
  the same in every form of the font a file holds. A glyph the reader gives as U+FFFD or a
  private-use code is keyed on the name the file gives it (`_Table.named`, asked by
  `glyph_names.recover` before its own table: a Type 1 slot name such as "NUL", or for the CID
  form the glyph number as text); the names the table knows must agree on one character. A big
  delimiter is the character it is sized from, a piece of a built-up one the Unicode piece
  character. Glyphs not settled by eye have no row (a lozenge in MT2SYAT, the stretched part of
  a long brace in MT2EXE) and a glyph read as a space cannot have one. The same code is another glyph in
  another font (U+F0A7 is a club in Symbol), so a code is never mapped without its font. Also, for
  fonts with no table: TeX's ligatures, dashes and quotes at control codes (OT1 or T1, told by the
  font's own codes), a spacing accent printed over a letter becomes the accented letter ("Ren´e"),
  and an unreadable glyph that starts two or more lines of a page, set off from the text by a gap
  and nowhere inside a line, is a bullet. A code with no row stays as it was (and is a gap
  mark by the end of `_text_blocks`). Left out: Wingdings 2 and 3, Webdings, ZapfDingbats, MSAM, the other MathTime fonts (MT2BMIS, MT2EXE and any not named above), and MSBM.

## Slide decks (`pipeline/slides.py`)

A deck is read as a sequence of slides, not of pages. After the pages are visited, `_read_deck`
shows `slides.detect` every selected page (size, PDF page label, text rows, pictures and drawings)
and the file's `/Creator`. Two things come of it: the pages that are only an earlier step of a slide
are left out, and each page of a deck has the deck's number (`DocumentFacts.deck_pages`).

- **Detect.** At least 80 % of the pages are slide-shaped (landscape 4:3, 16:9 or 16:10, within
  2 %; a landscape Letter or A4 sheet is not), and the file is one of: `/Creator` says Beamer; the
  pages have at least two different labels and the labels group some pages and not all (a label
  tree with a prefix and no numbers labels every page alike and is not evidence); or at least
  70 % of the pages have a title (`slides.TITLED_SHARE`): the largest text in the top third, or a
  title slide's title (below). The last needs no Beamer and no labels, which is what a PowerPoint
  or Keynote deck exported as PDF has. A deck may have up to a third of its pages untitled (a
  picture slide, a credits page). For
  the titles route a Letter or A4 sheet on its side counts as a slide page too: a deck printed to
  PDF is on one. Beamer and page labels still need the slide shape. A landscape file with no titles,
  a portrait document and a landscape table are not decks, and no rule below applies to them. A
  page kept whole as its image (a photographed slide) has no text, is never dropped, never makes
  the pages beside it a frame, and is untitled; it does not count against the titled share
  either (the share is of the pages that have text), so a deck with some scanned slides is
  still a deck, and a file whose pages are all kept whole is not. The deck number of each page
  of such a deck, scanned ones included, is on `DocumentFacts.deck_pages`; a heading the page reader
  makes on a slide is given that deck's reason (`slide_deck N`) in
  `run`, and `heading_levels` puts its level under the deck's title: the reader numbers the
  headings of a slide from its own title (1), which is a slide title (level 2) in a deck with a
  title.
- **Several decks in one file** (`slides._decks`). A deck ends where the page size changes, and
  where a title slide comes when the file's first page is one too. A title slide is a page whose
  largest line is at least 1.25 x an ordinary slide's title (the median title size of the file)
  and which has at most three other lines in its body (the top and bottom 12 % are headline and
  footline): a title, a subtitle, an author, a date. Its title may be anywhere on the page. A deck
  that starts on a title slide has that slide's title as its title (`Deck.starts`); the title's
  lines are one title when they follow each other in one size. When the file has more than one
  deck, or a deck has a title, every heading on a deck's pages gets the reason `slide_deck N`
  (`slides.DECK_REASON`) and a deck title also `slide_deck_title`. `heading_levels` then
  judges heading sizes deck by deck: a deck's title is level 1, each page's largest heading is
  its slide's title, one level under the deck's title whatever its size (one slide sets its
  title in 80 points, the next in 48; two headings of that largest size or within 5% of it, "Pros" and "Cons",
  are both titles; a slide whose only heading is small has it as its title, and so does a title
  slide's subtitle), the page's other headings are clustered by size under the
  slide titles, and a heading with no deck (the pages of a portrait part between two decks) is
  judged on its own. So two lectures in one file have titles at one level
  and slide titles one level below, whatever sizes each uses; `assemble.title_plan` (the one H1)
  then writes the document's title above the deck titles, or makes the only deck title the
  H1. A file with one deck and no title slide gets no reasons and the levels it had.
- **Frames.** Consecutive pages with the same label are one frame (hyperref gives every overlay
  step of a Beamer frame its number); without labels, the same title text. In a deck found by its
  titles alone (no Beamer, no labels) a frame is a run of pages each of which extends the page
  before it: every line and every picture or drawing of the earlier page is on the later one
  (`slides._repeats`, the same test as below), at the same size. Two slides that share a title
  and differ in content ("Example", "Example, continued") are two frames. The labels are read
  by `page_labels.pdf_label`, which decodes the UTF-16 form PyMuPDF returns for xdvipdfmx files
  (`<FEFF0031>`).
- **Overlay steps.** A page of a frame is dropped only when everything on it is on the frame's
  last page (`slides._repeats`): each row is a whole row there (the same text exactly, not a part
  of a longer row), the rows are in the same order and within 10 % of the page of where they were,
  and every picture and drawing is there too. Pictures are every raster image (a digest of its
  pixels, `get_image_info(hashes=True)`, empty ones skipped) and the vector drawings in the body
  (kind, color and box; the top fifth and bottom 12 % are the headline and footline), each within
  3 pt of where it was. A page's pictures and drawings are read only when its rows are all on
  the frame's last page (`slides.LazyMarks`), so a file that is not a deck never decodes its pictures
  for this. So `\pause`, `\item<n->` and `\uncover`, which only add, collapse, and a
  step with a different picture, a changed row or a reordering stays. A dropped page is removed
  before any page is asked for, so it costs no crop and no model call, and
  it is not in `DocumentFacts.pages`, `page_sizes` or `page_types` (as if the user had not selected it).
  A page that has something the last page lacks (`\only<1>{A}\only<2>{B}`) stays.
- **Frame titles.** A page's title is its largest text in the top third, at least 1.15 x the
  deck's body size (the lines that follow it in the same size, each within half a line of the one
  before, are part of it). A line that is a formula or a bare number and nothing else (no
  word of three letters besides function names like "sin" and "log", and a math sign, an italic
  math letter or no letter at all; a name that ends in a plus or two ("C++", "g++", "A+") and
  "Q+A" are not math signs, in any line, so "C++ 17" and "C/C++" are text, while "A+B", "N+1"
  and "x + y = 2" are formulas: `slides._is_formula`) is never a title, nor the title of a
  title slide: a slide with a large equation under its title is titled by the title. To decide whether a file is a deck, a page whose largest top line is a formula is titled like a slide all the same (`detect`, `_title(formulas=True)`).

## Headings

The page reader says which lines are headings and gives each a level; the PDF's own tags may add one
("Tagged PDFs" below). The heading step (`pipeline/heading_step.py`) makes one outline of them.

- **A heading with the same text as the heading directly above it, at any level**
  (nothing between them, case, spacing and punctuation aside: `heading_step.repeated_above`)
  is not a second heading. OpenStax prints a box's label and its title as two lines
  ("Teacher Support" at 14 pt over 12 pt); both are headings in the PDF, and a screen-reader
  user navigating by headings would hear the pair twice. The second line's fix is ACCEPTED,
  review `none`, reason `repeats_heading_above`, with no `HeadingFix`, and the assembler
  writes it as `<p><strong>`. It takes no part in levels or the outline. The same text with a paragraph or any other element between the two copies is a
  real second heading and stays one.

**Levels** (`heading_levels`). A heading the PDF's tags gave a level has it, else the level of its
bookmark (older results only), else the level the page reader gave it (`tagged_level`). In a deck with a
title slide the deck's title is level 1 and the reader's levels, which count from a slide's own title,
go one down. A heading with none of them, as older results have, is leveled by its size: the sizes are
clustered (within 5 %), largest = level 1; headings at body size sit one level below the smallest
size, and among them a deeper section number goes one level deeper. Levels cap at 6.

**The PDF's outline** (`outline.mark`, `heading_series.level_outline`). The reader sees one page at a
time and calls a subsection that opens a page a section. The outline (the bookmarks) says how deep each
section is, so a heading that is an entry on its page gets its level from the depth: the highest entries
have the level most of them were read at, and the deeper ones stand below. The other headings move with
the entry beside them. An entry and its heading may differ in the number that opens them, alone or after
one word ("Forces", "3.1 Forces", "Chapter 3 Forces"). The outline makes no line a heading, and it is
not used when it has one depth only, when fewer than 60% of its entries on the converted pages are a
heading there, when most pairs of entries on one page contradict the reader, or when the PDF's tags give
a level. A part of a file keeps the entries above its own (`pdf_probe._kept_outline`), so a part that
begins at 1.1 still says that 1.2 is as deep.

**Outline repair and evidence** (`heading_fixes`): a heading never goes more than one
level below the nearest earlier heading with a smaller raw level, and the first heading is
h1 or h2. Siblings stay siblings (`h1 h3 h3 h2 h3` becomes `h1 h2 h2 h2 h3`).

A heading has **strong evidence** when it is set larger than the body text, has a section number,
is a heading in the PDF's tags or bookmarks, or is the word "Abstract" alone on its line. A bold
body-size line or a standalone numbered line without any of these has weak evidence.

**Review tiers**. Every heading is written as a heading, and none asks a person to decide because
of what the heading step knows about it (a heading has evidence and no reading to check, and weak
evidence is not a checked reason: `core.triage.REASONS`, ADR 0012). There is one note,
`heading.evidence` / `heading.weak_evidence`, and no confidence:

| Heading | Status | `Fix.review` |
|---|---|---|
| strong evidence | ACCEPTED | `none` |
| weak evidence | ACCEPTED | `optional`, with the note |
| a heading with no text | ABSTAINED | `required` (`heading.empty_text`) |

Results stored before pipeline 0.5.37 may carry the notes this one replaced (all capitals, very
short, list-like, a sentence, an unconfirmed number, a level the outline repair moved), and those
stored before 2026-12-05 may hold required heading decisions, for one heading or for a group of the
same label (`group_key`, `group_size`). They keep their tiers and their words.

Older results also hold bold labels inside a worked example or lab box ("Solution", "Procedure") with
the reason `REASON_RUN_IN_LABEL` (`heading_step.run_in_labels`): bold text, not a heading, unless a tag
or a bookmark calls the line one.

## Title and language

`title` is the PDF metadata title unless it is empty, a file name (`notes.docx`) or a tool
default (`Untitled document`, `Microsoft Word - ...`); otherwise the first level-1 heading.
`lang` is the catalog `/Lang` when it looks like a language tag, else `en`. The text pass
decides the document's language from there (the chosen language, then the text, then
`/Lang`; see "Language" below).

## Tagged PDFs (`pipeline/tagged.py`)

A PDF exported from Word or PowerPoint with tags carries a structure tree. It is read once, after the
pages are built (`read`; both kinds of proposal come from the one reader of the structure tree,
`pipeline/pdf_pages/stated.py`, which reads it from the key the upload moved it to,
`core/structure_move.py`: the standard types of its own elements for the headings, the `Figure`
elements for the figures), and used as proposals (`apply`):

- a tagged `H1` to `H6` over a line whose text is the same (letters and digits, case
  aside) makes it a heading even in body-size regular type (a paragraph becomes a
  heading), with the reason `tagged heading h2`; the tag's level is the raw level
  (`heading_levels`) and the evidence is strong (confidence 0.90, no weak-evidence note).
  A tag over text that was split or joined differently changes nothing. A heading's text is
  the characters its own marked sequences own, read with the page's figures in one read
  (`stated.tags`); a page where a character two elements may both have painted still gives
  the headings whose characters are their own. A heading with such a character is left out and counted
  (`TaggedPdf.headings_left_out`, a loss); one whose element holds no text is counted apart
  (`TaggedPdf.headings_empty`, nothing to say). Both counts and the pages not read (`TagFacts`)
  are told to the worker as soon as the tags are read (`convert_pdf(tag_observer=)`, a message of
  the conversion child), and the worker logs them once for the attempt (`job_tags`), whether it
  ends stored, failed or stopped;
- a `Figure`'s `Alt`, matched to the figure by its `BBox` (or alone on the page), goes to
  `Element.source_alt` when `check_alt` finds no error and it is not Word's own
  "Description automatically generated". The figure step sends it to the model as context
  ("Alt text in the PDF's own tags (may be wrong): ..."); when the model gives no usable
  description (failed, abstained, or a description that fails an error check) the tag's
  text is the proposal, NEEDS_REVIEW and required, with the warning `figure.source_alt` /
  `source_alt_unchecked`. It is never written into the output unchecked.

Tables, lists and table header cells are not read from the tags.

Fixture: `tests/fixtures/tagged/` (HTML exported by LibreOffice as a tagged PDF, two
edits to look like Word's export; `make_tagged_pdf.py`).

## Hidden text and page types (`pipeline/page_type.py`, pipeline 0.4.0)

**Why.** A PDF can carry text nobody sees. An iPad notes app writes an invisible layer of
handwriting-recognition guesses over the ink (fill opacity 0, an Apple ".SF" font); an
OCR program writes its guesses over a scan in render mode 3, or paints the page image
over visible text. Read as content, a real 4-page set of iPad lecture notes became 26
headings and 72 paragraphs of garbage, titled with a 35 pt scrawl, with no math, no
model call and 0 decisions: "Finished. The accessible HTML is ready." OCR'd scans fell
into the same hole, and the app's own advice for scans ("run OCR and upload again")
produced exactly those files. So hidden text is never content, and a page that is a picture or ink is
read from its picture (with `FEATURE_IMAGE_PAGES`, off by default in code; production's value is in
`src/readablestem/ops/production.profile.toml`; [ADR 0007](decisions/0007-image-pages.md), measured in
[eval-image-pages.md](eval-image-pages.md); "Pages read from an image" below). Without that setting, and
where the reader cannot read it, the page is kept as its image, marked "Not converted", with a decision.

**What is never content** (`page_text._page_rows`):

- a span in render mode 3 (MuPDF's char flags show neither fill nor stroke);
- a span drawn under 2 pt (`page_type.TINY_PT`). The size is the one the glyphs are drawn at
  (`page_type.drawn_size`): dvips writes a bitmap TeX font as a Type 3 font measured in
  pixels and sets 10 pt text at a stated 0.24 pt (300 dpi) or 0.12 pt (600 dpi), so the
  stated size times the font's height in its own units is used, and every reader of the characters
  takes that size (`page_text._text_blocks`);
- a span at 5 % opacity or less (rawdict `alpha` <= 13), unless it is text used as a
  clip (render mode 7, a gradient- or picture-filled title: MuPDF gives it alpha 0 with
  the CLIPPED flag), `page_type.span_hidden`. Clip text is visible only when something
  is painted through it: it goes through the render test below, and a clip nothing was
  painted through counts as invisible;
- a visible character painted first and then covered by an image, a shading, a filled
  shape or a stroke at least 3 pt wide ("covered": ABBYY-style text under the page image,
  a black box over a line, a white bar or a marker scribble over it). Annotations count:
  a box, highlight or text box drawn with Acrobat's or Preview's tools over a line is the
  most common fake redaction. An icon the reader opens or moves (a sticky note's, an
  attached file's) is not a cover: the word under it is kept whole. Paint order comes from `get_bboxlog` and `get_texttrace`
  (only read when a visible span lies inside an image, a shading, an opaque fill or a
  thick stroke); a cover must hold the middle 60 % of the glyph, so an underline or a
  strikeout is not one; and the text counts as covered only when removing it (a
  text-only redaction on a one-page copy, its annotations made page content first, as a
  redaction deletes the ones it touches) does not change the rendered page there by more
  than 1 % of its pixels. That render is the opacity check: soft masks, color-key and
  stencil masks, constant alpha, blend modes and a yellow highlight all let the text
  show, and then it is kept. Up to 24 runs are tested per page, the rest follow them;
- a span the rendered page shows nothing of: white on white, navy on a navy box, black on a
  black box, a grey too faint to read. The page is rendered once (100 dpi, with its
  annotations) and the lightest and darkest pixels inside the span's box are compared: under
  a contrast ratio of 1.25 (WCAG's measure) the box is flat and the span is left out
  (`page_type._flat_spans`). The render is made only for a page with a span that could be
  flat, text lighter than 2:1 against white or text over an image or an opaque fill (dark
  text on the bare page is seen), and never on a page with a picture over the pixel budget.
  The earlier test that compared fill colors gave false positives and is not used. Their
  characters are counted with the other hidden ones (`hidden_text_ignored`) and leave
  `Element.text`, Listen, Word, EPUB and the other outputs at the row. They, and the spans
  under 2 pt, are painted text and not the mark of an OCR layer, so they do not count toward
  calling the page a scan under a text layer: a typed page with a long white sentence stays
  a typed page. The stored page type keeps their count (`unseen_chars`, written when above 0, 0 for
  a record stored before it), so the review screen counts the hidden text of a kept page as its
  notice does (`PageType.left_out_chars`). The glyphs the text pass reads (`page_glyphs`) do not look at the
  render: they skip only the spans of the first three kinds above, as they skip covered
  ones.

**A page saved sideways.** A page with no `/Rotate` whose text runs up or down the page (a
landscape page printed to PDF, a `sidewaystable` page) has only "vertical" rows if it is read
as it is. When at least 80 % of its visible characters (60 or more of them) run one way,
the page is turned before anything reads it (`page_type.turn_page`: 90 degrees clockwise when
the text runs up, 270 when it runs down): its `/Rotate` is set in the open document, so
rows, crops and page sizes are in the turned frame, as for a
page that has a `/Rotate`. Every reader that opens the PDF again
calls the same function on the pages it uses (the crop cache, the text pass, tagged figures,
the source facts, the page labels and the review page image in `web/pdf_probe.py`). A short label
set sideways (an axis title, an arXiv stamp) turns
nothing. The turn is in the document the readers open, not in the PDF file: the page visit keeps it on
the page's `PageTypeResult.turn` (not in the stored page type) and says it with the notice
`page_turned` (information, one per page). A scanned page that lies on its side has no text to tell
it by: a model is asked ([page-reader.md](page-reader.md)).

**Page types.** `page_type.classify` reads the rawdict and the drawings the page visit already
extracts (`_read_page`; image boxes come from MuPDF's image blocks, which decode no
image) and returns a kind, the characters it may trust, where its content would have to
come from, and content-free reason codes. Which pages the page reader is then asked to read, and what
becomes of one it does not build, is in [page-reader.md](page-reader.md), "When it runs".

| Kind | What it is |
|---|---|
| `born_digital` | visible text that covers the page's content, nothing hidden |
| `mixed_hidden_text` | visible text plus invisible or covered words; notice `hidden_text_ignored` (optional) with the count, or `hidden_text_check` (required) from `page_type.HIDDEN_BLOCK` (400) characters on |
| `mixed_ink` | visible text plus handwriting |
| `handwritten`, `handwritten_ocr` | vector ink, no or only a hidden text layer (kept reason `handwritten_page`) |
| `scan_no_text`, `scan_ocr` | a picture of a page, no or only a hidden text layer (kept reason `scanned_page`). With a little visible typed text and nothing hidden (a typed header on a scan, a title slide on a photo, a watermark or page number over a photographed page) the kept reason is `unread_page` |
| `vector_no_text` | drawings, little or no text; kept as `unread_page` when it has less than a line (40 characters) of visible text and its ink could not be analyzed in time |
| `blank` | nothing painted, or paper rules alone |

The decisions in the rules, with the measured values next to each threshold in the code:

- 40 visible characters make a page "have a text layer". Ink is "clean" when exact
  repeats are at most 35 % of the complex shapes, filled strokes share one pen width
  (80 % within 0.75-1.33 x the median of their color), and at most half the strokes have
  a same-size twin. A page of writing has 40 or more clean strokes in 3 or more rows; a
  typed page with 12 strokes in a row has some handwriting. With no visible text at all,
  5 clean strokes in a row are already a short note; under a typed title (1 to 39
  visible characters) the page needs 12 strokes or a second row, as a row of five
  machine-drawn curves (five waves on a slide, five inductor coils) is not handwriting,
  unless a hidden layer lies over them: that is a recognizer's guess at a note (machine
  drawings have none), so the page is `handwritten_ocr` whatever its title.
  A handwritten page refuses the upload whatever its typed title (as before
  page-type-v5.2): the few curves that may be machine-drawn are not called handwriting
  under a title in the first place.
- **Paper rules** are long (half the page or more) horizontal and vertical lines, each
  its own: the rules of ruled, squared, margin or Cornell paper. A page with only these
  is `blank`. A square wave, a step plot or a line-drawn block diagram joins its lines
  into one path, or has short ones: those are drawings.
- **The page is its CropBox**: image coverage and the off-page test of drawings are
  measured in the CropBox's frame, in which MuPDF gives every box, so a scan whose
  CropBox trims the scanner's margins is a picture of the whole page.
- **Hidden-ratio rule** (C1.2): a page is a picture or ink page whatever its visible text
  when its hidden characters are at least max(20, its visible characters), or when a page
  image covers half of it and 20 or more characters are hidden (a scan with a visible
  "Downloaded from" stamp; notes under a typed template header).
- **A text layer makes a page typed only when it covers the page's content**
  (`TEXT_NOT_COVERING`): a photographed notebook page with a watermark, a header or a page number
  as its only text is a scan. A visible text layer does not make a page typed when all of these hold: pictures cover 75 %
  of the page or more; 60 % of the page is picture with no visible text over it (boxes of text
  lines, or of characters on a slanted line); the text covers under 12 % of the page; the text
  has under 20 characters of *body* (furniture is translucent text, slanted text, or text whose
  line is in the top or bottom 8 % of the page: a watermark, a running header, a page number, a
  stamp); and a 72 dpi render shows ink (tone 45 grey levels from the page's usual one) on at
  least 2 % of the page outside the text. The kind stays `scan_no_text` and the page stays
  `unread_page` (its text read, so the words of a title slide are not lost when the pass is off),
  but `page_type.reads_image` is true and the image page pass reads it as a scan. The render is
  made only for a page the rule might apply to. A picture that is the template's background
  repeated on the pages or one plain color is not content: `page_facts` asks (`_page_picture`) and
  decides such a page again without the rule (`page_type.without_picture`).
  **Vector writing** (a page of writing, 40 clean strokes in 3
  rows, as iPad notes) under furniture-only text goes the same way: `handwritten`, read by the pass
  (`reads_image`), its text still read when the pass is off. For writing a header or footer line
  counts as furniture only when it is a page number (15 characters or fewer); a typed header line
  over notes is text (the corpus labels such pages `mixed_ink`, and a looser rule turned 2 of them
  into `handwritten`). Ink-annotated typed slides have body text and stay `mixed_ink`. Not caught:
  a watermarked page whose body text is real; a typed page
  with a photograph of handwriting covering less than 75 % of it (a figure; its writing is not
  read). A scan whose OCR layer is hidden (render mode 3, covered) is read from its image as it
  always was; a visible text layer that covers the picture is the page's text.
- **A scan is a picture of a page** (C1.5): images cover 85 % of the page, or half of it
  with no visible text at all. A slide title over a photo is a typed page with a figure.
  Hidden text with no picture of a page over vector ink (clean, or rows of writing the
  checks rejected, or ink not analyzed) is handwriting (`invisible_without_image`). Over any
  other drawings (text turned into outlines, a slide's state diagram whose labels an OCR program
  read) the page is `vector_no_text`: the hidden layer is dropped, the page reader reads the
  page's picture (`outlined_text`), and without it the drawings are figures. It is not called a
  scan, which would refuse the upload. Letters each written as one curve, too simple for the
  stroke test, are drawings here too.
- **Near-white paint** (every color component 0.97 or more) is seen only on something
  darker painted under it (page-type-v5.4, `page_type.paint_visibility`, used for the page's paths
  too): the topmost fill of 100 pt² or more at 50 % opacity or more painted before it
  that holds its middle is not near-white (a dark slide's background, a colored panel),
  or no fill holds it and a picture does. A dark slide's white diagram and its white
  chalk-style writing were dropped as invisible; a white box on the white page still is.
- **Work budget**: the ink analysis (pure Python) is bounded per page by
  counts of work, which are the same on every machine (`page_type.InkBudget`). A page with
  more than 200,000 path items (`INK_MAX_ITEMS`), or whose paths the analysis cuts into more
  than 500,000 pieces (`INK_MAX_SEGMENTS`), is not analyzed. No corpus page reaches a limit.
  Because the budget is per page, what a page holds
  never depends on how long the pages before it took. A clock stays only as a guard against
  a hang: 60 s a page (`INK_GUARD_S`). Such a page says
  `ink_not_analysed`, and its stored page type says why (`ink_cause`: `work` or `time`); the
  conversion writes a "not finished" fact for it (`page_type`, `work_budget` or `time_limit`),
  and a page read for its text gets the notice `drawings_not_analysed` ("Not handled in this file"), which
  holds the document, so the job page does not say "Everything was converted". A page not analyzed with less than a
  line of typed text has the kept reason `unread_page`; with a line or more it is a typed page.
- **The upload probe's budget**: the probe reads every page that is not clearly typed inside a
  child that is killed after 30 s, so the document has an allowance of 50,000 path items
  (`PROBE_MAX_ITEMS`; a page of dense handwriting has 35,000)
  and one deadline of 20 s as the guard (`PROBE_GUARD_S`). A page past either is not analyzed:
  it never refuses the upload, and the count of scanned and handwritten pages
  (`count_image_pages`) says "at least N" (`ImagePageCount`); a request to read such pages
  then still applies.
- **Page cap** (`page_type.PAGE_MAX_PATHS` = 50,000 drawings, `PAGE_MAX_ITEMS` = 500,000
  path items): the budget above is checked only after the work that costs most, and one
  dense page costs seconds and tens of megabytes of Python objects whatever the budget. A page over either number is not read for drawings at all: `ink_stats` returns at
  once with `analysed` False and `over_cap` True, the page says `ink_not_analysed` and
  `drawings_over_cap`, `_read_page` builds no paths for it, and `kept_reason` gives it
  `unread_page`, whatever the typed text on it. An upload of handwritten pages over the cap is accepted, not refused,
  as for every page whose ink was not analyzed. The largest real page found has under
  30,000 paths. The stored page record carries the reason code, so `kept_reason` gives the same
  answer from it.

**A page that raises** does not stop the document. If anything read from one page
raises (a bug), every other page is read. One rule, `context._PageGuard`, covers the visit
(`_read_page`), the slide-deck view of the page and the test for a blank one. A failed page that has
typed text is still read by the page reader; a page the reader does not build is kept as its image
with the reason `page_read_failed` (a required decision, the words "This page could not be read").
The log has the page number and the error's class and place, never its message or any text of the
page. A spend cap, a cancel, a configuration error and a refusal of the file (`PdfRefused`) are not
taken for a page that raised. A document in which every page it was to read has raised, none with
typed text, still fails (`_PageGuard.settle`).

**What makes a page worth reading** (`page_facts._shown`). A page is blank, and never sent to be read,
when nothing is typed, painted or drawn on it but what the document repeats: a line of the top or
bottom margin that stands there on half of the pages (two at least), the page's own number, a picture
or drawing at the same place on as many pages, a background or a frame, ruled paper. Words count
wherever they stand: a page wrongly called blank is lost, one wrongly read costs a request. Ink on the
page that the checks rejected or did not analyze is content too (`INK_REASONS`).

**At upload** (`page_type.probe_pages`, in the probe child): the text of every page
is read first and the check stops at the first typed page (with `count`, for a file of up to
`MAX_PAGES_PER_JOB` pages, it reads them all), so
only a PDF with none pays for the drawings and the ink analysis. A page that is surely typed is
told from its spans and the boxes of what it paints (`page_type.surely_convertible`); any other
is read glyph by glyph, as every page was. The first look decides nothing the glyphs would not:
it counts as visible only text that must be, takes everything else for hidden, and says yes only
where at least 40 visible characters outnumber the rest and pictures cover less than half the
page. A longer file is kept for its pages to be chosen, and each part is counted when it is cut:
counting the whole of it too took up to the 30 s an upload has (a 696-page book). Every page certainly handwritten or scanned, or
blank, refuses it before any quota is spent: `handwritten` (hidden recognition layer),
`handwritten_no_text`, `scanned_ocr` (hidden OCR layer) or `scanned`. A handwritten page
is certain whatever its typed title; a scan needs no visible text or a hidden layer
(`page_type._certain`). A full-page picture with a few visible characters and no hidden
layer (perhaps a slide), a short note under a typed title
that may be a row of machine-drawn curves, and a page whose ink was not
analyzed never refuse. The worker
fails a result with the same rule (`worker.result_outcome`).

### Pages read from an image (ADR 0007)

A scanned or handwritten page is read like every other page, by the page reader
([page-reader.md](page-reader.md)), where `FEATURE_IMAGE_PAGES` is on (`ConversionOptions.image_pages`;
`readablestem convert` turns it on unless it is set). `page_reader_build` makes the page's elements
through `pipeline/image_page.py` (ids `p{page}-e{n}`, `Element.reasons` has "image page"): it
validates every LaTeX and table grid, trims each box to the ink in it, and decides each fix:

| Block | What it becomes | Tier |
|---|---|---|
| display equation | an equation element with the picture-of-an-equation reason and the reader's LaTeX in `page_latex`, which is the proposal; the equation step reads the crop of its box as the check | **required** only where a check on the list asks (a crop that reads differently, a symbol the box does not show); `equation.no_text_layer` is a note (ADR 0012) |
| table | a TABLE element, `TableFix` from the reader's grid through the table step's constructor and checks | **required** only where a check asks (`no_text_layer` is a note) |
| paragraph, list item | an element and a `PARAGRAPH` fix | none (the page's notice `image_page_converted` says once that its words were read from a picture); **required** with an `[illegible]` or with an inline formula that failed |
| inline formula | an inline equation element validated like any LaTeX, accepted without a decision of its own (it rides with its paragraph) | none |
| heading | a heading element with the reader's level (`REASON_IMAGE_HEADING`); the heading step repairs the outline, then `tier_headings` | as for prose; required too when the heading step asks |
| figure | a figure element, the description as its alt text | optional; required where a check asks |
| a part the reader could not read | a figure element of its region (`IMAGE_PAGE_OMISSION_REASON`, `image_page.omitted_region`) | **required** |

A display equation whose crop cannot be read (box off the page, "not an equation") keeps the
reader's reading as the proposal (`image_page.rescued`, check `image_page.single_reading`). The page's
own picture is one more figure element, first in the page, with no fix (`IMAGE_PAGE_ORIGINAL_REASON`).
A page the model cannot read (refused, cut off, no usable block, a spend cap) is kept as its image.
Each page has a record in `DocumentResult.image_pages` (outcome, model, calls, tokens, dollars,
blocks by kind, markers, decisions and notes), its cost is in `DocumentStats` and its notice
`image_page_converted` (optional) on the job page. A scan's own text layer (an OCR program's,
invisible or painted under the picture) never becomes text.
Where the flag is on the upload probe lets a
PDF of scans through and counts its scanned and handwritten pages (`pdf_probe MAX_PAGES
image_pages`, `page_type.count_image_pages`), and `worker.result_outcome` does not fail the result for
being only scans; the job's spend allowance is wider ([web.md](web.md), "Scanned and handwritten
pages").

**What is not detected** (the text reaches the reader's check and the stored text as if it were shown,
or the content is lost):

- white text on a white page or a white cell (needs the color under each glyph);
- text under a shape that covers less than the middle of its glyphs, or under strokes
  thinner than 3 pt (many passes of a thin pen over a line);
- an annotation hidden from view (the Hidden or NoView flag) is not a cover, rightly:
  the text under it shows;
- very small text (0.4 pt "microtext");
- OCR text drawn visibly in place of the image (Acrobat ClearScan-like): it is trusted,
  garbled math included;
- white paint on a page whose dark background is a picture painted after it, or on a
  fill under 100 pt²: still taken as invisible;
- grids of small machine-drawn curves (sparklines, small multiples of loops) can look
  like handwriting (a PDF of only such pages is refused at upload, with or without a short typed
  title);
- a typed page with at least as much hidden text as visible text (an OCR layer run over a
  typed page) is called a scan under the hidden-ratio rule;
- a page of dense handwriting the ink checks reject (exact repeats among tiny strokes)
  is `vector_no_text` (or `born_digital` under a line of typed text).

**Accuracy, honestly.** On 996 labeled pages the page kind is right on 984 and the app's action (read
the text, keep the page as an image, cut out the ink) on 989. Every one of those pages was seen
while the rules were tuned. On the only set that was not, 31 pages from new generators, an earlier
version of the rules (page-type-v5) got 27 kinds and 28 actions right. The sets are not in this
repository. Only 4 of the pages are real handwriting, from one writer and one app (iPad); the rest,
the OCR layers and the scans were made from the documented properties of the programs. The labels
were given by the people who built the pages.

### Pen strokes drawn as samples (`pipeline/ink_strokes.py`)

Some notes apps (GoodNotes) write a stroke as one small filled shape per pen sample. The page type's ink
analysis (`page_type._ink_candidates`) does not test small filled shapes on its own (a disc has no wiggle:
it was a dot, so a page drawn as one disc per pen sample was `vector_no_text`). It asks this
module: `dot_grid_members` takes the shapes on a lattice out (dot-grid paper), `sample_run_end`
finds the run of touching short shapes of one color in paint order, and `is_sample_stroke`
(three or more) makes it one stroke, which replaces the shapes' own candidates. The page-level
tests are unchanged (40 strokes in 3 rows, no exact repeats, one pen width), so scatter-plot
markers (equal discs that repeat, rarely touch in paint order), stippled shading (rows of
identical dots, no writing rows) and dot-grid paper stay what they were. Fast pen samples whose shapes
do not touch split into single dots. Checked on synthetic ink and on the committed fixtures only.

## The text pass (`pipeline/text_pass.py`, pipeline 0.4.0)

After the pages are built and before any step, `run` calls `text_pass.apply` once. It reads the PDF
for what the page reader does not give (link annotations, `/Lang`, the color of each
glyph) and adds links, cross-references and languages to the elements, counting colored
text. It
never changes an element's text and sends nothing to a model; URLs are never fetched. It
never fails a conversion either: a PDF it cannot read again gives no links or colors
(cross-references and the language still come from the text), and an error inside the
pass leaves the elements as they were, logging only the exception type. What the output
does with all this is in docs/output.md ("Links and cross-references", "Language",
"Colored text").

### From the page to offsets in `Element.text`

No element records where each character of its text was printed: the text
is cleaned, joined across lines and dehyphenated. So the pass takes the glyphs of the
page (`page_glyphs`: the same raw extraction as the page visit's, in display space, with
the span's sRGB color, spaces left out), keeps those whose center lies inside the
element's box (1.5 pt slack), and aligns the element's text with them
(`text_pass.align`, `difflib.SequenceMatcher` over the characters; spaces and inline
markers are left out of the text side). The alignment is monotonic, so a dehyphenated
word, an extra glyph from another block inside a merged box or an inline equation's
glyphs only leave characters unplaced; an unplaced character never starts or ends a link
or a colored passage on its own. Alignment runs only for elements a link rectangle touches,
and for elements that have glyphs in a run color, a style (bold, italic or fixed pitch) or
a strike; text over 20,000 characters is not aligned.

A link covers the characters whose glyph box is at least half inside its rectangle
(`MIN_GLYPH_OVERLAP`), so a rectangle that grazes the next word does not take it. Offsets
are into the text as stored, markers included. A link stops at an inline equation and
starts again after it; a URL split over two lines (hyperref writes one annotation per
line) is one link again when only spaces separate the two pieces.

### Links

`Page.get_links()` gives each annotation's rectangle (display space) and kind:

| PDF link | Becomes |
|---|---|
| URI with http, https or mailto (`core.types.is_safe_href`) | `Link(kind="uri", href=...)` |
| URI with any other scheme (ftp, javascript, file), a launch action, a link to another PDF, an action PyMuPDF cannot read | no link; the text stays; notice `link_scheme_dropped` on the element (or the page, with a count, when it covers no text) |
| GoTo, or a named destination, on an analyzed page | `Link(kind="internal", target_id=...)`: the element at the destination |
| GoTo to a page that was not analyzed, a named action ("next page"), a link to its own element | nothing, and no notice |

The destination is a point: an explicit GoTo gives it in display space, a named
destination (hyperref's) in PDF space, which is turned into display space with the
page's transformation and rotation. The target (`target_at`) is the element whose box
holds the point (2 pt slack), else the nearest one below it, since a PDF puts a
destination a little above its target and hyperref puts a figure's at its caption, under
the figure; elements above the point count double their distance, and an element in the
point's column (6 pt slack) wins over one that is not. Only elements the assembler
writes with their id can be targets: headings and paragraphs with text, list items,
display equations, figures and tables. A target that is an inline equation becomes its
paragraph.

Link text that says nothing on its own ("click here", "here", "this link", "read more")
gets the optional notice `link_text_unclear`, and so does a bare URL longer than 40
characters with fewer than three words around it in its paragraph or list item ("Notes:
https://..."). A URL inside a sentence or after a reference ("Smith (2024). Notes on
kinematics. Retrieved from https://...") is not flagged: the text around it says what it
is (WCAG 2.4.4, link purpose in context), so a reference list does not fill the job page
with notices. The text itself is kept: it is the visible name of the link (WCAG 2.5.3),
and only the instructor can reword it.

### Cross-references

In paragraphs and list items, `references` finds "Figure 2.3", "Fig. 4", "Figures 2 and
3", "Table 1", "Equation (3)", "equation (3)", "Eq. 3", "Eqn. (4)", "Eqs. (3) and (4)"
and "Equations (3), (4) and (5)" (lists joined by commas, "and", "or", "&", "to" or a
dash), and a bare "(3)" not right after a letter, digit or bracket (so "f(3)" is not
one) and not at the start of a paragraph or list item (there it numbers the paragraph:
"(3) Measure the speed"). A bare "(3)" must also come right after a word that
introduces an equation ("from", "using", "into", "by", "in", "with", "substituting",
"adding", "comparing" and the like, `_BARE_CUE`), or be joined to such a reference
("using (1) and (2)", "substituting (3) into (4)"): procedure steps, parts of a
question and enumerations print "(2)" too ("Repeat steps (2) and (3)", "Answer question
(3)", "three parts: (1) measure ..."). On four real lab manuals (393 pages) the one bare
reference made before this rule, "Repeat (2)", was a step, not equation (2). The targets (`crossref_targets`) are figures and tables by the number at the start
of their caption, and display equations by every number in their `equation_label` ("(2)
(3)" on an `align` gives both). A reference links (`kind="crossref"`) only when exactly
one target has its number; a bare "(3)" only when an equation prints exactly "(3)"
beside it (an equation numbered "2.4" without brackets is not named by "(2.4)"). No link
when two targets share a number, when none has it, when it would overlap a PDF link or
an inline equation, or at the very start of a paragraph that reads like an unattached
caption ("Figure 2: ..."). The same table holds the other numbered things: a heading that
starts with "3.2" is "Section 3.2", one that starts "Chapter 4" is "Chapter 4", one that
starts "Appendix A" (or "B.2") is "Appendix A" ("Appendix B.2": `APPENDIX_REF` finds "Appendix A",
"Appendix B.2", "Appendix 1" and "Appendices A and B"; the letter is a capital, so "an appendix a
reader" is not one), and a
paragraph or heading that starts "Theorem 2.1." (or "(name)." or ":" after the number) is
that theorem; Lemma, Proposition, Corollary, Definition and "Example" (capital E, so "for
example 3" is not one) work the same. A reference is never linked to the element it is in.
`typed_addresses` makes "typed" links of the web and email addresses in the text that no PDF
link covers.

hyperref links only the number of `Figure~\ref{fig}` or `\eqref{eq}`; such a PDF link is
widened to the whole reference ("Figure 1", "Equation (1)") so the link text says what
it points at, keeping the PDF's own target (`widen_internal`).

### Language

The document's language (`DocumentResult.lang`, `lang_source`):

1. the language chosen at upload (`ConversionOptions.language`, from `Job.language`):
   source "user", no notice. It is not part of a step's key (`exclude=True`), as no model
   request reads the language;
2. else the body text (`language.document_language`): source "detected" and the notice
   `lang_detected`, or "pdf" when the catalog `/Lang` names the same language;
3. else the catalog `/Lang`, when it is a tag whose language is a real two- or
   three-letter code (`language.document_tag`; "x-none" and "und" do not count) and its
   script fits the text (`language.fits_text`): source "pdf". It is below the text because
   Word writes `en-US` into files in other languages;
4. else "en": source "default" and the notice `lang_assumed`.

No language holding 60 % of the letters adds `lang_mixed`. `lang_assumed` and
`lang_mixed` are required checks (`web.states`): the job says it is a thing to look at until the
owner confirms or changes the language on the job page
(`text_pass.set_document_language`, source "user"). A passage the page reader marked keeps its
language then, as in the conversion, unless it is the one chosen. `lang_detected` asks nothing: the job page
names the language and where it came from.

Detection (`pipeline/language.py`) counts letters by script (Chinese, Japanese and Korean
count like any other text) and classifies words only: inline equations, numbers,
single letters (mostly variables), symbols, styled math letters and code-like tokens
(anything with a digit, an underscore or a bracket in it) are left out. Kana, Hangul,
Hebrew, Greek and Thai fix the language by script; Han with no kana is Chinese. Latin,
Cyrillic and Arabic text goes to the detector, restricted to the languages written in that
script, and one table maps the labels with no voice ("ary", "arz") to the tag a voice
exists for ("ar"). The document needs at least 100 letters of such text (a letter of Chinese,
Japanese, Korean or Thai counts three, as it carries about that much) and a
probability of 0.90, the same for every language. Latin and the constructed languages
(Esperanto, Volapük) are never taken from detection alone: py3langid reads a
one-page list of English terms (reagents, element names, species) as Latin at 0.99,
and a wrong document language puts the whole file in the wrong voice, while the
default only asks for a check. A paragraph or list
item gets `Element.lang` when it has at least 40 characters of prose, at least 60 % of
its tokens are words, and the detector gives another language than the document's with
a probability of at least 0.98. Headings are never marked. A reference entry with a title in
another language can be marked: it is read in that language's voice, which is usually what a
reader wants.

The detector is py3langid 0.4 (BSD-3-Clause); `pipeline/language.py` says why it was chosen over
two others. It loads in about 0.3 s (once per process). It unpacks its
model into a temporary directory; when that cannot be written (a full disk) the model is unpacked in
memory instead. If the detector still cannot run, the document gets the default language with
`lang_assumed` and no passage is marked, and the rest of the pass (links,
cross-references, the color count) is kept: only the language depends on it.

### Color

Colored text is found and counted, not kept: the converted file uses its own colors. A colored
passage is a maximal stretch of placed characters in a paragraph or list item printed in one
run color, from the first to the last such character, across an inline equation when the text
on both sides has the color, minus any linked text (a link has the link color), trimmed of
spaces, and only with a letter, a digit or math in it. A color is a run color unless:

- it is the body color: the commonest glyph color of the analyzed pages, when it reaches
  4.5:1 on white (a light body color is not one, so light body text counts as colored);
- it is near black (OKLCH lightness below 0.2, whatever its tint) or a readable grey
  (chroma below 0.035 and 4.5:1 or more on white): it reads as body text;
- it is near white (lightness 0.96 or more): it was printed on a dark fill the output
  does not have, so it is body text.

A light grey counts; so does any real color. Headings are not counted. The count is
`colour_runs` in the trace, and the job gets one notice for the whole document, `colour_used`,
with the number of colored passages as its count and no text of the document. It tells the
instructor that the converted file does not keep color, so a meaning that only color carried
(answers in red) has to be said in words. No color is named: the pass has no table of color
names.

### Bold, italic and fixed-pitch words

Each glyph the text pass reads carries its face's weight, slant and pitch (`Glyph.bold`,
`italic` and `mono`, set once per span by `glyphs.face_traits`: the tests `_Char` makes for
`Element.bold` and the mono share of a code line, the font's flags then its name; a face
in a math font has none, so a variable or a bold vector in CMMI or CMMIB is never emphasis).
The pass makes no second read: the page's glyphs are read once, on every page, for color,
links, strikes and these runs. For a paragraph or list item, `text_pass.style_runs` maps each
style onto the text the way it maps color (`labelled_runs`, `across_markers=False`, so a run
stops at an inline equation) and writes a `strong`, `emphasis` or `code` run for each
stretch, trimmed of spaces and only with a letter or a digit in it. Three rules keep it from
inventing emphasis:

- a style that covers 70% or more of the element's placed characters is the block's own
  style (a paragraph set in italic, a bold caption), and makes no run (`STYLE_SHARE`);
- one italic letter is not a run: it is a variable the equation path left in the text, and
  the letters it took are inline-equation markers, which are never placed on a glyph;
- a PDF with no italic face has no italic glyph, so it has no italic runs. Slant is not
  guessed from geometry.

Headings, program code (`preformatted`) and glossary entries get none; `Element.bold` stays the
whole-line evidence heading detection uses.
The Word and LaTeX readers write the same runs from what the source says, with the same 70% rule
(docs/output.md "From a Word or LaTeX source").

### Highlighted words

A highlight is a run of kind `highlight`, written as `<mark>`, on a paragraph or list item.
Two marks make one, both read with the strikes in `page_paint` (one read of the page's
drawings and annotations, no second pass):

- the quads of a Highlight annotation: every glyph whose middle is inside one is highlighted;
- a filled rectangle behind the glyphs (a visible fill, at most 36 pt tall and 600 pt wide, a
  single rectangle) whose color is a color of its own and whose shape is one line of text
  (`text_pass.highlighted_glyphs`). The color is lighter than 0.5 (OKLCH; a darker fill is a
  bar or reversed text), not near white (0.96 or more: the page's own or a faint tint) and not a
  grey (chroma below 0.035: the shade of a table header, a code block or a boxed theorem). The
  height is 0.6 to 1.5 times the size of the glyphs it holds, so a box with padding round a line
  or round several lines is not a highlight. Three or more rectangles of one color, top and
  bottom on a page are shading (a table's header row, a heat map) and none is a highlight
  (`text_pass.highlight_marks`).

Two limits. A real highlight drawn as three or more touching rectangles on one line (one per
style run) is dropped with the shading, and paint order is not read. The second makes no false
highlight: a filled rectangle painted over text is opaque, so `page_type`'s cover rule ("Hidden
text and page types" above) leaves that text out of the page.

The glyphs map onto the text the way struck glyphs do (`labelled_runs`, `across_markers=False`:
a run stops at an inline equation), trimmed of spaces and kept only with a letter or a digit in
them. Table cells, headings, program code and glossary entries get none, because only
paragraphs and list items take runs. The color of the mark is not kept: the page's own
stylesheet writes every `<mark>` the same way (docs/output.md "Highlighted text").

### Struck text

Text struck through on the page is kept and marked as a `deleted` run (`Element.runs`), so
"October 3 October 10" with the first date struck is not read as two live dates. The marks
come from `page_paint`: every visible horizontal stroked line and every filled bar
no thicker than 3 pt (curves are skipped; a page too complex to read its drawings gives its
annotations only), and the quads of each StrikeOut annotation. A glyph is struck
(`text_pass.struck_glyphs`) when:

- a StrikeOut quad holds its center; or
- a rule crosses it between 25% and 65% of the glyph's height from its bottom, no thicker
  than 0.12 of its font size, and the rule crosses at least half of the glyphs of that row
  it touches. The glyphs whose vertical middle lies in the band of those it crosses are
  struck with them, so a rule drawn at x-height also covers the capitals and digits beside.
  The rule must start and end where those glyphs do (half the font size is allowed, for a
  space struck with the words) and cover 80% of them: a divider or a chart's frame that runs
  on across the page strikes nothing.

A rule under the text (an underline) or under a blank ("Name: ____") crosses no glyph in
that band and strikes nothing (`strike_rule.struck`). Struck glyphs become runs the same way as color
(`labelled_runs`, across inline markers), kept only with a letter, a digit or math in them,
on paragraphs, list items and headings. Each element with runs gets the optional notice
`struck_text` (with its page; no required decision). Glyphs are read on every page.

Two checks beyond the band rule, both in `text_pass`. A drawn mark that would strike text must
also show on the page (`drawn_strikes`): a strip of the page along it is rendered (8 pixels to
the point) and 90% of its columns must be inked, since a vector figure can keep a legend
sample in its drawings that its clip hides, and a reader who sees no line sees no deleted
text. Only marks that cross glyphs are rendered. And an inline equation the page strikes
through (a majority of its glyphs struck) is a run that is its marker alone (`deleted_runs`).
A struck table cell and a struck display equation carry no runs (a cell has no offsets into
glyphs, an equation is read by a model), so the strike cannot be kept; the table or equation
gets the optional notice `struck_not_kept` (`text_pass.struck_not_kept`), which says the words read
as plain text. An equation counts when most of its glyphs are
struck (a fraction bar or a line over a symbol also crosses glyphs); a table when a mark as
short as a cell (an annotation, or a drawn rule under 60% of the table's width) crosses two
letters or digits of the table's own size. This rule has been measured on generated pages only.
`page_paint` still lists marks that the page clips away or covers (it reads
`get_cdrawings()` without the clip entries), which is why the text pass renders the ones that
matter.

### Annotation comments and attached files

A reviewer's comments live in the PDF's annotations, not in its text, so a student who heard the
page heard the stale words alone. `text_pass.page_marks` reads each page's shown annotations
(not the Hidden or NoView ones) while the pass already has the file open: a sticky note, a caret,
a highlight, underline, squiggle, strike-out, box, circle, line, polygon or polyline with a
non-empty `/Contents`. A text box (FreeText) is not a note: its words are
already text on the page. A popup is the window of its parent's comment and is read once;
a file-attachment annotation's `/Contents` is the label of the file and is not a note. A page is
read for at most 500 comments and a comment for 10,000 characters. The box of an annotation is
read with the page turned upright (PyMuPDF gives it unreliably on a page with `/Rotate`) and then
turned into the display space the elements use.

`text_pass.comment_notes` writes each comment as a paragraph, "Note on the page: <comment>", after
the element whose text its box covers most (an annotation that covers none: the nearest element
beside it, a margin sticky note included, by overlap, then vertical, then horizontal distance).
A reply (`/IRT`) stands after the comment it answers. A caret that the file calls a replacement
(`/IT /Replace`, or a reply to a strike-out) says "replace with <text>", and stands after the struck
words it replaces; any other caret is the text alone. A highlight or underline without a comment
adds nothing and no new kind of run exists. The paragraph is made by the text pass, after the
passage languages, so no model request changes (the context texts were cut before). Ids are one past the
highest on the page and only `order` is renumbered. A note is a paragraph whose words an edit can change like any other. The notice `annotations_read`
(required, the whole document, a count) says how many were read, and holds the job (`look_first`).

An attached file (an annotation on a page or an entry of the file's embedded files) is not
converted. The optional notice `attachments_not_converted` carries the count and, in
`Notice.names`, each file's name (cut to 120 characters, 20 names): a name is document content, so it
is shown to the owner (the job page line, "The files: “rubric.txt”") and kept in the record, and it
is never logged. `Notice.names` is empty for every other notice and is left out of a stored notice
then. Counts by annotation type are not stored.

The drawings of annotations are not the page's art. A sticky note's balloon, a caret, a pushpin, a
highlight's fill and a box are painted after the page's own content, so they are the last of
`page.get_cdrawings()`. `page_type.without_annotation_art` takes, from the end of that list, those
that lie in the box of a shown annotation of a kind in `ANNOTATION_ART` (`ICON_ANNOTS`, the marks on text, the shapes
and lines, FreeText), and drops them. It is applied where the page's drawings are first read:
`page_visit._read_page` (the one list the page type and the page's paths use), and
the slide-mark pass of the same file. The hidden-text check still sees every drawing
(`classify(covers=...)`): a box drawn over a line is a fake redaction. A pen stroke (Ink) is kept: it is
handwriting. The budgeted ink probe (`page_type._probe_ink`) reads the list through the same function. Known limit: a drawing of
the page itself that was painted last and lies inside such a box is dropped with them.

### Underlines, blanks and form fields

`strike_rule.struck` is the one test of a rule that crosses glyphs (above). A rule under the text or in a
gap strikes nothing. `text_pass.token_runs` marks every run of three or more underscores
as a `blank` run and each of U+2610, U+2611 and U+2612 as a `checkbox` run, from the text
alone, with no model or setting.

A fillable form (AcroForm) is read the same way. `take_form_fields` reads each text,
choice, check box, radio button and signature field of a page and takes it off the open copy
of the page (the file is not written to), so what a field draws (its value, a tick, a frame,
a picture of a signature) is in no later read of the page's text, drawings or images;
push buttons stay. `_field_rows` puts each
field back as a row on the baseline and in the size of the line it stands in: an empty text field is a blank, a filled one or a choice field is its value, a
check box or radio button is U+2610 or U+2611 for its state, a signature field is a blank
followed by "(signature field)". The text pass reads the fields again for the value (the
first place in the element, under the field, where its text stands, is a `blank` run) and
raises one document notice `form_fields` ("Not handled in this file") with the number of
fields. Fields are written as described text, not as live inputs: the converted file cannot be
filled in. Not done: a radio group as one list of its options (each button is its own box),
a choice field's other options, and the field's own label from its tooltip (the label is the
text beside it).

### Source facts

`text_pass.link_count(doc, pages)` counts the link annotations of any kind on the given
pages of an open PyMuPDF document (hold `access._LOCK`): `SourceFacts.links`. The pass
also returns the same count for the analyzed pages as `TextPassResult.annotations`.

## Errors

`PdfRefused.code` is a category, safe to log; messages never contain document text.

| Code | When |
|---|---|
| `unreadable` | empty input, not a PDF (MuPDF would otherwise open a PNG as a one-page document), damaged content, or a page that crashes MuPDF in the probe child process |
| `encrypted` | the PDF needs a user password (owner-only restrictions are fine) |
| `no_pages` | the file has no pages, or `pages=[]` |
| `page_out_of_range` | a requested page index is negative or past the end |
| `too_many_pages` | more pages requested (or in the file, with `pages=None`) than `max_pages` |
| `content_too_large` | the object streams, a selected page or the selected pages together inflate past the content budget (`core.content_budget`; docs/security.md, "Content budget"), checked before any page is read |
| `too_complex` | a page needs more time or memory to read than a conversion has (a probe child that hangs, or is killed from outside for want of memory, included) |
| `image_too_large` | decoding the pictures took longer than a job may spend (`core.images.DECODE_BUDGET_S`) |

`crop` raises `ValueError` for `dpi <= 0` and
for an element whose page or box is not in the PDF.

## Untrusted PDFs: the probe process and MuPDF's messages

MuPDF is C code parsing bytes from the internet. Some damaged PDFs open and parse without
an error but make MuPDF abort the whole process while rendering (a glibc double free in
`fz_new_display_list_from_page`; fuzzing the fixtures found dozens with PyMuPDF 1.28.2,
one is committed as `tests/fixtures/layout/damaged_render_abort.pdf`). In the worker
thread inside the web process that would take the server down, and again on each retry
of the job. So before a page is extracted or rendered in this process, a child process
(`sys.executable -I -c ...`, PDF on stdin) extracts it the same way and renders it once at
72 dpi (`_probe_pages`), at most `PROBE_MAX_SIDE_PX` (2048) pixels on the long side, with
its address space capped at `PROBE_MEMORY_BYTES` (768 MB, plus twice the PDF's size):
MuPDF accepts page boxes far past the PDF maximum, and an 18000 pt page at 72 dpi was a
1 GB pixmap. The display list, where the crash is, is built whatever the zoom; a render
that runs out of memory under the cap is a Python error there and ignored like the
others. A child that crashes (any non-zero exit but a kill from outside) fails that probe
as `PdfRefused("unreadable")`; one that runs longer than `PROBE_TIMEOUT_S` (60 s), or is killed
by a SIGKILL this process did not send (the kernel's memory killer), as `("too_complex")`. Either
fails the file only when no page can be drawn (next paragraph); Python exceptions in
the child are ignored, because only crashes and hangs matter there. `page_facts.read` probes the
selected pages; `crop` probes a page it did not cover. Which pages passed is kept
by document hash (hashes only, 64 documents), so repeated calls do not probe again. The
child costs about 0.1 s per call (interpreter start-up) plus the trial render. Its output
is discarded: MuPDF's messages quote the PDF.

MuPDF prints parser errors and warnings to stdout, quoting content-stream tokens and
resource names (`unknown keyword: 'JaneDoe...'`), and stdout goes to the service logs.
Both are switched off (`TOOLS.mupdf_display_errors(False)` and the same for warnings) on
every call, because the switch is process-wide and other code could turn it back on, and MuPDF's
in-memory warning store is emptied after every `page_facts.read` and `crop`.

**A page that cannot be drawn** is that page's problem, not the document's
(`access.probe_failures`). `page_facts.read` first probes all the selected pages in one child.
If that fails, the pages are probed again in halves, and each half that fails in
halves again, down to single pages; a page whose own probe fails is a page that cannot be
drawn. Both halves are always probed, so a failure that comes and goes (a time limit on a busy
machine) is not pinned on a page that is not at fault: if the halves pass although the whole
did not, the file fails as it did. Such a page is not read at all (the probe covers the text
read as well as the drawing, so nothing of the page is trusted) and the conversion does not
build it again: no step, crop, tag, link or image reads it, the page-number pass skips it (its
number is the one its neighbors' printed numbers give it, if they bracket it; the PDF's own
label for it is not read), and its size for the page list comes from the page tree, the size
`Page.rect` gives (`page_visit._unloaded_size`): the MediaBox cut to the CropBox where they overlap
(both and Rotate inherited from the Pages nodes above), times the page's own UserUnit, turned by
Rotate, each read through an object of its own where the tree refers to one ("12 0 R", for a
whole box or one of its numbers); US Letter where the MediaBox is missing or empty, where the
CropBox leaves nothing of it, or if the tree cannot be read; a UserUnit of 0 or less is read as
1, where MuPDF makes the page empty; a page saved sideways that would be turned upright is not
turned). The web
process has no PyMuPDF call of its own: the upload check and the review screen's page pictures
run in child processes (`web/pdf_probe.py`), which is where a page that kills MuPDF may be
opened. It is kept with the reason
`page_not_rendered`: a figure for the page with no picture, a required decision (one decision for
all such pages, like the other kept pages), the notice `page_not_rendered`, and in the student file
the page break, the label "Not converted." and "This page could not be shown." The log names the
page and the probe's error code, never anything of the page. The other pages are read as
if the file had no such page. The search is bounded: after the probe of all the pages it starts at
most `PROBE_SEARCH_MAX` (40) probes and runs at most `PROBE_SEARCH_S` (300 s), each probe's
own time limit cut to what is left of them (a probe the clock ends is not taken for a failing
page); past either, and when every page fails or the halves find nothing, the file fails with the first probe's error, as
before. Two probes for each halving, so 2 * ceil(log2 n) find one bad page of n (14 for 100
pages), 40 find two bad pages in 100 and every bad page of a file of up to 20 pages. A page that
hangs costs its whole time limit (60 s plus 2 s for each page after the first in the probe) each
time it is in a probe that is run, which is why the search has a clock of its own. A page that
makes MuPDF abort is quick: the child dies at once.

What the probe does not cover: the analysis itself (Python code in this process) has no
time limit of its own. The worker gives it one: a conversion runs in a child process with a
time limit (`web/isolated_convert.py`).

## Cropping, the cache and threads

PyMuPDF is not thread-safe, so every PyMuPDF call in `pdf_pages/` runs under one module lock (`access._LOCK`);
concurrent callers are safe but serialised (crop on one thread; a thread pool only helps the
model calls). `page_facts.read` opens the document for that call only and closes it. `crop` caches
opened documents (4 at most), keyed by the identity of the bytes object and, failing that,
by its SHA-256, so cropping every element of a PDF parses it once. The cache holds user
content, so an entry unused for `DOCUMENT_CACHE_TTL_S` (120 s) is closed by a daemon timer
even if nobody calls `release`: an idle worker does not keep the last jobs' PDFs past the
retention purge. `pipeline.run.convert_pdf` also calls `release(pdf_bytes)` in a
`finally` when the job ends.

Crops render at `dpi` on a white background; when the long side would exceed `CROP_MAX_SIDE_PX`,
the zoom drops so it fits (one pixel of headroom absorbs MuPDF's rounding).

## Known gaps

- **Synthetic italics.** When a PDF fakes italics by slanting an upright font (Chromium does
  this when the italic face is missing), the font name and flags say upright, so the glyphs are
  upright to the text pass and to the checks of a reading.
- **A CFF math font in a Chromium print.** Chromium embeds a CFF (OpenType) math font such
  as Latin Modern Math as unnamed Type3 glyphs, so the font name gives no math signal. A
  TrueType math font that names itself (Noto Sans Math) is read correctly.
- **Hyphenated compounds across lines**: `well-` / `known` keeps its hyphen (the word
  list, then the document's own spelling). A compound of technical
  words that is neither in the list nor written whole or hyphenated elsewhere in the
  document (`eigen-` / `vector`, written nowhere else) loses its hyphen.
- **A page read without its ActualText** (`actualtext_ignored`): the line list sent to the page reader
  (`page_blocks`) still holds the file's replacement words, not the printed ones.
- **A page with `/Rotate` or saved sideways**: an element made from the lines the reader cited keeps
  its box in the unrotated frame, cut to the page.

## Tests and fixtures

The tests are `tests/test_pdf_*.py`, `tests/test_page_facts.py`, `tests/test_page_types*.py` and
`tests/test_text_*.py`. The committed PDFs they read are made by scripts. Commit a new PDF
only when the tests that read it pass.

```bash
uv run python tests/fixtures/layout/make_fixtures.py      # needs `uv run playwright install chromium`
uv run python tests/fixtures/layout/latex/make_pdfs.py --tectonic PATH
```

The LaTeX PDFs are byte-identical when built again with the same Tectonic version, and must stay
under 300 KB.

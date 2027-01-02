# The file a student gets

What is in the converted HTML file and the files made from it, the rules they must keep, and where each is written. The HTML is made
by `assemble.render_html` (`pipeline/assemble.py`) from a stored result: elements, fixes and notices. No model is asked here, so the
same stored result always gives the same file. How the result is made is in [steps.md](steps.md).

The other downloads (Canvas, cartridge, Word, EPUB) are made from the finished HTML and not from the result, so a change in the HTML
reaches all of them.

## Rules the file keeps

- **One file, nothing loaded from elsewhere.** Styles are inline and pictures are `data:` addresses. There are no scripts. The file works
  offline, and opening it tells nobody anything.
- **Nothing of the document is dropped in silence.** What could not be converted stays as a picture with a note. What
  was left out is named in the notice at the top.
- **No text of the document becomes markup.** Text is escaped, MathML is rebuilt from an allowlist, and links are http, https or
  mailto only (`is_safe_href`).
- **It never claims conformance** with WCAG or a law, and says what a person has and has not checked
  (`pipeline/checked.py`, `checked_words.py`).
- **Element ids do not change** (`p3-e7`: page 3, element 7). Review decisions, links and stored crops use them.

**Raise `assemble.RENDER_VERSION` when a change alters the HTML of a stored result.** Pages made by an older version are then written
again when they are next opened, and the version is part of the key of every stored export. The pictures in
them are not prepared again: they are taken from the older file when it was made with the same settings (`figure_images._encoder`).
A change to how a picture is prepared changes that function's text too.

## Whether a file may leave

`web/output.export_state` decides for every download, in one place. With no decision open the file is ready. With one open it is a
draft: its owner gets it after a confirmation, the name ends in `-draft`, and a banner says what is open. People who can only view, zip downloads and
combined files never get a draft.

A download counts as working on the document, so it restarts the clock for deleting it.

## What is in the page

1. A link past everything to the text, then the notice "Before you read" when nobody has reviewed the file or parts of it are pictures or
   missing.
2. The title as the only `h1`, and a contents list.
3. The document.
4. "About this version": what was converted, what a person checked, and a version id such as `b9487b-12`.

| Element | Written as |
|---|---|
| Equation | MathML, with its printed number as text beside it |
| Figure | `<figure>` with alt text; a long description or data table in a `<details>` after it |
| Table | `<table>` with a caption and header cells ([tables.md](tables.md)) |
| Code | `<pre><code>` |
| Glossary | `<dl>` |
| Item not converted | its picture, a dashed border and a label in words, `data-status` and `data-reason` |
| Page not converted | a picture of the page, and the words the PDF stores for it when there are any |

Reasons for some of these:

- **The long description is outside `<figcaption>`**, because a caption is read as the figure's name and would then be read whole each time.
- **A header cell with maths has an `aria-label`**, because browsers do not take a cell's name from MathML.
- **The picture of an unconverted equation says what it can.** If the PDF has characters for it, the alt text gives them and says that is
  where they come from.
- **Alt text is never made up here.** A figure without a description says so.
- **A page read from a picture says so** and offers the original page to compare with. A typed page, which was
  compared with its own text, does not.

Wide equations, tables and code scroll in a box of their own, so the page never scrolls sideways on a phone. The box is a tab stop only when its
content is estimated to be too wide; otherwise every equation would be one. On paper there is no scrolling: equations are made
smaller, down to 70%, and a note is printed when one is still cut off. The size comes from an estimate of the equation's width, which
is within about 20% for most and depends on the maths font of the reader's device. The note does not: the browser's own layout shows it when the
equation is wider than its column. (Firefox makes the box of some equations with stretched arrows or bars too narrow; their note is missing.) Long code lines wrap on paper. A table too wide for the sheet makes Chrome print the whole
document smaller.

A figure's picture fits the column first. The `<figure>` is a tab stop named by its caption, and while it has focus the picture is at its
printed size and the figure scrolls sideways. On a narrow window a line under a large picture says so; the stylesheet draws it, so it is
not read aloud.

### Figure images

`figure_images.py` makes pictures at most 1,600 pixels wide. Photos are JPEG unless the PNG is smaller; charts and diagrams
are PNG unless the JPEG is at most half its size, because JPEG blurs thin lines and small print. The same crop always gives the same bytes.

### Decoration

A picture counts as decoration, with an empty `alt`, only when something shows it: it repeats on at least half the pages, it is a thin
rule, or a person said so (`decoration.py`). The model's opinion alone is not enough, because a student cannot find out that a picture
was hidden from them. Such a picture is written with words ("Photo, probably decoration" when there are no better ones), and the owner
gets an optional notice.

## Headings

`assemble.Outline` repairs the levels so that none is skipped. The review screen shows the level that will be written
(`would_write`), not the stored one.

### One title

The title is the first of these that exists: what the owner typed, the PDF's title if it is usable, the first heading, the file name,
a stock name (`document_title`; `DocumentTitle.source` says which). A PDF title that is generic ("Contents") or a file
name written out is not usable. The names of downloads use the same title.

### One h1

`assemble.title_plan` decides. If the first top-level heading is the title, or is the only top-level heading and the owner typed no
title, that heading is the `h1`. Otherwise the title is added as the `h1` and the headings go down under it. `<title>` is always the text
of the `h1`.

## Navigation

- **Contents list:** from three headings up, and not when the document has its own.
- **Page markers:** a line and the words "Page 12" where each page of the original starts, so a student can follow "see page 12". The number is
  the first of: the PDF's page labels, the number printed in the margin, what the page reader saw. Without one it is "PDF page 12", because the number in the file
  may differ from the printed one. A marker is never put inside a paragraph.
- **Footnotes** link to their note and back.

## Links and cross-references

- The link keeps the words of the original. If they say nothing ("click here"), the owner gets an optional notice, since only they can
  reword it.
- A printed reference ("Figure 3") becomes a link only when **exactly one** thing has that number. A wrong link is worse than none.
- Links to anything but the web, email or the document itself are written as plain text (notice `link_scheme_dropped`).
- A link never contains an equation, because the equation may be a tab stop itself; the link is split around it.

## Language

A screen reader chooses its voice by `lang`. The document's language is the first of: what the owner chose, what its text shows, the PDF's
`/Lang` if its script fits the text, English. The text comes before `/Lang` because Word writes `en-US` into files
in any language.

When the language was assumed, or no language has 60% of the letters, the owner must confirm it (`lang_assumed`, `lang_mixed`). A paragraph or list
item in another language has its own `lang`; a phrase inside a sentence does not. The tool's own words are always
marked as English.

## Marked text

What styling means to a sighted reader is put into words or elements where a screen reader would miss it:

| In the original | In the file |
|---|---|
| Bold, italic, fixed-pitch words | `<strong>`, `<em>`, `<code>` |
| Struck text | `<del>` with "deleted:" and "end deleted" for screen readers |
| A blank to fill in, a check box | words |
| A comment on the page | a paragraph "Note on the page: …"; the owner must confirm it, as it may be private |
| Text color | not kept; the owner is told (`colour_used`) |
| Files attached to the PDF | not converted; the owner is told |

### Raised and lowered text

Written as `<sup>` and `<sub>`. A note says so when their position was lost (`scripts_flattened`).

### Highlighted text

Written as `<mark>`, with "marked:" for screen readers, because most do not announce `<mark>`.

### From a Word or LaTeX source

The same elements are used. A style that covers at least 70% of a paragraph belongs to the paragraph and is not emphasis.
A picture in the middle of a sentence is placed after the paragraph, and the sentence says "(picture below)".
In a figure whose pictures stand in a LaTeX `tabular`, the pictures come first and a cell with words says "(picture above)".
A LaTeX drawing with formulas or paragraph boxes in a paragraph is written as its words, and the sentence
says "(text of a drawing below)".

## Audiences of notices

A sentence in the file is for the student or for the person checking it, and `assemble.say` chooses between the two. Instructions such as
"compare with the original" appear only in a draft. A student must never be told to check something they cannot see.

## MathML is rebuilt, never pasted

All MathML passes `safe_html.py`, whether it came from a model, a Word file, LaTeXML or a stored result. It is parsed by a safe
XML parser and written again from lists of allowed elements and attributes, with limits on depth and size. An
unknown element rejects the **whole equation**, which stays a picture: an equation with a hole in it reads as a
different equation.

## The spoken reading, and the shape screen readers get

The words on the review screen come from `speech.py` ([steps.md](steps.md), "Speech"). They are not in the file. A screen reader reads the MathML
itself, so a student can move through a fraction part by part. An `aria-label` would replace that with one flat
sentence.

### Shape for screen readers

Engines read the same formula differently depending on its markup, so `mathml_shape.normal_form` gives every equation one
shape: a function name is one `mi` (else "s i n"), a function application is marked, a degree sign is one character, and rows that are
only aligned are not a matrix. The full list is in its docstring. Applying it twice changes nothing; keep that true, as it runs both when an equation is made and when the page is written. Chemistry has
its own rules ([chemistry.md](chemistry.md), "MathML shape").

Bold letters are written as Unicode maths letters, because browsers draw no other `mathvariant` than `normal`.

`tests/test_screenreader_shape.py` checks the shape with two real engines (chemistry.md, "Hearing what a screen reader says").

## The exports

Upload the file and link to it. Do not paste it into a course page: a course system's editor removes the pictures and styles. The app's page
`/help/posting` has the steps for instructors.

Exports are stored with the document (`web/export_store.py`) and deleted with it.

A character a font has no name for is written "[unreadable character]" in the HTML, so no export should hold one. Each export
checks its own finished file for such characters and refuses to hand it over if it finds one (`output_chars.py`): that is a fault in the export.

### The Canvas export

`export_canvas.py`, `GET /jobs/{id}/download/canvas?course=<number>`. A zip with the page, its pictures as files, a README and,
with a course number, `canvas-page.html` for the page editor. Canvas needs the course number in the picture addresses. Without it, or when
the page is over Canvas's limit of 500 KB, that file is left out and the README says why. That is often
so from 20 to 40 PDF pages on; the download form and `/help/posting` say it beforehand.

Styles are written on each element, and only properties Canvas keeps. What Canvas allows is recorded in
`tests/fixtures/canvas/canvas_sanitize_allowlist.json`, made from Canvas's own source, and `tests/canvas_sanitizer.py` applies it.
It has not been tried in a live Canvas yet ([canvas-sandbox-test.md](canvas-sandbox-test.md)).

#### What Canvas still removes

- `tabindex`: a wide equation or table cannot be scrolled with the keyboard. The README says how many there are.
- `headers` on table cells: `scope`, merged cells and captions stay. The README says how many tables this affects.
- `font-weight`, `overflow-wrap` and `caption-side`, and all rules for focus, print, dark mode and narrow screens.

### The Common Cartridge export

`export_cartridge.py`, `GET /jobs/{id}/download/cartridge`. The same page as an IMS Common Cartridge 1.3 file, which most course systems
import. The tests check its structure; the official IMS validator has not been run.

### The Word export

`export_docx.py`, `GET /jobs/{id}/download.docx`, or `readablestem export docx`. Made by pandoc, which must be installed; without it there is no button and the route
answers 503.

- **Pandoc runs as a separate program and is never linked**, because it is under the GPL
  ([THIRD_PARTY_NOTICES.md](../THIRD_PARTY_NOTICES.md)).
- Words in another language than the document's say so on themselves (`_mark_languages`), since pandoc drops the language of a
  paragraph, an item or a cell. Program code does not.
- It runs without the app's keys in its environment, in a private folder, with limits on time, memory and output. At most
  two Word files are made at a time.
- It runs twice at the same time for one file: for the page, where each equation is a number, and for a file that holds each
  different formula once. Then each formula is put in its place. A PNG or JPEG picture is given to pandoc with its size and
  nothing drawn, and the Word file gets the page's own picture.
- Afterwards the equations in the Word file are counted. One Word cannot hold is written in words with a sentence that says so.
  If the count still differs, or a formula is not there as often as in the page, there is no file (`DocxExportError`), rather
  than one with a missing or a wrong equation.
- A table whose caption has a formula is named in words, as on the page (`_name_tables`). Pandoc writes the formula there as TeX.
- A table's columns are as wide as their longest words, then as their text (`_fit_columns`). LibreOffice keeps
  the widths of the file, and so does Word where a cell holds several blocks (pandoc writes such a table as fixed); equal ones
  broke words and numbers in two. A table in a list is narrower by the list's indent. A table whose words are wider than the page
  still breaks some, in its widest columns first.

### The EPUB export

`export_epub.py`, `GET /jobs/{id}/download.epub`, or `readablestem export epub`. EPUB 3 with real MathML and a maths font. Long documents
are cut into files at headings. Colors, fonts and columns are left to the reading app.

- The accessibility metadata claims something only when it is true of every item, and never claims conformance to a standard.
- Our `intent` attribute is removed, because the EPUB checker rejects it.
- `.github/workflows/epub.yml` checks samples with EPUBCheck and Ace.

## Combining the parts of a long source

A source over `MAX_PAGES_PER_JOB` is converted in parts. `GET /jobs/{id}/combine` joins the finished ones (`web/combine.py` chooses
them, `pipeline/combine.py` joins).

- Only the owner's own parts are used, finished, not past their deletion date and with no decision open; at least two.
- Where parts overlap, the newest wins. Pages no part holds are named in the notice at the top.
- Ids and page numbers are rewritten to those of the source, and references are linked again, so "Figure 3" can point
  into another part.
- The language is that of most parts. A part in another language is marked with it.
- If a part changes or is deleted while the file is made, nothing is sent.
- HTML, Word and EPUB only. The joined HTML is kept on the first part, whichever type was asked for, and Word and EPUB are made from
  it, so the pages are drawn once for all three. A file over `export_store.MAX_BYTES` is not kept and is made again each time.
- A kept file is found by the versions on the rows of its parts, not by their results. So whatever writes a result must move one
  of them (`output.moves`, or `html_stale` and `html_version` for a file made again).
- Its pictures are taken from the files of the parts (`figure_images.take_back`), where they were already prepared.
- The joined files are deleted when any of the parts is.

## Checks

`html_checks.static_checks` runs on every file that is made: language, title, headings, alt text, ids, link targets, table headers, that nothing is loaded from elsewhere, and
others listed in its docstring. A failure is recorded with the result. `axe_checks` runs the axe-core rules in a browser
where Playwright is installed (`--axe`).

When you change the output:

- run the tests of what you touched: `tests/test_assemble_*.py`, `tests/test_export_*.py`, and `tests/test_student_file_browsers.py` (needs browsers);
- open a file at 320 px wide, in dark mode and in print preview, since the styles are written for each (`student_sheet.py`);
- raise `RENDER_VERSION`.

## From the command line

```bash
uv run readablestem convert notes.pdf --max-usd 1.00    # with the real models
uv run readablestem convert notes.pdf --fake            # no model, placeholder text
```

`--pages`, `--report` and `--axe` are the options used most; `--help` has all. The file is named `-draft` while a decision is open. Model answers
are kept for 7 days in `~/.cache/readablestem/answers` (under `$XDG_CACHE_HOME` when it is set), readable by you only, so a second run
asks only what is new; `--fresh` asks everything again. **They and the
`--report` file hold text of the document.** The first Ctrl+C waits for answers already paid for.

## Engineering limits

The public page `web/templates/limits.html` says these in plain words. Change both together.

- An equation wider than the screen scrolls in its own box; it is not broken over lines.
- A table that could not be read stays a picture. One without ruled lines may come out as text.
- Links over pictures or in captions of a PDF are not kept, nor are text colors.
- Struck text inside tables and equations is not marked, nor a blank inside an equation.
- Finding the language needs about 100 letters; with fewer the owner is asked. Only whole paragraphs or list items get
  a language of their own.
- On paper, a folded description prints open only in browsers that support it (Chromium 131 and later); elsewhere it must be
  opened first, and its summary says so.
- An item that needs review looks like any other in a draft.

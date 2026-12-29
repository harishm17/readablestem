# The output HTML

What `pipeline/assemble.py` writes for one PDF, why it looks that way, and which checks run
on it. The pipeline that feeds it is in docs/steps.md.

## One self-contained file

```html
<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="generator" content="ReadableSTEM, pipeline 0.5.43">
<meta name="readablestem-render" content="6">   (assemble.RENDER_VERSION: an older page is made again)
<meta name="readablestem-version" content="b9487b-12">   (the version id, only when the caller gives one)
<meta name="dcterms.modified" content="2026-11-10">      (the day of the last change, UTC)
<title>Speed and Velocity</title>
<style>/* ~25 lines, see "Styling" */</style>
</head>
<body>
<a class="skip-link readablestem" href="#main-content">Skip to main content</a>   (to the h1)
<main>
  <p class="notice readablestem" role="note">...</p>   (only when a notice is given)
  <h1 id="main-content" tabindex="-1">...</h1>
  <nav class="toc" aria-label="Contents"><details>...</details></nav>   (3 or more headings, see "Navigation")
  ... the document, in reading order ...
  <section id="about-conversion" ...>About this version (the note for students)</section>
</main>
</body>
</html>
```

There are no scripts and nothing is loaded from elsewhere: images are `data:` URIs and the
stylesheet is inline. The file opens offline, can be uploaded to a course or emailed,
and opening it never sends a request anywhere. `html_checks.static_checks` fails the
`external_resource` rule if that ever changes. It must not be pasted into an LMS page
(see "Posting it in a course").

- `lang` is `DocumentResult.lang`: the language chosen at upload, else the language of the
  text, else the PDF's `/Lang` when the text is too short to say, else `en` (see
  "Language"). Anything that is not a language tag falls back to `en`, so a crafted PDF
  cannot inject attributes.
- Links (`<a href>`, see "Links and cross-references") load nothing: following one is
  the reader's choice, and opening the file still sends no request.
- `<title>` is the text of the page's one `<h1>` (see "One h1"): the first top-level
  heading when it is the title, or the title itself, else the first heading, else the file
  name, else "Converted document" (see "One title", `assemble.document_title`).
- Every element keeps its pipeline id (`id="p3-e7"`), so a report or the review screen can
  link to `#p3-e7`. An id is used once even if layout produced a duplicate.
- If two fixes name the same element, the first one wins, as in `DocumentResult.fix_for`.
- An optional plain-text `notice` opens `<main>` as a labeled, outlined note ("Note:
  ..."). The CLI uses it for `--fake` runs, whose answers are placeholders: the file has
  to say so before any content, because the CLI has no review step.

## Posting it in a course

The file is meant to be uploaded as a file and linked, not pasted into a page (for Canvas
pages there is a separate export, below). Pasting
breaks it: Canvas's sanitizer keeps only http, https and relative image sources, so every
`data:` image (every figure and every equation kept as an image) is dropped, and it
removes the `<style>` block, `<main>` and `tabindex`, so the hidden "Equation" labels
show, printed list markers double ("1. (a)") and wide equations lose their scroll box
(read from Canvas's sanitizer allowlist, FEATURE-REVIEW "Beta 5"; not yet tried in a live
course). Pipeline 0.4.0 output loses more: the `headers` attribute (allowed on neither `td` nor `th`), so
an irregular table's header associations go, and the tab stops of wide tables' and
chart data tables' scroll boxes (`tabindex`); `details`, `summary`, `caption`,
`colgroup` and `math` survive. Moodle's HTML purifier drops `data:` images and MathML. The app's help page
`/help/posting` (`web/templates/help_posting.html`) gives the steps for Canvas (upload to
Files, link it where the PDF was, check it in Student View), says to make the HTML the
main version, with the PDF kept only as a labeled print copy (28 CFR 35.202 and the
Justice Department's fact sheet on the rule), and that it is guidance, not legal advice. The job
page links to it under the download link. The steps are stated as not yet tried in a live
Canvas course; once they have been (Canvas Lite, then UTD), update both pages and the Canvas
export's.

### The Canvas export (`pipeline/export_canvas.py`)

The paragraph above is about the file as written. For Canvas there is a second form of the
same document, made from the finished HTML alone (no pipeline step changes, and the
default file is byte for byte as before; the golden tests cover that). The job page's
Canvas zip (`GET /jobs/{id}/download/canvas`, listed for the owner; optional
`?course=<digits>`) returns a zip:

| File | What it is |
|---|---|
| `index.html` | The whole document with no `<style>` block. Each rule of the stylesheet is written into `style` attributes (selectors by tag, class, attribute, descendant and child, in cascade order), keeping only properties Canvas keeps. Every `data:` image is `images/image-NN.png` (or `.jpg`; one file per distinct picture). `tabindex` and `headers` stay, because a file is not sanitized. |
| `images/` | The pictures, as files. |
| `canvas-page.html` | Only with a course number. The same content as a fragment: no `<html>`, `<head>`, `<title>`, `<main>`, inside `<div lang>`; no `tabindex` and `headers` (Canvas removes them, so the file says what survives); rules for bare `p`, `h1`-`h6`, `ul`, `ol`, `li` left to Canvas's own styles; headings one level down (Canvas shows the page title as the top heading) unless the document has an `h6`; pictures at `/courses/<number>/file_contents/course%20files/<folder>/images/image-NN.png`. Not offered when it would exceed a Page's 500 KB body limit. |
| `README.txt` | First the page's statement of what was converted and reviewed (its `readablestem-summary`), then plain steps for the instructor, with the folder name and course number filled in, and only the "what Canvas still changes" notes that apply to this document. |

The folder name is `<ascii title>-<first 6 characters of the job id>` (`folder_name`). The
instructor makes that folder in Files, uploads the zip into it and expands it, so the
pictures sit where `canvas-page.html` says. Canvas resolves
`/courses/<id>/file_contents/<path>` through the folder tree
(`config/routes.rb`, `Folder.find_attachment_in_context_with_path`), so the address does
not depend on the file's id. Whether the pictures of an uploaded `.html` file load in
Canvas from relative addresses is not settled by Canvas's code, so the README does not
promise it and offers the Page as the route.

What Canvas decides is read from its source, not memory: the allowlist of
`gems/canvas_sanitize/lib/canvas_sanitize/canvas_sanitize.rb` in instructure/canvas-lms at
commit `c4912103269a6afa9e6957460b6d2bc6a1d8605f` (blob `1c70bcfb`, last changed
2026-03-19; unchanged on master `1c9f0bb8` on 2026-10-14), with the `sanitize` gem 7.0.0 default for what
happens to a removed element (`script`, `style`, `svg` go with their contents; `main`,
`html`, `head` and `body` are dropped and their text stays; a `<title>`'s text would show
in the page). `tests/fixtures/canvas/extract_allowlist.py` writes it to
`canvas_sanitize_allowlist.json` (elements, attributes by element, protocols, CSS
properties), and `tests/canvas_sanitizer.py` applies it. `tests/test_export_canvas.py`
runs the export of the demo result, the golden files and the LaTeX fixtures (every content
feature on) through it and asserts that the paste page loses nothing (sanitizing it changes
no byte) and that every picture keeps its alt text and an address Canvas keeps, every
equation its MathML, and headings, tables (caption, `th`, `scope`, spans), links, ids,
language and text are as in the source.

The equations carry a math font stack in the Canvas versions (T3-8,
`math_font.MATH_FONT_STACK`, shared with the student file's stylesheet): `font-family` on each `<math>`, written as a `style`
attribute like every other carried rule. Canvas keeps `font-family` (it is in its list) but
has no style block and no `@font-face`, so the stack can only name fonts the reader's
computer has; native MathML in Chrome, Edge, Firefox and Safari needs a font with an
OpenType MATH table, and the stack lists the families that have one, with the browser's own
`math` family last. The student file's stylesheet names the same stack on `math` (WS21.4), so
it helps a device that has one of those fonts and changes nothing on one with none: the file is
one HTML file and `/view` allows no font file (`web.security.VIEW_CSP`), so the font itself is
only in the EPUB. If Canvas draws the equations with its
MathJax instead, the stack is not used; `docs/canvas-sandbox-test.md` has the step that
shows which happens.

### The Common Cartridge export (`pipeline/export_cartridge.py`, T3-8)

The job page also offers a Common Cartridge (`.imscc`,
`GET /jobs/{id}/download/cartridge`, listed for the owner): an IMS Common Cartridge 1.3 package that
Canvas, Blackboard, Moodle and D2L import. It wraps the Canvas export's `index.html` and
pictures; nothing in the text, MathML, alt text, headings, tables or links is changed.

| File | What it is |
|---|---|
| `imsmanifest.xml` | Metadata (schema `IMS Common Cartridge`, version `1.3.0`, the document's title and language), one organization (a rooted hierarchy: an empty root item holding one item, titled as the document, that points at the page), and one resource of type `webcontent` listing the page and its pictures |
| `web_resources/<folder>/index.html` | The Canvas version's page (styles written into the page, the math font stack, pictures as relative files) |
| `web_resources/<folder>/images/image-NN.png` | The pictures |

The folder is the same `<ascii title>-<first 6 characters of the job id>` as the Canvas zip,
so two documents imported into one course do not overwrite each other. The same document
gives the same bytes. `tests/_cartridge_check.py` checks a package against the rules of the CC 1.3
profile that apply to this content (the list is in its docstring: root element and namespace,
schema and version, a titled LOM record, one rooted-hierarchy organization, items that point
at resources, `webcontent` resources whose `href` is one of their files, every listed file
present and every file listed, relative paths with plain characters, unique XML IDs), and
`tests/test_export_cartridge.py` runs it on every document the Canvas export is tested on and
breaks each rule once to show it is noticed. It is **not** the IMS validator: the official
XML schemas are not in this repository and nothing here fetches them. Whether a particular
LMS brings the page in as a file, a page or a module item is not settled by the format; the
sandbox steps in `docs/canvas-sandbox-test.md` record what Canvas does.

What Canvas still removes, and why that is accepted:

- `tabindex` (not allowed on any element): the sideways-scroll boxes of wide tables and
  equations cannot be focused by `tabindex` in a pasted page. Chrome and Firefox make a
  scroll container reachable by keyboard when it has nothing focusable inside; Safari may
  not. The README names the count of such boxes. `index.html` keeps the attribute.
- `headers` on `td`/`th` (not allowed): an irregular table loses its explicit cell to
  header links in a pasted page; `scope`, `colspan`, `rowspan` and `caption` stay. The
  README names the count of such tables. `index.html` keeps it.
- `font-weight`, `overflow-wrap` and `caption-side` (not in Canvas's CSS list; the browser matrix test finds the one visible effect, a long unbroken web address in the source note running past a 375 px screen in the standalone `index.html`): bold on the
  "Not converted." label, table captions and figure-description summaries shows in normal
  weight, and a very long unbroken string may not wrap. The label's text and the border
  still carry the meaning ("never by color alone").
- `:focus-visible`, `@media print`, the dark-scheme block and the narrow-screen margin of
  the about section: Canvas has its own focus rings, colors and layout.
- `.visually-hidden` uses `clip: rect(0,0,0,0)` instead of `clip-path` (not allowed), plus
  Canvas's own `screenreader-only` class, so the hidden "Equation" labels stay hidden.
- MathML is kept (all presentation elements the pipeline writes are on the list); the
  width of a space, an attribute Canvas removes, goes into its `style`. Canvas
  draws it with its own MathJax when the page has equations (`enhance-user-content/mathml.js`);
  that happens in the browser and is not tested here.
- Not tested against a live Canvas, UT Dallas's included; the zip's README, the job page and the offices
  page say so.

### The Word export (`pipeline/export_docx.py`)

A fourth form of the same document, made from the finished HTML alone (no pipeline step
changes): a `.docx` with native equations. `readablestem export docx FILE.html OUT.docx
[--title T]` writes it, and the job page's Word download
(`GET /jobs/{id}/download.docx`) serves it. Nothing is read but the file: no model, no network.
How many equations the file has as words is kept with it (`export_store.NOTE_KIND`) and said on
the job page beside the download, from the second visit after the file was first made.

[pandoc](https://pandoc.org) does the conversion (`-f html -t docx`): it reads the MathML and
writes Office Math (OMML), so an equation is an editable Word equation that Word's own
navigation and a screen reader with Word can read, not a picture. It is GPL-2.0-or-later and
is run as a separate program, never linked (THIRD_PARTY_NOTICES.md). The Docker image installs
it from the distribution (about 200 MB on disk; the Ubuntu 3.7 package's installed size is
201,810 kB, so read the real figure from the first Railway build). The tests pass with pandoc
3.1.3 (Ubuntu 24.04's own package), 3.1.11.1 (Debian trixie, the image, and the version CI installs from pandoc's release, `.github/actions/pandoc`) and 3.7. Without pandoc on `PATH` there is no Word download: the route is a 503 and the
job page lists no Word file. The pure-Python alternative was not taken: the Office MathML-to-OMML
stylesheet (`MML2OMML.XSL`) ships with Office and is not redistributable, and a converter of
our own would be a second MathML reader to keep right.

- **Before pandoc.** The same sanitiser as the EPUB (`export_epub._sanitise`): scripts, frames,
  forms, remote pictures (they become their alt text), `javascript:` links and event handlers
  go, so pandoc is given only a document that names nothing outside itself. (Pandoc's own
  `--sandbox` cannot be used: the distribution build reads its default styles from disk.) A
  figure's long description (`<details class="figure-description">`) becomes its summary line
  in bold and its paragraphs, after the figure; the Contents `<details>` the same way, so its
  summary is a bold "Contents" line above the list. `<main>` is unwrapped, so a draft's banner,
  the first thing inside it, is in the file; the Contents and the note "About this version" are
  inside `<main>`. A WebP picture is written as a PNG. The page's language and title are
  passed on. Every id an in-page link names is put where pandoc writes a Word bookmark:
  pandoc keeps an id on a heading, `div`, `span`, `section`, `table`, `pre`, list item and
  picture and drops it on a paragraph, a list, a row or a cell, so there the id moves to an
  empty `<span>` at the element's start (F-514). A figure's id is a bookmark only from pandoc
  3.2 on (production and CI run 3.1.11.1), so the filter wraps the figure in a div that
  has the id, the same in every version (F-581). A footnote's mark (`doc-noteref`)
  is renamed so pandoc's reader does not turn it into an empty note. A page marker
  (`div.pagebreak`) is its words, "Page 137", in a paragraph of the style "Page Marker": the
  number a class cites is not Word's own page number. In a list item or a cell it is
  "[Page 137]" before the first words, since a paragraph there would take the item's number.
- **In pandoc**, one Lua filter (`pipeline/data/export_docx.lua`, `--lua-filter`): the skip link is
  left out (a Word document has its own navigation), and a figure with no picture is written as
  paragraphs (pandoc would make it a one-cell table). The same filter tries every
  equation once, all together in a test file written by the writer that makes the real one: an
  equation pandoc cannot write as an Office equation (a MathML shape its TeX step refuses
  leaves raw TeX in the text, as `<mi mathvariant="bold">"</mi>` does, or nothing, as an
  empty `<math>` does) is written, in the "Not Converted" character style, as its reading and
  "This equation could not be written as a Word equation; it is complete on the web page."
  The other equations are unchanged and the file is made (F-502). The filter also writes each
  footnote as a real Word footnote: the note's words go to its mark, and the page's block and its
  "Back to the text" link are not written (F-566; a second mark for one note is its text, no
  link).
- **The child.** Its own process group, an environment of `PATH`, `LANG` and the like only
  (`core.childenv`: no keys, no database URL), a private temporary directory removed
  afterwards, 90 s of CPU, a file-size cap, 256 open files, a 2 GB heap (`+RTS -M2g`), and 60 s
  on the clock, after which the group is killed. A failure is an error with a category code
  (`unavailable`, `failed`, `timeout`, `equations`, `invalid`) and no document text. The web
  route lets two run at once.
- **After pandoc**, in `word/document.xml`, whatever the pandoc version:
  - every picture's alt text is also written on the picture itself (pandoc writes the
    picture's address there, which a screen reader would read out);
  - a picture the page writes with an empty alt (decoration, WS6.4) is marked as decorative
    the way Word does it, `adec:decorative val="1"` in the extension list of its `wp:docPr`
    (`_mark_decorative`), so Word's accessibility checker does not ask for alt text for it
    and a screen reader leaves it out;
  - a table whose first row is a header gets `w:tblHeader`, so it repeats on each page and is
    read as a header;
  - pandoc's title paragraph is dropped when the first heading says the same thing (the
    title stays in the document properties);
  - an in-page link whose bookmark is not in the file (an id the page does not have) is written as its words, not as a link that
    leads nowhere, and counted (`DocxExport.links_unlinked`, printed by the CLI);
  - a list that keeps its printed markers (`printed-markers`, "(A)", "3)") points at a copy of
    its numbering whose levels write nothing (`none`), so Word neither shows nor reads "1."
    before "(A)"; it stays a Word list with its indent. The list is found by a bookmark put in
    its first item's marker before pandoc runs, and the bookmark is taken out after.
- **What the file has.** Headings as Heading 1 to 6; lists as Word lists; links as hyperlinks
  (inside the document by bookmark); a quotation as "Block Text" and an aside as "Sidebar"
  (WS16.3); tables with their caption; alt text on each picture; the
  document language and title; equations as `m:oMath`, or, where one could not be written, its
  words (above; `DocxExport.not_word` lists their element ids, `readablestem export docx`
  prints them, the route logs the count). The export fails (`equations`) rather than hand over
  a file with fewer equations than the HTML has `<math>` and no words in place of the missing
  ones, or one where an equation Word cannot hold has a reading too long to write (over 400
  characters: only the sentence would be in the file). A stored document picks this up the next time it is downloaded: the file is made on
  request from the stored page.
- **What it does not have.** The page's stylesheet (the styles are pandoc's own), the colors
  of the flagged boxes (their words and each image's alt text stay), inline SVG, remote
  pictures, and any conformance claim: the tool assists, and nobody has checked how the file
  reads in Word with a screen reader. The review record says so.
- **In "Download all" and "Combine parts".** `?format=docx` on `/app/download`,
  `/courses/{id}/download` and `/jobs/{id}/combine` gives a zip of Word files (or the joined
  file as Word), with the single download's rules (`routes.exports.make_file`: the same two
  pandoc turns, the same errors). Each document in a Word zip is a pandoc run, so a Word zip
  holds at most 10 documents (`web.bundle.MAX_DOCUMENTS_BY_FORMAT`; the rest are named in
  `contents.txt` as not included, and not made); a document that cannot be made is left out and
  counted there too, and if none can be made the page says so. The default stays the HTML
  files, the file to post. Each document counts as downloaded as `docx`.
- **Tests** (`tests/test_export_docx.py`): the demo, the golden documents and the LaTeX
  conversions opened with python-docx (as many `m:oMath` as `<math>`, heading styles in the
  HTML's order, alt text on every picture and never an address, the language, the title);
  a page with every feature; a remote address never opened; a fake `pandoc` for the timeout,
  failure, missing-equation and secret-free environment cases; and LibreOffice opening the
  file when it is installed. They skip, saying why, without pandoc (CI installs 3.1.11.1, `.github/actions/pandoc`).

### The EPUB export (`pipeline/export_epub.py`)

A third form of the same document, made from the finished HTML alone like the two above
(no pipeline step changes). `readablestem export epub FILE.html OUT.epub [--title T]` writes an
EPUB 3; the job page's EPUB download (`GET /jobs/{id}/download.epub`) serves the same file. "Download all" (`?format=epub` on `/app/download` and
`/courses/{id}/download`) and "Combine parts" (`?format=epub`) give a zip of EPUB files and the
joined file as an EPUB, up to the HTML zip's 25 documents; a document with a picture the EPUB
cannot hold is left out of the zip and counted in `contents.txt`. Nothing is read but the file:
no network, no model.

| File | What it is |
|---|---|
| `EPUB/content.xhtml` | The document as XHTML (a long one continues in `chapter-NN.xhtml` files, below). Text, headings, lists, tables, ids, links and alt text are not changed. The page's stylesheet goes in as the book's own sheet (below). The one MathML change: `intent` on `<math>` (chemistry, docs/chemistry.md) is dropped, because EPUB 3 validation refuses it (RSC-005). Scripts are not carried. |
| `EPUB/nav.xhtml` | `toc` from the headings, nested by level (a document with no headings gets one entry for the start); a `page-list` from `role="doc-pagebreak"` markers when the document has them, and `landmarks` (the start of the text at the first heading; the contents file is not in the reading order, so it is not a landmark); both are hidden in the book and used by reading systems. |
| `EPUB/fonts/latinmodern-math-1.959.woff2` | The math font, in a book that has math, with `GUST-FONT-LICENSE.txt` and `MANIFEST-Latin-Modern-Math.txt` beside it (the license allows an unmodified copy; `THIRD_PARTY_NOTICES.md`). The stylesheet asks for an installed copy first (`pipeline/math_font.py`). |
| `EPUB/images/image-NN.png` | Each `data:` image as a file (one per distinct picture), `alt` kept on the `<img>`. |
| `EPUB/package.opf` | Title, language, a UUID made from the document, `dcterms:modified`, accessibility metadata, manifest, spine. |

- **MathML stays native.** Each `<math>` gets the MathML namespace and the content document is
  listed with `properties="mathml"`. Equations kept as pictures stay pictures with their alt
  text, as in the HTML.
- **What is carried, exactly.** The book fetches nothing and runs nothing.
  - Dropped with their contents: `<script>`, `<iframe>`, `<frame>`, `<object>`, `<embed>`,
    `<applet>`, `<audio>`, `<video>`, `<source>`, `<track>`, `<canvas>`, `<noscript>`, `<link>`,
    `<base>`, `<meta>` (so `http-equiv` too) and event-handler attributes (`on...`).
  - Forms are unwrapped: their words stay, `<input>`, `<button>`, `<select>`, `<textarea>`
    go, so nothing can be submitted.
  - Links: on `<a>`, `#` links, `http(s):` and `mailto:` are kept; any other `href` (the demo
    page's "Back to ReadableSTEM" is `/`; `javascript:`, `data:`, relative files) is written
    without its address and the words stay. Other address attributes (`src`, `srcset`,
    `action`, `formaction`, `poster`, `data`, `xlink:href`) are kept only as `#` references
    to the same file.
  - Pictures: only a `data:` image (PNG, JPEG, GIF or WebP, valid base64) becomes a file. An
    `<img>` that points anywhere else (remote, protocol-relative, relative) is replaced by its
    alt text as plain text, or removed when it has none. A `data:` image of another type
    (SVG, for example) or with invalid base64 stops the export: the command prints
    `cannot write an EPUB: ...` and exits 2, and no file is written.
  - Styles: `@import` and any declaration with `url(...)` are removed, in the stylesheet and
    in `style` attributes. The rest of the page's stylesheet stays.
- **ARIA and DPUB.** Roles stay; `doc-pagebreak`, `doc-noteref`, `doc-footnote` and
  `doc-backlink` also get the matching `epub:type`. The contents `nav` has `role="doc-toc"`.
- **Metadata is written from what is in the document.** A feature is claimed only when every
  item it applies to has it: `tableOfContents` and `structuralNavigation` only when the
  document has headings (a document with none gets a one-entry contents list, because the
  format needs one, and neither feature); `MathML` when there is a `<math>`; `alternativeText` only when every picture has
  non-empty alt text or is decoration (inside `class="decorative"`, written only with evidence,
  see "Decoration"); `longDescription` only when every `<figure>` has a figure description
  (a `<details class="figure-description">` inside it or right after it); `pageNavigation`
  when there is a page list. Also `schema:accessMode` (textual, and visual when there are
  pictures). The `accessibilitySummary` is the page's statement (`readablestem-summary` in
  its head: how many equations are MathML, how much a person reviewed, what is a picture or
  left out; a draft's page adds "Check it before students use it.", the student file does not);
  a page without it (made before it existed) gets "This file does not record what was
  converted or reviewed." `accessModeSufficient` is
  always written: `textual` only when the page says the text alone is enough and no item is
  flagged, else `textual,visual`. `accessibilityHazard` is `none` (no script, audio or video
  is written), and `unknown` only when a picture is a GIF or WebP file, which can move. A page
  list also adds `dc:source` ("Source PDF", `source-of` pagination).
- **No claim of conformance.** The package has no `dcterms:conformsTo` and the summary says the
  tool assists with accessibility. The tests run EPUBCheck 5.4 (no errors or warnings) and
  DAISY Ace (no serious or critical violation) on the golden documents, the demo, the LaTeX
  conversions and a synthetic page with page markers, when both are installed
  (`.github/workflows/epub.yml` installs them in CI, Ace from the lockfile in `.github/ace`,
  and fails if they are missing). That shows
  those two programs found nothing on those documents; it does not show a reading system reads
  the file well. The page list is built from `role="doc-pagebreak"` markers; a file
  without them has none.
- **The book's own sheet** (`student_sheet.epub`). The page's colors, font family, base
  size and column (the rules of `body`, `html` and `:root`, and `max-width`, `margin` and
  `padding` on `main`) are left to the reading system, so its dark, sepia or large-text theme
  and its margins apply instead of being fought. No rule keeps a `color` or `background`, and
  the `prefers-color-scheme` and print blocks are not carried. The components keep their shape
  (borders, spacing, wrapping). A book with pictures frames each in the text's own color
  (`outline: currentColor`), so a picture shows on any theme.
- **Chapters.** A document of at most 100,000 characters of XHTML is one file. A longer one is
  cut inside `<main>` before a top-level `h1` or `h2` once the file so far is 40,000 characters
  long (`content.xhtml`, `chapter-02.xhtml`, ...). Each file has its own `<main>`; the skip link
  is in the first and the footer in the last. A link to a place in another file names that file
  (`chapter-02.xhtml#p3-e4`), and the contents, page list, landmarks, manifest and spine list
  every file. A document with no top-level heading to cut at stays one file.

## How each element is written

| Element | Converted | Not converted (ABSTAINED, FAILED, REJECTED, no fix) |
|---|---|---|
| Heading | `<h1>`-`<h6>` from the heading fix (with an `id`, and an entry in the contents list, see "Navigation") | `<p>` with the original text; a bold line a reviewer rejected ("Make them bold text") is `<p><strong>`, bold as in the PDF |
| Paragraph | `<p>`, inline equations placed at their markers; a line end the page keeps (a poem, an address: a `break` run, docs/layout.md "Kept line ends") is `<br>` | (no fix) |
| List item | `<li>` in a `<ul>`/`<ol>`, inline equations placed at their markers (see "Lists") | (no fix) |
| Inline equation | `<math display="inline">` inside the paragraph or list item (a wide one in a `<span class="equation-scroll">`, see "Wide equations") | the crop inline, outlined, with "(equation not converted)" |
| Block equation | `<div class="equation"><math display="block">`, then its number if it has one | `<div class="flagged">`: the crop, its number, a note |
| Program code (T2-16), algorithm steps (WS2.6) | `<pre><code>` with the lines and indentation as printed, no highlighting (an algorithm's inline equations are written as math inside the `<code>`; in the Word file such a block is lines of a paragraph, its indentation no-break spaces); a block with a line over 24 characters (it first scrolls at 30 at 320 px, at 25 with WCAG text spacing) is `tabindex="0" role="group" aria-label="Program code"` so it can be scrolled by keyboard | (no fix) |
| Glossary entries (T2-16) | consecutive entries as one `<dl>`: the term in `<dt><strong>`, the definition in `<dd>` (see docs/layout.md "Glossary entries") | (no fix) |
| Contents page (T2-17) | a list (`<ul>`, nested by indent) of the entries' titles, each a link to the heading it names when there is one; no dot leaders, no page numbers | (no fix) |
| Figure | `<figure><img alt="..."><figcaption>`, then `<details class="figure-description">` when it has a long description or a data table (see "Long descriptions and chart data") | `<div class="flagged">`: the figure with alt "Figure not described", plus a note; also a figure called decorative that waits for a decision (`data-reason="decoration_unproven"`, see "Decoration") |
| Page kept as an image (pipeline 0.4.0: handwritten, scanned, nothing readable) and handwriting on a typed page | (never converted) | `<div class="flagged" data-reason="handwritten_page">` (or `scanned_page`, `unread_page`, `page_read_failed`, `handwriting_on_page`; `page_not_rendered`, a page that could not be drawn at all, has no image: "The original image is not available.", the label "Not converted." and "This page could not be shown."): the page image with alt "Page 2: handwritten notes, not converted to text." ("Page 5: a scanned page, ...", "Page 3: not converted to text."; for `handwriting_on_page`, "Part of page 3, shown as a picture, not converted to text.", the label "Shown as a picture, not converted to text."; its label alone says it, with no further reason), the label "Not converted." and a short reason: "A page of handwritten notes." (the explanation is once, in the notice at the top: see "Flagged items"). When text was read from an `unread_page` too, that text opens with `<p class="notice flag-note unread-parts-note" role="note">`: "Not converted. Parts of this page could not be read and are missing from the text below. The page is shown as a picture after it.", the last sentence a link to the picture (F-451: an equation drawn with lines leaves a hole in its sentence); a hole in that text fails the `html.sentence_holes` check |
| Page read from an image (`FEATURE_IMAGE_PAGES`, ADR 0007) | at the start of the page, `<div class="image-page-note" role="note">` with the notice and `<details><summary>Show the original page 2</summary><img alt="Original of page 2, shown for checking the converted text."></details>`, then the page's blocks as ordinary elements (see "Pages converted from an image") | a prose block the instructor keeps as the picture: `<div class="flagged" data-reason="image_page_text">`; an equation or table whose reading could not be used: the usual flagged equation or table |
| Decorative figure (with evidence, see "Decoration") | `<div class="decorative"><img alt="">` (a `<figure class="decorative">` if it has a caption) | |
| Table (pipeline 0.4.0) | `<div class="table-scroll" role="group" tabindex="0">` around a `<table>` (see "Tables"); a grid that is not a table of data is its text in reading order: a grid of terms as a `<ul>` (layout), one the model calls not data as a `<dl>`, `<ul>` or paragraphs in a `<div id>` | `<div class="flagged">`: the image of the table with alt "Table not converted", its caption, a note (`data-reason="table_not_rebuilt"` while rebuilding tables is off) |

A trimmed excerpt of `tests/fixtures/assemble/sample_document.json` after assembly:

```html
<h1 id="p1-e0">2.2 Speed and Velocity</h1>
<p id="p1-e1">Average speed is distance over time, <math display="inline" id="p1-e2">
  <mrow><mi>v</mi><mo>=</mo><mfrac>...</mfrac></mrow></math>, where
  <span class="flagged-inline" id="p1-e3" data-status="abstained" data-reason="low_confidence">
    <img src="data:image/png;base64,..." alt="Equation not converted" width="16" height="16">
    <span class="flag-label readablestem" aria-hidden="true">(equation not converted)</span></span>
  is the distance travelled.</p>
<div class="equation" id="p1-e4"><math display="block">...</math></div>
<div class="flagged" id="p1-e5" data-status="failed" data-reason="budget_job_usd">
  <img src="data:image/png;base64,..." alt="Equation not converted" width="213" height="53">
  <p class="flag-note readablestem" role="note"><span class="flag-label" aria-hidden="true">Not converted.</span>
  Shown as an image of the original.</p></div>
<figure id="p1-e6"><img src="data:image/png;base64,..." alt="Line graph of position against
  time: a straight line rising from the origin." width="437" height="267">
  <figcaption>Figure 2.5 Position against time for a cart moving at constant velocity.</figcaption></figure>
```

A picture that was not converted is told once to a screen reader: when its alt text says "not
converted" (or "not described"), the label beside it ("Not converted.", a figure's "No
description.") carries `aria-hidden="true"` and stays for the eye, as the label of an inline
equation does. The note's own sentence and the link to the instructor are read. When the alt text
gives the PDF's characters ("v = d / t, as written in the PDF") or a description a person wrote,
it does not say the part was not converted, so the label is read. Without a picture
(the original's text, or none) the label has no alt text to repeat it, so it is read. The checker's
"Needs a description." is an instruction, so it is always read. Listen and EPUB skip the hidden
label; Word, which does not read `aria-hidden`, shows and reads both (`assemble._alt_says_label`).

## Navigation (skip link, contents list, page markers, footnotes)

`pipeline/navigation.py` writes the markup; the assembler decides where it goes. All of it
is the tool's own words, so it carries `AUTHORED_CLASS` (the wording check reads it, and a
document in another language marks it `lang="en"`).

- **Skip link.** The first thing in `<body>`: `<a class="skip-link" href="#main-content">`
  "Skip to main content" (WCAG 2.4.1). It is hidden until focused (`.skip-link:not(:focus)`)
  and jumps to the page's one `<h1>` (F-116), or to the "Before you read" notice above it
  when the page has one (`href="#checked-notice"`), so that following the link never passes
  over the statement that parts are pictures or that nobody reviewed the page. The target
  carries `tabindex="-1"`: that makes it focusable by following the link, so focus moves
  there with the link (in some browsers a link to an element that cannot take focus only
  scrolls; not tested with a named screen reader, see `docs/device-checks.md`), without
  making it a tab stop. A title the assembler
  adds has the id `main-content`; a heading that is the title keeps its own id, and the link
  points to it. Canvas removes `tabindex` from a pasted page, one more reason the paste
  version has no skip link (it drops the id `main-content` too). The skip link is the first
  tab stop of the file, so a test that tabs through a file presses Tab once more.
- **Contents list.** `<nav class="toc" aria-label="Contents">` right after the `<h1>`, inside
  `<main>`: a `<details class="toc-details">` whose summary is "Contents" and whose body is a
  nested `<ul>` of links to the headings, made from the outline as written (after the
  repair above), when there are at least 3 headings (`MIN_TOC_HEADINGS`). The title itself is
  not an entry (it stands right above the list). The title comes
  first, so on a 390 px screen it is on the first screen and a long list is one closed line
  below it (it was above the title, 1,245 px of it for 30 entries). The `<details>` is closed
  in the markup, so every reader that draws no style (Canvas, Word, a transcript) gets the
  short form too. The page's style shows it open from 40rem of width up and on paper, without a
  script: where the browser has `::details-content` the list is drawn and the summary is hidden
  (a control that is not there cannot say "collapsed" over an open list), and the words
  "Contents" are written by the style. Where it does not (older browsers) the closed line
  stays, a control that works from the keyboard, and on paper its summary asks to open it
  first, as a figure description's does. A heading that repeats under the same parent
  ("Teacher Support" in every section) is one entry that links to the first; the later ones
  follow it as links named by their number ("Teacher Support 2", visible "2"). The list is not
  written when the PDF has a contents page of its own (an element with the reason
  `contents entry`, `layout.CONTENTS_ENTRY`; a test keeps the two strings equal): a second list
  of contents would be one too many, and that page's entries already link to their headings.
  An equation in a heading is called "[equation]" in the list, as in a title. Every heading has
  an id, so every entry has a target: the heading's pipeline id (`p3-e7`, the same on every
  render of a result), or `heading-N` for one whose id is missing or repeated. A heading that
  is the title is the first entry, with the rest under it.
- **Page markers.** Between the blocks, at each source page boundary:
  `<div class="pagebreak"><hr role="doc-pagebreak" aria-label="Page 12" id="pagebreak-N">
  <span aria-hidden="true">Page 12</span></div>`. The role is on an `<hr>` because axe accepts
  `doc-pagebreak` on `hr` only; the same words are visible text beside it, so a reader that
  drops the role or the label, or an LMS that keeps no pseudo-element rules, still shows the
  page. The id is by the page's position in the PDF (`pagebreak-N`, N from 1), so it never
  repeats. A marker is written before the first block of each page that has any, never
  inside a block of text: a paragraph that runs over a page boundary is one element and
  stays whole (layout joins it) and the markers of the pages it runs into are written before
  the next element that is on one of them (not right after it: a figure or note that follows
  it on its first page stays under that page's marker), a list that runs over one keeps one
  `<ul>` and the marker stands at the start of the item that begins the page, and the same
  for a glossary entry. A
  document with blocks on one page only has none. The words of a marker are one of:
  "Page 12" for a printed label; "PDF page 5" for a page without one, when any page of the
  document has one (so two different pages never both read "Page 5"); "Page 5" (the position
  in the PDF) when no page has a printed label. The printed label of a page is, in order:
  1. the PDF's own page label (`/PageLabels`: "iv", "12"; `Page.get_label`; a Beamer deck's is
     its frame number, so the steps of one frame that are all kept share it, and the steps that
     are not read at all (`docs/layout.md`, "Slide decks") have no marker);
  2. the number printed alone in the top or bottom 7 % of the page ("7", "Page 7", "- 7 -",
     "7 of 30", "7 / 30", a roman numeral), when at least two pages show a number at the same offset
     from the PDF's position (so one figure number in a margin is not taken for a page
     number); an arabic offset also labels the pages between them that print none;
  3. none: the marker then says the page's position in the PDF, 1-based, as above.

  `pipeline/page_labels.py` reads 1 and 2 once after layout (`DocumentResult.page_labels`,
  0-based page to label, only pages that have one; left out of the JSON when empty). The
  label is a convenience, so a failure there loses nothing. A part of a long PDF is cut
  out with its pages' labels (`web/pdf_probe.py extract`), and records which page of the whole
  source each of its pages is (`DocumentResult.source_pages`, `web.combine.number_part_pages`:
  "PDF page 31" for the first page of "31-59" when it has no printed label; the file is made
  again when the first render was before that). A page
  the instructor left out has no marker, and the student note names it.
- **Footnotes.** A footnote (the notice `footnote`, `layout._layout_notices`) stays where
  it falls. Its mark in the text above it already linked to it (`layout._footnote_links`);
  now the mark's `<a>` has `role="doc-noteref"` and, for the first mark of a note,
  `id="noteref-<note id>"`; the note is `<div role="doc-footnote" id="<note id>"><p>text
  <a class="backlink" href="#noteref-<note id>" role="doc-backlink">Back to the text</a></p></div>`,
  with no backlink when no mark was written for it. It is not a `doc-endnotes` section
  because the notes are not collected at the end. The assembler is told which elements are
  footnotes by `render_html(footnote_ids=...)` (from the notices; `rerender_html` does the same).
  A link between two blocks that is not to a footnote is an ordinary link.
- **Block roles (WS16.3).** `Element.role` (`"aside"` or `"quote"`, left out of the JSON when
  empty, so a stored result reads unchanged) says what a paragraph is to the document. A
  paragraph with a role is written inside `<aside aria-label="Sidebar">` (a pull quote, a
  sidebar, a margin note; a page with more than one is named "Sidebar 1 of 3", "Sidebar 2 of 3",
  and so on, so a screen reader's list of regions tells them apart; a sidebar holds only
  paragraphs, so it has no heading of its own to be named by; it is not in the outline and screen readers list it as a
  complementary landmark) or `<blockquote>` (a block quote); neighbors of one role share one
  wrapper. A list item or a defined term never takes a wrapper. A footnote is not a role (it is
  the notice `footnote`, above) and code is `Element.preformatted`. The Word reader
  (`source/docx_reader.py`) sets `quote` on the paragraphs of a quotation, so a quotation in a
  Word source comes out as a `<blockquote>`; so does the LaTeX reader (`source/ltx_reader.py`)
  for the paragraphs of a `quote` or `quotation` environment (LaTeXML's `blockquote.ltx_quote`;
  a `verse` environment, which LaTeXML marks `ltx_role_verse`, stays plain paragraphs whose line
  ends are kept: each `\\` is a space with a "break" run over it, written `<br>`, as a kept line end of
  a PDF is (`_inline_text`, `in_verse`);
  `displayquote` needs `csquotes`, which is refused at upload). Layout sets no role on a PDF (no
  detector passes the "at least 2 real cases and no false one" bar, docs/layout.md): there the
  reviewer sets it, in the page editor's "Change page N" ("Make it a sidebar", "Make it a
  quotation", "Not a sidebar", "Not a quotation": docs/web.md, `web/page_edits.set_role`). A text
  edit and carry-over keep the role, a role set by hand is carried to the new conversion of the
  same words, and "make heading" clears it.
  Each output: the web page draws an aside with a bar at its left in the text color; Word
  writes the quote as the paragraph style "Block Text" and an aside as the style "Sidebar"
  (pandoc drops `<aside>`, so the export wraps it in a styled `div`; Word has no landmark for
  it, so the role is the style's name); the EPUB keeps `<aside aria-label>` and `<blockquote>`;
  Canvas and the cartridge keep both elements and the `aria-label` but not the bar (Canvas has
  no stylesheet; the margin and padding stay inline); Word has styles and no region names, so
  every sidebar keeps the one style "Sidebar"; Listen says "Side notes, Sidebar" (or "Side notes,
  Sidebar 2 of 3") before
  an aside and "Quote" and "End quote" around a quotation.

The tab order is the skip link, then the contents list's links, then the file.

How the exports treat it (Canvas's allowlist keeps `nav`, `hr`, `role`, `aria-label`, `id` and
relative `#` links, and removes `<main>` and `tabindex`; `tests/test_navigation_export.py`):

| Part | `index.html` and the cartridge page | `canvas-page.html` (pasted) |
|---|---|---|
| Skip link | kept; shown as a plain link at the top, because `.skip-link:not(:focus)` is a pseudo-class rule Canvas cannot carry | left out with its target (it would jump to `<main>`, which Canvas removes; Canvas's page has its own skip link); the README says so |
| Contents list | kept | kept, nested as in the source (headings go one level down, the list does not) |
| Page markers | kept; the page is visible text | kept; the sanitizer changes nothing in them |
| Footnote links | kept | kept |
| `tabindex` | none added | none added |

An LMS that removes more (Moodle's purifier is not documented to keep `role` or `aria-*`;
not verified) leaves the page numbers, the contents entries, the notes' marks and "Back to the
text" as visible text and working `#` links.

## Combining the parts of a long source

A source over the page limit is converted in parts of at most `MAX_PAGES_PER_JOB` (100) pages, each a document of
its own (web.md, "Large files in parts"). The results page of a part links "Combine parts" when
two or more finished parts of the same source are kept: `GET /jobs/{id}/combine` (owner only;
a GET like the other downloads, so it needs no token) returns one HTML file. `pipeline/combine.py` joins the parts' elements, decisions and pictures and
writes them with the same assembler, so the file has one contents list from all the headings,
page markers that continue (a part's pages are renumbered to the source's), one student note,
and each part's equations, figures and tables as in the part.

- **Which parts.** `web/combine.py` `kept_parts`: the same `part_group`, the same owner
  (`user_id`: another person's part is never in it, whatever the group), finished, not past
  `retain_until` (an expired part counts as deleted before the purge, as `job_access` does),
  and whose `part_label` names as many pages as the part has; a part with a decision still
  open is a draft and is held back by the same rule as a download (`web/output.py`
  `export_state`), as "Download all" holds it back. When two parts name a
  page in common (the same pages converted twice) the newest is kept and the older left out.
  In page order. The "Combine parts" link counts exactly these (`JobView.combinable`), so it is
  never offered when the file would be a 409 page; with fewer than two (reached by an old link)
  it is one. Parts still converting, deleted or held back are not joined, and the results page
  says so.
- **Like "Download all".** Each part that is in the file restarts its deletion clock
  (`retention.restart_clock`) and counts as downloaded (`events.record_download`); the file is
  kept, below.
- **Kept.** The file is built once for these parts and kept on the first part like the other
  exports (`web.combine.combined_file`, `web.export_store`, file type `combine-html`,
  `combine-docx` or `combine-epub`). Its key holds the first part's version, `RENDER_VERSION`
  and a digest of the title, the contact line, the alt-text setting and each part's id, version,
  pages and stored result: a new decision, a release, a part added, deleted or made again each
  build it once more. It goes with any part of the group (`ops.retention.delete_jobs`), so no
  copy of a deleted part is left. Measured before it was kept (3 parts of 30 pages, 5 requests,
  one process, box load about 20): 0.75 to 1.0 s for light pages (180 elements a page), 1.1 to
  1.3 s for medium (360) and 2.0 to 2.5 s for dense (580); as EPUB 1.4 to 4.6 s.
- **Gaps.** Source pages between the first and last part that no joined part holds are named
  in the student note ("Pages 5, 6, 7 and 8 of the original PDF were left out of this file.",
  the sentence for a page the instructor left out), so the file never reads as complete when
  it is not.
- **Ids.** `p{n}-e{k}` is rewritten to the source page, which no other part has; any other
  id gets `s{part number}-` in front. The same rewrite is applied everywhere an id is named,
  including the equation markers inside text (their length changes, so the offsets of links,
  raised and lowered runs and a glossary term's end move with them) and the pictures.
- **Links.** A part cannot link to what is printed in another part: its contents entry for a
  later chapter, or "Chapter 2" or "Figure 3" naming something in the next part, stay plain
  words there. After the join `pipeline/combine.join` runs the passes that made those links in
  the parts once more over all the elements (`layout.elements._contents_links`, then
  `text_pass.source_links`: contents entries, typed addresses and references by number; an entry
  with a section number links only to a heading with the same number), so a
  contents entry and a reference whose target is in the file link to it. A link a part already
  has is kept and moves with its target's new id. A link the PDF itself made to a page of
  another part is not restored (the part did not keep it). The combined file has no link to an
  id that is not on the page.
- **Title.** The title the instructor chose for the first part, else the source file's name
  without the part tag and extension; the contact line is the first part's that has one.
- **Language.** The file's `<html lang>` is the language most parts have (by language
  subtag: "en" and "en-US" are one; an earlier part first on a tie). A part in another
  language keeps it: its paragraphs, list items and headings are written with their own
  `lang` unless they have one already (`combine._element`), so a screen reader changes voice
  at the part. A part whose language was assumed or mixed (`lang_assumed`, `lang_mixed`, not
  yet confirmed) votes for nothing and is marked with nothing, since its tag is a guess: it
  is read in the file's language until its owner confirms it on the part's page
  (`text_pass.set_document_language`), and the next file made follows. The combined file is
  made from the parts and has no language control of its own. The combine
  page asks once for the whole (`web.combine.language_check`, `#combine-language`), however
  many parts are unconfirmed, and also when the parts disagree and no language is held by
  more than half of them. Tables, figures and equations carry no `lang` of their own, in a
  part or in a document.
- **Not done.** It is not offered as
  a Canvas zip or cartridge (download the parts one by one for those).

## Tables

`pipeline/table_html.py` (`render_table`) writes every data table: the rebuilt tables
and, later, the data tables of charts. It follows the W3C WAI tables tutorial:
`<caption>` only when the PDF had a "Table N" caption, the header rows in `<thead>`,
`<th scope="col">` (`"colgroup"` with `<colgroup>` elements for a spanning header in the
first row), `<th scope="row">`, a body split into one `<tbody>` per section with
`scope="rowgroup"` on a full-width section heading, and `headers`/`id` only when scope
cannot say which headers apply (a row header after data cells, a column header below the
header rows, or nested column headers whose spans cross). Cell text and captions are
escaped. Math in a cell is written the way math in the text is
(`assemble.converted_mathml`): MathML rebuilt by `sanitize_mathml` (the cell's text when it
cannot be shown). A header with math in it also gets the formula's reading as its `aria-label`
(a cell stores none, so it is made the way `speech.reading_for` makes one for a stored equation
with no current reading, the same words the review screen and Listen say), because browsers name a `<th>` from
its text, never from MathML, and screen readers announce a cell's headers by name. The
MathML stays in the header, not hidden from anything, so a braille display gets the math.
Where no reading can be made the header has no name (the static rule
`html.table_header_text`, which does not count MathML as header text, then says so); it is
never named from the cell's LaTeX. A
broken grid (`core.types.grid_problems`) still renders as a rectangular table.

`pipeline/assemble_tables.py` wraps a rebuilt table in a box that scrolls sideways on a
narrow screen; a table that may be wider than a 320 px screen
(`estimate_min_width_em` >= `WIDE_TABLE_EM`) is also a tab stop, named by the caption
(else "Untitled table"), so keyboard users can scroll it, as wide equations are. A proposal without
a caption gets the element's "Table N" caption (layout took it out of the text). Any table
that was not rebuilt keeps its image, flagged. Table CSS is added only to documents with
a rebuilt table, so other documents are byte-for-byte what 0.3.0 wrote. The table step,
its checks and the width estimate's calibration: [tables.md](tables.md).

## Long descriptions and chart data

A chart, diagram
or complex illustration can have a long description and a chart its data table
(`FigureFix.long_description`, `data_table`). Following the W3C WAI complex images
tutorial (a short alt on the image, a long description next to it), they are written
right after the figure, folded, by `pipeline/figure_details.py render_details`:

```html
<figure id="p3-e0"><img src="data:image/png;base64,..." alt="Line graph of position
  against time: a straight line rising from 400 m." width="437" height="267">
  <figcaption>Figure 2.3 ...</figcaption></figure>
<details class="figure-description"><summary class="readablestem">Description of Figure
  2.3</summary><p>Line graph of the position of a car against time.</p><p>...</p>
  <div class="table-scroll" role="group" aria-labelledby="p3-e0-data-caption" tabindex="0">
  <table><caption id="p3-e0-data-caption">Data read from Figure 2.3; the values are
  approximate</caption><thead>...</thead><tbody>...</tbody></table></div></details>
```

- The `<details>` follows the `<figure>` instead of sitting in it: a `<figcaption>` must
  be the figure's first or last child, and a long description inside the figcaption
  would become the figure's accessible name, read in full on entering it.
- The summary names the figure from its caption ("Description of Figure 2.3", "Data for
  Figure 2.3" when there is only a table); figures without a number are counted among
  themselves, as sidebars are ("Description of picture 2 of 3"), so a screen reader's list of
  buttons tells them apart, and one alone is "the figure". The summary never quotes the alt
  text, which stands on the picture just above (F-118). The data table's caption names the
  figure the same way. It works without
  scripts.
- Each line of the long description is a `<p>`; everything the model wrote is escaped.
- The data table goes through `table_html.render_table` like a rebuilt table, in a box
  that scrolls sideways and takes focus, named by its caption. It is always written, and the
  caption says how sure its values are (`figure_details.table_caption`): "Data shown in Figure
  2.3" when they are printed (docs/steps.md, "Printed or estimated"), "Data read from Figure
  2.3; the values are approximate" when they were read from the image.
- The facts are a list after the long description. A value read from the image ends in
  "(estimated)" unless its own words say it ("about 3"; `figure_details.fact_text`).
- Nothing is written for a decorative figure or a proposal that is not used (rejected,
  failed, abstained). Its CSS (`student_sheet.FIGURE_DESCRIPTION`, plus `TABLE` with a table) is added
  only to documents with one.

## Decoration (WS6.4)

`alt=""` tells a screen reader there is nothing there, so a picture is written with it only
as decoration with evidence (`pipeline/decoration.py`), never on the figure model's word
alone. The evidence is one of:

- `repeated`: the same picture (the same crop, pixel for pixel) on at least half of the
  document's pages, and on two or more: a logo or a banner in the body (layout already drops
  the ones in the header and footer bands);
- `shape`: a rule, a band at least 8 times as long as it is thick and at most 16 pt thick;
- `person`: a reviewer accepted that it is decoration, or checked "Decorative" on the card.

The rule is the same for a figure the model calls decorative and for one whose reading
failed (`decoration.settle`, after every step in the PDF and LaTeX converters, and again
before a stored result's page is made again, `review.rerender_html`, and before each part of a
combined file is joined, `web.combine.combined_html`). With evidence, the
figure is decoration and the evidence is stored on its record (`FigureFix.decoration`, left
out of the JSON when absent); a figure whose reading failed becomes decoration with an
optional note (`figure.decoration`, `decoration_by_rule`). Without evidence, a figure the
model calls decorative is written with words, the file's own alternative text or its kind
("Photo, probably decoration"), and an optional note (`figure.decoration`,
`decoration_unproven`). One that waits for a person because its answer contradicts itself or
its confidence is low is written like any figure with no description until then: flagged, with
alt "Figure not described". Decoration is written inside `class="decorative"`
(`assemble.DECORATIVE_CLASS`), and the output check `html.img_alt_content` fails on any
other empty alt text. The EPUB, Canvas and Word files keep the page's alt text (Word marks
decoration as decorative, below), and Listen skips decoration and says "Image, not converted:
Figure not described" for the rest.

## Figure images in the student file (UX review MF23)

Figure images are re-encoded for the student file only (`pipeline/figure_images.py`;
the stored crops and the review screen keep their PNGs). At most 1600 px on the long
side, never upscaled; photos and illustrations as JPEG at quality 82 unless the PNG is
smaller; charts, diagrams and anything else (flagged figures and scanned pages too) as
PNG unless the JPEG is at most half its size, which happens for raster charts that are
photographs or JPEG scans; an image with transparency is kept. MuPDF does the encoding,
so there is no new dependency, and the bytes depend only on the crop and the figure
type, so a stored result re-renders to the same file. A file made again takes the images whose crop
did not change from the stored file (`figure_images.take_back`, docs/web.md) instead of encoding
them again. Equation images are not touched.

A figure's box is close, not exact. Where its edge runs through a line of text that is in the
file as another block's words or as its own caption, the picture is cut just clear of that line
(`layout.clear_region`), if the strip that goes holds nothing else. A label of the drawing never
moves an edge, a scan has no text lines and stays as it is, and a model is sent the box as ever.

| File | Before | After | Images |
|---|---|---|---|
| The public demo (OpenStax Physics 2.3, 7 figures; stored result re-rendered with its crops) | 2,210 KB (gzip 1,657 KB) | 666 KB (gzip 460 KB) | 3 JPEG (a photo, two raster charts), 4 PNG |
| The committed demo page, rebuilt on 0.5.0 (2026-10-14, with Claude, 25 calls, $0.105; 2026-10-09 with OpenAI and the 0.3.0 build before), written again by the Tier 3 assembler from the stored result (`readablestem demo rerender`, no model call) | 2,211 KB (gzip 1,657 KB) | 668 KB (gzip 461 KB) | the same 3 JPEG and 4 PNG |
| `tests/fixtures/layout/` PDFs converted offline (`lecture_notes`, `two_column`, `worked_example`; one small figure each) | 35, 14, 40 KB | the same | PNG kept: line art, smaller than JPEG |

A page-sized crop (1700 x 2200 px) takes about 0.15-0.3 s to re-encode, so a document of
many scanned pages takes a few seconds more to re-render after each review decision.
The UX review expected about 250 KB for the demo with WebP, which MuPDF does not write.

## Lists

Layout reports each list item as an element of its own (`Kind.LIST_ITEM`) with the marker
as printed (`list_marker`: "•", "a.", "(iii)"), `list_ordered` and `list_level`
(docs/layout.md, "Lists"). The assembler turns consecutive items back into lists:

- An item one level deeper nests inside the `<li>` before it. Levels are taken relative
  to the first item and never go more than one deeper than the item before, so every
  nested list has a parent item (a list starting at level 2, or a jump from 1 to 3,
  still nests correctly).
- At one level, items of one family share a list: bullets; numbers printed the same way
  ("1." "2."); letters or roman numerals printed the same way ("a." "b.", "(i)" "(ii)").
  A different family starts a new list. The glyph of a bullet is not kept: browsers
  choose disc, circle and square by nesting depth.
- A regular ordered list (markers counting up by one, ending in a full stop) is an `<ol>`
  with `type="a"`, `"A"`, `"i"` or `"I"` and `start` when it does not start at 1, and the
  browser prints the markers. Single letters are letters ("h. i. j." is h to j);
  otherwise roman numerals ("i. ii. iii.").
- Anything else ("(a)", "3)", a gap in the numbering, mixed case) keeps the printed
  marker as text in `<span class="list-marker">` inside a list with `list-style: none`
  and `role="list"` (Safari drops the list semantics of a list without a list style).
  A marker the page sets in bold while the item's words are not (`Element.list_marker_bold`,
  from `text_pass.bold_marker`, under the rule of a bold run) is written in `<strong>` inside the
  span, and a list with one is written with printed markers, since the browser's own number
  cannot be bold.
- The page number a printed contents entry ends in is a `<span class="page-number">` after its
  title and a space (a `page` run), inside the entry's link when it has one. Word, EPUB,
  Canvas and the listen view carry it as the entry's last word; none writes a word of its own
  for it.
- A paragraph or heading between items ends the list; a numbered list that resumes
  after it gets `start`, so the numbers stay right. A display equation between two items
  is written inside the item before it (after its text, before any nested list), so the
  list and its nesting go on after it, as layout reports them. A display equation after
  the last item stays outside the list.

```html
<ol><li id="p1-e34">Compute <math ...>...</math> with the fundamental theorem.</li>
<li id="p1-e36">Show that<ol class="printed-markers" role="list">
  <li id="p1-e37"><span class="list-marker">(a)</span> <math ...>...</math>, and</li>
  <li id="p1-e39"><span class="list-marker">(b)</span> the area under ...</li></ol></li>
<li id="p1-e44">Estimate the integral in the first exercise with four strips.</li></ol>
```

## Equation numbers

A display equation's number (`Element.equation_label`, "(2.4)", "2.4", "Eq. 2.4") is not
part of its crop or its MathML: layout keeps it out (docs/layout.md). The assembler writes
it after the math, as printed, with a visually hidden "Equation " in front so a screen
reader says "Equation (2.4)" rather than a bare number:

```html
<div class="equation equation-labelled" id="p3-e5"><math display="block">...</math>
  <span class="equation-label"><span class="visually-hidden readablestem">Equation </span>2.4</span></div>
```

The wrapper is a flex row that wraps: the math takes the remaining width and stays
centerd, the number sits at the right. The math never shrinks below its own width, so
when both do not fit (a long equation on a 320 px screen) the number moves to the next
line, right-aligned, instead of being painted over (WCAG 1.4.10). An equation that was
not converted keeps its number too, after the original image in the flagged box.

## Wide equations

An equation cannot wrap, so one wider than the screen scrolls sideways in its own box
and the page does not (WCAG 1.4.10, reflow at 320 CSS px). Every display equation's
`<div class="equation">` scrolls when it has to (`overflow-x: auto`). A box can only be
scrolled from the keyboard if it can take focus, but a tab stop on every equation makes
a long document tedious to tab through, so only equations that may be too wide for a
phone become named tab stops:

```html
<div class="equation" id="p3-e5" tabindex="0" role="group" aria-label="Equation (2.4)">
  <math display="block">...</math>...</div>
<p>The sum <span class="equation-scroll" tabindex="0" role="group" aria-label="Equation">
  <math display="inline" id="p3-e7">...</math></span> is long.</p>
```

Which ones is an estimate from the MathML (`assemble.estimate_width_em`: token widths,
fractions as wide as their wider part, scripts at 71%, table columns): at least
`WIDE_EQUATION_EM` (11 em of the math font), against the 14.5 em that fit in the 288 px
column of a 320 px screen. On the gold equations the estimate was within -18% and +44%
of Chromium's widths; the margin covers other math fonts. A wide inline equation gets
its own scroll box (`.equation-scroll`, an inline block); short ones stay plain, since
a scroll box sits on the line differently. `tests/test_assemble_wide.py` checks in
Chromium at 320 px that the page does not scroll sideways, that every gold equation
that overflows is a tab stop, that arrow keys scroll it, and axe.

## On paper

Nothing scrolls on a sheet, so the print block of the stylesheet (`student_sheet.PRINT`,
`TABLE` and `CODE` there) makes sure nothing is cut without a mark (SW45 rule 6; the rest of
the print build waits for WS21.1):

- A table wraps inside the sheet (`overflow-wrap: anywhere` in its cells, no scroll box).
- Code wraps (`pre-wrap`).
- An equation of at least `PRINT_FIT_EM` (14 em, estimated) has the classes `pw pw-N`, N its
  estimated width rounded up to 4 em (16 em above 48), and is scaled to the sheet down to
  70%: `font-size: max(0.77em, min(1.1em, 100cqw / var(--pw)))`, `main` being the container.
  An equation still too wide at 70% stays in its box, which clips on paper, and prints "This
  equation is wider than the paper. It is complete on the web page." The note is generated
  content on the equation's box, so it is not in the text of the page, Word, EPUB or Canvas.
  The rules of each width step are added to the stylesheet only when an equation has it.
  Measured (O-094, O-399): of the 123 display equations in 73 stored pages, 54 carry the classes and the
  widest is 1.23 times the sheet's text width on screen (1.29 at the first measure), which the 70%
  floor covers (it reaches 1.43 times), so none is cut on paper. Against Chromium's own widths
  (the math element's width in em of its font) the estimate of the 54 is 0.79 to 1.22 of the true
  width (10th to 90th percentile 0.90 to 1.12, median 1.02). The note is checked at five text
  columns (em of the body text; the column is 37.3 em on Letter and A4 at 100% with Chromium's
  margins, 33 em with 1 in margins, 29.9, 24.9 and 18.7 em at 125%, 150% and 200% print scale):
  an equation flagged that fits is 0, 5, 3, 1 and 2 of the 123, and one clipped with no note is 0
  at every column. So the note shows for a few equations that fit only on a narrower sheet, never
  the other way; a printed PDF at Letter and at A4 has no note on any of the 73 pages. The
  estimate was not changed: constants refitted to these widths (and to the 30 public gold
  equations) trade a flag that was wrong for a clip with no note at the columns people print at,
  and a clip with no note is the failure the rule exists to prevent.
  A landscape page for an equation beyond the floor (`@page` with a name, `page:` on the
  equation) prints in Chromium for an equation up to about 2.2 times the column, but container
  queries and `cqw` are evaluated against the portrait width there, so the scale and the note are
  wrong, and an equation left to overflow shrinks the whole sheet (to 9 pt). It was not built.
- A picture is never wider than the sheet (`max-width: 100%`) on paper, and on screen while the
  window is wider than 40 em (a figure's: at every width, until it has focus).

### Kept pictures on screen (WS21.3, reduced)

- A kept picture (`.flagged > img`: a crop of an equation, a table, a drawing or a whole page)
  holds what could not be read as text. In a window narrower than 40 em, which is what zoom to
  200% or more makes of a desktop window (and a phone), it keeps its printed size and the
  `.flagged` box scrolls sideways, so the writing in it stays as large as the text around it
  instead of shrinking with the column. Wider than that, it fits the column as before.
- A figure's picture (`figure[tabindex]`) is seen whole first: it fits the column. The
  `<figure>` is a tab stop named by its caption ("Picture" without one), and while it has focus,
  from a tap or the Tab key, the picture is at its printed size and the figure scrolls sideways,
  its caption in view (`position: sticky`). It shrinks again 0.3 s after the focus goes, so a tap
  on what follows still lands. In a window narrower than 27 em a line under a picture of 400 CSS px
  or more says so ("Select the picture to enlarge it."): drawn by the sheet with empty
  alternative text, so it is not read aloud, and only where the browser has `:has()` and
  `content` with alternative text. A photo and a decoration shrink with the column.
- An inline kept equation (`.flagged-inline`) is an inline block with its own line height: the
  line grows to hold the crop instead of the crop overlapping the lines next to it.
- The box that can scroll is a named tab stop, as a wide equation's is (`tabindex="0"`,
  `role="group"`, `aria-label="Original picture"`, `assemble._picture_scroller_attrs`), so a
  keyboard user can scroll it (axe `scrollable-region-focusable`). Only a box whose own child
  is the picture, or a figure, and a picture at least `WIDE_PICTURE_PX` (240 CSS px) wide or of
  no known size, gets one: a narrower one fits the narrowest column. At 320 px axe reports the rule once on a 672 px kept equation without
  the attributes and nothing with them. The EPUB, Word, Canvas and cartridge files carry or
  drop the attributes like those of a wide equation; EPUBCheck finds nothing.
- Left out (triage: reduce): the "Larger" switch, moving an inline crop wider than half the
  column to its own line, and the dark-mode inversion of crops. The EPUB sheet already frames
  pictures and does not invert them.
- A figure's long description prints open (`details.figure-description`); where the browser
  has no `::details-content`, its summary says "open this description before printing".

The estimate is not calibrated (A23); a table cell with math that is wider than its column
is not scaled. Canvas has no style block, so none of this is in it; Word and the EPUB
reader's own pagination do not use these rules.

## Audiences of notices (SW16)

Every notice the tool writes is built through one helper, `assemble.say(Words, audience)`, which
says who hears it. `STUDENT` words are in the student file and in every file made from it
(Word, EPUB, the Canvas zip, the cartridge, the Listen transcript and speech): what is missing
and whom to ask. `CHECKER` words are written to the person who checks the file, and appear only
in a draft's page (`render_html(audience="checker")`, made from the stored result when a draft
leaves, never stored; `web/drafts.py` keeps it in memory for a few minutes): the image-page
note "Converted from an image of the page. Check it against the original." (the student's is
"This page was read from a picture of the original, so small errors are possible."), the alt
text of that page's original ("..., shown for checking the converted text."), the equation alt
suffix "...; not checked" (the student's: "as written in the PDF"), the figure label "Needs a
description." (the student's: "No description.") and the
statement's last sentence "Check it before students use it.". `RENDER_VERSION` was raised to 8 for these
words. A student file with no checker sentence is a rule (`tests/test_assemble_render.py`),
not a wording. Which audience a notice has does not depend on `core.triage.REASONS`: a note on
the list (a style that was compared, a missing text layer, an uncertain heading) is an optional
item on the review screen and asks nobody to decide, and the words of the student file and of the
draft are the same whether a fix was a note or a decision.

## Flagged items

*What gets a flag (2026-12-05, ADR 0012).* A mark on the page and a decision on the review screen
come from one closed list, `core.triage.REASONS`: a reason is a check or a reason code that was
made and that says a person must look (a symbol the PDF has that the reading lacks, a second reader
that differs, nothing made, a picture the model was not sure of). The model's confidence is a
reason for a picture only. A reading the main model gave that fails no listed check is accepted,
and a style comparison, a missing text layer and an uncertain heading are notes (the review
screen lists them as optional items). A box the main model says is not an equation is not flagged
at all: it is words where the PDF has characters and a described picture where it has none.

Anything the pipeline could not convert keeps the original crop. Sighted readers lose
nothing, and screen reader users hear a fixed, honest alt text ("Figure without a
description") and a note, instead of a guess read aloud as if it were right.

An equation kept as an image (`assemble.equation_alt`) has the text the PDF holds for its
region as alt text, with a marker that says where it comes from: `6.0 m/s, as written in the
PDF`, or `Equation (2.4): v = d / t, as written in the PDF` when it has a number. The student
file says only that; a draft, made for the person who checks it, says `read from the PDF
text; not checked` (audiences, below). Where layout saw fractions, roots, exponents or several
lines in the region, the flat text layer has lost their order and size (`v2 = v20 + 2ad` for
v squared = v0 squared + 2ad), so the alt text says first that the equation is not converted
and that the characters that follow run fractions and exponents together, and only then gives
the characters: `Equation (2.2), not converted. The characters the PDF has for it, with
fractions and exponents run together: d = 12gt2` (`Equation not converted. ...` with no number). A
listener who stops early has not heard a wrong formula as the equation. A draft's version adds
`and not compared with the page` before the colon. An inline equation's exponents are not always
known, so `g = 9.8 m/s2` can be one. Without usable text (none, no letter or digit, or more than
200 characters) the alt text is `Equation (2.4), not converted` (the number as printed) or
`Equation not converted`. Nothing is written that the PDF does not hold. The visible note
and label are unchanged. The evaluations that read the PDF's text back out of the alt text
(`assemble.equation_alt_text`) strip both forms. In a document in another language the alt
text is marked `lang="en"`, as the other fixed words are. The page's `generator` tag names the
pipeline that converted the result the page is made from (`ReadableSTEM, pipeline
<PIPELINE_VERSION>`), so a stored file made again still says which pipeline converted it; a
page made from several results names each version its parts were converted at. Pages made
before 2026-12-14 say "ReadableSTEM 0.1.0", a package version that was never bumped.

- The flag is a dashed border **and** a text label, never color alone (WCAG 1.4.1). The
  border survives forced-colors mode and printing.
- The note is a `<p role="note">`. On an inline equation the visible label is
  `aria-hidden` when the alt text already says the same thing, and read when it does not.
- `data-status` and `data-reason` carry content-free codes for tooling. Reasons come from
  the steps (e.g. `low_confidence`), from the run (`budget_daily`, `budget_job_usd`,
  `budget_job_calls`, `internal_error`, `crop_error`) or from assembly (`no_fix`,
  `no_output`, `mathml_rejected`).
- If there is no crop, the extracted text (if any) is shown in monospace with "The
  original image is not available."
- A page (or handwriting) kept as an image is never called a figure: its alt text names
  the page and what it is, and its note says what it is in a few words ("A scanned page.")
  (`assemble.KEPT_IMAGE_WORDS`, one table of alt text, label and short reason by the fix's
  reason, so a stored result renders the same). The explanation is not repeated at each box
  (F-114): the notice at the top says once that a screen reader cannot read a picture, beside
  the statement that says to ask the instructor for a version one can read
  (`assemble.NOT_CONVERTED_WHY`, built through `say` so it has an audience). The same holds for
  an equation, a table, writing left out of a page and a figure with no description: each
  box has its label and its reason ("Shown as an image of the original."), and the link to
  write to the instructor when the owner gave a contact line. `handwriting_on_page` is also what a box of vector
  lines was named before the reader had pen evidence, so it never says "handwriting": the
  part is "shown as a picture, not converted to text" in its alt text, label and note, and
  in its link in the statement ("Part 2 not converted: picture, page 1",
  `checked_words.STUDENT_KIND_WORDS`). The review screen and the job page keep their own
  words for it. A drawing has no reason of its own yet and joins the table when it has.
  Alt text is never made at render: it is the instructor's own description, the stored
  proposal's text, or these fixed words, in that order.
  Hidden text from such a page is never in the file: layout never reads it.
- NEEDS_REVIEW fixes are shown as converted and not flagged here: the review screen is
  where they are handled. So are fixes accepted with an optional note
  (`Fix.review == "optional"`).

## Pages converted from an image (ADR 0007, `FEATURE_IMAGE_PAGES`)

A typed page (route R2 or R3) that the page reader built and whose words the text-layer check compared
(`page_reader_layer_check`, no skip) was not read from a picture: it has none of what follows
(no note, no original, no `image_page_converted` notice, no no-text-layer checks;
`image_page.held_against_layer`). Its blocks are tiered like those layout builds.

A page `page_type` calls scanned or handwritten, with the flag on, is read by one vision call
and written as ordinary elements (`pipeline/image_page.py`); with the flag off, or when the
read fails, it is a page kept as an image as before ("Flagged items"). What the output holds
for such a page:

- **The notice and the original.** The page starts with a bordered note, labeled in words and
  not by color alone: "**Note:** This page was read from a picture of the original, so small
  errors are possible." (a draft says "**Converted from an image of the page.** Check it
  against the original." instead: it is written to the person who checks, `assemble.CHECKER`),
  and under it a `<details>` whose summary reads "Show the original page N" (the page as its
  marker names it, `page_in_words`: the printed number; so is every page named in an alt text or
  a link to the instructor). Opened,
  it shows the page's own picture (a JPEG at the student file's size, `figure_images`) with the
  alt text "Original of page N." (a draft: "..., shown for checking the converted text."). No script: the control
  is the browser's own disclosure, so it works with the keyboard (Enter, Space) and a screen
  reader announces it as one. The element is the figure for the whole page
  (`IMAGE_PAGE_ORIGINAL_REASON`); it has no fix, because nothing is decided about it, and the
  steps leave it alone.
- **The blocks.** Headings, paragraphs and list items as written elsewhere; a display equation
  as `<math>` with its printed number; an inline formula as `<math>` inside its paragraph; a
  figure as `<figure><img alt>` with the model's short description as its alt text; a table as
  a `<table>` with `scope`d headers. A word the reader could not read is the visible marker
  `[illegible]`; an inline formula that did not validate is its LaTeX in square brackets.
- **What readers are told.** The about section says which pages were converted from images.
  The wording assists; it never says the conversion is right (architecture rule 7).
- **When the instructor keeps text as the picture.** A prose block rejected on the review
  screen is written as the picture of its region (a figure with
  `data-reason="image_page_text"`, alt "Text on page 3, not converted to text.", the label
  "Not converted."), like any kept image.

How the pipeline tiers each block, and why every one is a review item, is in
[ADR 0007](decisions/0007-image-pages.md); how it was measured, in
[eval-image-pages.md](eval-image-pages.md).

## Equations kept as pictures (T3-15)

An equation that was not converted is shown as the crop of the PDF
(`pipeline/equation_scale.py`). Two things are done for it:

- **Text size.** The picture is shown at the size its text would have in the file, not at
  the size it was printed: scaled by 18 CSS px (the file's text) over the PDF's text size
  at 4/3 CSS px a point. The PDF's text size is that of the paragraph an inline equation
  stands in, the equation's own size for a display equation when it is within 0.6 to 1.8
  times the body size, else the document's body size (the size most paragraph and list
  text is set in). A 10 pt handout's pictures are shown 1.35 times their printed size, a
  12 pt one's 1.125 times, a slide deck's 24 pt text brings them down to 0.56 times. The
  scale is kept between 0.5 and 2, and is 1 when the document has no text to measure by.
  Width and height are set together from the crop's pixels, so the picture keeps its
  shape (it was set from the equation's box before, which left out the 2 pt of margin
  the crop has: small pictures were squeezed).
- **Sharp.** The crop is cut at three image pixels for each CSS pixel it will take
  (`crop_dpi`: 288 dpi times the scale), not at the 200 dpi of other crops, and says so in
  its PNG header (pHYs), which is how the assembler knows to size it from its pixels. The
  model is sent the same 200 dpi crop as before (a second cut, so what the model reads is
  unchanged); the stored crop, which the review screen also shows, is the sharp one. A
  result stored before this has untagged crops and gets the printed size times the scale.

The cost is size: the 14 flagged equations of the problem-set fixture take 3 KB more each
(60 KB to 102 KB for the file). Figures, tables and pages are not changed.

## Inline equations

Layout writes a marker such as `⟦p1-e7⟧` (`core.types.inline_marker`) into the paragraph
text where an inline equation sits, and gives the equation `parent_id` = the paragraph.
The assembler replaces each marker with the equation's MathML, or with the flagged crop.

- Markers are honoured in paragraphs, list items, headings and figure captions.
- An equation whose marker is not found is rendered at its own position as a block, so
  nothing is lost.
- A marker with no matching equation is left as text. That only happens if layout has a
  bug, and leaving it visible makes the bug easy to spot.

All running text (paragraphs, list items, headings, captions) goes through
`inline_text.render_inline_text`, which places the equations and, for an element's own
stored text, writes its links and runs. Text without them is written exactly
as before pipeline 0.4.0.

## Links and cross-references

The text pass (docs/layout.md "The text pass") puts `Element.links` on paragraphs, list
items and headings; offsets are into the stored text, markers included.

```html
<p id="p1-e1">The <a href="https://example.org/physics/syllabus">course syllabus</a> lists
  the reading, and questions go to <a href="mailto:instructor@example.edu">the instructor
  by email</a>.</p>
<p id="p1-e10">Eliminating <math display="inline">...</math> between
  <a href="#p1-e7">Eqs. (1)</a> and <a href="#p1-e9">(2)</a> gives ...
  <a href="#p1-e12">Figure 1</a> shows the cart.</p>
...
<figure id="p1-e12"><img ...><figcaption>Figure 1: A cart on a ramp.</figcaption></figure>
```

- **Web and email links** ("uri") keep the PDF's visible text as the link text, never an
  `aria-label` in its place (WCAG 2.5.3, label in name), and are written only while
  `href` is http, https or mailto (`core.types.is_safe_href`, tested again when the
  file is written). Any other PDF link (ftp, a file, a program, javascript) is not
  written; its text stays, and the job page lists the notice `link_scheme_dropped`.
- **Links inside the document** ("internal": a PDF link to a place in it; "crossref":
  "Figure 2.3", "Eq. (3)", "Table 1", "Section 3.2", "Chapter 4", "Appendix A",
  "Theorem 2.1" in the text) point at `#` + the target element's id. A PDF link on a printed
  number ("Figure 4.32") goes to the thing with that number, whatever block stands where the PDF
  points (`text_pass.to_the_number`); the picture of a whole page is never a target. Figures, tables, display equations,
  headings, paragraphs and list items already carry their ids, so nothing new is written
  at the target. A reference is a link only when exactly one thing in the document has
  that number: "Section 3.2" needs a heading that starts with 3.2, "Chapter 4" a heading
  "Chapter 4", "Appendix A" (or "Appendices A and B") a heading that starts "Appendix A", and "Theorem 2.1" (also Lemma, Proposition, Corollary, Definition,
  Example) a paragraph or heading that starts "Theorem 2.1." or "Theorem 2.1 (name).".
  No such target, or two, and the words stay plain text; so does a reference inside its
  own target.
- **Typed addresses** ("typed": `https://...`, `http://...`, `www....` and `name@host.tld`
  printed in the text with no link in the PDF) are written as web and email links like
  the PDF's own, after the same `is_safe_href` check. The full stop or comma that ends a
  sentence is not part of the address, and an address cut at a line end is whole only
  where the converted text joins it. They get no `link_text_unclear` notice, because nobody made them links.
- **Word and LaTeX documents** get the same typed addresses and references by number, from
  the same two functions (`text_pass.source_links`, called where `source.convert` finishes
  the elements; the PDF-only parts of the pass need glyphs and link annotations, and a source
  has neither). The reader's own links ("uri": a Word hyperlink, LaTeX's `\href` and `\url`)
  come first and are never overlapped or replaced; nothing is linked inside math (an inline
  formula is a marker).
  LaTeX prints a heading's or caption's number in a tag the reader leaves out of the text
  ("1.2 ", "Figure 3: "), so the reader hands it over as `Reading.printed` and the targets
  are found as if it were there. Word captions and "Theorem 1." paragraphs hold their words
  already. LaTeX's own references are exact, so they win: LaTeXML has written `\ref`,
  `\eqref`, `\autoref`, `\cite`, `\pageref` and each `\tableofcontents` entry as a `#id` link,
  the reader records which element each LaTeXML id became (a heading, a numbered equation, a
  theorem's paragraph, a figure, a table, a bibliography entry, or the paragraph that holds
  the id) and each such link is an "internal" link to that element (`ltx_reader.link_internal`;
  the words are LaTeXML's, usually just the number, and `source_links` widens them to the
  word before them, as it does a PDF's: "Section 2", "equation (1)"). The guessed link is made
  only where the file had no reference, and never overlaps one. An id that became no element,
  and a link inside the element it names (a theorem citing itself) make no link; the words
  stay text. A reference in a table cell, a caption, a footnote or a heading is a link like
  one in a paragraph (see "Links of a Word or LaTeX source" below). `\pageref` prints the number of its target (LaTeXML has no pages), so its words
  say "page 2.1" and the link goes to that target. A Word hyperlink to a bookmark on a heading
  is the same kind of link (`docx_reader`; pandoc keeps no other bookmark, and the words of a
  `REF` field are plain text).
- A link never wraps an inline equation: a wide one is a tab stop of its own, and a tab
  stop cannot sit inside a link (axe `nested-interactive`). A link across an equation is
  written in two pieces around it.
- A span that starts or ends inside a marker, reaches past the text, or overlaps an
  earlier link is skipped, so a stored result edited by hand cannot break the markup.
- Links keep the browser's link style (color and underline), so they are not told apart
  by color alone. A long URL as link text wraps (`overflow-wrap: break-word` on
  `<main>`), so the page still reflows at 320 px.
- Link text that does not say where it goes ("click here", a long bare URL with next to
  no text around it) is kept as printed, with the optional notice `link_text_unclear`:
  only the instructor can reword it.

## Language

`<html lang>` is the document's language. A paragraph or list item that the text pass
found confidently in another language carries its own (`Element.lang`), written by
`inline_text.passage_attrs` on its block:

```html
<html lang="en">
...
<p id="p1-e15" lang="fr">La vitesse moyenne est le quotient du déplacement par la durée
  du trajet, et elle s’exprime en mètres par seconde.</p>
```

A screen reader switches voice for that paragraph (WCAG 3.1.2), and MathCAT speaks math
in the page's language. The sources are tried in this order, with no voting between
them (`text_pass._document_language`):

1. The language chosen on the upload form ("Language of the document"; "Detect it" is the
   default). It is stated, never assumed: source "user".
2. The text. Letters are counted by script: kana makes Japanese, Hangul Korean, Hebrew,
   Greek and Thai their own languages, and Han with no kana is Chinese. Latin, Cyrillic and
   Arabic text goes to the detector, restricted to the languages written in that script,
   with the same bar for every language. Source "detected" (notice `lang_detected`, unless
   the file's own `/Lang` names the same language, then "pdf").
3. The file's `/Lang`, only when the text could not decide and its script fits the text.
   Word writes `en-US` into files in other languages, so it is not trusted over the text.
4. Otherwise `en`, assumed: source "default" and the notice `lang_assumed`.

A passage is found the same way, block by block. When no language holds 60 % of the
letters the document is mixed: its language is the largest one, and the notice
`lang_mixed` says so.

A PDF that looks cut off (repaired when opened, its last pages empty) is a required check of
the same kind, `file_cut_off`, with one difference: the owner's answer ("continue with the
pages before the empty ones") keeps the notice, so `CheckedSummary.converted.cut_off_pages`
still names the pages and every statement of what was converted (the student note, the EPUB
accessibility summary, the Canvas README, the record) says they are not in the file.
`file_repaired` (optional) is the line for a repaired file with content on every page.

`structure_ignored` (optional, one line for the document) says a tagged PDF was read like an
untagged one: its structure tree was dropped for its cost by an earlier upload
(`structure_bound.IGNORED_KEY`), so its headings and picture descriptions come from the page. It
is listed under what was not checked. Only files stored before the structure tree was moved off the
catalog (`core/structure_move.py`) can say it: a file uploaded now keeps its tree and is read.

`lang_assumed` and `lang_mixed` are required checks: until the owner confirms the language
or changes it, the job's state says it is a thing to look at
(`look_first`, `web.states`). Where the document language
came from is `DocumentResult.lang_source`. The job page shows the language and lets the
instructor change it: the route calls `text_pass.set_document_language(result, tag)` (a
BCP 47 tag such as "fr" or "pt-BR", or an English name such as "French"; ValueError
otherwise), which sets the language and source "user", drops the three notices and works
out the passages again against the new language, then re-renders the file with
`web.review.rerender_html` and stores both, as after a review decision.

Text the tool itself writes (the notes, "Equation" before an equation number, the about
section) is English whatever the document's language.

## Raised and lowered text

Raised and lowered text of upright text (`Element.script_runs`: g/cm3, a footnote mark, a letter
subscript; formulas and ions such as H2O and Na+, and a nuclide's numbers before its symbol, are
inline equations since 2026-10-21, see "Chemistry" below and docs/layout.md) is
written as `<sup>` and `<sub>` inside the paragraph, list item or heading, inside any link or
color:

```html
<p id="p1-e2">Gold is 19.3 g/cm<sup>3</sup>, and the measurement is in Nature<sup>1</sup>.</p>
```

A lowered and a raised run side by side (the count and the charge of SO4 2-, the two
numbers before a nuclide's symbol) are one stacked pair, with a rule added to the document
only when it has one. The two stay in the order of the text, which is the order a screen
reader says them in (4, then 2-; the mass number, then the atomic number); the raised one is
drawn on top whichever comes first (`flex-direction: column-reverse` when the lowered one does):

```html
SO<span class="script-stack script-stack-low-first"><sub>4</sub><sup>2-</sup></span>
```

The text itself is unchanged (`H2O`), so search and copy read as before. A run is skipped
when it would start inside an inline equation's marker or overlap another. What cannot be
carried (a lowered run in a figure caption or a table cell, a script with nothing before it) is
written flat, and the notice `scripts_flattened` ("Worth a look") says where. A raised run in
a caption is written in superscript characters ("10⁸"), as a table cell's is.

The page, Word and the EPUB keep the raised or lowered run as `<sup>`, `<sub>` or Word's own
superscript and subscript, which a screen reader reads as plain characters ("g/cm3"). Listen
says which it is, so a listener can tell "cm3" from "cm cubed": "19.3 g/cm superscript 3",
"x subscript 1 end subscript y". "End superscript" and "end subscript" are said only when text
goes on right behind the run (not before a space, a punctuation mark or the end); the ending
of an ordinal ("10th", "2nd") adds no words, and neither does a footnote's mark, which is said
as its link ("link 1").

## Chemistry

Formulas, ions, state symbols, reactions and concentrations are inline or display equations
(docs/chemistry.md). The MathML the converter makes for them is shaped for a screen reader:

```html
<!-- the ion Fe3+, from \ce{Fe^3+} -->
<msup><mi mathvariant="normal">Fe</mi><mrow><mn>3</mn><mo>+</mo></mrow></msup>
```

- An element symbol is one `mi` (`Na`, not `N` and `a`; `NaCl` is `Na` and `Cl`; upright by
  `mathvariant="normal"` only beside other math, see below), and a
  charge or a count hangs on the symbol it belongs to: the converter wrote `\mathrm{Na^+}` as
  `N`, `msup(a, +)` and a reader said "N a to the power plus"; it is now `msup(Na, +)` ("N a
  plus"). A word the model wrote in one `\text{...}` is split the same way. Only real element
  symbols in a row that holds chemistry (a count or charge, a state, two symbols side by side, an
  arrow between formulas, a nuclide) are changed (`Hz_2`, `km^2`, a lone `\text{H}` or `\text{No}`
  stay as the model wrote them; `pipeline/chem_mathml.py`).
- A state `(aq)`, `(s)`, `(l)`, `(g)` after a species is `mo (`, `mi aq`, `mo )`; a nuclide
  `^{14}_{6}C` is `mmultiscripts(C, mprescripts, 6, 14)`; a label over an arrow is in the `mover`
  directly, without an `mstyle` or `mpadded`.
- A formula or reaction that is the whole equation has `intent=":chemical-formula"` or
  `":chemical-equation"` on its `<math>` element, so MathCAT (NVDA, JAWS) reads it as chemistry:
  state words, "reacts to form". These are the only `intent` values written or accepted, and only
  on `<math>` ("MathML is rebuilt, never pasted"); a reader that does not know `intent` ignores it.
- With `intent` on `<math>` the symbols carry no style (Speech Rule Engine reads an explicit
  `mathvariant="normal"` aloud, "normal H"); the stylesheet of the standalone file draws them
  upright (`math[intent] mi { text-transform: none; }`). A neutron, proton, positron, alpha, beta or
  gamma with prefix numbers keeps the converter's shape (an empty base holding the numbers): MathCAT
  has no nuclide rule for them.
- `^\circ` after a symbol is the degree sign (U+00B0); `\overline` and `\underline` use the macron
  and the low line (`pipeline/mathml_shape.py`). The screen-reader measurements and the cases the
  engines do not read as chemistry are in docs/chemistry.md, "MathML shape".
- A subscript or superscript after a closing bracket belongs to the whole group, `[A]_0` is
  `msub(mrow([A]), 0)` and `Al_2(SO_4)_3` has `msub(mrow((SO4)), 3)`; the converter used to hang
  it on the bracket alone (`msub(], 0)`), which was read "close bracket sub 0". This is done for
  every `(...)` and `[...]` that carries a script, in chemistry and in math.
- A reaction arrow is an `mo` (`\longrightarrow` came out as an `mi`).
- The review screen's reading says "H 2 O", "S O 4 charge 2 minus", "aqueous", "reacts to form", "is in
  equilibrium with", "open bracket H 3 O plus close bracket" (`pipeline/speech_chem.py`).

A formula's own MathML is checked like any other (`mathml.*` checks) and against the PDF's text
layer. A reading the model wrote as mhchem (`\ce{...}`) that the converter does not read is
refused by the LaTeX check, so the equation stays a picture with a required decision.

## Colored text

The converted file does not keep color: text printed in a color other than the body's (which
colors count is in docs/layout.md "Color") is written in the body color, and the job gets one
notice for the whole document, `colour_used` ("Passages printed in color: 3. The converted file
does not keep color. If a color carries a meaning here (for example, answers in red), say that
meaning in words."): its count is the number of colored passages the PDF has, and it holds no
text of the document. (`FEATURE_COLOUR`, which kept the color as `tc-` classes, was deleted on
2026-12-14; it was never on in production.)

## Struck, bold and other marked text

Text whose look changes its meaning is kept as a run of the element's text
(`Element.runs`, `core/types.Run`), offsets into the stored text like links and color
runs. Seven kinds exist: `deleted`, text struck through on the page ("The midterm is
on ~~October 3~~ October 10"), `blank` and `checkbox`, a blank to fill in and a printed
or form check box (below), `strong`, `emphasis` and `code`, bold, italic and fixed-pitch
words inside a paragraph or list item (below), and `highlight`, words the page highlights
(below).

A struck run is kept, never removed, and written as `<del>` with the words said around it:

```html
<p id="p1-e1">The midterm is on <span class="visually-hidden readablestem">deleted: </span><del>October 3</del><span
  class="visually-hidden readablestem"> end deleted</span> October 10 in room 2-190.</p>
```

Most screen readers say nothing for `<del>`, so the meaning would depend on the reader's
settings; the two hidden phrases ("deleted: " before, "end deleted" after) say it in every
reader and in Listen. They sit outside `<del>`, so the strike covers only the page's words,
and they carry the `readablestem` class (the tool's own words, `lang="en"` in a document in
another language). A document with struck text gets one rule, added only then:

```css
del { text-decoration-line: line-through; text-decoration-thickness: 0.1em;
  text-decoration-skip-ink: none; }
```

A text decoration is drawn in the text's own color, so it stays in forced-colors mode and
on the dark page. Nesting, outermost first: link, struck, color, style, raised or lowered. A struck
run is outside color so that a color change inside it never cuts it in two (a cut run would
be said twice); a link stays outermost so it is never cut. A struck run may cover an inline
equation (the hidden words go around the math).

What each output holds for the struck date above:

- **HTML and EPUB:** as above (the EPUB sanitizer keeps `del` and the spans).
- **Canvas page and index, Common Cartridge:** as above, the hidden spans also given
  Canvas's `screenreader-only` class and its inline hiding style.
- **Word:** "deleted:" and "end deleted" as ordinary words, and "October 3" struck through
  (pandoc writes `<del>` as strike; Word has no hidden text that a screen reader reads).
- **Listen:** "The midterm is on deleted: October 3 end deleted October 10 in room 2-190."

Where runs come from: the text pass marks struck PDF text (docs/layout.md "Struck text"),
and the LaTeX reader turns `\sout` and `\xout` (ulem) into deleted runs. Each element with
struck text gets the optional notice `struck_text` ("Worth a look", with its page; it adds
no required decision): the instructor may want to take out words students no longer need.
A text edit that changes struck words takes the run off, and the edit's message counts it
("1 struck-text mark was taken off because its words changed"); the notice goes with the
last run.

A strike on a table or a display equation that a model step reads cannot be kept (such a cell or
equation has no runs): that table or equation gets the optional notice `struck_not_kept`, and
the words read as plain text. The page reader's tables keep it: a cell's struck, handwritten, bold,
italic and highlighted words are marked as in a paragraph, a formula among them included
(`TableCell.runs`; for a cell that holds maths, `TableCell.parts`, its LaTeX cut where a mark
begins or ends). A caption is flat text: it says "deleted:" and "handwritten:" and keeps no bold,
italic or highlight.

### Bold, italic and fixed-pitch words (F-510)

One use of bold carries meaning by itself: several printed choices of which one alone is bold or
highlighted, as in an answer key. That one is said, with hidden words before and after as for
struck text: "marked: T end marked F". What counts as choices:

- on one line of a paragraph, item or cell: the letters and words a form prints side by side ("T F",
  "Yes No", "A B C D"; `inline_text._picked`). A row of a truth table is not one;
- on a page the page reader reads, also the options of one question; words divided by slashes
  ("increase / **no change** / decrease") that follow a question or come again with another part
  bold; and choices with no slash that stand on two lines of the page, or in two
  cells of a column, with a different one bold (`Run.picked`, `page_reader_build._pick_repeated`).
  A fraction, a unit, a sentence and a header are none of these.

A choice with no such company ("Capacity Conflict **N/A**", once) stays bold and nothing is said.

Words a PDF sets in bold, in italic or in a fixed-pitch face inside a paragraph or list item
are runs of kind `strong`, `emphasis` and `code`, written as `<strong>`, `<em>` and `<code>`:

```html
<p id="p1-e0">Please <strong>do not open</strong> the exam until told, and read <em>Moby
  Dick</em> soon, then <strong><em>both at once</em></strong>.</p>
```

They add markup and no words, so a screen reader that announces emphasis says it and one that
does not says the same words as before; the output audit and the conservation check count
the same words. Nesting, outermost first: link, struck, color, `<mark>`, `<strong>`, `<em>`, `<code>`, raised
or lowered. The text is cut at every edge of every run and each piece is wrapped in the tags of
the runs that cover it, so any mix of links, color, struck text, raised text and bold and
italic nests: a run that crosses a link's edge is two tags, one in the link and one outside. Bold
and italic may overlap each other and code. A run that covers an inline
equation holds it (`<strong>F = <math>…</math></strong>`); one that reaches a blank is written in two
pieces round it, and `<code>` is never put round an equation. Headings get no style
runs (a heading is bold as a whole), nor does program code (`<pre>`) or a glossary entry.
A document with fixed-pitch words gets one rule, added only then (`code`, 0.9 em, a
fixed-pitch stack). Word keeps bold, italic and a "Verbatim Char" style for code; EPUB, Canvas
and Listen are written from the same HTML. A text edit moves the runs with the words that did
not change and takes off those whose words did, without a message (it is only the look of
the words). Runs come from the text pass (docs/layout.md "Bold, italic and fixed-pitch
words"); a Word or LaTeX source says them outright and gets the same runs (below).
The runs are counted too (`strong_runs`, `emphasis_runs`, `code_runs` in the trace). A font is fixed-pitch by its
name ("mono", Courier, Consolas, Menlo and the like); a name that holds "Monotype", the foundry
(Monotype Corsiva is a script face), is not.

#### From a Word or LaTeX source

The Word reader takes `Strong` and `Emph` from pandoc's reading of the file (a run's `w:b`
and `w:i`, or a style that sets them), the highlight a Word run carries as `highlight`, and
`code` from the character style "Verbatim Char" and from a run whose own font is fixed-pitch
(Courier, Consolas, Menlo and the like: the package step gives such a run the style, because
pandoc drops a direct font; a run struck through is left as it is, and loses a code style it
has, since code carries no strike and the words would read as live). Pandoc reads a strike only
as `w:strike` on the run, so the package step writes a double strike (`w:dstrike`) and a strike
that a character style or a paragraph style sets that way too (`_keep_strikes`). The LaTeX reader takes them from LaTeXML's classes (`\textbf`,
`\emph`, `\textit`, `\texttt`, `\verb`). Both use the PDF path's rules: a style on 70% or more
of a block's characters is the block's own and makes no run (a bold heading, a whole italic
theorem body, a header cell set in bold), a run never holds an inline equation or a blank
edge, and it needs a letter or a digit (and, as on the PDF path, a single italic letter is a
variable, not an emphasis, so it makes no run). An `\emph` inside a theorem's italic body is a run
(the words stand out against the italic). Headings, program code and glossary entries get
none. Nothing is guessed from looks: a heading style is not bold text. A table cell of a Word
or LaTeX table that holds no math keeps its runs (`TableCell.runs`, offsets into the cell's
text) and the table is written with the same tags: `<td><strong>closed</strong> book</td>`. A
cell edit in the review screen drops them, like a text edit that changes words.

Links of a Word or LaTeX source (a web or mail address, `\\ref`, `\\cite`, a Word bookmark on
a heading) are kept in a paragraph, a list item, a heading, a table cell and a footnote, which
is written after its sentence as "(note: ...)". A table cell holds its links as `TableCell.links`
(offsets into the cell's text, like its runs): a web address is a link, and a reference to a
heading, equation, theorem, figure or table of the document is an internal link, as in a
paragraph (a cell's link to its own table makes none). The table's page writes them as
`<a>` inside the cell, and a cell edit in the review screen drops them with the runs. A table
too large for a grid is a list, one item a row: its rows keep their runs and links, and a
formula in a row is an equation of its own item. A caption (`Element.caption`,
`TableGrid.caption`) stays plain text, with each formula said in words, which the figure and table
steps and the readers of it take as they did; its links are beside it: `Element.caption_links` for a
figure (offsets into `caption_marked` when the caption has formulas, else into `caption`) and
`TableGrid.caption_links` for a table (offsets into `caption`), left out of a stored result when
empty. A
web address and a reference to a place in the document (a heading, equation, theorem, figure
or table) are links as in a cell; the figure's `<figcaption>` and the table's `<caption>` write
them as `<a>`, and the page writer leaves a link whose target is not in the document off. The
reader keeps a caption's links only while the words it reads them from are the caption's own
words (a caption that holds a picture reads differently and gets none), and a caption turned into a paragraph (a float with no picture or table) holds its links like any
paragraph. A PDF's captions have none.
A picture in the middle of a sentence is a figure straight after the block that holds it (the
output has no place for a picture inside a sentence), and the sentence reads "(picture below)"
where it stood, so the words do not run together (a picture on its own line leaves nothing). A
Word source, which is off in production, does the same. Two places are different in a LaTeX
source. A heading is its words only: a picture in it follows the heading as a figure and leaves no
mark in the title, which a reader would hear in the outline and the contents. A link that holds
only a picture, inside a sentence, is read as the picture's alt text when the source has one,
else as the address it goes to (so a person who hears the links read knows where it leads, which
"(picture below)" does not say); a link to a place in the document has no words to give, and the
mark stands beside it, outside the link.
A table cell with a picture says "(picture below)" in both sources, also when it holds nothing
else or a formula (the table is still a required decision, and the picture follows it).

Color of a Word or LaTeX source follows the PDF path: a passage in a real color is counted,
and the job gets one `colour_used` notice with the count. The Word reader counts it from the
file's own runs (a run's `w:color`; not a hyperlink's, not "auto"), the LaTeX reader from the
color LaTeXML wrote on words; neither carries it.

### Highlighted text (SW51c)

Words a Highlight annotation covers, or a colored band printed behind them, are a `highlight`
run, written as `<mark>`: `<p>Read <mark>chapter 4 before the lab</mark> twice.</p>`. A table's
header shading, a code block's background and a boxed theorem are not highlights (docs/layout.md
"Highlighted words"). The `<mark>` rule is added only to a document that has one, in the
page's own stylesheet:

```css
mark { background: #fff0a0; color: #1b1b1b; padding: 0 0.1em; border-bottom: 2px solid #7a5c00; }
@media screen and (prefers-color-scheme: dark) {
  mark { background: #5c4a00; color: #f5f5f5; border-bottom-color: #ffd34d; }
}
@media (forced-colors: active) {
  mark { background: Mark; color: MarkText; border-bottom-color: CanvasText; }
}
```

The text on the band reaches 4.5:1 in both schemes, and the line under the words (3:1 against
the page) shows where the band does not: paper that prints no backgrounds, and forced colors.
Nesting, outermost first: link, struck, color, `<mark>`, `<strong>`, `<em>`, `<code>`, raised
or lowered. Word writes the words with Word's own yellow highlight; EPUB, Canvas and Listen keep `<mark>`
(the book's stylesheet drops the page's colors, so the reading system draws the band).

### What the reviewers wrote on the page (F-541)

A comment of a PDF's annotation is a paragraph of its own, "Note on the page: Correction: use 30 mL,
not 25 mL.", after the text it marks, in every output: a paragraph in the HTML (the Canvas page,
Common Cartridge and EPUB too), a paragraph in Word, a sentence in Listen. A struck date and
the caret that gives the new one read "October 3 ... deleted ... Note on the page: October 10"; a
caret the file calls a replacement says "Note on the page: replace with October 10". The notice
`annotations_read` (required) counts them and holds a finished job until a person has looked
(`core.page_checks`, `holds`): a comment may have been written for the instructor alone, and every one is in the
student file. `attachments_not_converted` (optional) names the files attached to the PDF ("The
files: “rubric.txt”") on the job page. Neither adds a decision; the note paragraph is an
ordinary one, whose words an instructor may change. No tool takes one paragraph out: the
page can be left out, or the PDF uploaded again without the comment.

Struck runs are always stored and written (since 2026-11-18; the shadow rollout that only
counted them is gone). A result without runs is stored and
written byte for byte as before (the field is left out of the JSON when empty), and a
result with runs loads in a release that does not know them, which writes the words plain.

### Transcriber's notes

A note of the page reader on how the page looks is written "Transcriber's note: ... end note" at
its place in the words. One that stood alone in the reader's answer (`Note.apart`) is a paragraph
of its own after the block, never inside the list item or answer before it. A note that says only
that a part of the page is in a box is shorter or gone (`pipeline/box_notes.py`): gone where the
box opens with a heading, a sidebar or a bold label, else "The next part is in a box." A note that
says more is kept whole, and the stored note and the reviewer's copy are never changed.

In a document in another language, `lang="en"` is on the words "Transcriber's note:" and "end note", and
on the note, caption or picture description between them only when that is in English
(`language.reads_as_english`).

### Blanks, check boxes and form fields

A blank (a drawn rule in a gap of a row, or three or more typed underscores), a printed check
box (U+2610, U+2611, U+2612) and the fields of a fillable PDF are runs of kind `blank` and
`checkbox` (docs/layout.md "Rules near a baseline, blanks, boxes and form fields"). The
characters the page printed stay, hidden from a screen reader, and the tool's own words are
said in their place, in the same visually hidden span as the struck text's:

```html
<p>Date: <span class="blank"><span class="visually-hidden readablestem">blank</span><span aria-hidden="true">_____</span></span></p>
<p>I agree <span class="checkbox"><span class="visually-hidden readablestem">Checkbox, checked: </span><span aria-hidden="true">&#9745;</span></span></p>
<p>Course: <span class="blank"><span class="visually-hidden readablestem">blank, filled in: </span>ENVS 101</span></p>
```

A reader hears "Date: blank", "I agree checkbox, checked:" and "Course: blank, filled in: ENVS
101". The spans carry a class and no style, so the page's stylesheet is the same. Word has
no hidden text a screen reader reads, so it holds both the words and the printed characters;
Listen skips the `aria-hidden` characters and says the words; EPUB and Canvas are written from
the same HTML. A document with a fillable form gets one notice, `form_fields` ("Not handled
in this file", no page, the number of fields): the converted file cannot be filled in, so the
instructor keeps the PDF for students who fill it in. There is no switch: what these runs
mark is in the text, and a result without them is written as before.

## MathML is rebuilt, never pasted

MathML in the output is re-serialised by `safe_html.sanitize_mathml` (also importable as
`assemble.sanitize_mathml`; tables use the same function), never inserted as a string
(rule 2 of the architecture doc):

1. Parse with `defusedxml` (no DTDs, entities or external references). A parse error means
   "not converted".
2. Walk the tree and write back only allowlisted presentation elements (MathML Core plus
   `menclose`) and layout attributes (`mathvariant`, `stretchy`, `columnalign`, ...).
   `href`, event handlers, `style`, `class`, `id` and colors are dropped. Attribute values
   must match `[A-Za-z0-9 .%+-]{0,64}`. All text is escaped. The one MathML 4 speech attribute
   kept is `intent`, on the `<math>` element only and only as `:chemical-formula` or
   `:chemical-equation` (`core/mathml_intent.py`); any other `intent` value, or `intent` on any
   other element, is dropped here and refused by `check_mathml` (`unsafe_attribute`).
3. **Bold letters.** MathML Core (Chromium) draws only `mathvariant="normal"`, so a bold or
   bold-italic token is written as Unicode mathematical bold letters instead
   (`mathml_shape.normal_form`): `\boldsymbol{\omega}` is U+1D754, `\mathbf{\omega}`
   U+1D6DA, the way `\mathbf{d}` was already U+1D41D, and the attribute (also inherited from
   an `mstyle`) is removed from the tokens that could be written so. The converter does it
   when it makes the MathML (`validate.safe_latex_to_mathml`) and the sanitiser does it
   again for MathML stored before, so every screen reader says "bold omega" and every
   browser draws it bold (`tests/test_math_bold_greek.py`, Chromium). Other variants are
   left as they were. A bold number is written so too (`\mathbf{0}`, the zero vector; a table's best score); an
   index is not styled. `normal_form` also
   joins a spelled function name or an upright word into one `mi`, writes a prime as
   `<mo>′</mo>`, drops `mathvariant` from operators and records, on every table, whether it is
   the aligned rows of one equation (`data-aligned-rows`, kept by the sanitiser; guessed once
   for MathML that has no record); see "Shape for screen readers" below.
4. `semantics` and `maction` are replaced by their first child, which is what a browser
   shows anyway; annotations and alternatives are dropped.
5. Any other element (`script`, an HTML or SVG element, `mfenced`, a nested `<math>`)
   rejects the whole equation, which then falls back to the original image with
   `data-reason="mathml_rejected"`. Dropping just the unknown element would show math
   with a silent hole in it, and a wrong equation read aloud is worse than an honest "not
   converted".
5. More than 64 levels deep, more than 5,000 nodes, or no text at all also rejects it.
6. `display` is set from where the equation is placed (inline in text, or block).

`tests/test_assemble_render.py` checks that latex2mathml output for fractions, roots,
arrays, sums, integrals, `\boxed` and prescripts passes through unchanged, and that the
hostile cases above are stripped or rejected.

## The spoken reading, and the shape screen readers get

Each converted equation has a plain-English reading, made by `pipeline/speech.py` and stored on
the fix (`EquationFix.speech`). The review screen and Listen say it. The student's file holds
the MathML only, with no `alttext` and no `aria-label` on the `<math>`: some screen readers would
take the sentence as the equation's whole name, and the reader could no longer step through it or
read it in braille.

### The principle: a word only when the expression itself says it

The speech says an interpreting word (a function, a unit, an element,
"cases", a name as a word) only when the expression itself makes that reading unambiguous.
Otherwise it reads the symbols as written ("cap F", "R e", "A B"). A spelled reading is safe, a
confident wrong word is the worst result, so a rule that would interpret on weaker evidence is
narrowed or deleted. What counts as the expression's own evidence: a group right after a
function name; a number and a space (or a decimal) before a unit word of two letters or more;
what only chemistry writes (`chem_mathml.has_evidence`, the one test the page's MathML, the states,
the arrow and the bonds all follow; docs/chemistry.md) for chemistry; the author's
`cases` environment for cases; a joined
upright token that is a function name, a unit or a lowercase word. A lone `(s)` after a letter, a bare
`(x)` after an element name, one upright capital after a variable and a joined token of capitals
(`AB`, `HA`, `CPI`) are not evidence.

### Shape for screen readers

What a student's reader says comes from the MathML, so its shape is the main thing (the details
and the measurements are in docs/chemistry.md, "MathML shape"):

- Chemistry is one `mi` per element symbol with its count or charge on it, a state as
  `(` `aq` `)`, a nuclide as `mmultiscripts`, an arrow as `mo`, and `intent=":chemical-formula"` or
  `":chemical-equation"` on `<math>` when the whole equation is chemistry. MathCAT (NVDA, JAWS) then
  says "aqueous" and "reacts to form"; the only `intent` values accepted anywhere are those two.
- `^\circ` is the degree sign U+00B0 (read "degrees"), not the ring operator that Speech Rule
  Engine reads "composed with"; `\overline` and `\underline` are read "bar".
- Matrices, determinants, `cases`, aligned lines, limits and sums are `mtable`, `munder` and `msub`
  elements that MathCAT and Speech Rule Engine already read as rows, columns and limits.

One normal form, `pipeline/mathml_shape.normal_form`, is applied by the LaTeX writer, by the page
writer (`safe_html.sanitize_mathml`, so MathML stored earlier is also written clean) and to the
LaTeXML source MathML at ingest:

- A function name is one identifier, `<mi>`: `sin`, `cos`, `max`, `det`, `gcd` and `lim` are one
  `mi`, never `s` `⁢` `i` `⁢` `n`, which a reader spells; the limits of `\max_x` and `\lim_{x\to 0}`
  stay a script on that `mi`. `Pr` is one name like the others: `\Pr`, `\operatorname{Pr}` and
  `\mathrm{Pr}` are `<mi>Pr</mi>` and are read "probability". An italic run `Pr` stays two letters
  (the Prandtl number is not the probability).
- A name that is not a standard function is marked by the reading, not guessed by the
  converter: the reading prompts (`models/prompts/`, each prompt that asks for LaTeX) tell the
  model to write an upright, bold or sans-serif name as `\operatorname{...}` and a word, label or
  unit as `\text{...}`, and italic letters stay separate symbols unless the page plainly writes a word.
- `\operatorname{...}`, `\operatorname*{...}` and a name inside or around a weight command
  (`\mathbf{\operatorname{rref}}`) are one `mi`, the same as a TeX function name; spacing commands
  and inner fonts in the argument are dropped, hyphens and digits stay (`SHA-256`,
  `NFA-to-GNFA`), and the weight is not kept (`pipeline/operator_names`, written around
  latex2mathml, whose own tokenizer takes letters only and wrote an empty `mo` for the rest).
- The pass reads a command only where latex2mathml does: `\operatorname` after an even run of
  backslashes (`\\operatorname{rank}` is a line break and letters, as in TeX); nothing inside the
  arguments the library takes as text (`\text`, `\textrm`, `\mbox`, `\hbox`, `\tag`, ...), inside
  `\verb` or in a comment; and a name is put back only into the `<mo>` the library wrote for
  `\operatorname`. If a marked name does not come back exactly once, or the placeholder
  (`qzxjkvwq` and the number of the name in letters, a run of consonants no reading writes by
  chance) is left anywhere in the output, the writer raises `LatexConversionError` instead of
  showing it.
- An argument that is not a name (`\operatorname{log_2}`) is set as upright maths. An empty
  `mo`, `mi` or `mn` is a failed check (`mathml.structure`, `empty_token`), except what is
  empty on purpose: a null delimiter (`\left.` and `\right.`, an `mo` with `fence` or `stretchy`),
  the empty base of a script (`{}^{14}C`, `x'`), and a token that is only no-break spaces.
- A name of two letters or more that the converter finds as `<mo>` (LaTeXML or a stored page) is
  written as `<mi>` too, so the speech, the comparison with a gold MathML and the scorers see
  one form (`core.mathchars.is_name_text`). A single letter stays an operator (`<mo>T</mo>` in
  `A^T`, `<mo>d</mo>` in a differential), and so do the words that join two things
  (`WORD_OPERATORS`: `mod`, `and`, `or`, `xor`, `not`, `if`, `iff`, `in`, `choose`,
  `otherwise`), which are one list for the normal form, the scorers and the speech.
- An upright word is one token: `\mathrm{Hz}`, `\text{min}`, `\operatorname{rank}` and a stored
  `<mi>` per letter are one multi-letter upright `<mi>`, on the page and in the speech (the
  speech runs the same normal form on any MathML it reads: a stored reading, a table's, Listen's,
  a book's), so the alt text and the page say the same about a name.
- A name applied to an argument carries the function application, the invisible operator
  U+2061 (`<mo>&#x2061;</mo>`), right after it, decided once on the MathML as given
  (`mathml_shape.applies_to_argument`). A name written as an operator (`\min`, `\det`,
  `\operatorname{...}`, `<mo>min</mo>`) is applied when an operand or a group follows
  (`2\min x`); a name written as letters (`\mathrm{min}`, `<mi>min</mi>`, an upright name of
  TeX's list, `core.tex_functions`) only when a group follows it closely: a bracket, `\left(`,
  `|x|`, `\|x\|`, an `mfenced`, a script on a group. A space before the group, or a number and a
  space before the name, says what the letters say: `5\,\mathrm{min}\,(\text{approx})` is "5
  minutes (approx)", `2\mathrm{min}(a,b)` is "2 minimum open parenthesis ...". A name that is
  also an element (`Pr`, `Re`) keeps its function marker and its word unless the row has
  chemistry evidence other than the name itself and its own brackets
  (`\mathrm{Pr}(\mathrm{NO}_3)_3`: the element, no function application on the page;
  `\mathrm{Pr}(s)` and `\Pr(A)+\Pr(B)`: the function), and a name the markup writes as letters
  with no group after it is spelled (`\mathrm{Re}` alone is "R e"). The speech never reads a marked name as a unit. The scorers drop the
  marker with the other invisible operators (`eval.equations.normalize`, which keeps it only
  with `for_speech=True`). Speech Rule Engine reads it as a function application: ClearSpeak says
  "of" between the name and its group (`rank A` is "rank of A"), MathSpeak says nothing for it.
- A unit written upright after a quantity is a unit, whole: the token is the unit when it is one
  (`\mathrm{mol}`, `\mathrm{Hz}`; "Fe" is never an F and an e), and it never ends inside
  letters typed together (`2\,\mathrm{CO}` is "2, C O", not two coulombs and an O, while
  `2\,\mathrm{C}` and `500\,\mathrm{MW}` are units). A quantity is a number
  (`2\,\mathrm{h}`), a number times a constant (`2\pi\,\mathrm{rad}`) or a variable after a
  space when the token is a unit word of two letters or more (`n\,\mathrm{mol}`; one letter
  after a variable is a letter: `n\,\mathrm{F}\,E` is "n cap F cap E"), and a spaced run after a
  decimal reads whole (`9.8\,\mathrm{N/kg}`); a measurement over a unit is one measurement
  (`\frac{2\,\mathrm{m}}{\mathrm{s}}` is "2 meters per second"); a thin space between units is
  a product (`kg\,m/s^2`). A token that is an element symbol too (`C`, `H`, `K`, `S`, `Pa`,
  `Cd`) is the unit when a space separates it from the number (`2\,\mathrm{C}` is two
  coulombs) and the element when it is tight against a whole number (`2\mathrm{C}` is two
  carbon); a pure element (`Fe`, `Na`, `Mg`) is never a unit. A script on a name that takes
  limits is said (`\max^2 f`: "the maximum squared of f").
- A degree sign before a scale is one unit: `25\,^\circ\mathrm{C}` and `98.6^\circ F` are the
  number and `<mi mathvariant="normal">°C</mi>`, which MathCAT says "25 degrees celsius" (it
  said "cap c pre super degrees": the converter writes the degree as a script on an empty base
  or a space). A degree on an empty base with no scale after it goes onto the number before it
  (`30\,^\circ` is "30 degrees"); an isotope's empty base (`{}^{12}\mathrm{C}`) is not touched.
  A degree sign typed on a letter (`E°`, `\Delta G°`) is its script, the same MathML as `E^\circ`.
- A script stands on what it belongs to: the mass number of `-^{18}\mathrm{O}`, `\delta^{18}\mathrm{O}` or
  `(\alpha,\gamma)^{19}\mathrm{Ne}` moves from the sign or bracket before it onto the element after it
  (`free_scripts`). A power that no element follows (`(x+1)^2`, `x =^{2} y`) stays where it is.
- Nothing in a quantity is a function: after a number, a space and unit or species words, an
  upright token before a bracket gets an invisible times U+2062 (`<mo>&#x2062;</mo>`), so
  `4.7\,\mathrm{g}\,\mathrm{K}\left(\frac{1\,\mathrm{mol}}{39.10\,\mathrm{g}}\right)` is "cap k
  times" and not "cap k of" (`mathml_shape.mark_quantity_products`). A function name keeps its
  application (`f(x)`, `\max(a,b)`, `5\,\mathrm{min}(a,b)` are unchanged), and letters an
  invisible times parts are not joined into one name (`m⁢s` is metres times seconds, not
  milliseconds). Letters are joined only in a row: a script's base and its subscript are two
  places, so `\mathrm{K_a}` and `\mathit{v_x}` keep their subscript ("cap K sub a"; before,
  `<msub><mi>Ka</mi></msub>`, a script with no subscript, read "K a").
- A unit with a Greek letter is one token. `\mu` and `\Omega` are typed in maths, outside the
  text group of the rest (`5\,\mu\text{m}`, `10\,\text{k}\Omega`), and used to stay an italic
  variable beside a word ("5 mu m"). In a measurement (a number, then units, also in a fraction)
  the prefix and the unit it touches are joined (`µm`, `kΩ`), and an ohm alone after a space is
  upright (`mathml_shape._join_greek_units`): "5 micrometers", "10 kilohms", "4 ohms". The
  prefix is written as the micro sign U+00B5, because MathCAT reads "μm" with the Greek letter
  as letters. A `\mu` with no number before it, or before an italic letter (`\mu m g`), stays a
  variable, and so does an `\Omega` that touches its number or a variable (`2\Omega t`).
- A compound unit typed as one text (`3\,\text{m/s}^2`) is a token for each unit and an operator
  for each sign, the power on the last (`mathml_shape._split_unit_texts`). MathCAT names one unit
  to a token: it said "m/s squared" and now says "metres divided by seconds squared".
- What the speech reads as a unit is marked for the reader: the page writer
  (`safe_html.sanitize_mathml`) runs our own reading once and writes `intent=":unit"` on each
  token whose unit name it said (`speech.spoken_hints`), so MathCAT says "metres seconds to the
  negative 2 power" and "kilo-grams" where it said "m s" and "kg"; a token our reading says as
  a letter is not marked (the `K` of "0.12 moles K", potassium, which MathCAT would call
  kelvins, and the letter of `5\,\mathrm{J/kg\ K}`). The mark is the writer's
  own: `:unit` in stored or model MathML is refused like any intent other than the chemistry
  two, and the EPUB drops every `intent` in maths (epubcheck refuses the attribute).
- Two more readings are marked the same way. A value with its uncertainty, `36^{+5}_{-4}` (a
  number, or a letter with decimal amounts, with signed amounts of opposite signs), is "36, plus
  5, minus 4", not a subscript and a power; the page writes `intent="_($v,$p,$m)"` with an
  `arg` on each part, and MathCAT says "36 positive 5 negative 4". The circled dot as a
  subscript (`M_\odot`) is "sun" in both, `intent="sun"`; between two terms it keeps its name.
  Signed whole numbers on a letter (`T^{+1}_{-1}`) are indices, and on a bracket or a bar limits:
  both read as before.
- A row is chemistry only with evidence, decided once for the page and the speech
  (`chem_mathml.has_evidence`; docs/chemistry.md, "MathML shape"). One upright capital with a script
  (`\mathrm{C}_1 e^x + \mathrm{C}_2`, `\mathrm{B}_0`, `\mathrm{K}_5`) is a constant or a name and one
  upright `e` with a power (`3\mathrm{e}^{i\pi}`) is Euler's number, each read as the capital with its
  subscript or the letter. Which brackets hold a species is decided once for an expression, every
  bracket or none (docs/chemistry.md, "Reading it aloud"). Capitals in an `mtext` that spell element
  symbols (`NO`, `CO`) are said as letters.
- TeX's function names are one list, `core.tex_functions` (the 32 names the LaTeX kernel defines,
  the ten of them that take limits, and the one name added, `mod`). The speech tables, the
  name pass, the canonical form, the layout's maths words, the slide text rule, the allowed
  command list and the scorers' name patterns read it or derive from it, and each says what it
  adds or leaves out.
- A cell the writer left empty in the LaTeX carries `data-typed-empty="true"` on its `mtd`,
  only in a table where an entry is what an empty cell is: the matrix family, an `array` of two
  or more columns, a one-column `array` inside fences (a vector), `cases`
  (`mathml_shape.mark_typed_empty_cells`, written only by the LaTeX converter; kept by
  `serialize_mathml`, the sanitisers and, for the speech, `normalize`). A `data-*` attribute is a
  global attribute of MathML Core, so no renderer or screen reader reads it. The speech says
  "blank" for a marked cell and counts it (`row 1: a, blank`; "the 3 by 1 column matrix; row 1:
  1; row 2: blank; row 3: 3"). An empty line of `gathered`, of a one-column `array` that is not
  fenced and of `aligned` is spacing, as is the space after a row break (`\\[2pt]`, never read).
  An unmarked empty cell (book MathML puts an empty column after every entry) is said only
  inside a column that has an entry; a column or a row of them is layout spacing. A typed cell
  is never guessed away (a trailing `&` is read as the blank it typed), and bars round a table
  that is not square make a matrix (`\begin{vmatrix}1&2&3\\4&5&6\end{vmatrix}` is "the 2 by 3
  matrix"). A `\multicolumn{n}{spec}{x}` is one cell with `columnspan` n. Braces around a table
  are a matrix fence (`Bmatrix`). A lone `{` is cases when the writer wrote `cases`: the
  converter records the environment (`data-cases="true"`, from `mathml_shape.record_tables`),
  and a `cases` whose rows are aligned equations (`x+y&=1`) is a system. A brace drawn round any
  other table (`\left\{\begin{array}...\right.`) is "of the values, row 1: ...; end values" right
  after a function of a set of values (`\min`, `\max`, `\gcd`), when no row has a condition; a
  system when aligned; cases when every row
  is a value (no relation-class operator, no condition word: `|x|`, `\sum` and a text are values)
  and a typed condition (a relation or a word such as "if" or "otherwise" after it);
  a matrix when every cell holds a plain value; otherwise read as written ("brace, row 1: ..."),
  never "matrix" and never "cases". A condition gets "if" only when it states one, and a cell that starts with a relation
  (`\in A`) goes on with the value; a `cases`
  cell of plain values is read as written. An augmented matrix says its bar where the
  column changes ("row 1: 1, 0, vertical line, 5"), and a matrix ruled into blocks its lines both
  ways ("row 1: cap A, vertical line, cap B; horizontal line; row 2: ..."); a bar in a ruled or value
  table with no brackets (`\begin{array}{c|c}`, `\hline`) is not said.
- A slash that is notation (Feynman's `\slashed{p}`, `\not p`, `\not\partial`) is drawn as the stroke
  of `\cancel{p}` is, one `menclose`, and carries `data-slashed="true"`: the speech says "slashed p"
  for it and "crossed out p" for work struck out.
- Every `mtable` the converter writes carries `data-aligned-rows`, "true" for the rows of one
  equation and "false" otherwise, from the environment it rewrote (`aligned`, `align`, `split`,
  `gathered`, an `array` set up as `a & = & b`): the speech reads it and never decides it. MathML
  with no record (a book's, stored before it) is guessed once, in the normal form
  (`mathml_shape._guess_aligned`): the whole equation with its columns aligned, or a cell that
  begins with a relation. The rows of an equation have no marked empty cells: an empty one is
  alignment.
- `\Big.`, `\bigl.`, `\Bigr.` and `\middle.` are the null delimiter `\left.` is: an empty
  fence, drawn and read as nothing (the converter wrote a period).
- A table has as many rows as the LaTeX wrote. latex2mathml drops the last row when its final
  cell is empty (`\begin{pmatrix}1&2\\3&\end{pmatrix}`); the writer puts `{}` in such a cell
  first, and `check_mathml(mathml, latex)` fails a table with fewer rows than the LaTeX
  (`lost_row`).
  `\mathrm{Cov}` and `\mathbf{LUx}` stay one `mi` per letter, because TeX does not say whether
  they are a name.
- A bold number keeps its bold, as a bold letter does: `\mathbf{1}` is `𝟏`, "bold
  1", and `\mathbf{0.66}` is said "bold 0.66". A digit in a script is an index: not styled, and no
  `mathvariant="bold"` on `mn` (the double-struck digit symbol stays).
- A converter attribute that no engine or MathML Core uses is dropped (`mathvariant` on `mo`).
- A prime is an operator in the superscript, `<msup><mi>f</mi><mo>′</mo></msup>`, not an `mi`.
- Every table carries `data-aligned-rows` ("true" for the rows of one equation, "false" for a
  matrix, a ruled table, an array of entries), so the page and the alt text agree on what a table is.

The stored speech of a document made before this is not rewritten; the page's MathML is.

Both engines are run offline by `scripts/screenreader_speech.py` (`docs/eval.md`, "Speech under
screen-reader engines"). That is not a listening test: VoiceOver is not covered, and the
engines' settings are the defaults. The test with a person is D5 of
[device-checks.md](device-checks.md).

## Headings

Levels come from the heading fixes (WP2), which already repair the outline. A reviewer
rejecting a heading (or a heading fix that failed) can reopen a gap the heading step had
closed, since rejected headings become paragraphs. So the assembler repairs the outline
once more, keeping the headings still open on a stack: a heading first closes those at
its own level or deeper, then goes at most one level below the one left open. The output
never skips down a level, siblings keep the same level, and the children of a rejected
heading move up together:

| From the fixes | Written |
|---|---|
| h1 Chapter, ~~h2 Section 1~~, h3 Sub 1.1, h3 Sub 1.2, h2 Section 2 | h1, p, h2, h2, h2 |

(Clamping to "previous heading + 1" alone would make Sub 1.2 a child of Sub 1.1.) The
first heading keeps its level; an outline with no gaps is written unchanged. The repair
is `assemble.Outline`; the review screen asks it (`would_write`) before saving or
accepting a heading level, refuses a level the output would show differently, and shows
the level the output writes when a change to an earlier heading moved it.

### One title (SW14)

A document has one title, said the same in every place and file: the student page's
`<title>` and `<h1>`, the Word and EPUB title, the Canvas and Cartridge names, manifest and
README, the download file name and the names in a "Download all" zip, the job page, My
documents and the batch table, feedback, the record, Listen, the share page and the delete
page. One function makes it, `assemble.document_title(override, raw, headings, filename)`,
which returns the text and where it came from (`DocumentTitle.source`), in this order:

1. `yours`: the title the instructor typed.
2. `pdf`: the document's own title, without its section number, when it is not generic
   ("Contents", "Overview") and not a file name written out (no spaces and an underscore or
   letters mixed with digits, such as "MIT6_0001F16_Welcome").
3. `heading`: the first heading that is not generic.
4. `file`: the file name without its extension, `_` and `-` read as spaces.
5. `stock`: "Converted document", only when there is nothing else.

`assemble.title_plan` keeps the one-H1 rule (below), so a single top-level heading that
is not the title still becomes the H1 and the page's `<title>`, and then the title is that
heading (`heading`). The web layer reads it through `documents.document_title(job)`
(`jobs.title_override`, the stored `jobs.result_title` and `jobs.filename`; no result is
loaded) and `titles.effective_title` for a caller with only the columns. `jobs.result_title`
is what the page writes without the instructor's choice (`documents.list_facts`, set
whenever a result is stored); a row from before is the PDF's own title until its result is
stored again, and shows the same words except where the page took a heading or the file name.
A page is made with the file name (`render_html(filename=)`); the pipeline does not know it,
so the worker marks a page whose title is the file name out of date and it is made again
from the stored result on first use. A combined document is titled by the file its parts came
from (`web.combine.title_of`), not by the first part's heading.

My documents and the batch table lead with the title and put the file name on the line
under it; when the title is the file name as written there is one line. The job page's title field
says where the suggestion comes from ("From the title in your PDF.", "From the first
heading.", "From the file name.", or "No title found: students will hear “Converted
document”. Type one.").

### One h1 (T3-13, SW6c)

A file has exactly one `<h1>`, and the title is said once (`assemble.title_plan`, one rule
for the page, the contents list, the EPUB, the Word file and Listen, which all read the
page). The title is the one the instructor typed on the job page, else the PDF's title as
`document_title` gives it ("One title" below). Two titles are the same when they match with case folded,
punctuation and spaces collapsed and the section number removed ("2.3 Kinematics" and
"KINEMATICS." are one title, `assemble.same_title`).

- The title is the same as the first top-level heading of the repaired outline: that
  heading is the `<h1>`, not moved, and nothing is added.
- Otherwise, when the outline has exactly one top-level heading, it is the `<h1>` (a title
  the instructor typed is never replaced by a heading: it is added as below).
- Otherwise (no top-level heading, or several and none the title) the title is written as
  the `<h1>` and the headings move down under it, so the shallowest is an `<h2>` (capped at
  `<h6>`): a slide deck's slide titles are `<h2>`. When the H1 is a heading of a slide deck
  (several top-level headings), its own section stays where it is and the rest move down.

`<title>` is always the H1's text. The stored levels never change: the move comes after the
repair above, so the review screen's levels (`would_write`, "In the document: level N") are
the levels before it: in a slide deck its numbers are one less than the file's. Word drops
pandoc's title paragraph when it is the same title as the first heading
(`export_docx._drop_title_paragraph`, the same comparison), so a title that differs only in
case is not read twice there either. The "About this
version" title is a labeled paragraph, not a heading: the `<footer>` is named by it
(`aria-labelledby`), so a screen reader user reaches it as a landmark, and it is not a
section of the document's outline.

## The note for students ("About this version")

The file ends with a short note for the people who read it, a labeled `<section>` at the
end of `<main>` (`id="about-conversion"`, MF7 of the UX review). It is inside `<main>` so every
output made from the page gets it from the same markup: pandoc reads only what is inside
`<main>`. It is a region landmark named "About this version", not a heading, so the outline is
unchanged. Its sentences are the summary's
(`pipeline.checked`, docs/web.md "What was checked"), made by `pipeline/checked_words.py`,
so it says no more than was done. It has no review screen's words ("needs review",
"rejected"). In order:

- what this is: "This is a web version of a PDF from your course, made with ReadableSTEM, a
  tool that assists with accessibility." The noun is the source's (`checked_words.source_noun`,
  the one function every surface that names the file uses): "PDF", "LaTeX source", "LaTeX
  slide deck", "Word file". The medium is the file's: the EPUB, Word, Canvas and Common
  Cartridge files say "an EPUB version", "a Word version", "a Canvas version", "a Common
  Cartridge version" (`assemble.with_medium`, done on the finished page, so the page itself
  is unchanged). Then how many equations a screen reader can read:
  "Its equations are written so that screen readers can read them aloud." when all are, "2
  of its 5 equations are written so that screen readers can read them aloud; the others are
  pictures." when some are, nothing when none is (the pictures sentence says so);
- what a person reviewed, in one of three forms: "This version has not been reviewed by a
  person." until someone makes a decision; "Your instructor reviewed 3 of 5 items the tool
  flagged, on October 9, 2026."; and the same with " 1 item was kept although a check found that
  it differs from the original." after such an answer. An optional note nobody opened is
  among the flagged parts and never among the reviewed ones. The date is the day of the
  last decision (`render_html(checked_on=...)`, which the job page's re-render reads from
  the review log); with no recorded decision (decisions carried from an earlier
  conversion, the pipeline) there is no date. When the page count is known
  (`render_html(pages=...)`), the pages-left-out sentence says "(7 of 8)";
- when something is a picture of the original, how many: "4 parts could not be converted
  and are shown as pictures of the original, marked "Not converted" or "Needs a
  description": ask your instructor for a version you can read." (for a LaTeX source,
  "shown as they were written in LaTeX"); an equation of a Word or LaTeX file has no picture,
  so the sentence about equations the reader cannot make into MathML ("the others are shown
  as LaTeX text") never says picture; when whole pages are kept as images, which ones
  (`assemble.kept_pages_note`);
- when pages were left out, which: "Pages 2, 3 and 4 (3 of 8) of the original PDF were left
  out of this file.";
- when pages were read from an image of the page: "Page 2 was converted from an image of the
  page: it starts with a note and the original page to check it against."
  (`assemble.image_pages_note`);
- "If something is hard to read or looks wrong, tell your instructor.";
- an optional plain-text `source_note`, such as an OpenStax attribution;
- when the caller gives a stamp (`render_html(stamp=assemble.Stamp)`), the last line, "Version
  b9487b-12, November 10, 2026" (`<p class="about-version">`): which version of the document
  this file is. See "The version id" below.

The note says "reviewed" for what a person did and never "checked" (the tool's checks are
"structure checks", and they are not mentioned to students). Model cost is not in the HTML:
the file is meant for students.

### The version id

Two copies of one document can be told apart (WS20.1). The id is the first six characters of the
job id, a hyphen and a count of the changes that have reached the document's output
(`jobs.output_version`, from 1): `b9487b-12`. The date is the day (UTC) of the last change
(`jobs.output_changed_at`), written in full with no time. The student file says both in its About
note and its head (`readablestem-version`, `dcterms.modified`); the Word, EPUB and Canvas files
carry the note's line because they are made from the same page, and nothing is added to their own
metadata. The job page shows the same line to the owner and a reviewer. The
assembler takes the stamp as a parameter and reads no clock and no database: the web app passes
`web.output.stamp_of(job)`; the command line has no job, so it gives none and its files say
nothing of a version rather than invent an id. Which changes count is in docs/web.md "The output
version".

The same statement opens the page, in `<main>` before the content, when nobody has reviewed
it or a part is a picture or left out: a `<section id="checked-notice"
aria-labelledby="checked-notice-title">` (a region named "Before you read", no live role, so
it is read once in the page's order) with the statement and a list of links: "About this
version", one per picture ("Part 1 not converted: equation, page 3", numbered so no two
links have the same name; after ten, the rest are counted) and "Which pages were left out".
The statement is also in the head, `<meta name="readablestem-summary">` (plus
`<meta name="readablestem-access-sufficient" content="textual">` when the text alone is
enough), for the files made from the page. Cost is in the result JSON (`DocumentResult.stats`) and the CLI summary.

Text the tool writes (notes, labels, the student note) carries `class="readablestem"`. The
`banned_wording` check reads only that text, so course content that legitimately uses
words like "compliance" (beam flexibility in mechanics) is not flagged.

## Styling

About 100 lines of inline CSS, all of it in one module, `pipeline/student_sheet.py`. The sheet
is a set of named parts: the core every page has (base, headings, equation, lists, hidden
text, figure, kept picture and notice, about, skip link, then the narrow-screen, print and
dark blocks), and the parts a page gets only when it uses them (code, definition list,
table, contents list, page marker, footnote, figure description, stacked scripts, struck
text, colored text, the print fit of a wide equation, the image-page note). Three builds
are made from the parts: the screen build is what the page carries; the EPUB build
(`student_sheet.epub`, below) is the same text cut by the EPUB writer; and what the Canvas
export may carry into `style` attributes (`student_sheet.CANVAS_PROPERTIES`) is defined
beside them.

- the type scale, in em of the 1.125rem (18 px) text: h1 2 (36 px), h2 1.5 (27), h3 1.3
  (23.4), h4 1.15 (20.7); h5 and h6 stay at the text's size, never under it, and are told
  apart from it and from each other by weight and style (h5 bold, h6 bold italic). Captions,
  the notes beside a kept picture, footnotes and page markers are one step smaller, 0.9 em
  (16.2 px), with more room above a caption. No text on the page is under 14 px; the
  stacked scripts of a nuclide or an ion are 0.8 em (14.4 px), and a script inside a script
  (`sup` in `sup`, `sub` in `sub`, and the mixed pairs) takes the size of the script it is in,
  not another step down (`sub sub, sub sup, sup sub, sup sup { font-size: inherit }` in the
  sheet and in `app.css`; the browser's `smaller` gave 12.5 px). The exception is the scripts
  inside math, which the browser sizes by script level and no floor is set for: measured in
  Chromium 156 with the student sheet at the default text size (18 px), the math is 19.8 px
  (1.1 em), a first-level script 13.9 px and a second-level script 9.9 px (the same at 1280 and
  390 px wide). A floor would make a second-level script as large as a first-level one, and the
  size is how math says "this is a script of a script"; the reader's zoom and the text-size
  setting scale all three together. The scale is the same
  in the EPUB (sizes are relative there, so it follows the reader's own text size) and in
  the standalone Canvas page; the Canvas page for pasting leaves heading sizes to Canvas's
  own theme (rules on bare `h1` to `h6` are not carried into it). The Word file is made by
  pandoc and takes none of it;
- system font at 1.125rem with 1.6 line height, a 42rem column, near-black on white
  (about 17:1 contrast; for a dark scheme see "Dark colors");
- images at their printed size (PDF points x 96/72) and never wider than the column; an
  equation kept as a picture is the exception ("Equations kept as pictures" below);
- display equations scroll sideways inside their `.equation` box when wider than the
  screen (see "Wide equations");
- block math keep the browser's own `display: block math` and centring (overriding
  `display` on `<math>` breaks MathML layout);
- lists with a hanging indent for printed markers (reset for anything nested in such an
  item, since `text-indent` is inherited), equation numbers to the right of their
  equation, and a `visually-hidden` class (clipped, not `display: none`, so screen
  readers still read it);
- a visible `:focus-visible` outline and a print block (below, "On paper");
- only in documents that have one: a figure's folded description (a bold summary with
  the browser's own marker, no new colors) and table rules.

Documents with rebuilt tables get the table rules.

### Dark colors (T3-14)

`:root { color-scheme: light dark; }` lets the browser choose its own scheme for what the
file does not style (links, scrollbars), and a `@media screen and (prefers-color-scheme:
dark)` block sets the file's colours for a reader whose browser asks for dark: `#121212`
page, `#ececec` text (about 15:1), the dashed boxes of unconverted items and the notice
in `#ffa066` and the focus ring in `#8ab4f8` (both above 3:1 on the page), a thin
`#8c8c8c` edge on pictures (they are white-backed crops and would otherwise be a bare
white block), and dark versions of the code block and table rules (borders `#767676` and
`#a6a6a6`). MathML takes the text color (nothing sets one on it), so equations follow the
scheme. Pictures are not inverted: a figure's colors mean something. The block is
`screen` only, so printing a file from a dark browser gives dark text on white paper.
Features add their dark rules to their own CSS (code, tables), so a document pays for
what it uses. `tests/test_assemble_dark.py` runs axe in both schemes in Chromium (browser suite).

## Checks

`html_checks.static_checks(html)` returns one `Check` per rule, passed or not:

| Check | Code when it fails |
|---|---|
| `html.lang` | `missing_lang` |
| `html.title` | `missing_title` |
| `html.main` | `main_count` (not exactly one `<main>`) |
| `html.heading_order` | `heading_skip` |
| `html.heading_text` | `empty_heading` |
| `html.img_alt` | `img_missing_alt` (`alt=""` is allowed) |
| `html.img_alt_content` | `empty_alt_content` (`alt=""` outside `class="decorative"`, since 2026-11-11) |
| `html.unique_ids` | `duplicate_id` |
| `html.list_structure` | `list_structure` (an `<li>` outside `<ul>`/`<ol>`, or an element other than `<li>` or text directly in one; axe's `list` and `listitem` rules) |
| `html.math_display` | `math_missing_display` (warning) |
| `html.self_contained` | `external_resource` (a link's `href` is not a resource; the link rules check it) |
| `html.wording` | `banned_wording` |
| `html.table_headers` | `table_no_headers` (a data table without `<th>`; documents with a table only, like the four below) |
| `html.table_header_scope` | `th_without_scope` (unless the `<th>` has an id and its table uses `headers`) |
| `html.table_header_text` | `empty_th` |
| `html.table_caption` | `table_caption_missing` (warning: a "Table N" paragraph beside a table with no `<caption>`) |
| `html.table_layout` | `layout_table` (`role="presentation"` or `"none"` on a table) |
| `html.link_text` | `empty_link` (an `<a>` with no text or img alt in it) |
| `html.link_href` | `unsafe_link` (an `href` that is not http, https, mailto, or `#` and an id in the file) |
| `html.lang_tags` | `invalid_lang` (a `lang` value that is not a well-formed BCP 47 tag) |
| `html.characters` | `unreadable_character` (a character that is not text, or the gap that stands for one; see "Characters that are not text") |
| `html.sentence_holes` | `sentence_hole` (a page kept for unread content only: a lone stop or a dangling "the -x" in its text) |

`html_checks.axe_checks(html)` runs the vendored axe-core 4.14.0
(`src/readablestem/pipeline/vendor/README.md`) in headless Chromium with the `wcag2a`,
`wcag2aa`, `wcag21aa` and `wcag22aa` rules (`AXE_TAGS`; `wcag22aa` is axe's WCAG 2.2 AA set,
in 4.14.0 target size, 2.5.8). Run on the output fixtures (the golden files, the LaTeX
conversions, the test documents of the browser suite) it reported nothing in light or dark
colors, so no change to the output was needed for it; the one violation it did report while
the navigation was written (`aria-prohibited-attr`: a role axe accepts on `hr` only) is why the
page markers are an `hr`. The page runs with networking off. Each violation
becomes `Check(name="axe.<rule>", code="<rule>")`, an error for serious or critical
impact and a warning otherwise; only rule ids and impact leave the browser, never page
content. Without Playwright or its Chromium it returns one
`Check(name="axe", passed=True, severity="warning", code="skipped")`. A run takes about
a second.

`convert_pdf` stores the static checks on `DocumentResult.html_checks`. The CLI prints them and writes them to
`--report`; the web app lists the failed ones on the job page and re-runs them whenever
it makes the file again after review decisions (once for a run of decisions: web.md,
"Review screen"). `static_checks(result.html)` is deterministic
and fast, so anyone holding only the HTML can recompute them.

## Characters that are not text (`pipeline/output_chars.py`)

No output holds a character that is not text: control characters, private-use code points
(a symbol font that gives no letter), noncharacters and U+FFFD. A screen reader says
nothing or "question mark" for them. `render_html` writes each one as
`<span class="flagged-inline readablestem">[unreadable character]</span>` (with `lang="en"` on a page in another language)
in the text, and as plain `[unreadable character]` in the title, attributes and math, so
the student hears where something is missing; `html.characters` then fails so the job page
says to compare those places with the PDF. The base64 of the embedded pictures is not
searched, since it can be nine tenths of a page and holds only letters: while `render_html`
writes and searches a page, a short mark stands in each picture's data URL (half of it random
and new for each render, so no document can hold one), and the pictures go in last;
`static_checks`, which gets a finished page, leaves out the base64 letters up to the closing
quote of a picture's `src` and reads everything else. Titles from `web/titles.py` and
`web/combine.py` are cleaned the same way, so file names and `contents.txt` are clean too.
Every export reads the page, and each checks its own built text again: Canvas (and so the
Cartridge) and EPUB refuse with the code `unreadable_character`, Word with the
`DocxExportError` of that code (its list styles, `word/numbering.xml`, are left out: Word
draws bullets with Symbol glyphs at private-use code points); the HTML file stays available.

## How `convert_pdf` fills it in

`pipeline/run.py`:

1. `layout.analyze` (raises `LayoutError` for unreadable, encrypted or too-long PDFs).
   The table detector runs only on pages that could hold a table
   (`tables.may_hold_table`, docs/tables.md "Which pages are looked at").
2. Page by page, on the calling thread (PyMuPDF is not thread-safe): crop each equation
   and figure from its own bbox (inline equations included), then queue its step on a
   `ThreadPoolExecutor(concurrency)`. Cropping page N+1 overlaps the model calls for
   page N.
3. Once every crop is made and the steps are at work, on the same thread:
   `text_pass.apply` (links, cross-references, the document and passage languages, and
   the count of colored passages; docs/layout.md "The text pass"; it sets `lang`,
   `lang_source` and its notices on the result, and never fails the run) and
   `heading_step.heading_fixes` on all elements (if it raises, every heading becomes
   FAILED `internal_error` and renders as a paragraph). Neither changes anything a step
   reads or needs a model, so they run while the models answer rather than before the
   first request.
4. Each step gets ~600 characters of neighboring text as untrusted `context_text`: for an
   inline equation, its paragraph or list item around the marker (`[this equation]`
   marks the spot); otherwise the end of the previous text element (paragraph, heading or
   list item) and the start of the next. Other
   markers become `[equation]`.
5. A step that raises becomes FAILED `internal_error`; a crop that fails, FAILED
   `crop_error`. Only the exception type is logged, never its message (it may quote the
   document). The exception is a misconfigured run: `config.ConfigError` (no
   API key for the provider; the client reads it on its first request) or
   `pricing.UnknownModelError` (an unpriced model) would fail every element the same
   way, so the first one stops the run (queued steps are cancelled, nothing new starts)
   and `convert_pdf` re-raises it. The CLI turns it into `error: ...`; the web worker
   fails the job instead of storing a document with everything flagged.
6. The first `BudgetExceeded` (or a step returning reason `budget_<scope>`) stops new model
   work: queued steps are cancelled, and everything not yet processed becomes FAILED
   `budget_<scope>` with its crop kept. Calls a step made before the refusal were billed,
   so a recording wrapper around the client keeps them on the FAILED fix.
7. `progress(pages_done, pages_total)` runs on the calling thread when all of a page's
   steps have finished, and `stage_progress(ProgressEvent)` as each stage starts and
   moves on: "layout" (when analysis starts, then with the pages and the elements found
   per kind), "equations", "figures" and "tables" (their totals first, then after every
   element: scanned pages and failed crops count as done), "assemble" and "checks". An
   exception from either aborts the run.
8. Once the last crop is made, `layout.release(pdf_bytes)` drops WP2's cached copy of
   the PDF (also when the run fails), so a long-lived worker does not keep a user's
   document in memory until newer jobs evict it.
9. `pipeline.source_facts.measure` reads the PDF once more for the job page's
   comparison with the PDF (tagged, /Lang, title, bookmarks, pictures and, in a tagged PDF,
   pictures with alt text, links; from the elements and fixes: equations, those whose
   text layer loses a fraction, root or script, bold math letters stored as plain
   characters, tables). Numbers only; a fact it cannot read keeps its default, and it
   never fails the run.
10. `render_html` (with the caller's optional `notice` and `source_note`), then
   `static_checks`.
11. `pipeline.notices.from_fixes` derives the notices that follow from the fixes (a table shown as a picture, a scanned page, a color-only figure, a chart or diagram
   without a long description) and merges them with the
   others on `DocumentResult.notices` (one per code and element, or code and page with a
   count).

Stats: document `latency_ms` is wall-clock time for the whole run; page `latency_ms` is
the summed time inside that page's steps (pages overlap in the pool, so per-page wall time
would mislead). `prompt_versions` are the versions the calls actually used, else the
step modules' `PROMPT_VERSION`.

## CLI

`readablestem export epub FILE.html OUT.epub` is described under "The EPUB export" above, and
`readablestem export docx FILE.html OUT.docx` under "The Word export"; each exits 0 when the
file is written and 2 when the input cannot be read or turned into that file type or the
output cannot be written (a message on stderr, no traceback).

```
readablestem convert FILE.pdf [--out OUT.html] (--max-usd X | --fake) [--pages 1,3]
                  [--concurrency 4] [--fresh] [--report OUT.json] [--axe]
```

Without `--out` the file is written beside the input with its name and `.html` (`notes.pdf`
gives `notes.html`). A file with decisions still open is a draft, as in the web app: it opens
with the draft line, its notes are in the words for the person who checks it, and without
`--out` its name ends in `-draft` (`notes-draft.html`). With `--out` the name is kept and one
line under "Draft:" says the file is a draft because decisions are still open.

Each answer of the model that a real run could use is kept in a file of its own
(`cli.kept_answers`), in `$XDG_CACHE_HOME/readablestem/answers` or `~/.cache/readablestem/answers`,
which only you can read. The files hold the document's text; the next `convert` deletes those older
than 7 days. A later run that asks the same question gets the kept answer and pays nothing for it:
"Cost" and "Model calls" are this run's own, and a line "Kept" says what the answers used again had
cost (the JSON report's `stats` count both). A line "Answers" names the folder of the new ones. Another model, setting or prompt is another question.
`--fresh` asks for everything again and keeps the new answers; `--fake` keeps and reads none. Ctrl+C
sends no new request, waits for the answers already paid for, keeps them and ends with exit status
130; a second Ctrl+C ends the command at once.

`--max-usd` caps this run with an in-memory spend guard; `MAX_USD_PER_JOB` and
`MAX_MODEL_CALLS_PER_JOB` cap it too. Before converting, a real run checks that
the provider's key is set (`ANTHROPIC_API_KEY`, or `OPENAI_API_KEY` with
`MODEL_PROVIDER=openai`) and that its two models have prices: either problem is
`error: ...` and exit 2, and nothing is written. `--fake` uses the offline fake client
(no key needed); its answers are placeholders (an equation "x", a figure "Figure
(offline placeholder)" with an empty long description, a
one-cell table "Table (offline placeholder)", each a decision: `models.OFFLINE_DEFAULTS`),
so the HTML opens with the note "Offline test run: equations, figure descriptions and tables in
this file are placeholders from a fake model, not conversions. Do not publish it." Progress
("page 1/1 done") goes to stderr; the summary on stdout is content-free. A run with
`--fake --report notes.json --axe` (fake layout and steps, as in the CLI tests):

```
Pages:       1
Elements:    4 (1 headings, 1 paragraphs, 0 list items, 2 equations, 0 figures)
Fixes:
  kind        accepted
  heading            1
  equation           2
Model calls: 2
Cost:        $0.0044 (fake client, nothing billed)
Time:        0.0 s
Checks:      static 15/15 passed
             axe-core no violations
wrote /tmp/wp4-demo/notes.html
wrote /tmp/wp4-demo/notes.json
```

`--report` writes `{"result": DocumentResult without html, "checks": [...], "axe": [...]}`.
It contains document text, so treat it like the HTML.

When a limit stops the run, the summary names it, e.g. `Budget: stopped early
(budget_daily: the --max-usd cap for this run)`. The run cap is an `InMemorySpendGuard`,
which reports the scope `daily` because it stands in for the web app's daily cap.
`--out` and `--report` may not be the input PDF or each other.

`--concurrency` (at most 16; default `MODEL_CONCURRENCY`, 8, lowered to what `--max-usd`
can hold) is how many equation and figure steps run at
once. Every model request first reserves its worst-case cost and settles to the real
cost when it returns, so the reservations of the steps in flight count against
`--max-usd` until they settle. A small cap therefore fills before it is spent: with
`--max-usd 0.10` and 4 steps of about $0.02 worst case each, a real run refused a call
after $0.016 of real spend. That is why the default follows the cap; a number given with
`--concurrency` is used as it is, and when the run cap then stops a real run with more
than one step at once, the summary says so and suggests `--concurrency 1`, which reserves
one call at a time.

## Engineering limits (the source of the known-limits page)

The public known-limits page (`web/templates/limits.html`) states these in plain words.
Keep the two in step when a limit changes.

- An equation wider than the screen does not wrap: it scrolls sideways inside its own
  box (a tab stop when it may not fit a phone screen).
- NEEDS_REVIEW items look like converted ones in an export made before review.
- When the model cannot read a data table, it stays an image with its "not converted" note and a
  required decision. A table the detector misses (an unruled table of numbers only)
  stays in the text flow, sometimes read as a display equation; a grid of key terms
  printed with rules becomes a list of its terms.
- If one equation marker appears twice, the equation is rendered twice (the second
  without an id).
- A figure's long description and data table are folded on screen. On paper they print open
  where the browser can draw a folded `<details>` (`::details-content`: Chromium 131 and later);
  where it cannot, the summary says "open this description before printing" and they print
  only if opened first (not run in Firefox or Safari yet, WF44). A chart's data table read from the image is approximate (its
  caption says so).
- A PDF link over an image or a drawing (not over text) is not kept; neither is a link
  in a figure's caption. A link whose rectangle covers only part of a word links that
  part.
- Link text is kept as printed, also when it says nothing on its own ("click here"):
  only the instructor can reword it (the job page lists it in `#worth-checking`).
- Language detection needs about 100 letters of prose; a short handout of mostly math is
  assumed to be English unless the PDF says otherwise, and the job then waits for you to
  confirm the language. You can also choose the language when you upload. A passage is
  marked only when it is a whole paragraph or list item in another language (a quoted
  phrase inside an English sentence is not).
- Color inside figures stays in the image; color in headings is not kept.


## Review edits that reach the file (T3-5, T3-16)

- **A description in words** (`Fix.described`) is the alt text of an equation, table or page
  kept as an image, instead of the PDF's text marked not checked or the fixed words. It is
  cleaned and checked as alt text and escaped when written. The image is still labeled "Not
  converted."
- **Pages left out** (`DocumentResult.omitted`) are not in the file; the student note says
  "Page 1 of the original PDF was left out of this file." (`checked_words.left_out_sentence`), and an
  internal link or cross-reference to an element on such a page is taken off at render
  (`assemble._without_dead_links`).
- **A paragraph or list item left out** (`DocumentResult.left_out_blocks`) is not in the file,
  like the elements of a page left out, because it is moved out of the result's elements and
  the assembler never sees it; the student note counts it ("One paragraph or list item on
  page 3 of the original PDF was left out of this file.", `checked_words.left_out_sentence`)
  and says it with the pages left out. Links to it are refused when it is left out, so none
  dangles.
- **Edited words, a paragraph made a heading, a sidebar or a quotation, an added picture or
  equation** are ordinary elements and fixes in the stored result (a picture added by hand has the id `p3-x1` and a fix
  the reviewer made); the assembler writes them like any other.

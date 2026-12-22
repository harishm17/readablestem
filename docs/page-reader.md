# The page reader

Code: `src/readablestem/pipeline/page_reader*.py` (the request, the answer, the build, the pass),
`pipeline/reader_route.py` (which pages it takes); tests: `tests/test_page_reader_route.py`,
`tests/test_page_checks.py`. The setting is `FEATURE_PAGE_READER`; it is on in production since 2026-12-12 UTC
(`PAGE_READER_SCANS` since 2026-12-13 UTC).
The measurement reports (S3 page checks, S4 graded run, OP-40 display equations) are working
notes of wave 17 and are not in this repository; this page gives their numbers, each with its
sample size, and says what they do not show.

## What it does

For a page the text layer cannot explain, the reader sends one model call with a picture of the
whole page (200 dpi) and the page's own text lines. The model answers with the page as HTML in a
small closed vocabulary (headings, paragraphs, lists, tables, display and inline maths,
figures, notes) and a short report (what it left out, what is unreadable, notes for the
reviewer). The answer is built into the same elements and decisions every other page makes, so
the review screen, the exports and Listen work on it unchanged. A figure it describes is looked
at again from a 400 dpi close-up; the close-up replaces the first description only when its
answer parses. An answer that cannot be used (a refusal, no closed page, a build error) sends
the page the image-page way, which is today's path; a page whose answer ran out of room is read
again as two halves, both at the same time.

## When it runs

Layout decides once, before it joins paragraphs over page breaks (`reader_route`), and records
the decision on the result (`page_routes`):

- **R1**, visible content with no trustworthy reading: a scanned, picture-only or handwritten
  page, a scan with one typed line, vector ink, a page with more drawings than the cap, a typed
  page with handwriting regions or something painted that nothing was read from, text turned
  into outlines under a recognition layer, a page whose reading failed. R1 pages are read only
  with `PAGE_READER_SCANS=true` and when the job asked to convert scanned or handwritten pages.
  With `PAGE_READER_SCANS` off (the default), the reader never reads an R1 page: the
  image-page pass reads it, or leaves it as layout did, exactly as with the reader off. An
  R1-reason page that also holds maths is read, as an R2 page (with
  `PAGE_READER_NO_MATH_PAGES`, so is one that holds a figure, a table or a gap in its text
  layer, as an R3 page).
- **R2**, typed maths the equation step would read: a typed page with an equation element
  (inline or display, except a bold letter in running text). R2 pages are read whenever the
  setting is on, whatever the job's choice, so a typed page with maths is sent as a whole page.
- **R3**, a typed page with no maths that the text layer cannot carry whole. Three reasons, in
  this order: `typed_figure` (layout made a figure element that is not a handwriting region or a
  page image), `typed_table` (layout made a table element) and `text_layer_gaps` (the page's
  text holds a mark for a glyph the PDF has no Unicode value for, the mark that becomes
  "[unreadable character]" in the output). A page is routed R3 only with
  `PAGE_READER_NO_MATH_PAGES=true` (default off, and off in production: no row is written for
  such a page and layout reads it, as before the route); with it on they are read exactly like
  R2 pages, whatever
  `PAGE_READER_SCANS` and the job's choice say, and the request for one is the request for an R2
  page. A page with maths is R2 and gets no R3 reason. A page
  with an R1 reason gets the R3 reasons after it, in `also`. A plain text page with a whole
  text layer stays with layout: it is right there, and costs about $0.0006 a page against
  about $0.024 for the reader.

  Why R3 (40 real typed course pages with no maths, each built by layout and by the reader and
  graded blind, 3 graders a page, an error counted when 2 of 3 confirmed it): of the 20 pages
  with a table or a figure, layout had a serious error on 9 and the reader on 1 (text inside a
  figure or screenshot left out or described wrongly, a table read wrongly or garbled, software
  output flattened into one line), and layout cost about as much as the reader on them (mean
  $0.048 against $0.059). Of 5 pages whose text layer had glyphs with no Unicode value, layout
  printed unreadable-character marks on all 5 (213 on one page) and the reader on none. Two of
  those 5 held maths that the maths route could not see for the same reason. Small samples from
  one set of courses: they do not show the rate on other documents.

A typed page the reader took (R2 or R3) whose words were held against its own text layer
(`page_reader_layer_check`) was not read from a picture (`image_page.held_against_layer`).

With the setting off, the decision is still recorded and nothing is asked. A fault in the
decision is logged by its error type and leaves every page to today's path.

## What students get

The page as the reader wrote it: its headings, paragraphs, lists, tables and figures, with the
maths as MathML and the figure descriptions as alt text and long descriptions. The reader keeps
what the image-page path loses: struck terms and the reasons written beside them, transcriber's
notes (a margin note, a slip in a question), blanks and checkboxes, and the medium (handwritten
or printed) of a block. A figure the reader says a description cannot serve (`data-enough="no"`)
is a decision, and only facts it read as printed reach the student's page; an estimated fact
waits for a reviewer. The marks it makes where it was unsure are not on the student's page.

## What the reviewer sees

- **Decisions.** Each block that the reader marked unsure asks (`reader_doubt`); so does a
  figure whose description is not enough, a table or equation the existing steps ask about, and
  a display number that disagrees with the page's label. Each is an ordinary card with the
  reading and, where the reader gave one, the other reading.
- **Two readings of a display on a page with no text layer.** The reader's reading of a display
  equation is the one served; the equation step still reads the crop, and the crop's reading is
  the second reading. When the two agree the equation carries a passed note; when they differ it
  is a required decision that shows both (`reader_crop_mismatch`; `page_reading_mismatch` is the
  case with one reading shown), and one action picks the crop's. "Read again" makes the new crop
  reading the proposal and offers the reader's as the other one. On a typed page the
  reader's reading is served with no crop call. (Before wave 17's S5 the crop's reading was the
  one served on pages with no text layer; "What was measured" says why that changed.)
- **Doubt marks are reviewer-only.** The reader's doubts (what it was unsure of and the other
  way it may read) go on the reviewer's cards and never on the student's page: they were
  needed about a third of the time and cover few of the real trouble spots (see below).
- **One page note for words the build could not place.** A label the page prints (an answer
  option's number, a figure's tick) that the build could not place, words the reader wrote
  outside its two answer parts (`outside_chars`), a chart's table that makes no grid or a second
  one (`words_unplaced`), and a report that is missing or cannot be read (`report_unreadable`: what
  the reader said it left out is unknown) each leave the same one optional note, which says it is
  about the page. Everything else the reader writes is kept somewhere: words between blocks are a
  paragraph, a block inside a list item or definition is a block after the item's words, blocks
  in a cell are its lines, any part of a figure is a line of its long description, a caption
  beside a table or figure is its caption (else a paragraph), a plain table in a figure with a
  description is a table after the figure, and an element the build drops (a script, a `math`)
  leaves a doubt mark. It sits on the page's first paragraph or list item; a page with none has it on its first table or figure;
  a page of only headings and display equations has it on the first of them once the steps have
  made their cards. The page's record counts the notes placed (`omitted_note_placed`), the ones
  made later (`omitted_note_deferred`) and the ones with no place at all (`omitted_note_unplaced`,
  a page with no block, or a block whose card was not made), so a flagged page never loses the
  decision without a count.
- **The ink check on a page read from its picture.** The image-page pass's check for ink no
  block accounts for (`image_page.omitted_regions`, one function for both routes) runs on each
  page the reader built from its picture alone (no text layer lines sent): the blocks' boxes
  are the page's elements' boxes, and a page with a block that has no box of its own is not
  judged (`ink_unjudged`). On reader scans the check caught 0 of 3 real loss blocks with 12 and
  16 false flags (OP-46 step 1), so a region is counted (`ink_regions`) and gives the page the
  optional note above, not a decision; `page_reader_build.READER_INK_CHECK_REQUIRED` makes each
  region the image-page pass's required decision (`omitted_region`) once a replay of recorded
  reader answers (`scripts/page_reader_ink_replay.py`, $0) catches at least 2 of the 3 known
  losses with at most 2 false flags on the 14 clean pages. `IMAGE_PAGES_OMISSION_CHECK=false`
  turns it off here as on the image-page pass.
- **The text-layer check (OP-46 step 2, Fix 2).** `pipeline/page_reader_layer_check.py` runs at
  $0 on each page the reader built that has a visible, cleanly decoding text layer (not rotated,
  under 5% undecoded characters, no hidden, covered or unseen text). It also runs on the pages
  of the image-page pass (`image_built`), where it can only count, never restore: those pages
  cite no layer lines. It aligns the page's words with the words of the blocks the reader wrote (word
  level first, then letters inside the gaps; digits count), leaving out page furniture (the
  lines layout's own ledger let go of as running heads, footers and page numbers, and a line of
  page digits at the edge), the margin band, the pictures' own text (lines in layout's figure
  boxes or the reader's figures that no block cites: a ruled table or a boxed example that a
  block cites is compared) and maths runs. A stretch
  with no partner is not a flag when it has `MOVED_MIN` or more letters and stands as a run of
  the same words in one stretch of the output that has no layer partner either (it moved within
  the page), when every line it touches is a line of `MOVED_MIN` or more letters
  found whole in the output (a moved line; a short one never counts), or when it is found as
  a run of words elsewhere in the document. A stretch the
  reader left out is put back (`layer_restored`) only when the layer's own words stand on both
  sides in one line, in one plain paragraph or list item that cites that line, with the aligned
  word at the offset being that word and no maths letter in the slice, so nothing is
  moved; every later offset in that element moves with it. A restore gets a "layer" note, which
  is the reviewer's: it is on the review screen ("Checked against the page's own text") and
  never in the student's file, and the job page counts the pages that have one
  (`layer_words_noted`, optional). The note prints the words put back, a power as `x^2` and
  never as LaTeX. Every other stretch is counted (`layer_unrestored`). Stretches sharing layer
  lines are one group, and a group of `DROP_MIN` (20) letters or more, one stretch or stretches
  holding `LINE_SHARE` of their lines' letters, or whole lines no equation cites (a table's
  row, whatever its size), is a lost passage: it becomes the required
  "writing the reading left out" decision (`omitted_region`) at its place, with a "layer" note
  of the page's words for the reviewer (not counted as words put back). Shorter groups are
  counted only: in a blind check of the notes on census pages (2026-12-11) 1 of 12 was a real
  loss, the rest words the reader wrote in another block, running heads outside the margin band
  and pieces of equations. A whole line found once among the output's own unpartnered runs, and
  whole lines of a figure's labels given in its description, are not flags, nor is a stretch
  whose two sides hold the same letters in another order (a right-to-left word the layer
  stores in pieces). The other way, words of a block the layer speaks for that the layer does
  not have, or that differ from its word by `EDIT_MIN` letters or more, are words the reader
  added or changed: unless the layer has them where it is not compared (a figure's or the
  margin's text, a maths run) or left them unpartnered elsewhere (a moved line), or they are
  the reader's own (LaTeX, notes, list markers, equation labels; a caption's formulas said in
  words), a run of `ADDED_MIN` such letters asks `layer_words_differ` on the block, with the
  words in a "layer" note (a heading has it once the steps have made its fix,
  `page_reader_layer_check.add_checks`). Lost stretches in one run of lines no block cites are
  one passage (one decision); a lost passage whose lines print a formula (more digits, signs,
  maths runs and lone letters than letters of words) and that no table cites is a display the
  reader left out (`LAYER_DISPLAY_REASON`), which the page's summary counts as an equation that
  is not MathML (`checked.converted`). Maths: blocks that share cited lines are one group, and
  in a group with an equation whose LaTeX's letters and digits the layer holds (`MATHS_SHOWN`
  of them, outside the group's words: a page that draws its formulas as pictures has none), the
  digits and the signs and relations of its lines are compared with those its reading prints
  (words, LaTeX, labels, markers; a hyphen next to a letter or between digits is an uncertain
  minus). A digit that differs asks the equation check's `symbol_mismatch`, a sign or relation
  `sign_mismatch`: on each equation that holds what the reading has too much of (any equation,
  when the reading only lacks something) and whose own characters do not stand in the lines, in
  order and spaces aside, as the reading has them; when all stand, on the first that holds it
  alone. An equation that stands only with other digits in the places of its own (digits
  exchanged between equations, which no count shows) asks `symbol_mismatch` too. The check
  reports and repairs only: a page it cannot judge is left as built and counted (`layer_skipped_<reason>`, `layer_skipped_failed`). The page's
  record also counts the letters compared (`layer_letters`), the flags (`layer_flags`) and the
  time in ms (`layer_ms`).

## What it sends, and to whom

A picture of each page it takes, with the page's text, and a 400 dpi close-up of a figure that
needs one, go to the model provider (Anthropic only: the setting refuses to start with another
provider) on `PAGE_READER_MODEL`. This includes whole typed pages with maths, a table, a figure or a gap in their text layer,
not only scanned or handwritten ones. The privacy page, the vendor line and the offices pages state it from one
row of `web/recipients.py` (`page_reader`), dated 2026-12-11 and starting 2026-12-12; a
production start with the setting on is refused before that day. Scanned, handwritten and other
pages that the reader takes only with `PAGE_READER_SCANS` have their own row
(`page_reader_scans`), dated 2026-12-12 and starting 2026-12-13. `docs/security.md` has the
table row. Requests carry no file name and no email, and the PDF itself is not sent.

## The flag

`FEATURE_PAGE_READER=true`, with `FEATURE_IMAGE_PAGES` as the job's choice for R1 pages.
`FEATURE_PAGE_READER` is on in production since 2026-12-12 00:22 UTC.
`PAGE_READER_SCANS` (default off) lets the reader take R1 pages too. It was kept off at first
because a blind-graded test showed the reader is much better than the image-page path on typed
pages with maths but dropped lines on scanned pages without saying so (OP-46). OP-46 step 3 and
the second run over the course PDFs (below) found it now does better than the image-page path
on those pages, so it is on in production since 2026-12-13 03:00 UTC. It matters only when
`FEATURE_PAGE_READER` is on. The rule is
`reader_route.Takes` (`scans`); layout and `run` (which hands the image-page pass its pages)
both use it. With `PAGE_READER_SCANS` off the reader still takes a typed page with maths that
also has handwriting or a picture on it, or whose text is drawn as outlines with a recognition
layer. `PAGE_READER_SCANS` has its own privacy row (`page_reader_scans`), so a production start
with it on before 2026-12-13 is refused.
`PAGE_READER_NO_MATH_PAGES` (default off, off in production) lets the reader take R3 pages:
typed pages with no maths that have a table, a figure or a gap in their text layer
(`reader_route.reader_routes`, `no_maths`; off, nothing new is stored, so a result reads the
same on the version before the route). It is a setting of its own because it sends pictures of
pages the privacy notice does not name yet: its row (`page_reader_no_math`) has no date, so a
production start with it on is refused until the notice states it. The corpus also has no
recorded reader answers for its 25 R3 pages (17 uploads); they are recorded when it goes on.
`PAGE_READER_MODEL` (default `claude-sonnet-5-5`) names the model. The settings refuse to start
the reader on a (model, prompt version) pair that was not measured (`page_reader.MEASURED` and
`page_reader_figures.MEASURED`); the pairs are Sonnet 5.5 with prompt v7 and with v8
(`page_reader-30bfbe08`, `page_reader_figure-e19c4f6f`), v8 measured by the S4 run below.

## What was measured

All numbers are exact 95% Clopper-Pearson intervals unless marked. The S4 run (v8, 2026-12-10)
cost $2.85 of a $6.50 cap. Graders were blind model reviewers (Opus for set U; Fable for the
doubts and set T), three per part. The pages are a small private sample of real course and
handwritten pages, so the intervals are wide and none of this is a claim about other documents.

**Set U** (15 pages of handwritten, scanned and mixed course pages, reader against today's path):

- The gate (no more regressions than improvements by a margin) passed: regressed 3 pages,
  improved 6; weighted errors 147 for the reader, 122 for today's path. One page of dense small
  handwriting (page15) carries 114 of the reader's 147; without it 33 against 64. The gate is a
  no-regression rule, not a test that the reader is better.
- Preference, 15 pages: the reader on 14 (0.933, [0.681, 0.998]).
- Tasks met on the 5 handwritten or mixed pages (55 tasks each): reader 31/55 (0.564,
  [0.423, 0.697]; pages resampled [0.292, 0.864]); today's path 23/55 (0.418, [0.287, 0.559];
  [0.096, 0.83]). Neither reaches the 0.80 bar.
- Cost: reader $0.81 and 446 s for 15 pages; today's path $0.67 and 202 s.

**Set T** (6 handwritten pages, reader alone, 7 checks each): 37/42 met (0.881, [0.744, 0.960];
pages resampled [0.762, 0.976]). Not met: struck terms kept with their reasons (3 of 6 pages
failed), and no value copied twice (2 of 6 failed).

**Doubts and notes** (reader only): notes that describe the page 31/36 (0.861, [0.705, 0.953]),
4 false. Doubts that were needed: 5/16 (0.312, [0.110, 0.587]); the 27 frozen spots covered 5/27
(0.185, [0.063, 0.381]), 20 of them on page15. That is why the marks stay reviewer-only.

**Display equations on scans and handwriting (OP-40)**: the reader's reading was compared with
the crop's on the 25 displays that differed in the maths (three blind judges, majority). Reader
right 11/25 (0.440, [0.244, 0.651]); crop right 8/25 (0.320, [0.149, 0.535]); both right 2,
neither 2, no majority 2.

| set | n | reader right | crop right |
|---|---|---|---|
| T | 19 | 11/19 (0.579, [0.335, 0.797]) | 5/19 (0.263, [0.091, 0.512]) |
| U | 6 | 0/6 (0.000, [0.000, 0.459]) | 3/6 (0.500, [0.118, 0.882]) |
| pooled | 25 | 11/25 | 8/25 |

The reader's reading alone keeps struck terms and their reasons; the crop readings repeat a
neighbour's lines where boxes overlap (3 displays). The intervals overlap on every row, so this
does not show that either reading is more accurate; it is why the reader's reading is the
served one and the crop's is a second reading that asks when they differ.

**Left-out words (S3)**, the second text-layer aligner (deleted 2026-12-13; the text-layer check
above does its work, from the page's own text): it was right on 15/21 flags (0.714, [0.478,
0.887]; arXiv 11/16, course 4/5) with 0.10 false flags a page.

**OP-46 step 3: hard scanned pages** (2026-12-11, 20 pages of 16 files chosen to be hard: 11 of
handwriting, 1 of typed text and handwriting, 8 typed scans of exams, tables and other pages; arm
(a) `PAGE_READER_SCANS=true`, arm (b) off, both at the same code; three blind Opus labellers a
page). The pages over-sample failures by design.

| per page | (a) reader | (b) image-page path |
|---|---|---|
| a line or more lost with no mark | 3/20 (0.150, [0.032, 0.379]) | 6/20 (0.300, [0.119, 0.543]) |
| wrong maths | 2/20 (0.100, [0.012, 0.317]) | 3/20 (0.150, [0.032, 0.379]) |
| invented content | 0/20 | 5/20 |
| required review items (mean) | 0.85 | 1.55 |
| cost in the pass (mean) | $0.047 | $0.072 |

The paired difference in silent loss is not significant (discordant 2 against 5, exact p 0.453).
Graders preferred (a) on 10 pages, (b) on 4, with 6 ties. One of (a)'s losses was a product bug
(a printed option number on a table cell was dropped by the vocabulary), fixed in 0.5.32.

**The 11 course PDFs, second run** (2026-12-11): the 31 pages of the 11 real course PDFs that the
switch moves (27 scanned, 2 mixed, 2 others), both arms at the same code, graded by blind Opus
graders in two rounds (three a page in the second).

| per page | (a) reader | (b) image-page path |
|---|---|---|
| a high-severity error | 19/31 (0.613, [0.422, 0.782]) | 21/31 (0.677, [0.486, 0.833]) |
| a high-severity error, scanned pages | 18/27 (0.667, [0.460, 0.835]) | 20/27 (0.741, [0.537, 0.889]) |
| no high or medium error | 9/31 (0.290, [0.142, 0.480]) | 5/31 (0.161, [0.055, 0.337]) |
| errors, high / medium / low | 45 / 24 / 38 | 69 / 36 / 42 |

Graders preferred (a) on 20 of the 29 pages they did not tie (0.690, [0.492, 0.847]); (a)
improved 8 pages and regressed 4 (pages whose count of high-severity errors went down, and up). The switch cuts about a third of the high-severity errors, but
two thirds of scanned pages still carry one: scanned course pages are not yet as good as typed
ones.

What none of this shows: any document type beyond these samples, whether students read the page
better for it, or a result against another model.

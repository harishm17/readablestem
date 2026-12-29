# The page reader

Code: `src/readablestem/pipeline/page_reader*.py` (the request, the answer, the build, the pass),
`pipeline/reader_route.py` (which pages it takes); tests: `tests/test_page_reader_route.py`,
`tests/test_page_checks.py`. The setting is `FEATURE_PAGE_READER`; it is on in production since 2026-12-12 UTC
(`PAGE_READER_SCANS` since 2026-12-13 UTC). It is on in the code's defaults too, with
`PAGE_READER_SCANS` and `PAGE_READER_TYPED_PAGES`, so the CLI, the tests and the evals run what
production runs. With `MODEL_PROVIDER=openai` the default is off, since it was measured on Claude only.
The measurement reports (S3 page checks, S4 graded run, OP-40 display equations) are working
notes of wave 17 and are not in this repository; this page gives their numbers, each with its
sample size, and says what they do not show.

## What it does

For a page the text layer cannot explain, the reader sends one model call with a picture of the
whole page (200 dpi) and the page's own text lines. The model answers with the page as HTML in a
small closed vocabulary (headings, paragraphs, lists, tables, display and inline maths,
figures, footnotes, notes, the language of a passage that is in another one) and a short report
(what it left out, what is unreadable, notes for the
reviewer). The answer is built into the same elements and decisions every other page makes, so
the review screen, the exports and Listen work on it unchanged. A figure it describes is looked
at again from a 400 dpi close-up; the close-up replaces the first description only when its
answer parses. Where one gives nothing (it failed, was refused or cut off, cannot be read, or the
spending limit was met) the first description stands, with an optional note on the figure, or one on
the first figure of the page when several gave nothing. The close-ups of a page are asked at the same time, within the job's limit of
calls at once. A photograph that only illustrates gets none, and neither does a small picture of a
few words (a logo, a badge: at most 2 % of the page) whose words the reader wrote and marked
complete. Of the page pictures and close-ups, only one of over 25 million pixels is held at a time, from its drawing
until it is shrunk to the size sent (`layout/access.py`, `LARGE_PIXELS`): a photograph saved at one point a pixel is
drawn at 100 million. Writing it could not read inside a
picture it describes is an optional notice on that picture. Text nobody can see on the page is
not among the lines it is sent. An answer that cannot be used is asked for once more ("When the
reader does not build a page", below). A page in columns is put together column by column. The running head and foot are kept once, at the top of the
document's first page and without the page's number. A raised mark whose note is on another page stays
raised.
What a list item or a definition holds beside its words (paragraphs, display maths, tables,
figures) stays inside it (`Element.item_level`).
Problems the page sets as plain paragraphs ("9.17. ...", "**24** ...", "(b) ...") are the items of a
list when two or more numbers of one form count up in one place (so are lists of one item that
count on, which the answer under each question had cut), with the printed number as the marker and the answers, tables and parts between two of them inside the first
(`page_reader_numbered.py`). A title with a number in it ("**2.1 Example:**") is not one.
The last one ends at the next problem or title, and holds no more blocks than the others do.
A note keeps its formulas as formulas, and does not name the text lines the reader was sent.

## When it runs

Layout decides once, before it joins paragraphs over page breaks (`reader_route`), and records
the decision on the result (`page_routes`):

- **R1**, visible content with no trustworthy reading: a scanned, picture-only or handwritten
  page, a scan with one typed line, vector ink, a page with more drawings than the cap, a typed
  page with handwriting regions or something painted that nothing was read from, text turned
  into outlines under a recognition layer, a page whose reading failed. R1 pages are read only
  with `PAGE_READER_SCANS=true` and when the job asked to convert scanned or handwritten pages.
  With `PAGE_READER_SCANS` off, the reader never reads an R1 page: the
  image-page pass reads it, or leaves it as layout did, exactly as with the reader off. An
  typed page with an R1 reason (handwriting or a picture beside typed text, outlined text) that
  also holds maths is read, as an R2 page; with `PAGE_READER_TYPED_PAGES` every such typed page
  is, as an R3 page. A page that is a scan or handwriting with no typed text to build is never an
  R3 page: it is sent only when the job asked.
- **R2**, typed maths the equation step would read: a typed page with an equation element
  (inline or display, except a bold letter in running text). R2 pages are read whenever the
  setting is on, whatever the job's choice, so a typed page with maths is sent as a whole page.
- **R3**, every other typed page, so that with `PAGE_READER_TYPED_PAGES=true` (the
  default) the reader takes every typed page with something on it. The reasons say what
  is on the page, in this order: `typed_figure` (layout made a figure element that is not a handwriting region or a
  page image), `typed_table` (layout made a table element; the table search is not made
  with the setting on, so only results stored before have it) and `text_layer_gaps` (the page's
  text holds a mark for a glyph the PDF has no Unicode value for, the mark that becomes
  "[unreadable character]" in the output), or, when none of them holds, `typed_text` (a page of
  words). With the setting off no row is written for such a page and layout reads it. With it on
  they are read exactly like R2 pages, whatever `PAGE_READER_SCANS` and the job's choice say, and
  the request for one is the request for an R2 page. A page with maths is R2 and gets no R3
  reason. A page with an R1 reason gets the R3 reasons after it, in `also`. A blank page has no
  reason and is never sent; a page whose only text is its number is sent. A typed page with more drawings than the cap (`over_cap`) is taken too.

  Why R3 (40 real typed course pages with no maths, each built by layout and by the reader and
  graded blind, 3 graders a page, an error counted when 2 of 3 confirmed it): of the 20 pages
  with a table or a figure, layout had a serious error on 9 and the reader on 1 (text inside a
  figure or screenshot left out or described wrongly, a table read wrongly or garbled, software
  output flattened into one line), and layout cost about as much as the reader on them (mean
  $0.048 against $0.059). Of 5 pages whose text layer had glyphs with no Unicode value, layout
  printed unreadable-character marks on all 5 (213 on one page) and the reader on none. Two of
  those 5 held maths that the maths route could not see for the same reason.

  Why a page of plain words too: a second test, registered before it was run (2026-12-14 UTC),
  took 40 other pages of the same set of courses, from 29 files, with no maths, table, figure or
  unreadable mark, and had them graded the same way. A page had a confirmed serious error on 1 of
  40 as the reader built it (0.025, exact 95% interval 0.001 to 0.132) and on 9 of 40 as layout
  did (0.225, 0.108 to 0.385); no page had one from both, and the exact McNemar test gives
  p = 0.0215. Layout's 9: 3 exam pages lost the marks printed in the margin, 1 page lost its top
  line as a running head, 1 contents page lost a sentence and ran its entries together, and 4 lost
  only emphasis that carries meaning (a warning, a requirement, the questions to answer), which
  counts as serious because the rule counts lost content so. Without those 4 it is 5 against 1.
  The reader's 1: Listen left out the numbers of a numbered list, which is fixed since. A page
  cost $0.0236 with the reader and $0.0005 with layout (medians; the reader's dearest page cost
  $0.19).

  Both tests are small and from one set of courses, and layout has changed since (the first
  measured it at pipeline 0.5.34, the second at 0.5.35): they do not show the rate on other
  documents.

  With Opus 5.6 and Sonnet 5.6 reading, six more tests were registered before they were run
  (2026-12-25 UTC), each on typed pages of any kind that no test had used, two blind graders a page
  and a third on every error either called serious. Pages with a confirmed serious error: 8 of 125
  (exact 95% interval 2.8 to 12.2%), then 4 of 125 (0.9 to 8.0%), 3 of 125 (0.5 to 6.9%), 3 of 125
  (0.5 to 6.9%), 4 of 170 (0.6 to 5.9%) and 1 of 170 (0.01 to 3.2%). The bar for turning the setting
  on was at most 2: the first five missed it and the sixth met it. What each test found was repaired
  before the next, so the counts are of six builds and are reported together, never the last alone
  (all six: 23 of 840 pages, 2.7%, 1.7 to 4.1%). The first three drew from one set of courses, some of
  its files more than once; the fourth and fifth took one page each from files nothing had used; the
  sixth took other pages of files used before, so it is weaker evidence than new files would be. In
  the last three every fault was in how the answer was built or spoken (a sign the formula check
  refused, columns mixed where a page was read in two halves, words printed in a blank dropped, marked
  answers shown in bold and not said), not in how the page was read. A page cost $0.046 on average in
  the sixth, and neither grader reported anything on 133 of its 170 pages.

A typed page the reader took (R2 or R3) whose words were held against its own text layer
(`page_reader_layer_check`) was not read from a picture (`image_page.held_against_layer`).

**What the other steps still do on a PDF with every typed page taken.** A page the reader built
makes no page order request, no table request, no equation request (its equations were held
against its own text layer) and no figure request beside the reader's own close-up. Nor does a
page it did not build.

**What runs over a page break** is one element, as on pages layout reads (`pipeline/page_joins.py`,
on every page the reader reads, scans and maths pages included). Layout leaves the breaks beside a
reader page open, and they are decided once the pages are read. Two parts are joined when both
pages say so (`continues_to_next` in the report of the first, `continues_from_previous` in the
second's; for a page layout read, layout's own test of the two), when the later part is the first
text of its page and the first part ends the running text of its own (footnotes may stand under
it, and a figure or a table at the foot of the one page or the top of the other, as in layout's
join), and when the words themselves go on by layout's test (the first does not end a sentence, the
second starts inside one). A list item is never joined to one with a printed label, one a level
deeper or one in another language. A heading or a display equation between the two, a page
nobody read, a decision about either part, or a later part with a doubt or a note the first part
does not have (it would be shown beside the wrong page) leaves both as they are. So does a second block at the foot
of a scan that could go on in the later part too: a footnote written as a paragraph may stand
under the sentence that does, and nothing on a scan tells them apart. A table is not joined: a part that opens the
next page is marked as the rest of the one before and is written with its column headers (docs/tables.md,
"The header of a continued table"). The joined element stands on
the page it starts on, `Element.last_page` says where it ends and `Element.later_parts` where each
further page's words begin, and a hyphen at the break is handled as layout handles one. A list item takes the unmarked words of the
next page only when layout's test says they are its rest, or on a scan, which has no layout, when both
reports and the words themselves say so: the reader gives every item a marker, so an item at the top
of a page is a new one. On the recorded answers of the repository's own files,
10 of 24 breaks between two reader pages have both flags, 13 have neither and 1 has one of them;
8 of the 10 are joined and all 8 are right. Of the other two, one is a new list item and one a list
item whose rest layout's test does not vouch for.

**When the reader does not build a page.** An answer that came and cannot be used (a refusal, one
that ran into its output limit, does not parse or builds nothing) is asked for once more, of
`claude-opus-5-6`, if the spend limits allow it. A service that gave no answer is not asked again
here: the client has made its own tries. A page still without an answer is served as its picture,
with the text lines the PDF stores for it folded under it, whatever kind of page it is; layout's
build of it is not served. It has one required decision, one per reason for the whole document, and
"Convert the missing items" is offered. The reason is one of three codes, also on the job page, in
the Record and in the student file:

| Code | Cause |
|---|---|
| `reader_service_failed` | the model service gave no answer (an error, a timeout) |
| `reader_limit_reached` | a spend limit refused the request, the first or the second |
| `reader_answer_unusable` | both answers were refused or could not be used |

Results stored before this keep their notes `page_reader_unread` and `page_reader_stopped`, which
stood where layout's build of a typed page was served. Replayed with every request failing, the
45 documents of the corpus (100 pages) keep all 100 pages, with one decision for each document.

The answer is used as it came when its report says the page is dense (`too_dense`). Until
0.5.40 such a page was read again as two halves; of 130 recorded answers 5 said so, all 5 were
complete, and none ran into the output limit (the longest used 12,942 of 16,000 tokens).

**A fault in layout does not cost the page.** The reader needs the page's picture and its text lines,
not layout's reading of it. A typed page layout raised on is routed as `page_read_failed` with
`typed_text` in `also`, and is read like any typed page; a fault in a step that works on the whole
document sends the reader every page that has typed text (docs/layout.md, "A page that raises").

With the setting off, the decision is still recorded and nothing is asked. A fault in the
decision is logged by its error type and leaves every page to today's path.

## What students get

The page as the reader wrote it: its headings, paragraphs, lists, tables and figures, with the
maths as MathML and the figure descriptions as alt text and long descriptions. The reader keeps
what the image-page path loses: struck terms and the reasons written beside them, transcriber's
notes (a margin note, a slip in a question), blanks and checkboxes, and the medium (handwritten
or printed) of a block. A figure the reader says a description cannot serve (`data-enough="no"`)
is a decision. A value it read off the picture, in a figure's data table or its facts, reaches
the student's page too, and is said to be approximate. The marks it makes where it was unsure are not on the student's page.

## What the reviewer sees

- **Decisions.** A block that the reader marked unsure asks (`reader_doubt`) when the other
  reading would change what a student is told (`reading_alternatives.matters`): another word,
  number or symbol, a script letter for a plain one, a decimal point for a comma. A mark that ends
  or parts a sentence, the shape of a dash or a quote, and a bold, italic or upright letter are
  optional notes (`doubt_noted`). So is a doubt about something the student does not depend on
  (`ReaderDoubt.aside`): a label inside a picture whose description stands
  (`unread_in_picture`), or a display's printed number that disagrees with the page's label. A
  figure's caption, and the words of a picture of text or of a table, are read as the page's text
  is and ask as it does, unless the close-up call read the same words and was sure of them. What
  the first look could not read in such a picture asks unless the close-up has a line more
  (`LINE_WORDS`) or marks what cannot be read. Asked too: a figure whose description is not
  enough, and a table or equation the existing steps ask about. Each is an ordinary card with the reading and, where the
  reader gave one, the other reading.
- **Two readings of a display on a page with no text layer.** The reader's reading of a display
  equation is the one served; the equation step still reads the crop, and the crop's reading is
  the second reading. When the two agree the equation carries a passed note; when they differ it
  is a required decision that shows both (`reader_crop_mismatch`; `page_reading_mismatch` is the
  case with one reading shown), and one action picks the crop's. "Ask the model to read it again" makes the new crop
  reading the proposal and offers the reader's as the other one. On a typed page the
  reader's reading is served with no crop call. (Before wave 17's S5 the crop's reading was the
  one served on pages with no text layer; "What was measured" says why that changed.)
- **A formula in a sentence has its own place.** The reader gives a place for a block, not for a
  formula in it. On a page with a text layer the block's words are matched to the printed lines, and
  the formula's box is what stands between the words on either side (`printed_places`). Where they
  can't be matched (handwriting, a scan) it keeps the block's box.
- **Doubt marks are reviewer-only.** The reader's doubts (what it was unsure of and the other
  way it may read) go on the reviewer's cards and never on the student's page: they were
  needed about a third of the time and cover few of the real trouble spots (see below).
- **One page note for words the build could not place.** A label the page prints (an answer
  option's number, a figure's tick) that the build could not place, words the reader wrote
  outside its two answer parts (`outside_chars`), a chart's table that makes no grid
  (`words_unplaced`), and a report that is missing or cannot be read (`report_unreadable`: what
  the reader said it left out is unknown) each leave the same one optional note, which says it is
  about the page. Everything else the reader writes is kept somewhere: words between blocks are a
  paragraph, a block inside a list item or definition stays inside it, blocks
  in a cell are its lines, any part of a figure is a line of its long description, a caption
  beside a table or figure is its caption (else a paragraph), a plain table and code in a figure with a
  description are blocks after the figure (a figure that is only writing is that writing in its
  place, with its caption), and an element the build drops (a script, a `math`)
  leaves a doubt mark. It sits on the page's first paragraph or list item; a page with none has it on its first table or figure;
  a page of only headings and display equations has it on the first of them once the steps have
  made their cards. The page's record counts the notes placed (`omitted_note_placed`), the ones
  made later (`omitted_note_deferred`) and the ones with no place at all (`omitted_note_unplaced`,
  a page with no block, or a block whose card was not made), so a flagged page never loses the
  decision without a count.
- **No ink check on a page read from its picture.** The image-page pass's check for ink no block
  accounts for also ran here until pipeline 0.5.37 and left the optional note above. It found 0 of 3
  real losses and raised 28 false flags (OP-46 step 1), so it runs on the image-page path only.
- **The text-layer check.** `pipeline/page_reader_layer_check.py` compares, at $0, the words of
  each page the reader built with the page's own text layer. Page furniture is left out (the
  lines layout's own ledger let go of, and page digits alone at the edge), and so are maths runs
  and words with a character the layer cannot name or its font names wrongly (docs/steps.md,
  "Glyph checks"). Hidden text is in no line the check reads, so a page that has some is compared
  on its visible lines, and a page that is turned to be read has its lines turned the same way. A
  page with no text layer and one too long to align are not compared (`layer_skipped_<reason>`); a
  page with 5% or more undecoded characters is
  compared on the words that do decode, and does not count as held against its layer
  (`layer_unclean`). Four things can follow:
  - **Lost lines are put back** (`layer_lost`), except a garbled line on a scanned page with
    handwriting (`layer_garbled`): it is an OCR program's guess at the writing, and an optional
    note says so.
    The words of a sentence are the file's own, so each
    has an optional note (`text.lines_added`). Where the words in a row may not be what the page
    shows, there is one required decision for the page (reason `text.lines_missing`, notice
    `lines_missing`): a line with maths, with letters or digits at two heights that the layer does
    not mark (a power or a fraction at full size), with a bar drawn over or through its words or
    between two lines, or on the same spot as another line (one of the two is covered). No single
    word is put back into such a line either. Until 0.5.42 every one asked: on 795 real pages it put back 12
    paragraphs, and none was a loss of the document's content. A line is lost when the page lacks, in any
    order, `LOST_WORDS` (3) ordinary words of it, and no element that cites it has as many words
    of its own (a PDF can store other letters than it prints) that no line it cites explains. The
    letters of a picture font (Wingdings and its like) are no letters. An ordinary word has four or more
    letters and no digit, in any alphabet; in a script with no spaces each letter counts as part
    of one. Accents, ligatures, words split or joined, and the names the LaTeX writes as commands
    make no difference. One ordinary word is enough for a line that no element cites, most of whose
    words are missing ("4. Define momentum."), and for a line of a table's cell that is missing
    whole. A line that is printed more than once is on the page as many times (a table's line once: a
    lost row whose words stand in other rows is put back only in part). Fewer than three
    missing words of a line that is cited are not reported: they are too often a formula's names,
    and a line that is only a formula is not checked here.
    The words go back as paragraphs beside the line before them, each with its crop. What the
    reader says it left out (`left_out`) is held to the same rule, but for a line that repeats in
    the document or stands in the margin. Not lost: a running head or foot (by the reader's word,
    or because another page has the same line), a figure's label or line its description holds, and
    a line in a font whose words are mostly read otherwise across the document.
  - **A word dropped inside a line** is put back (`layer_restored`) only when the layer's own words
    stand on both sides in one line, in one plain paragraph or list item that cites that line, with
    no maths letter in the slice. It gets a "layer" note, with a power printed as `x^2` and never
    as LaTeX.
  - **A wrong digit, sign or unit in a sentence** gets a "layer" note with both readings
    (`layer_numbers_noted`): one word that differs between two words that agree, and is a number or
    stands beside one. At the start or the end of the cited lines one word that agrees is enough
    when the word is a number whose sign or value differs. The reading is not changed.
  - **A table whose numbers are not those of the lines it cites**, in any order, gets a "layer"
    note that names them (`layer_tables_noted`). A minus sign and a percent sign belong to the
    number. Cells and lines with maths are not asked for any.

  The notes are the reviewer's: they are on the review screen ("Checked against the page's own
  text") and never in the student's file, and the job page counts the pages that have one
  (`layer_words_noted`, optional). A page the check cannot judge although it has a text layer is left
  as built and counted (`layer_skipped_failed`, `layer_skipped_too_long`); the reviewer is told, and
  asked when the second look is missing too (below). The record also has the letters compared (`layer_letters`) and the time
  (`layer_ms`). On the 45 open example files (100 pages) it reports no page. On 715 saved real
  pages it reports 8: two short lines a slide had lost, and lines that are no loss of the document's
  own content (a slide's foot, a book's notice, a list set in an odd font).

## The second look

`FEATURE_SECOND_LOOK=true` (on in production since 2026-12-27; off by default in the code and in
every replay of the recorded answers, which hold none for it; it matters only with the reader on).
Once a document is built, each page read from its picture is compared with that picture once more
(`pipeline/second_look.py`). The model gets the same 200 dpi picture (the one the reader sent, kept
in memory until then, up to 32 MB a document; the last page, and any past that, is drawn again) and
the finished page in two numbered lists that `pipeline/page_listing.py` writes from the file itself:
`text`, what a sighted reader of the file sees, and `listen`, what Listen says, without the lines
that say sign for sign what a line of `text` shows. It is asked only for errors that would mislead a
student. So it also sees what this program did after the reading (a
heading's level, a lost block, how a formula is spoken), which no check of the reading alone can.

- **What a finding does.** It changes nothing on the page. The block it is about becomes a required
  decision (`second_look`) whose card shows what the file says, what the page shows and why it
  matters (`Element.findings`); the student never sees it. The block is the one whose line holds
  most of the words the finding quotes. A finding the check calls only likely, and that is about the
  spoken words of plain text alone, is an optional note (`second_look_noted`): the picture settles
  what the page has, not how a sentence is best said. What is said of a formula or a table still
  asks, because a sign or the header a value belongs to can be wrong in the spoken words alone.
- **When there is no answer.** A failed call, an answer that is not the JSON asked for, or a
  spending cap leaves the page as it was built, with an optional note. The same note stands on a page
  whose comparison with its own text broke. Where both are missing nothing has checked the reading:
  the page is one required decision (`page.unchecked`), one for neighboring pages together. A scan
  has no text to compare with, which is no failure.
- **When it finds more than it can say.** A finding past the limit of an answer, or one that fits no
  block of the page, is not shown; an optional note says that there was more (`second_look_more`).
- **What it costs.** The request is the reader's own up to and including the picture, and the check's
  instructions come after it. So the provider reads the picture from its prompt cache, at a tenth of
  the price, when the check comes within five minutes of the reading: the last pages of a document
  (`page_reader_pass.SHARED_PAGES`), which is every page of one of up to about 40. That needs the
  same model and effort for both. [deploy.md](deploy.md) has what a page costs and what the limits
  then cover.
- **What was measured (2026-12-29).** The pass mark was written down first: at least 25 found and at
  most 3 false alarms. On 35 versions of pages in which graders had confirmed a serious error it
  named that error on 27 (77%, 95% interval 60% to 90%); on 36 versions with no error reported it
  raised no false alarm (0%, 0% to 10%). Its first form, with instructions and a picture of its own
  and the whole `listen` list, had found 26 with 2 false alarms on the same pages (2026-12-26). Four of the 35 stand in the set twice; of the 31
  distinct ones the first form found the error on 22 (71%, 52% to 86%). The pages came from this program's own
  earlier tests, some of them written by a chatbot, and many of their errors have been fixed since.
  Among the errors it missed: a dropped title block, an instruction left out, formulas run together
  and a formula misread from handwriting.
- **On ordinary pages (2026-12-26, in its first form).** On 90 typed pages as they were built then it named 4 things on 4
  pages. Two graders who did not know what they were looking at checked each: 3 were true, all
  minor, and 1 was not (1 page in 90 with a false alarm, 1.1%, 95% interval 0.03% to 6%). The rule
  written down first was to leave it off with a false alarm on more than 9 of the 90. What it missed
  on these pages was not counted.

The settings refuse to start it on a model, prompt version or effort other than the measured one
(`second_look.MEASURED`: Sonnet 5.6, medium effort).

## What it sends, and to whom

A picture of each page it takes, with the page's text, and a 400 dpi close-up of a figure that
needs one, go to the model provider (Anthropic only: the setting refuses to start with another
provider) on the reader's model. This includes whole typed pages that hold maths, not only scanned or handwritten ones. The privacy page, the vendor line and the offices pages state it from one
row of `web/recipients.py` (`page_reader`), dated 2026-12-11 and starting 2026-12-12; a
production start with the setting on is refused before that day. Scanned, handwritten and other
pages that the reader takes only with `PAGE_READER_SCANS` have their own row
(`page_reader_scans`), dated 2026-12-12 and starting 2026-12-13. Every page of a PDF, with
`PAGE_READER_TYPED_PAGES`, is the row `page_reader_typed`, dated 2026-12-24 and starting
2026-12-26: until it is on the privacy page lists it under "Coming changes", and once it is on it
stands in place of the row `page_reader` (`Material.replaces`) and the rows for the page order and
for scans say what they still send beside it (`Material.rewords`). The second look sends
the same page picture again, with the finished page's words: the row `second_look`, dated
2026-12-26 and starting 2026-12-27. `docs/security.md` has the
table row. Requests carry no file name and no email, and the PDF itself is not sent.

## The flag

`FEATURE_PAGE_READER=true`, with `FEATURE_IMAGE_PAGES` as the job's choice for R1 pages.
`FEATURE_PAGE_READER` is on in production since 2026-12-12 00:22 UTC.
`PAGE_READER_SCANS` lets the reader take R1 pages too. It was kept off at first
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
`PAGE_READER_TYPED_PAGES` lets the reader take R3 pages, so
every typed page (`reader_route.reader_routes`, `typed_pages`; off, nothing new is stored). It is
a setting of its own because it sends pictures of pages the privacy notice did not name before its
row (`page_reader_typed`): a production start with it on before 2026-12-26 is refused. It matters
only when `FEATURE_PAGE_READER` is on. "Large documents with every
page read" in [deploy.md](deploy.md) has what a 100-page document asks for with it on.
The model is `claude-sonnet-5-6` unless `ANTHROPIC_STEP_MODELS` names another for `page_reader`
(the close-up included). A page or a close-up another model refuses is asked once more, the same
request, of `claude-opus-5-6`; the page is recorded under the model that answered, its close-ups
go to that model, and a second refusal ends as any refusal. The settings refuse to
start the reader on a (model, prompt version) pair, or at an effort, that was not measured (`page_reader.MEASURED` and
`page_reader_figures.MEASURED`); the pair is Sonnet 5.6 with
`page_reader-abed8688` (medium effort) and `page_reader_figure-54753a1d` (high effort; the close-up has
not been compared on 5.6). Sonnet 5.6 replaced Sonnet 5.5 on 2026-12-22, and this second version of
the prompts the first one on 2026-12-24.

## What was measured

December 2026, on a small private sample of real course and handwritten pages, graded by blind model
reviewers. The intervals are wide and none of it is a claim about other documents; the tables are in git
([history.md](history.md)).

- Sonnet 5.6 against 5.5 (2026-12-22): 17 hard pages (scanned, photographed or handwritten), the text
  and maths of three unnamed versions graded against the picture by two readers each, figure
  descriptions left out. Pages on which both readers found a serious error: 4 of 17 for Sonnet 5.5 at
  high effort with its second looks (95% interval 7% to 50%), 0 of 17 for Sonnet 5.6 at medium effort
  without them (0% to 20%). The 5.5 pages came from version 0.5.33, so this compares what was served
  then with 5.6, not the two models alone. A prompt a third shorter was preferred to this one on 2 pages
  and ranked below it on 6 (15 pages both readers ranked alike), so the prompt stayed.
- Every typed page read by the reader (2026-12-25, version 2 of the prompt): unseen course pages, one
  version, two graders a page and a third on every serious item; a page counts when two of the three
  confirm a serious error. Typed pages 8 of 125 (95% interval 2.8% to 12.2%; the bar was 2, missed),
  hard pages 4 of 40 (2.8% to 23.7%; the bar was 6, met), the owner's eleven course files 3 of 85
  (0.7% to 10.0%; not a random sample). Neither grader reported anything on 56 of the 125 typed pages.
  Eleven of the fifteen errors came from this program's own steps after the reading, not from the model,
  and were fixed; the fixed build was tested on other pages.
- The fixed build, the same way on 125 other unseen typed pages (2026-12-25): 4 of 125 (0.9% to 8.0%; the
  bar was 2, missed). No confirmed error was a misread word, number or sign. One was a wall poster too
  dense for the reader, which kept the PDF's own text and a required decision; two were how a formula
  was spoken (a cross product as "times", brackets round a formula as a concentration); one joined two
  equations of a table cell. The last three are fixed. Neither grader reported anything on 75 pages.
- The rest of this list was measured on Sonnet 5.5.
- Handwritten, scanned and mixed pages, the reader against the image-page path: graders preferred the
  reader on 14 of 15 pages, and the gate (no more regressions than improvements, by a margin) passed.
- Hard scanned pages (OP-46 step 3, 20 pages): the reader lost a line with no mark on 3 pages against 6,
  and invented content on 0 against 5. The difference in lost lines is not significant.
- The 31 pages of 11 real course PDFs that `PAGE_READER_SCANS` moves: high-severity errors 45 against 69.
  Two thirds of the scanned pages still carry one, so scanned course pages are not yet as good as typed
  ones.
- 5 of 16 of the reader's own doubts were needed. That is why the marks stay reviewer-only.
- Where the reader's display equation and the crop's differ, neither reading was shown to be more
  accurate (reader right on 11 of 25, crop on 8). The reader's is served, because it alone keeps struck
  terms with their reasons, and the crop's is the second reading that asks when they differ.

What none of this shows: any document type beyond these samples, whether students read the page
better for it, or a result against another model.

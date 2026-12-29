# Evaluation

How ReadableSTEM measures its own output, on what data, and what the numbers leave out.

Two things are measured by code in this repository:

- **That a change changes nothing it did not mean to.** The test corpus is converted again from
  recorded model answers, and every page must say the same words and ask for the same decisions
  as the committed record (`eval burden --same`, below). CI runs it on every pull request that
  touches the package. It costs nothing, and it does not measure accuracy.
- **The published results**, each registered before any system ran. Each names the commit or the tag
  whose code made it.

The component evals (`eval pipeline`, `eval gate`, the gold sets' builders, the held-out commands)
scored single steps on three sections of one book. They did not run the product as it is hosted, and
were removed in December 2026. The tag `evals-component-2026-12` is the last commit that has them,
with the page that explained them ([history.md](history.md)). Every published result is in
[results.md](results.md).

**Registered held-out results, newest first.** Each was registered before any system ran, and
each page says which pipeline version it measured; an older one is history, not the current
system.

| Result | Report |
|---|---|
| fresh5, 2026-11-04: 26 documents, 1,715 gold equations. Registered verdict on the primary score: no difference this set can detect from the Opus chatbot (0.840 against 0.836); silent-error and flag-recall criteria not met; stratum D (chemistry) not a success. Pipeline 0.5.9 | [eval-equation-fresh5.md](eval-equation-fresh5.md) |
| fresh4, 2026-10-26: 15 papers, 1,600 equations | `eval-equation-round3.md` in git ([history.md](history.md)) |
| fresh3, 2026-10-23: a third set of papers | `eval-equation-round2.md` in git ([history.md](history.md)) |
| Real-world held-out part, 2026-10-21: 15 arXiv papers, 1,826 equations | [results.md](results.md#earlier-held-out-and-development-results) |
| First registered result, 2026-10-14: 15 OpenStax sections. Pipeline 0.4.0 | [PROOF.md](../PROOF.md) (the replayed report, frozen at the tag) |

## The test corpus

The workflow tests and the replay read one set of files, listed in
`tests/workflows/corpus/corpus.json` and read through `src/readablestem/eval/corpus.py`.
As of 2026-11-11 it has 72 entries; 47 of them have reading-order labels (91 pages).

**Where a file may come from.** Every entry is one of three kinds.

- `public` (27 entries): a file on MIT OpenCourseWare (25) or arXiv (2). The
  manifest pins the URL, the SHA-256, the size, the license and who to credit. The file is
  fetched into `.cache/corpus/` (not committed) and the tests use a page range cut from it.
  A download whose hash differs is refused and never reaches the cache.
- `committed` (34 entries): a file in the corpus folder. 29 were made for this repository
  and sit next to the HTML, LaTeX, Markdown or Word source they were printed from; each is
  at most 200,000 bytes. 2 are ten-page cuts of OpenStax textbooks, kept because the
  publisher's download URLs stopped serving the bytes that were measured. 3 are files from
  Wikimedia Commons (CC BY 4.0, CC0 and public domain), kept because Wikimedia answers a
  CI runner's download with "too many requests". Someone else's file is committed only
  under one of those three licenses, with its credit, and is at most 5,000,000 bytes.
- `builder` (11 entries): a file made on demand by a builder in `tests/workflows/builders/`.
  The builders make 39 files in all; 38 give the same bytes on every run, and their hashes
  are in `builders/recorded.json`. The encrypted one cannot, and is checked by what
  it contains.

**Rules.**

1. No file from an instructor's course, and nothing from the private audit corpus, is
   committed, fetched or named. A manifest line that holds a path on one machine, or a URL
   outside the allowed sites, fails to load.
2. Someone else's file is committed only when its license is CC BY 4.0, CC0 or public
   domain, with the attribution in the manifest and in the corpus README, and only up to
   5,000,000 bytes. CC BY-NC-SA files (MIT OpenCourseWare) are fetched, never committed.
   A model's recorded answer about such a file repeats what the file says (its equations,
   its tables, a page read from a scan), so those answers are kept out of the repository
   too ("Recording and replay" below).
3. A URL is pinned to one version. arXiv entries name the version (`v1`, `v4`).
4. Only files listed here, or files a builder makes, are sent to a model.

**Gold labels.** A gold file gives, for each page, the blocks in reading order, each with a
role (heading, body, list, table, caption, footnote, aside, form, figure, or dropped for
text that must not be read, such as a running header). For files made here the block text is
stored. For anyone else's file no text is stored: a block is a list of character ranges into
the page's words (PyMuPDF's words in file order, NFKC-normalized, joined with nothing
between), the lengths of its tokens, and the SHA-256 of its text. `load_gold` rebuilds the
text from the file and checks every hash, so a different file, or a PyMuPDF that reads the
page differently, fails loudly instead of scoring against the wrong text. Where the labeled
text is not among the page's words (chart axis labels and some mathematical glyphs), the
characters are stored as written: 390 characters over 682 blocks.

The public-page labels were made on 2026-11-10 from candidate blocks produced by poppler's
`pdftotext -bbox-layout`, which is independent of this project's layout step; order and
roles were set by reading each rendered page, in one pass, with four blocks corrected in
review. They were not labeled twice by independent readers. Labels for files made here
come from the source each file was printed from. The manifest's `labels` table records the
method and date for every gold file.

**Commands.**

```bash
uv run python -m readablestem.eval.corpus check            # committed and built files, no network
uv run python -m readablestem.eval.corpus check --fetch    # also fetch the 27 public files by hash
uv run python tests/workflows/builders/record.py list      # the 39 built files and what each shows
uv run pytest tests/workflows/test_corpus_manifest.py
```

### Recording and replay

The workflow tests (`tests/workflows`, `pytest -m workflow`) upload each corpus file to the
real app, with production's behavior settings (`ops/production.profile.toml`), and convert
it from recorded model answers. Nothing is sent to a model. A conversion that asks a
question the recording does not hold fails its test with the step and what changed since
the recording (a prompt, a model, a picture), so a change to what is sent to a model shows
up as a named miss and never as a silent call.

**Two files.** The recording is split by the license of the file an answer was read from:

| File | Holds | As of 2026-11-11 |
|---|---|---|
| `tests/workflows/corpus/answers.jsonl.gz` (committed) | answers read from files made here, and from CC BY 4.0, CC0 and public-domain files | 270 answers |
| `.cache/corpus/answers.jsonl.gz` (not committed; `$CORPUS_CACHE` moves the folder) | answers read from the 25 CC BY-NC-SA files | 1,303 answers |

An answer a committable file and a kept-out file both read goes to the second file. Where
the second file is absent, as in CI, a test that converts a CC BY-NC-SA file is skipped and
says why; the five workflows built first (typed notes, dense solutions, slides, a chemistry
exam, handwriting and scans) all read MIT OpenCourseWare files, so they run only where
that file is. The recorded cost of the 1,713 answers one full replay reads is $5.10; a
replay pays nothing.

**Answers still owed.** 29 files ask for 1,286 answers that are not in the recording
(2026-11-19). Until wave 1a it was ten files and 126 answers (pictures that changed since the
first recording, and files added after it). Wave 1a changed what a conversion asks on 18
files (words with their styles, kept line ends, new boxes) and paid for no recording, so one
refresh owes them all. `harness.OWED` lists them with the count for each, and the replay
test fails if a file misses more or fewer than its count. Their conversions still finish: a part with no answer is left for the reviewer,
as when a model is unavailable.

**Refreshing.** `scripts/corpus_refresh.py` runs the same tests against a working copy of
the recording and writes back what they read. In a refresh, `test_replay_complete.py` also
converts every upload of every corpus file, so every answer a conversion asks for is read; an
answer no test read is dropped, and only when every test passed and every corpus file was
converted (otherwise nothing is dropped and the script says why). A live refresh skips the
files whose answers are kept out of the repository and keeps their answers.

```bash
uv run python scripts/corpus_refresh.py --check                # replay; write nothing
uv run python scripts/corpus_refresh.py                        # replay; drop unread answers
uv run python scripts/corpus_refresh.py --live --max-usd 0.50  # pay for what is missing
```

Only `--live` can spend, and it needs `--max-usd`: the most the run may pay for answers the
recording lacks, refused above $1.00. The limit is enforced where a real request is made
(`MODEL_ANSWERS_LIVE_USD`, `eval/answers.py`), because the app's daily cap counts replayed
costs as well. Past the limit a missing answer is refused and stays missing. The script
prints what was read, what was missing and why, and what was paid.

The answers were recorded with the table-structure model present (`make table-model`), as
in the deployed image. Without it tables are read another way, the questions differ, and
the tests say so instead of running.

**Marking an open finding.** A workflow test that a known, unfixed finding makes false is
marked `@harness.finding("F-nnn")`. The mark is a strict expected failure: when the fix
lands the test passes, the run fails, and the same change removes the mark. A finding
cannot be fixed by accident and stay marked open. The audit's register ends at F-558; a
finding met while the plan is built takes the next number.

### The hostile-input set (`tests/workflows/hostile_set.py`)

Files made to hurt the app, each from a builder (`tests/workflows/builders/hostile.py` and
`hostile_sources.py`), and for each the one way it must end: refused at upload with a named
code, kept for choosing its pages, or queued and ended `done` or `failed` with a named code.
`tests/workflows/test_wf49_hostile_input.py` uploads each file under production's size
limits while a second person uploads a two-page syllabus behind it, and checks four things:

| Check | What must hold |
|---|---|
| ends | the file ends as its case states |
| bound | the upload request and the job together take no more than the case's processor time (30 s for a job, 10 s for a refusal, 60 s for the LaTeX file that works until its memory cap), and no process holds more than 600 MB |
| next | the second person's file is converted, from the recording alone, after no more processor time than the hostile job's bound plus 15 s |
| planted | a string the builder planted where it could run (a script, a link that runs its target, an open action) is in no page or download and no log line; planted markup is only ever text; no page or download has a handler attribute or a link that runs its target |

The queue is run by a worker in a process of its own, stopped after twice the bound, so a
file that hangs the worker or ends it fails its case and not the run. A LaTeX source runs
once under bubblewrap and once under Landlock, where the machine can start each (Landlock in a
user namespace of its own, so that its limit on tasks does not count the tests beside it).

As of 2026-11-11 the set has 36 files: 6 on the size of pages and pictures, 3 on page
count, 8 on the structure of the PDF, 5 on content that must stay data, 8 zips and 6 LaTeX
sources. All 36 end as stated. The one that did not, a page whose content inflates to 256 MB
from a 260 KB file (F-559), was taken and read for 7 s in the upload request and 24 s by the
worker; the content budget (docs/security.md) now refuses it at upload in under a second.

Owed:

- **That a model was not steered.** Three files carry text that tells a model what to
  write. The check reads the model's answers, and none is recorded for them (two a file).
  One recording under a cap of $0.25 pays for them; until then the set shows only that
  their output is safe.
- **Cases for readers the app does not have yet.** A second PDF text extractor, readers
  for Word, PowerPoint and notebook files, a structure checker and a TeX compile step each
  add their cases in the change that adds the reader (docs/dependencies.md names the test
  for each).
- **One slice of waiting.** The app converts two documents at once, so one hostile job leaves
  a place for the next person's short document; two of them do not. When the queue works in page
  slices the `next` check becomes one page slice.

## What a page costs, how long it takes, what it asks and what its files hold (`eval cost`, `eval speed`, `eval burden`, `eval outputs`)

The four commands are made from one **measured replay** of the test corpus (`eval/measure.py`).
Every upload of the corpus (`corpus.UPLOADS`: each file once, and again with the boxes a
person would tick for it) is converted the way the worker converts a job: production's
behavior settings (`ops/production.profile.toml`), the job's own caps, the conversion in a
process of its own, and the recorded answers in front of the model client. Nothing is sent
and nothing is spent. The database and the web app are not part of it.

Each upload is measured in a fresh process, one at a time by default, so its highest memory
use and its start-up are its own and no cache carries over. With several at a time
(`--at-once`) the processes are forked from one that has done the imports and seen no
upload. What is kept for an upload is content-free: its pages and the kind of each, its step
facts (operations.md, "Step facts and the step report"), dollars, wall and CPU seconds, peak
memory, and each decision it asks of a reviewer (page, kind and reason codes).

**A page has one kind**, the first of these that fits, so that the kinds add up to the run:

| Kind | A page that |
|---|---|
| `scan` | is scanned or handwritten: read from its picture when the upload asked for that, kept as a picture when it did not |
| `source` | is a unit of a document read from its LaTeX source |
| `slide` | has the shape of a slide |
| `dense_math` | has 9 equations or more |
| `table`, then `figure` | has one |
| `typical` | is none of these |

```bash
uv run readablestem eval cost --out data/eval/cost-corpus.json
uv run readablestem eval speed --runs 2 --cores 2/3 --out speed.json --against data/eval/speed-corpus.json
uv run readablestem eval cost --only s15_charts_figures      # one file
uv run readablestem eval speed --records kept.json           # keep what was measured
uv run readablestem eval cost --from kept.json               # report on it again, measure nothing
uv run readablestem eval burden --out burden.json --against data/eval/burden-corpus.json
uv run readablestem eval outputs --out outputs.json         # builds and reads every file
```

The reports record the four things `eval bar` asks for, with the commit and the machine,
and hold their figures under `metrics`, so `eval bar` can read one
(`--measure kinds.dense_math.usd_page.p95`). The corpus is a development set: it was chosen
to cover kinds of document, and the readers were built while looking at it. So no
report can meet a bar or carry a public claim, and each says "Proof owed" in its header. A
replay of held-out whole documents needs a recording that does not exist yet.

A report also lists the steps that stopped before they were done (`not_finished` in the
record: the upload, the step, the page and the reason, from the step facts) and names them
in its header. A step stopped at a time limit gives another result on a busier machine: one
corpus run made while four test suites ran lost a handwritten page to the 10-second clock
of the page-type step, and its counts differed from the run before it. A baseline is a run
in which no step stopped at a time limit. When nothing could be measured, each command says
so and exits with 2.

### `eval cost`

A request to a model is a step fact with the page it was about. A page's dollars are the
dollars of its requests, plus an even share of any request about the whole document, so the
pages of a document add up to the document. The report prints:

- a document's dollars a page (its cost divided by its pages), over the documents;
- dollars of one page by page kind, at the median and the 95th percentile, with the mean;
- dollars by step, over the pages the step ran on, and its mean over every page;
- the mean of each step on each kind of page;
- the steps of the accuracy round that are not built (text check, line-strip
  check, table read, figure checker, structure read, cheap first read of a scan): what the
  run spent on each, which is 0 until it runs, and the estimate for one unit with what it
  rests on;
- the two figures the public pages are built from (`TYPICAL_PAGE_USD` and `DENSE_PAGE_USD`
  in `ops/limits.py`) beside what this run measured, and how many pages a day's open pool
  pays for with and without the checks.

An upload whose recording lacks an answer it asks for is left out and named: a refused
request costs nothing, so its pages would look cheaper than they are.

The record kept (`data/eval/cost-corpus.json`) is of pipeline 0.5.10 (2026-11-11): 63 of the 73 uploads,
315 pages, $4.85 in the recording. A page of text alone sends nothing to a model and costs nothing; the
money is in the pages with equations, figures and tables.

### `eval speed`

A replay waits on no model, so its seconds are the local work. The report prints:

- seconds a page by page kind, at the median and the 95th percentile. A page is given its
  document's seconds divided by its pages: exact for a document of one kind, blurred for a
  mixed one (the page trace, next, is not blurred);
- seconds of one page, from the page trace: the conversion times each layout step on each
  page (`read`, `tables`, `rows`, `figures`, `equations`, `order`, `blocks`, `elements`) and
  the page's `crops` (`pipeline/step_facts.PageTrace`, docs/layout.md "The page trace"). The
  report gives the median, the 95th percentile and the slowest of the pages, each step's
  median, 95th percentile and share of the traced time, and the five slowest pages with the
  step that took most of each. Steps over the whole document (the margin filter, list
  markers, the notices) and the models belong to no page, so the traced layout steps are
  less than the layout stage: the report prints the share (84% on the corpus). A record made
  before the trace says "no page trace". The trace is in the run record (`--records`) and the
  report's `metrics.trace`; a job in the web app does not store it;
- seconds a page by stage (`layout`, `image_pages`, `steps`, `assemble`, `checks`), over the
  documents that have the stage, with the stage's mean over every page and its share;
- start-up apart, as seconds of a job: starting the conversion process and loading its code
  takes the same time for 1 page and for 40;
- wall and CPU seconds apart, and the most memory held by the conversion process and by the
  process that called it (without the model providers' SDKs, about 35 MB, which a job's worker
  also holds);
- what the models took when the answers were recorded, per step, apart from all of the
  above.

`--runs N` replays the corpus N times and counts each upload's fastest run: a slow run is
the machine, a fast one cannot be. `--cores A/B` pins run 1 to CPU list A and run 2 to B.
Where two runs of the same code differ by more than the allowance at a kind's median, the
report says the machine was too busy to judge.

**The bar** (`--against RECORD`): no page kind is slower than in the earlier record by more
than a tenth (`--allowance`, 1.0 for a shared runner) at the median or at the 95th
percentile. Two records are compared only when they name the same CPU model and core count.

| Exit | When |
|---|---|
| 0 | the bar is met, or no record was given |
| 1 | a page kind is slower than allowed; the lines name each |
| 2 | not judged: another machine class, or the machine was too busy |

No speed record is kept: the first runs were made on a busy machine, and the report said so. What they
show is where to look: most of the local time is layout, and in layout the table search, then the crops.
The page trace is always on and has no switch; it costs about 26 microseconds a page.

### `eval burden`

How many decisions a page asks of the person who reviews it, before anyone has reviewed.

**One definition.** A decision is what the review screen counts: a fix the pipeline marked
`required`, with a group (places of a page with the same doubt and the same answer, pages kept
as pictures for one reason, repeated headings of a stored result) as one decision. `core/triage.py` holds it (`units`, `required_decisions`, and `decisions`,
which returns the same decisions as rows: page, kind, reason codes, members). The review
screen, the documents list, the review record, the weekly report, the command line's
summary and this report all count through it. Building the report found two counters that
did not: `triage.review_load` and the weekly report's review-load table counted only
equations, figures, headings and tables, so the paragraphs of a page read from its picture
(6 decisions in this corpus) were on the review screen and in neither. Both now count every
kind of fix.

A decision is on the page of its first member. The report prints:

- decisions a page over the whole set, and a document's decisions a page at the median and
  the 95th percentile over documents (what one instructor meets);
- decisions of one page by page kind, at the median and the 95th percentile, with the share
  of pages that ask nothing;
- decisions by what is decided (equation, figure, heading, table, paragraph);
- decisions by why they were asked, each with its rate per 100 pages. The reason codes are
  `triage.tier_reasons`: a failed check that asks, the fix's own reason, a repeated heading,
  or `below_accept` when only the confidence held it back. A decision with two reasons is
  counted under both;
- the documents that ask the most a page.

An upload whose recording lacks an answer it asks for is left out and named: an unanswered
request fails its element, and that decision would be the recording's, not the
conversion's. A record kept before decisions were measured is "not measured", not a
document that asks nothing.

**Equations and table math not compared.** The record also says how many equations (and how
many tables with math in a cell) the check against the page could not compare, by cause
(`not_compared` in the record, a table in the printed report): `no_characters`,
`no_usable_characters`, `unmapped_characters`, `bold_letter`. The check is a passed one, so it
never shows as a decision; this is where it can be counted. A table cell of math writes the
same passed check (`table.math_not_compared`) with the same causes (and `no_local_grid` or
`grid_not_aligned` when the page's own text has no grid to hold the cell against), and no card.

**The bar** (`--against RECORD`): the whole set and every page kind with at least 10 pages
ask for no more decisions a page than in the earlier record (`--allowance`, 0 by default).
Two records are compared only when they are of the same documents and measured the same
number of uploads.

| Exit | When |
|---|---|
| 0 | the bar is met, or no record was given |
| 1 | the set or a page kind asks for more than before, or a decision of band 1 or 2 became optional; the lines name each |
| 2 | not judged: other documents, or a different number of uploads measured (with `--same`: no upload was measured) |

The last line printed is the verdict ("The bar is met: ...", "The bar is NOT met." or "The bar was not judged: ..."); the lines that say where it fails, and the note that the band check was not made, stand above it.

**A decision that became optional.** The count cannot see a risky decision turned into a note.
Each upload's row in a record also holds its decisions' elements with their bands (`asked`)
and the elements whose fix is optional (`optional`). Against an earlier record that holds
them, the bar fails when an element that was a decision of band 1 or 2 is optional now, and
names it (`upload element`). Element ids can move when a reader changes, so a line naming an
element that no longer means the same thing is read, not trusted. A record made before the
rows held these (`data/eval/burden-corpus.json` is one until it is made again) is compared by
the counts alone and the output says "The band check was not made".

**Fewer is not better by itself.** A change that stops asking about something wrong lowers
this figure and raises the errors nobody is told about. The bar is read with the counts of
silent errors, never alone.

**The replay record, and CI.** `data/eval/burden-corpus.json` is also the record CI's eval
gate holds a pull request to. With `--same` the bar is not "no more decisions" but "what the
record has", in two parts:

- **the decisions**: every upload measured now must ask for exactly the decisions, on exactly
  the pages, that the record has, fewer as well as more, because a rule that stops asking
  about something wrong is as much a change as one that asks more;
- **what each page says** (`content` in the record, `eval/content.py`): the page as Listen
  says it, one line for each heading with its level, paragraph, list item, table row and
  picture description, with each formula in spoken words. No count of decisions sees a lost
  heading or a minus sign that became a plus; this does. The tool's own notes on a page (the
  note before the document, the contents list, the closing note) are not in it, and neither
  is bold or italic type, which Listen does not say.

A page of an openly licensed file is kept as its lines, so the failed run prints what changed as
a diff, and the re-made record shows it in the pull request. Of a file whose answers are kept
out of the repository only a hash and the counts of lines and words are kept. A record made
before the pages' words were kept fails until it is made again. An upload measured now and not in the record is a
difference; an upload the record has and this machine cannot replay is not compared. CI
holds the public files only: the answers for the CC BY-NC-SA files are kept out of the
repository (`corpus.KEPT_OUT`), so CI replays about half the uploads and the box replays
all. The record is made on the box, with the kept-out answers, by this command and never by
hand:

```bash
uv run readablestem eval burden --out data/eval/burden-corpus.json
uv run readablestem eval burden --against data/eval/burden-corpus.json --same   # what CI runs
```

CI runs the second command in two shards, each with `--only` for half of the files
(`scripts/eval_gate_shard.py`). `--same` compares only the uploads a run measured, so the two
shards together hold the whole record's bar.

A pull request that changes the pipeline fails the second command when its change moves any
upload's decisions or any page's words, and passes when the record was re-made in the same pull request. The
eval guard (`eval-guard.yml`) asks for the re-made record when a change touches a rule that
decides acceptance ("Eval guard"); the replay finds the change the guard could not name.

### `eval outputs`

Every other eval stops at the element list or at the markup of the student page. This one
opens the files a student is given and counts what is wrong in them.

**What is read.** From each converted upload the command builds the student page, the Word
file, the EPUB, the two Canvas files (the page for a Canvas Page and the file for Canvas
Files), the Common Cartridge and the Listen transcript, through the code the downloads use,
and reads each one back from its bytes into one inventory (`pipeline/output_audit.py`):
the blocks of words in reading order, the equations and whether each has a spoken form, the
pictures and their alt text, the tables with their header cells, the links inside the file
and whether each lands, the notes and the language. Words a reader hears and does not see
(`alt`, `aria-label`, `alttext`, text for screen readers only) are read as what they are.

**What is compared.** An export is right when it says what the page says, so each export is
compared with the page it was made from. The page is compared with the stored result: every
element has a place, in the stored order, and every open decision and kept picture is
marked. Whether the words inside a place are the right words is the business of the lane
evals, and is not counted here.

A count is one wrong place: a kind, the output, the page and the element id, and none of
the document's words. Each place is counted once.

| Kind | A place where |
|---|---|
| `out_char` | a character is not text (private use, a replacement character, a control, or the placeholder of a picture left in words: U+FFFC in text, in a paragraph's or a Word run's words) |
| `out_text_lost` | words of the page are in no place of the output, or an element's own words are not at its place (3 or more of them and a quarter or more; `Facts.words`) |
| `out_text_twice` | words that are once on the page are twice in the output |
| `out_order` | a block is in another order than on the page |
| `out_math_fallback` | an equation is not an equation in the output, or has no spoken form |
| `out_link_dead` | a link inside the file leads nowhere in it |
| `out_alt_missing` | a picture that is not decoration has no alt text |
| `out_table_header` | a table has no header cell where the page's has one |
| `out_heading` | a heading is empty or skips a level, or the title is said twice |
| `out_lang` | the file states no language, or another than the document's |
| `out_note_lost` | a note of the page is not in the output (its back-link is no part of the note) |
| `out_hole` | a sentence has a gap: a space before its full stop or comma, "the -x" |
| `out_notice_missing` | an open decision or a kept picture has no note at its place |

**What an output leaves out on purpose** is a written list (`output_audit.ABSENT_BY_DESIGN`),
and nothing else may be missing: Word has no skip link and no visible page labels, the EPUB
has neither and builds its own contents list, the Canvas page has no skip link, and the
transcript says neither the page labels nor the title of the contents list.

**What a format cannot hold is not asked of it.** Each limit is one rule:

- A Word table can mark a row as a header and nothing else. A header column of the page is
  not asked of the Word file.
- Each format numbers a note's mark in its own way, so the mark's digits are not compared.
  A Word footnote with no words is a mark that leads nowhere, and is a dead link.
- A voice adds the word "link" before a link's name and reads a table row by row, so the
  transcript's words are compared by their letters.
- The transcript closes the space before a full stop, and says a paragraph that is only a
  formula in words. A gap is therefore judged where the page has it, and counted for the
  transcript when the transcript says that sentence.
- A formula in a table cell is written once for a voice and once for the eyes. It is one
  thing: a file that shows both is counted as words twice.
- A picture is decoration only where the page says so; an export is held to the page's
  count of them.
- MathML counts as a spoken form.

**It measures the page before anyone has reviewed it.** The replay converts and nobody
decides anything, so every proposal that waits for a required decision is open. A page that
shows such a proposal with no mark at its place is counted under `out_notice_missing`. That
is the largest figure of the record, and it is a count of the draft, which cannot leave as a
finished file while a decision is open. It is counted because a draft can be downloaded
after a confirm, and its reader has only the banner at the top to go by.

**Known false positive.** `out_hole` also fires where the source itself writes a space
before a colon or a full stop (a slide that sets "O(1) :").

```bash
uv run readablestem eval outputs --out data/eval/outputs-corpus.json
uv run readablestem eval outputs --only r18_arxiv_opt        # one file
uv run readablestem eval outputs --from kept.json            # report on a kept replay
```

**Pictures.** Beside the audit, each upload's row holds `pictures` (`eval/pictures.py`):
`not_converted`, the figures shown as the picture of the original, by reason; `other_pictures`,
equations, tables and paragraphs shown as pictures; `empty_alt`, pictures the page does not mark as
decoration and gives no alt text; and `handwriting_regions`, the page and box of each region called
handwriting. Counts and boxes only, no words.

It spends nothing and gates nothing. Exit code 0: measured; 2: nothing could be measured.
An upload whose recording lacks an answer is reported apart, as in the other reports.

The record kept (`data/eval/outputs-corpus.json`) is of pipeline 0.5.10 (2026-11-11). The release bar is
0 for `out_char`, `out_text_lost`, `out_link_dead`, `out_alt_missing` and `out_notice_missing`, judged on
a held-out replay, which does not exist yet.

What none of the reports has yet:

- A replay of held-out whole documents (the recording is not made), and so a bar or a
  public figure.
- A long document. The longest corpus file has 39 pages; the 100-page math-heavy document
  the audit timed is not in the corpus.
- A LaTeX source, a Word or a PowerPoint file: the corpus has none whose answers are
  recorded, so the `source` kind has no row.
- How long a background (batch) check takes to come back: no batch answer is recorded.

## The same file gives the same document on any machine

A score or a replay means something only if a result does not depend on the machine that
made it. The rule (`core.types.NotFinished`, tests/test_determinism.py):

- A budget counts work: candidates tried, cells tested, pixels read. That is the same on
  every machine.
- A limit on time, memory or money may only stop a step. It never quietly changes what a
  page contains.
- A step that stops says so with a "not finished" fact: `{step, page, reason, done, of}`,
  with no document text (operations.md, "Step facts and the step report"). Every report made
  from a measured replay lists these facts in its record and names the steps in its header.

Three tests hold the rule:

1. **Every clock is named.** The test finds each read of a clock in `pipeline/` and
   `source/` and compares the list with a table in the test file that says what each is for:
   a timing field, a cache's expiry, a limit that ends the conversion with a code, a limit
   whose step writes the fact. A new read fails the test until it is added to the table,
   which is when to ask whether it can change a document.
2. **A planted step.** A conversion with a step planted in it that leaves a page out once
   its clock has passed a second is compared with the same conversion at full speed. The
   comparison names the earliest part of the result that differs, and passes only when the
   step wrote the fact.
3. **The corpus, twice** (`-m workflow`). Every corpus upload is replayed as it is and
   again held back to a quarter of the time (`eval.measure.run(..., share=0.25)`: the
   conversion and everything it started are stopped and continued ten times a second, so
   every clock they read runs four times as fast against their work). The two results are
   hashed part by part with the fields of seconds left out (`measure.parts`: page types,
   elements, the fixes of each kind, the HTML, the rest). An upload may differ only if a
   step of the slower run wrote a "not finished" fact the quicker one lacks, or if it is
   in the test's `KNOWN` list with the plan item that ends its difference.

The ink analysis of a page is limited by a count of work (`page_type.INK_MAX_ITEMS`,
`INK_MAX_SEGMENTS`); its clock is only a guard against a hang (`INK_GUARD_S`, 60 s a page). So which pages
are read for handwriting does not depend on how fast the machine is.

The table search (WS5.14) is the other clock that can change a page, and no count of work
can replace it: its cost is inside PyMuPDF and its layout package, and nothing on the page
before the search predicts it. Its limit is the CPU time of the thread that searches
(`time.thread_time`), so a machine that is only busy does not reach it, and a stop writes
`table_search` with `time_limit` for each page it cut short and the notice
`tables_not_searched` on that page (tables.md, "Which pages are looked at", has the sizing).
No corpus upload reached it at a quarter of the speed. The regression test in
`tests/test_determinism.py` plants a sleep of two seconds in each search under a limit a wall
clock would pass on the first page and the result does not change by a byte; the same file
with no time left gets the facts and the notices and no table on its first page, and with
`TABLE_SEARCH_UNLIMITED` it gets its table. Evals and replays run the search without the
limit (`TABLE_SEARCH_UNLIMITED`, set by `measure.replay_settings` and by every
`readablestem eval` command), so no score depends on the machine. A replay in which the
search stopped anyway is not measured: its upload ends with the error `table_search_stopped`,
which every report lists. A search that could not be made at all (the add-on missing) writes no
such fact, so a measure run (`measure.run`) refuses to start where the add-on cannot be loaded
(`NoTableDetector`).

Not covered: a document long enough to reach the limits by its size. The corpus's longest
upload is short of that, so a 100-page math-heavy document converted under several CPU
limits is still owed.

### Development and held-out, and the two bars (`eval/split.py`, `eval bar`)

A bar set on the pages a fix was built on says nothing about the next document, and a score
under settings production does not run is a score for another product. So, for every eval
added from November 2026 on:

1. The set is split into development and held-out by document, never by page:
   `split.split(seed, {document id: sha256 of the file})`. A document's side depends only on
   the seed and its id, so a new document moves no other.
2. Thresholds, prompts, worked examples and rules are tuned on the development side only.
   The held-out side is read only by the scorer, and `Split.verify` checks its hash (ids and
   file hashes) against the registered one before a run.
3. Each eval has two bars. The release bar is the first held-out measurement under the
   production profile (`ops/production.profile.toml`): a release may not be worse. The goal
   bar is the figure the fix is built toward.
4. A held-out set that was used to choose between designs is spent. Its documents are passed
   as `spent` and are development from then on; new ones are drawn.
5. The stop rule, standing since 2026-11-25. A release is a pipeline version
   (`PIPELINE_VERSION`). A held-out set is scored once for a release, on the head that is to
   be released. If a row is worse than its release bar, that release is not made: the bar is
   not changed, no page is opened, and there is no second run for that version. A rule built
   in knowledge of a failed row's totals is not judged on this set again, under any version
   number: the same set with the version raised is the second run this rule forbids. Such a
   rule is judged on a held-out half drawn after it was built. What may follow on the same
   set is a later release whose changes were not chosen by the failed totals, judged by its
   own single run.

A report says four things about its run: `split.name` and `split.set_sha256`
(`Split.stamp`), `profile.sha256` and `pipeline_version`.

```bash
uv run readablestem eval bar report.json --measure kinds.dense_math.usd_page.p95 --at-most 0.1
uv run readablestem eval bar report.json --measure errors_per_100 --at-most 3 --kind goal
```

| Output starts with | Exit | When |
|---|---|---|
| `bar met` | 0 | held-out documents, production profile, the number meets the bar |
| `bar not met` | 1 | held-out documents, production profile, the number does not |
| `development score` | 2 | scored on development documents, or not under the production profile |
| `refused` | 2 | the report lacks one of the four, or has no number at `metrics.<measure>` |

The older reports (`eval pipeline`, the 15 registered sections of `gold/heldout.py`) record
their profile and pipeline version but no split, so `eval bar` refuses them: their bars are
the ones `eval gate` checks.

### Eval guard (`eval-guard.yml`)

A pull request that changes a setting in `src/readablestem/config.py` that decides what a
model answers (the model ids such as `ANTHROPIC_MAIN_MODEL` or `ANTHROPIC_STEP_MODELS`, the
`*_effort*` settings, `*max_output_tokens`, thinking and reasoning settings; an explicit list
in `scripts/eval_guard.py`, compared by parsed value, so reformatting is not a change;
timeouts, retries, concurrency and call limits are not on it) or a prompt (a `.md` file under
`src/readablestem/models/prompts/`, subfolders included; a file moved with its content
unchanged is not a change) fails unless it also changes the matching
`data/eval/latest-*.json` report(s). The message points to "How to rerun". The mapping is in
`scripts/eval_guard.py` (tests: `tests/test_eval_guard.py`): a prompt needs the reports of
the tasks that use it (`equation*.md`: equations and document; `figure*.md`: figures and
document; `judge_*`: figures; `table.md`: tables local and document; `image_page*.md`,
`IMAGE_PAGES_MODEL` and
`ANTHROPIC_EFFORT_IMAGE_PAGES`: `latest-image-pages.json`, a run of the scanned and handwritten
pages pass (the document task reads typed PDFs and never calls that pass; the committed one is the
36-page typed-scans run of `scripts/typed_scans_check.py`, first made at 0.5.28, docs/eval-image-pages.md;
`page_order.md` and the page order settings: document; `page_reader*.md` and
`PAGE_READER_MODEL` (a constant of `config.py`): the replay record `burden-corpus.json`, the one record that
sends its requests: the committed `latest-*` reports were made while the code's default was off); a change to the Claude model pair
needs all four Claude reports (equations, headings, figures, document); the OpenAI pair
needs none, because no committed report was made with it. A prompt or a model setting the tables
do not list fails with the name of the table to add it to (`PROMPT_REPORTS`, `MODEL_REPORTS`): no
report is assumed to send it.

**A report counts when it was made with the change that needs it, judged by content.** Let R be
the commit the report says made it: `provenance.commit` of a report or record (the top-level
`commit` of a measured record such as `burden-corpus.json` when it has no `provenance`), when
`clean` is true and git has the commit (`git cat-file -e`). R is that commit whether or not it
is an ancestor of the head: a commit of the pull request, one on main before the branch, one on
another branch, or a main commit the branch has not merged; the change from it to the head is what
counts. A report with no stamp, a stamp of a tree with changes, or a stamp
that is no full sha falls back to the last commit of the pull request that changes it, which is the
commit that brought it in; so does a report that names a clean commit the clone does not have.
The guard prints which way it judged each report. A report that is missing at the head (deleted) keeps all its reasons. The guard works out
the reasons for the reports again from R to the head, tree to tree (`git diff R head`, R itself
the base, not the merge-base; the same code that finds them for the pull request), and the report
counts as updated when none of its reasons is among them: the acceptance rule, the inline prompt text, the prompt `.md` and the
model setting it is needed for are the same in R as at the head. A record committed before the
rule it records was changed is not a measure of that rule, so the guard names it ("the report was
made without the change that needs it") and asks for a re-make; so is a stamped record made
without the change however it arrived (merge, cherry-pick, `git checkout other -- path`, revert).
The commit that changes the rule and the report together counts; so does a later one, and so does
a later commit that only moves a comment or edits another rule of the same module, or a clean
merge of main. The order of the commits is not read. What the stamp cannot settle: a record with
no stamp that is brought in by cherry-pick, copy or revert counts from the commit that brought it
in (re-make it). Nor can it settle a clean stamp of a commit the clone does not have. The
workflow's `fetch-depth: 0` fetches the branches on GitHub, the tags and the pull request's ref,
so a commit amended, squashed or rebased away before the push, or one only on a branch that was
never pushed or was deleted or force-pushed since, is not there; the guard says "the commit it
names, <sha12>, is not in this repository: amended, squashed, rebased, or made on a branch that
was never pushed" and counts the report from the commit that brought it in. An honest record whose
commit was rewritten then passes, as it should; a record made at the old rule on an unpushed
branch and brought in by cherry-pick or copy passes too (re-make it). The guard cannot tell the
two apart from git history alone.
A stamp is what the record says about itself, so the guard trusts the writers in
`src/readablestem/eval/`, not a hand-edited file. Those writers take the state of the source
before the run starts (`run_record.source_state`) and stamp the report with it, so a commit made
while a long run was going does not become the report's commit; and they check it again when they
write (`run_record.source_at_write`): a tree that differs at write time (another commit, or
changes it did not have at the start) is stamped as having changes. A branch switched and switched
back, or an edit made and undone, during the run is not seen: don't change the checkout a run
reads from while it goes. `eval ... --records` keeps
the state in the kept-records file, and `--from` stamps its report with it; records kept before
that have none and are stamped as made on a tree with changes (the guard then counts the report
from the commit that brought it in).

**What decides acceptance.** A change to a rule that decides whether a reading is accepted or
goes to a person needs the replay record, `data/eval/burden-corpus.json` ("The replay
record"), re-made in the same pull request. The rule is small and has no line numbers. A
module under `src/readablestem/pipeline/` or `src/readablestem/source/` decides acceptance
when one of its functions sets `Status.ACCEPTED` or `Status.NEEDS_REVIEW`, makes a `Check`
(what is flagged), asks `core/triage.py` which tier a reading gets, or routes a "not an
equation" box. Such a module counts whole: every module-level constant (`UPPER_CASE`, a
leading underscore included) and every function and method, private helpers too, is a rule,
because a helper that sets nothing (a fallback's `_owes_main_reading`) still moves what is
accepted. So is a `config.py` setting with `accept` in its name. They are compared by parsed
value (`ast`; a function without its docstring), so a comment, a docstring or `0.80` written
`0.8` is no change, and a constant in a module that decides nothing (`layout/`) is not a rule.
A module is found by what it does, so a new step that sets a status or makes a `Check` is
covered without a list to update.

Some modules decide without any of these and are named in the script (`WATCHED_MODULES`):
`pipeline/run.py`, the orchestrator, which passes the arguments that move a tier (an image
page's `fallback`) and decides which earlier answers are used again (`reusable`,
`_PageAnswers`); `pipeline/not_equation.py`, which says which box becomes words or a figure;
`pipeline/validate.py`, which checks a converted reading; and
`pipeline/text_layer_compare.py`, which compares a reading with the page's text layer. The
closed list itself, `core/triage.py`, counts as well (a row moved is a rule moved). In them
every function and every constant, private ones included, is a rule. Most edits of `run.py`
therefore ask for the replay record; it is a $0 re-make, or the `Eval-Unchanged` trailer when
the edit moves nothing.

Three more kinds of module are watched the same way (every function and constant is a rule,
`watched_paths`): the `eval/` modules `pipeline/run.py` hashes into the identity of a stored fix
(`_CONVERSION_MODULES`, read from that file: the converter's normal form, the scorers' symbols,
the tree distance, which are also the page-agreement path); the speech modules
(`pipeline/speech*.py`); and the helpers the deciding modules import, one step (a module of
`core/` or `pipeline/` that a module with a rule, above, imports: `mathml_shape`,
`operator_names`, `core/mathchars`). What a helper itself imports is not followed. The rest of
the packages `code_identity` hashes (`core`, `models`, `pipeline`, `source`) is not watched
as a rule: a module that is none of these and builds no request can change what a student is
given without the guard asking.

Text held in Python and sent to a model is found by what reaches a request, not by its length
(`model_texts`). In the modules of `core/`, `models/`, `pipeline/` and `source/`, a function
that makes a `VisionRequest`, `TextPart`, `Question` or `Choice` is a
root: what it puts into the request and into the local names that go in is text, and so is
every module-level constant and helper function that text names, all the way down, with
the numbers that cut it (`LATEX_LIMIT`). Nested tuples and dicts,
f-strings and text added together are all compared by their text (a re-wrapped line is no
change). In a `models/` module every module-level string is also one, whatever its length
(a constant such as `EQUATION_INSTRUCTIONS`). A comment, a docstring, a `raise`, an `assert`
and a log message are not text. A change needs the reports of its task: `EQUATION*` the
equations report, `FIGURE*` the figures report, a module `equation*`, `figure*`, `table*`
or `image_page*` that task's reports, a `page_reader*` module the
replay record, a module of the model clients that every request goes through the document
report and the replay record; any other fails until it is added to `MODULE_REPORTS`. A constant or helper a request takes from another module of those packages (`from m import
NAME`, `m.name()`) is followed one step, into that module, and counts as `m.NAME` in the module that
imports it, so changing the helper's text asks for the same reports as changing the importer's.
What is not found: a prompt put together two modules away.

Opt-out, for a change that does not alter what a model is asked, which model answers or what
is accepted (a renamed constant, a comment): add the label `eval-unchanged` to the pull request (it
waives the whole pull request, and a person sets it on purpose), or put a trailer
`Eval-Unchanged: <reason>` in the last paragraph of a commit message (the reason is required). A
trailer counts only for the change it sits on: the waiver holds only when every commit of the pull
request that changes a file that makes a report necessary (a prompt `.md`, `config.py`, a module
whose acceptance rule moved, a module that holds a moved inline prompt, and the modules whose text
that prompt reads; not every changed module of the packages) carries one. A commit that changes
only reports, data or docs neither waives nor needs one, so a trailer written for a report commit
waives nothing else. A merge commit counts for the files its own resolution changes (`git log
--diff-merges=remerge`: how the merge differs from the one git makes by itself; git 2.36 or newer,
and the workflow's `ubuntu-24.04` has 2.43 or newer), so a prompt rewritten while resolving a
merge is a change of its own, and a clean merge is none, also when main and the pull request edited
the same file in different places (GitHub's merge commit of a pull request).
The guard prints the waiver and the reports it did not need, so a reviewer sees it. Prompt text a
model reads is never a refactor: change it and re-run.

## The public demo

The committed demo is OpenStax *Physics* 2.3 "Position vs. Time Graphs" (13 PDF pages), built
with the real models. It shows the pipeline's proposals as they come, including ones a reviewer
would fix. A `--fake` build is marked as a placeholder and `ops launch-check` flags it.

```
MODEL_CONCURRENCY=4 uv run readablestem demo build --page 2-3-position-vs-time-graphs \
    --profile production --max-usd 1.50 --answers ../demo-answers.jsonl
```

It prints the page to PDF, converts it, and writes `index.html` (the converted page with a
short note saying it is a demo of an OpenStax CC BY page, with attribution
and a link to the original), `report.json` (the `DocumentResult` without the HTML) and
`source.pdf` (the exact input) to `src/readablestem/web/demo/`. The page is
looked up live, and only a book under CC BY is accepted. What follows a new
demo is in [web.md](web.md), "The demo and the public pages".

When only the output changes (the assembler, the stylesheet) and the models' answers do not,
write the page again from the stored result, with no model and no cost. The report keeps the
stored answers and the pipeline version that made them:

```
cd src/readablestem/web/demo
uv run readablestem demo rerender report.json source.pdf index.html
```

## What the numbers do not show

- **Small samples.** Every result is quoted with its sample size and an interval. On the
  development sample of 30 equations one equation is 3.3 points, and at 0.80 the 95% interval is
  about 0.63 to 0.90.
- **Clean inputs.** The OpenStax sets are printed from web pages: one renderer, one set of fonts, a
  single column, no scanning noise. Expect real documents to score lower.
- **The scorer's ceiling.** A perfect transcriber scores 0.83 on the primary equation score of the
  development sample, because five known-correct readings are written in another shape. Exact match
  also ignores how a screen reader speaks the result: two different MathML trees can read the same.
- **The figure judge is a model.** Its pass rate means "agrees with a model that reads the picture
  and the OpenStax alt text", not "helps a blind student". It was never checked against a
  person's labels.
- **Automated HTML checks.** Static and axe-core checks find only the problems a machine
  can detect. Zero violations does not mean the output is usable with a screen reader;
  nothing here replaces testing with assistive technology and people who use it.
- **No conformance claim.** ReadableSTEM assists people making course material accessible.
  None of these numbers establishes conformance with WCAG or any other standard.

## Files

| Path | Role |
|---|---|
| `src/readablestem/eval/corpus.py`, `eval/answers.py` | the test corpus and its recorded model answers |
| `src/readablestem/eval/run_record.py` | the commit and the state of the tree a report was made from |
| `src/readablestem/eval/measure.py` | one measured replay of the corpus: each upload converted as a job is, in its own process, with page kinds, step facts, dollars, seconds and memory |
| `src/readablestem/eval/cost.py`, `eval/speed.py`, `eval/burden.py` | `eval cost`, `eval speed` and `eval burden`: the reports made from a measured replay, and the speed and review-load bars |
| `src/readablestem/pipeline/output_audit.py`, `eval/outputs.py` | the output audit (a reader for each file a student is given, and the counts) and `eval outputs`, which builds the files from a measured replay and reports the counts |
| `data/eval/outputs-corpus.json` | the last output-audit record of the corpus (development set) |
| `src/readablestem/eval/pictures.py` | the count of pictures (not converted by reason, content pictures with empty alt, regions called handwriting) that `eval outputs` keeps for each upload |
| `data/eval/cost-corpus.json` | the last cost record of the corpus (development set). The speed record, `data/eval/speed-corpus.json`, names its machine and is not kept |
| `src/readablestem/cli/eval_cli.py` | the `eval` commands |

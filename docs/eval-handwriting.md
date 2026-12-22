# Handwriting, measured once: an answer key of real human ink (2026-10-21)

Of the scripts named here only `handwriting_accuracy.py` and `handwriting_eval.py` are still in
`scripts/`. The others were removed after the measurement and are in git at `bfe933e8`
(`git show bfe933e8:scripts/<name>`).

[eval-image-pages.md](eval-image-pages.md) measured the scanned and handwritten pages pass
([ADR 0007](decisions/0007-image-pages.md)) on synthetic scans of printed pages and on real papers
made into scans, and says plainly: "Handwriting is measured only by eye on four pages. There is no
handwriting answer key." This page builds that answer key and measures handwriting once, so that the
owner can decide whether the app may advertise handwriting. The set, the metrics and the decision
rule were registered before any model call
([data/handwriting/PREREGISTRATION.md](../data/handwriting/PREREGISTRATION.md), hashed in
`data/handwriting/REGISTRATION.sha256`, committed in `7e33024`); nothing about the pipeline, the
prompt or the settings was changed after any number. Every model answer was recorded once and
every table below is re-scored from the recordings (`scripts/handwriting_eval.py report`).

**The short version.** On 24 pages of real human handwriting (205 expressions, held-out), the image
page pass with `claude-opus-5-5` ends with **0.566** of the equations exactly right end to end on
the primary score (95% cluster interval 0.515 to 0.618; 0.576 on the symbols score), and **no wrong
equation without a review item** (0 silent wrong equations, on the symbols and on the strict
score). Registered rule: advertise if the primary is at least 0.50 and silent wrong equations are 0.
**By the letter of the rule, both hold.** What the rule does not capture, and the owner should read
before advertising: 43% of the equations are wrong, and the reason none is silent is that the
model calls 85% of handwritten blocks `medium` or `low` confidence, so 5.7 decisions per page are
required (typed pages: 1.4); it silently dropped four whole display equations of one page (nothing
flags them); and 35 of the 56 expressions set as display equations came out as inline math in a
paragraph or list item, not as display equations. The cost is $0.066 a page. Total spend $2.09 of
the $8.00 cap.

**Added afterwards (same day): the silent omission is now a required item.** A check compares the
page picture with the regions the blocks account for and makes a stretch of writing nobody read a
required decision ("The omission check" below). Replayed at no cost, it flags the known page, adds
no decision on the 10 development pages and 0.04 a page on the clean held-out pages (one false
flag in 23), and changes neither the primary score nor the silent wrong equations (0 and 0). It
does not touch the 35 display expressions read as inline math.

**The ceiling, stated plainly.** Most of the "wrong" equations on this answer key are not the
reader's mistakes: two thirds are ink (or a label) that one reading cannot settle, about a quarter are a
notation the label chose (`\overline` for `\bar`, `\binom` for a matrix), and real misreads of clear ink
are 3% to 11% of the wrong ones (3, 10 and 2 equations on the development, first held-out and fresh
parts). The same model reading each expression alone, from the clean ink with no page and no scan, scores
0.61 to 0.64, the same as the page reading, so the primary score on this answer key tops out near 0.65
for this model whatever is done to the page, the picture or the prompt. See "Root causes and fixes".

**Updated the next day (2026-10-22): root causes, fixes and a fresh held-out set** ("Root causes
and fixes" below). Two thirds of the wrong equations are ink a reader cannot settle from the page,
about a quarter are a notation the label did not use, and the model reading each expression alone from
clean ink gets the same share right as the page reading; so nothing tried raised the share of
equations right beyond noise (fresh set, paired: +0.031, interval -0.024 to +0.083) or cut the 5.8
required decisions a page. What was fixed: display lines set as inline math (16 of 49 on the fresh
set, now 56 of 57) and writing a reader left out (now read, not only flagged). **What did not hold up:
the zero silent wrong equations above: 2 of 192 on the fresh set, 2 of 161 for the unchanged pipeline,
both in blocks the model called `high`.** The numbers in this part, up to here, are the first
measurement's and stay as they were.

## The set

Real human ink from Google's MathWriting dataset: people copying a rendered LaTeX expression on a
touchscreen or with a digital pen, so that the label is what the writer was asked to write.
**License CC BY-NC-SA 4.0 (Google LLC), so none of it is committed**: the repository holds the
builder and `data/handwriting/manifest.json` (identifiers and SHA-256 hashes of every ink file,
page picture and gold file); `scripts/handwriting_eval.py fetch`, `build` and `verify` rebuild the
set from the 2.9 GB archive (verified byte for byte on the author's machine, with the DejaVu Serif
font hashed in the manifest). Attribution: [data/handwriting/ATTRIBUTION.md](../data/handwriting/ATTRIBUTION.md)
(Gervais, Fadeeva and Maksai, arXiv:2404.10690). Only human ink is used; MathWriting's synthetic
ink is not. Other sources: CROHME 2019 (research use only, no license file found) and openly
licensed scanned lecture notes with a typed transcript (none found) were not used, so there is one
source; its breakdown is by the dataset's own splits and by strata.

| | Dev (MathWriting `valid`) | Held-out (MathWriting `test`) |
|---|---|---|
| Units / PDF pages | 5 / 10 | 12 / 24 |
| Gold equations (display / inline) | 75 (32 / 43) | 205 (56 / 149) |
| Tokens 3-7 / 8-15 / 16+ | 42 / 32 / 1 | 51 / 141 / 13 |
| Ink black / blue / graphite | 15 / 46 / 14 | 72 / 101 / 32 |
| Plain / ruled paper | 57 / 18 | 120 / 85 |

Manifest SHA-256 `81dcbe862ec01e10ebf6fdddfac8276d2800d1fe422e612c93af139b6d9f8676`. The two parts
are different splits of the dataset, which keeps every expression in one split only.

**How the pages are made** (`src/readablestem/eval/handwriting_set.py`). A label is used if it
converts by the pipeline's own LaTeX path with no unknown command, has 3 to 40 tokens, is at most
150 characters, and has no text mode and no run of plain letters spelling a word. Pages are US
Letter at 300 dpi, two to a document, up to seven blocks each: a short typed sentence with one or
two handwritten expressions inside it ("Since [ink] we obtain [ink] directly."), or a handwritten
display expression on a line of its own, centerd or after a typed label ("3."). The ink is drawn at
pen width in black, blue or graphite, a third of the documents on ruled paper, and each page is
degraded by `eval/scan.py` (150 to 200 dpi, small rotation, shading, grain, blur, JPEG 55 to 75) and
set in an image-only PDF with no text layer. The gold is one record per expression in the document
task's format, so the existing scorers apply unchanged.

**What it is not.** The ink is not paper handwriting: it is touchscreen ink, often fast and sloppy,
drawn onto a composed page and then degraded like a scan. The label is the writer's task, not a
transcription of the ink, so a faithful reading can be marked wrong. The words around the inline
expressions are typed, and the prose is not scored. There is no handwritten prose, diagram, table,
crossing-out or multi-line derivation. Claude may have seen MathWriting in training.

## How it was run

Production pipeline at `origin/main` (`e4edab1`), `FEATURE_IMAGE_PAGES=true`, page reader
`claude-opus-5-5` at its default effort (`low`) and 200 dpi, equation step `claude-opus-5-5` main and
`claude-haiku-5-5` cheap, no second automated check, one unit at a time, once per part: dev (cap
$2.00), then held-out (cap $8.00 minus the dev spend). Image page prompt `image_page-632b4d29`
(unchanged, hashed in the registration). Both runs finished every unit; no cap stopped either.

## Results

| | Dev (75 equations, 10 pages) | **Held-out (205 equations, 24 pages)** |
|---|---|---|
| **equations right end to end, primary `exact_lenient`** | 0.587 [0.493, 0.663] | **0.566 [0.515, 0.618]** |
| equations right end to end, symbols (credit) | 0.653 | 0.576 |
| detection recall / precision | 0.973 / 0.986 | 0.980 / 1.000 |
| **silent wrong equations**, symbols / strict | 0 / 0 | **0 / 0** |
| matched equations that are an asked item | 72 of 73 | 194 of 201 |
| output equations with no gold partner | 1 | 0 |
| gold equations nothing was aligned to (missed) | 2 (not asked) | 4 (not asked; one page, below) |
| blocks `medium` or `low` confidence | 56 of 64 (0.875) | 133 of 157 (0.847) |
| required decisions / optional notes per page | 5.8 / 0.6 | 5.7 / 0.8 |
| `[illegible]` markers | 1 | 0 |
| pages read / kept as image / fell back | 10 / 0 / 0 | 24 / 0 / 0 |
| page read: $ per page / whole pipeline: $ per page | 0.043 / 0.051 | 0.062 / 0.066 |
| page read: seconds per page | 9.2 | 10.6 |

(The interval is a 95% cluster bootstrap over units: 10,000 resamples, seed 20261021. Dev is not
pooled with held-out. On the symbols score the held-out interval, uncredited, is 0.520 to 0.634.)

### By stratum (held-out; descriptive, no tests; the per-unit range is 0.385 to 0.750)

| | gold equations | found | primary right | symbols right |
|---|---|---|---|---|
| display (set on its own line) | 56 | 52 | 32 (0.571) | 33 (0.589) |
| inline (inside a typed sentence) | 149 | 149 | 84 (0.564) | 85 (0.570) |
| black ink / blue / graphite | 72 / 101 / 32 | 68 / 101 / 32 | 0.542 / 0.564 / 0.625 | 0.542 / 0.574 / 0.656 |
| plain / ruled paper | 120 / 85 | 120 / 81 | 0.542 / 0.600 | 0.558 / 0.600 |
| 3-7 / 8-15 / 16+ tokens | 51 / 141 / 13 | 51 / 138 / 12 | 0.627 / 0.539 / 0.615 | 0.647 / 0.546 / 0.615 |

Nothing in the strata separates clearly: a difference of a few points on 32 to 150 equations
is inside the noise of 12 units (the interval above is 10 points wide). Ruled paper and graphite ink
are not worse.

### What the review flags did (held-out)

- **Nothing wrong was silent, because almost everything was asked.** 194 of 201 matched equations
  belong to an asked item; the 7 that do not are all right. Of the 85 wrong ones, all 85 are in an
  item a person is asked to decide. The mechanism is not the design's structural rule: a paragraph
  is required when the model gives it `medium` or `low` confidence, and on handwriting it does so for
  85% of the blocks (Opus on the scans of printed pages: 1% on the development scans, 7% on the held-out paper scans). So the zero is a measured
  property of this model's confidence on this ink, not something the pipeline enforces, and it
  could change with a model or prompt that is more sure of itself.
- **Display equations are not display equations.** Of the 56 expressions set on a line of their
  own, 17 came out as display equation blocks (each a required decision with a second reading of
  the crop: the crop and page readings agreed on 14, 3 of the 14 wrong, and disagreed on 3, all
  3 wrong), 35 as inline math inside a paragraph or list item (the model made 35 list items on
  these pages, every one with a marker such as "1." or "(b)", about the number of labeled display
  lines; I did not check them one by one), and 4 were not found. So "every display equation is required by construction" held
  for a third of them; the rest were covered by their paragraph's confidence.
- **One page lost four equations without a flag.** In `hw-heldout-08` the reader returned only
  the first line of the second page (216 output tokens: "If [k] then [..] follows.") and nothing for
  the four display equations below it (`x=\sum_{i=1}^{K}w_{i}P_{i}s_{i}`, `P=\frac{W}{t}=\frac{1}{2}\frac{F^{2}}{m}t`,
  `\Delta\sum_{x}f(x)=f(x)`, `F(z)=F^{\prime}(z)F^{\prime\prime}(z)`). The page counted as converted;
  its one paragraph was `medium`, so a person is asked about that paragraph and not about what is
  missing. These four are the whole of the "missed" row; the original page is one click away
  ("Show the original page"), and nothing says to look. This is not counted as a silent wrong
  equation by the registered definition (it is unmatched, not matched and wrong). It is a silent
  omission and is the one failure here that the review design does not catch.
  **Closed afterwards** by the omission check below: that page is now flagged.
- **The model guesses.** It wrote `[illegible]` 0 times on 24 pages where 43% of the equations are
  wrong; its protection is the confidence label, not an admission that a symbol cannot be read.

## The omission check (added afterwards, the same day)

`hw-heldout-08` above is a page the pass called converted whose reader stopped after one line. The fix
needs no model and no change of the prompt: `pipeline/image_page_omission.py`
([ADR 0007](decisions/0007-image-pages.md), point 8) compares the page picture's ink with the regions the
blocks' boxes cover, and makes a stretch of writing no block is near a required decision
(`image_page.omitted_region`). The thresholds were set on development material only, but held-out pages were
looked at while the check was built, so its held-out numbers are not a clean "once".

Measured by replay at $0 (`scripts/image_page_omission_replay.py replay`): the known page is flagged; no
flag on the 10 handwriting development pages or the 36 printed development scans; 2 of 24 held-out
handwriting pages flagged, one falsely (+0.083 decisions a page); 3 of 7 real photographs flagged falsely (a
shadow along a paper's edge, boxes far off their ink). The primary score and the silent wrong equations do
not change. In a simulation that dropped blocks from the reader's own answers, it found 0.78 of the
handwriting blocks that held more than 12% of the page's ink and few of those under 6%.

**What it cannot catch.** A wrong reading (it looks at where ink is, not what it says); a dropped line or
short paragraph next to a block (inside the margin of error of the boxes, 6% of the page height) or whose
ink lies under a loose block's box; writing in the outer 1.5% of the page, a line or two in the top and
bottom 6% (running headers and footers), or inside a frame drawn round text; a page on which a block has no
usable box (not judged) or whose picture could not be read.

## Root causes and fixes (2026-10-22)

Why the wrong equations were wrong, from the recorded answers of the development and held-out parts, and one
run of the fixes against the unchanged pipeline on a **fresh held-out set** registered before it was run
([PREREGISTRATION-ACCURACY.md](../data/handwriting/PREREGISTRATION-ACCURACY.md), hashed in
`REGISTRATION-ACCURACY.sha256`). The tables behind these lines are in git ([history.md](history.md)).

- **What the wrong equations are.** Of 199 over the three parts, by eye: 65% are ink or labels a reader
  could not settle from the page (`x` or `X`, `p` or `\rho`), 23% a notation the label did not use, 8% real
  misreads of clear ink, 4% left out. The label's spelling alone costs 6 to 8 points of the primary.
- **The ceiling.** The same model reading each development expression alone, from the clean ink, gets 0.613
  to 0.640; the page reading gets 0.587 to 0.600. The errors are in the ink and the reading of it, not in
  the page, the scan or the resolution.
- **Layout, fixed.** A numbered display line came back as a list item with one formula in it. A paragraph or
  list item that holds one valid formula and no words is now a display equation with the marker as its
  number (`image_page.lone_formula`), and the prompt says the same.
- **Omission, fixed.** The stretch of ink the omission check finds is cut out and read again
  (`IMAGE_PAGES_RECOVER_OMISSIONS`), so what a reader left out is read and not only flagged.
- **The confidence labels say almost nothing.** 85% of handwritten blocks are `medium` or `low`; `medium` is
  right 57% to 62% of the time, and the AUC of the three levels for being right is 0.52 to 0.61.
- **Tried, no gain.** Effort `medium`, 234 dpi, a reworded confidence, and a second reading of each `medium`
  line that holds a formula: two readings by one model of one ink make the same mistake (agreement was
  right 48% of the time on the fresh set), so agreement cannot lift a decision. The second reading was
  removed in wave 18.

### The fresh held-out set (registered, run once)

192 equations (57 display) in 12 units, 24 pages, from MathWriting `test` ids and labels that neither
earlier part used, the same builder. Control: the unchanged pipeline at `f206326`; **its run was stopped
by its spend cap after 10 of 12 units** (two page reads were billed at four times their list rate, a
refusal-fallback effect the first write-up also met; addendum 1 of the registration), so the
control is reported on its 161 equations and the comparison is paired on the 10 units both finished.
New: this branch, shipped configuration (second reading and acceptance off; replayed from the
recording that has the second reading on).

| | First held-out (control) | **Fresh, control (10 units)** | **Fresh, new (12 units)** | New, 10 common units |
|---|---|---|---|---|
| gold equations (display) | 205 (56) | 161 (49) | 192 (57) | 161 (49) |
| **primary `exact_lenient`** | 0.566 [0.515, 0.618] | 0.559 [0.477, 0.629] | **0.589 [0.521, 0.654]** | 0.590 |
| symbols (credit) | 0.576 | 0.615 | 0.641 | 0.646 |
| paired difference, new minus control, primary / symbols | | | | **+0.031 [-0.024, +0.083] / +0.031 [-0.025, +0.090]** |
| detection recall / precision | 0.980 / 1.000 | 0.950 / 1.000 | 0.990 / 0.990 | |
| **silent wrong equations**, symbols / strict | 0 / 0 | **2 / 2** | **2 / 2** | 2 / 2 |
| required decisions / optional notes per page | 5.71 / 0.83 | 5.79 / 0.68 | 5.79 / 0.67 | |
| blocks `medium` or `low` | 0.847 | 0.854 | 0.832 | |
| gold display equations set as display | 17 of 56 | 16 of 49 | **56 of 57** | |
| page read: $ per page / whole pipeline | 0.062 / 0.066 | 0.080 / 0.088 (0.043 / 0.052 without the two dearer-billed reads) | 0.041 / 0.058 | |
| seconds per page | 10.6 | 9.7 | 9.7 | |

(The interval is the 95% cluster bootstrap over units, 10,000 resamples, seed 20261021. With the second
reading recorded on, the same run costs $0.051 and $0.068 a page and 13.8 s: the second reading is
$0.010 a page and 4 s.)

**Against the registered rule** (shipped configuration against the control):

1. silent wrong equations on the symbols score are 0: **not met**, 2 (the control also has 2);
2. the primary is not lower than the control's by more than 0.02: met (0.590 against 0.559 on the same
   10 units);
3. at least 80% of gold display equations set as display equations: met (98%);
4. required decisions a page not more than the control's plus 0.2: met (5.79 against 5.79).

(The paired and layout views of `handwriting_analysis.py` and the by-eye classes of the fresh wrong
equations were written after the run; they compute from the recorded answers and change none of the
registered numbers.)

So the rule is not met, on the criterion the first measurement's "no silent errors" stood on, which
the unchanged pipeline does not meet either. **Accuracy improved: not detected** (the paired interval
includes 0), as the registration said it would be called. The analysis predicted a gain only from
layout and notation, and notation did not change: on the 10 units both arms read, `\bar` was written
7 times in each and `\overline` never, and `\mathbb` or `\mathfrak` once in each, with the prompt rules in
place. A prompt does not change that, and changing the reader's notation to the label's would be
fitting the answer key; so those points stay with the scorer.

The first held-out numbers reproduce on the fresh set through the control (primary 0.566 and 0.559, `medium`
or `low` 0.85 and 0.85, decisions 5.71 and 5.79, display set as display 30% and 33%); the zero silent
wrong equations does not (0 and 2). The fixed pipeline's 2 silent equations are 1.0 per 100 gold
equations.

## What this does not show

- It is one source and one population of writers (MathWriting contributors, mostly on touchscreens),
  composed onto pages with typed words, and degraded synthetically. It says nothing about paper
  notebooks photographed under a lamp, handwritten prose, diagrams, tables, crossings-out,
  multi-line derivations, or other scripts. The ink was written to copy a printed formula; real
  notes are written to think.
- The label is what the writer was shown, not a reading of the ink. A faithful reader scores below
  100% on ink that does not show its label, and the notation conventions of LaTeX (`\bar` or
  `\overline`) are a source of "wrong" the scorer cannot tell from a misread. The by-eye split is one
  reader's judgment.
- One run per part, 12 held-out units, 205 equations: the interval is 10 points wide, and no stratum
  is tested. The rule's threshold sits 6.6 points below the point estimate and 1.5 points below the
  interval's lower end; a rerun with the same model would move it by an unknown amount (the earlier
  OpenStax runs moved by 0.7 points; no repeat was made here, by rule).
- Zero silent wrong equations is an observed count of a model's confidence labels, not a property
  of the design: 85% of handwritten blocks were `medium` or `low`. It says nothing about a reviewer.
  (It did not replicate on the fresh set: 2 silent wrong equations of 192, in `high` blocks.)
  Nothing here tests whether a person given 5.7 decisions a page finds the 43% that are wrong.
- The set's pages are sparse (6.5 blocks a page); cost per page on a dense handwritten page would
  be higher, as on the dense papers ($0.136 a page).
- MathWriting may be in the model's training data; contamination cannot be checked, and would push
  the numbers up.
- License: CC BY-NC-SA 4.0. This is an evaluation of a free accessibility tool and no model is trained
  on the data, but the owner should confirm that a product decision counts as non-commercial use
  before the set is used again; nothing of it is committed.
- The equation step's prompt hash on `origin/main` (`equation-68ebbbf9`) differs from the one
  recorded in eval-image-pages.md (`equation-df0e12f1`) because the chemistry change merged in
  between; the image page prompt is unchanged (`image_page-632b4d29`).

## Reproduce

```
uv run python scripts/handwriting_eval.py fetch      # download, check the archive's SHA-256, unpack
uv run python scripts/handwriting_eval.py verify     # rebuild and compare with data/handwriting/manifest.json
uv run python scripts/handwriting_eval.py report --part heldout   # needs the recorded run
```

A new live run needs `ANTHROPIC_API_KEY`, `run --part dev|heldout --max-usd N`, and a registration
whose hashes hold; it refuses a second live run of a part.

`scripts/handwriting_errors.py` classifies every wrong equation of every recorded arm by what
differs (case, Greek against Latin, another letter, digit against letter, `z` against `2`, `x`
against `×`, minus against dash, lost or added or changed script, fraction, root, structure,
accent, operator or bracket, left out), the edit distance in symbols, and whether the product's
speech code says the reading and the label alike. It reads the recorded answers and the gold, calls
no model and writes a text table and, with `--json`, counts and examples per arm. The kinds are
found from the symbol stream the symbol score uses, so one equation can have several, and a wrong
equation with identical speech is a notation the label did not use. The JSON examples hold gold
and reading LaTeX from the evaluation set (CC BY-NC-SA 4.0): keep the file out of the repo (the
script prints this warning when it writes one). `--arms-root` and `--gold-root`
point it at another recording.

The second track (root causes, fixes, the fresh set):

```
uv run python scripts/handwriting_accuracy.py build-fresh   # compose the fresh set (needs `fetch`)
uv run python scripts/handwriting_accuracy.py verify-fresh  # rebuild and compare with data/handwriting/manifest-fresh.json
uv run python scripts/handwriting_accuracy.py build-vector --verify  # vector-ink dev set, $0 (needs `fetch`)
uv run python scripts/handwriting_vector_checks.py DIR [DIR ...]  # the stroke checks on built vector sets, $0
uv run python scripts/handwriting_analysis.py classes --part heldout --arm control   # needs the recorded run
uv run python scripts/handwriting_errors.py [--arm NAME] [--part PART] [--json FILE]   # every recorded arm, $0
uv run --env-file .env python scripts/handwriting_accuracy.py run --part dev --arm NAME --max-usd 1 \
    [--prompt FILE] [--env KEY=VALUE ...] [--offline]
uv run python scripts/typed_scans_check.py compare --arms base new   # the pass on typed scans
```

The fresh set's live runs refuse to start unless the registered files hash as registered
(`data/handwriting/REGISTRATION-ACCURACY.sha256`), and a second live run of an arm.

## A vector-ink dev set

The sets above are raster, and the pipeline's stroke reader (`pipeline/ink_strokes.py`) reads only
vector ink. `src/readablestem/eval/handwriting_vector.py` builds the matching dev set: MathWriting
expressions (the `test` split, none that a registered part used, by id or by label) drawn into
PDFs as paths, the way notes apps export. No model is called and the cost is nothing.

```
uv run python scripts/handwriting_accuracy.py build-vector [--verify] [--units N] [--seed S] [--out DIR]
```

- **Three drawing styles**, the three `ink_strokes` reads: `path` (one stroked polyline per
  stroke, round pen), `samples` (one small filled disc per pen sample) and `outline` (one filled
  pen outline per stroke). Units of two pages cycle through the styles, then plain and ruled paper
  (pale rules and a margin line: furniture a reader must drop), and every second unit has a short
  typed header on its first page (at most `page_type.BODY_MAX` characters, so it does not make the
  page typed). There is no text layer under the ink.
- **Layout:** one expression to a line, so every gold record is display; there are no typed
  sentences (the raster sets have them). Pen width and letter size follow the ink.
- **Gold:** one JSONL file per unit, the same records as the raster sets' (LaTeX label, MathML made
  by the pipeline's own path), with the drawing style and the stroke count added, so the document
  task reads the folder as it reads the others.
- **`manifest.json`** has the identifiers, ink hashes, boxes and stroke counts, and `rebuild_hash`,
  a SHA-256 over all of it, including each PDF's page content hash (the PDF container's own bytes
  carry a document id, so the hash is over the drawing operations and the text). `--verify`
  builds again into a temporary folder and compares. It is not a registered part: no registration,
  nothing committed. The seed and the pool size are in the script.

The pages, gold and manifest are CC BY-NC-SA 4.0 material (see
[data/handwriting/ATTRIBUTION.md](../data/handwriting/ATTRIBUTION.md)). They go to
`~/.cache/readablestem/handwriting-vector/` and the command refuses a folder inside the repository.

**What the first build shows** (default seed, 6 units, 12 pages, 69 expressions; one build, no
repeats). `ink_strokes.extract_ink` recovers every stroke of the `path` and `outline` pages, and
the ruled paper is dropped as `rule`. On the 4 `samples` pages it finds 380 strokes for the 374
drawn, and only 4 of 6 expressions exactly on the worst page (a fast curve splits, and crossing
strokes join). `page_type.classify` says `handwritten` for all 8 `path` and `outline` pages and
`vector_no_text` for all 4 `samples` pages, because its stroke test took a closed shape for a pen
stroke only if it wiggles and a filled disc is a dot to it. It now reads runs of touching samples
with the same rule `ink_strokes` uses (docs/layout.md, "Vector ink and strokes"), and says
`handwritten` for all 12 pages. Whether a real GoodNotes page does the same is for the probe on
real exports to settle.

## Checks from strokes (`pipeline/image_page_vector.py`, H8)

A clean re-render of vector ink did not beat the scan for the reader (0.60 against 0.66 exact on 74
expressions, one run, not significant: "Note, 2026-11-03", in git, [history.md](history.md)), so the strokes are not used to re-read.
They are used for four things, none of which asks a model (docs/layout.md, "Strokes in the image
page pass"): the picture of each expression drawn from the ink, and three checks that add a reason
or a note and never take away the required decision. `scripts/handwriting_vector_checks.py` measures
the checks at no cost, from readings written by the script: the gold LaTeX of the vector dev set
with errors put in, and the drawn boxes moved about. No model was asked and no spend.

```
uv run python scripts/handwriting_vector_checks.py DIR [DIR ...] [--jitter PT]
```

**Data.** Calibration set: `build-vector --units 10 --seed vec-A` (20 pages, 115 expressions, 1,686
strokes). Held-out: three more builds, seeds `vec-B`, `vec-C` and `vec-D` (54 pages, 318
expressions, 4,559 strokes; 1 to 2 expressions of each also in the calibration set). The ink is
MathWriting `test` ink, drawn as `path`, `samples` and `outline` strokes on plain and ruled paper,
one expression to a line, letters 15 to 21 pt tall, pens 1.2 to 2.2 pt; it is CC BY-NC-SA, built into `~/.cache`, never
committed. The thresholds were set on the calibration set. One decision was taken on both: after the
first held-out run I dropped the letters p and y from the case check (see below), so the held-out
case numbers are not a clean single look.

**How errors are put in.** A "recall" is the share of put-in errors the check names, and a "false
alarm" the share of untouched gold readings it names; precision is given at one error to one control
(recall over recall plus false-alarm rate), which is not what a real page has (21 of 74 readings
were wrong on the practice set).

| Check | Put-in error | Held-out recall | False alarms on gold | Precision at 1:1 | Calibration set |
|---|---|---|---|---|---|
| Case | one of c o s u v w x z in the other case, line has its own letters to measure against | 21 of 37 (0.57) | 6 of 25 (0.24) | 0.70 | 24/27, 2/16 |
| Case | the same, line has none, page heights used | 6 of 7 | 1 of 3 | 0.72 | 0/2, 1/1 |
| Script lost | a raised script (a digit or letter in it) taken out | 27 of 65 (0.42) | 12 of 172 (0.07) | 0.86 | 13/27 |
| Script lost | a lowered script taken out | 40 of 129 (0.31) | (same) | 0.82 | 11/46 |
| Script added | a symbol read as the superscript of the one before | 9 of 47 (0.19) | 12 of 172 (0.07) | 0.73 | 8/24 |
| Script moved | a raised script read as lowered, or the reverse | 58 of 190 (0.31) | 4 of 172 (0.02) | 0.93 | 23/72 |
| Leftover ink | one block of a page left out, boxes off by up to 14 pt | 314 of 318 (0.99) | 0 of 54 pages | 1.00 | 114/115, 0/20 |
| Leftover, raster check (for comparison) | the same pages | 290 of 318 (0.91) | 11 of 54 (0.20) | 0.82 | 103/115, 4/20 |
| Leftover, raster check, ink at 30% strength | the same pages, pale pen | 0 of 318 | 11 of 54 | 0 | 0/115, 4/20 |

How to read it:

- **Case.** By letter (held-out): c 4/6, o 1/1, s 4/10, u 1/1, v 1/1, w 3/3, x 11/16, z 2/6. The check is
  only as good as the hand: a writer who makes a small x as tall as a capital is a false alarm. It
  says nothing about 6 of the 34 controls that have a letter in doubt (no letter on the line to
  measure against and no page heights) and about every expression whose symbols and glyphs do not
  pair one to one (a letter written touching its neighbor, a symbol written in two pieces that do
  not overlap). Of the 318 held-out expressions, 28 gave a case verdict. k, p and y are not measured:
  with p and y measured from the baseline, over both sets, 58 of 105 put-in errors were named and 16
  of 56 controls (0.55 and 0.29); without them 51 of 105 and 10 of 56 (0.49 and 0.18). The tail
  letters were right about as often as chance (p 2 of 12, y 0 of 5 on held-out), and k as tall as K
  (0 of 4).
- **Script.** The raised scripts are the signal: a power sits well above the line, and where the
  reading keeps its digit on the line the check names it 0.42 of the time at 0.07 false alarms.
  Subscripts are written close to the baseline and are weaker. Scripts made of a minus, a prime or
  a comma are smaller than the dots the check ignores and are not in the put-in errors. "Added" is
  the weakest, and some of the 12 false alarms are real: the writer wrote a subscript as large as the
  letter before it. A check that finds a third of dropped scripts is a pointer, not a guard: the
  required decision stays.
- **Leftover ink.** Every dropped block is found unless it lies within the box margin of a block
  that stayed. The comparison was run on pages with 100 pt between lines. On a notebook page with
  lines 25 to 30 pt apart a missing line between two read lines is closer than the margin
  (1.2 glyph heights, about 20 pt for writing of this size) and is missed, as it is by the raster
  check (its margin is 6% of the page height, about 47 pt). Stretches of three or more glyphs count, so a
  single dropped symbol does not.
- **Cost.** Per page, the leftover check takes 1.6 ms (18 pages, no budget needed); the case and script
  checks 1.1 ms an equation; drawing a picture 17 ms. Reading the strokes (`extract_ink`) is the page
  type's cost and is bounded by its budget. Grouping gives up past 2 million stroke pairs.

**What was not measured.** No page was converted: the readings are the gold with put-in errors, so
the share of real model errors that these checks name is not known (the kinds of error are those of
"Note, 2026-11-03", in git: about 9 of 21 wrong readings were a case or script ambiguity). Real iPad ink
(filled shapes drawn by GoodNotes, a slow writer, a notebook) has not been tried; the thresholds are
for the sizes and slopes of these pages. The case check cannot tell a capital from a small
letter written large, and none of the checks can tell Greek from Latin. The sharp pictures (the
pictures of expressions drawn from the strokes, `IMAGE_PAGES_VECTOR_CROPS`, never on in production)
were never measured on a live run, and the earlier result said not to expect a gain (0.595 against
0.662 exact, n=74). They were removed in wave 18 with their code; `IMAGE_PAGES_VECTOR_CHECKS`,
which only adds reasons, is on. To try them again, the recipe was: run the image page pass twice
over the same pages (the vector dev set and real exports), once with the pictures drawn and once
without, and compare exact and lenient match, required decisions per page and silent wrong
equations, with intervals (about $0.05 a page).

## A set of real iPad ink with answer keys nobody typed

Every page measured above is MathWriting ink drawn onto a page and degraded like a scan. Notes
exported from an iPad are vector, and this set has none. The kit in
[data/handwriting-copy](../data/handwriting-copy/README.md) (`scripts/handwriting_copy_set.py`) has a
few volunteers copy CC BY OpenStax worked examples by hand in their own notes apps. It picks the
passages with a written, seeded rule behind a license gate, writes each writer a brief, matches the
PDFs they send back to passages, and builds the answer key from the textbook's published MathML. A
writer's pages are published, under CC BY 4.0 and a pseudonymous id, only if that writer said yes and a person has looked at the page; the
manifest keeps counts for the rest. No page has been collected and no number comes from it yet.

## Own handwritten notes

The measured set above is other people's ink on composed pages. `scripts/handwriting_own.py` and
`scripts/handwriting_gold_form.html` are the harness for a set of one's own handwritten notes, so
the same question can be asked of real exported pages. The notes never enter the repository: they
and everything derived from them live in one private folder outside it, and every command refuses a
folder inside this repo or any git working tree (`.gitignore` also guards `readablestem-private/`,
`handwriting-own/` and `handwriting-private/`). Only counts are published, and only with the
notes' author agreeing.

**`run` sends the PDFs to Anthropic**, the model provider, so the pages leave the machine. Nothing
else in this harness does: intake, the split and the form are local, and the form's server listens
on 127.0.0.1 only. Do not run it on notes that must stay private.

**When the notes are ready (about 30 to 45 minutes of typing):**

1. Export the pages as PDFs, at least two files (about ten pages in all is the plan), and drop them
   in `~/readablestem-private/handwriting/pdfs/` (create the folder), or keep them elsewhere
   outside the repo and pass `--src`. To use another location, set `HANDWRITING_OWN_DIR`.
2. `uv run python scripts/handwriting_own.py intake` (add `--src FOLDER` if the PDFs are
   elsewhere). It copies the PDFs in, renders the page pictures, and splits the files by hash into
   dev (about 30%, at least one) and held-out, before any model sees a page. The split is written
   once to `registration.json` with its hash; a later `intake` with different PDFs refuses.
3. `uv run python scripts/handwriting_own.py form`. A browser tab opens on `127.0.0.1`. On each
   page, drag a rectangle round one expression and type its LaTeX yourself in the box that appears.
   There is no model draft; the preview comes from the repo's own converter and only checks that
   the LaTeX parses. Choose inline or display. Tick "can't tell" for ink you cannot read; those are
   kept out of the primary score. Every change is saved as you type, so you can stop with Ctrl+C
   in the terminal and come back. When a PDF is done, tick "This PDF is finished". `--part dev`
   opens the dev part only.
4. `uv run python scripts/handwriting_own.py status` shows counts only.
5. Later, with the answer key finished for a part and `ANTHROPIC_API_KEY` set:
   `uv run --env-file .env python scripts/handwriting_own.py run --part dev --max-usd 1`, then the
   same with `--part heldout`. `--max-usd` is required, at most 2.00, and a total for the notes
   across restarts: what the recorded answers of both parts already cost is subtracted, and a run
   stops at the rest. Held-out needs dev recorded first; a part is recorded live once (`--offline`
   replays). The settings are those of the evaluation above (image pages pass, `claude-opus-5-5`,
   no second check), applied for the run only.

Under the private folder: `pdfs/` the notes, `pages/` the page pictures, `registration.json` and
`registration.sha256`, `gold/<unit>.json` the typed answer key, and `runs/<part>/` the gold in the
document task's format, the recorded answers, the report and a spend log of counts and dollars.


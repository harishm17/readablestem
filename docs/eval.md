# Evaluation

How ReadableSTEM measures its own output, on what data, and what the numbers leave out.

The committed reports (`data/eval/latest-<task>.json`; "Versions of the committed reports", below) come
from three sections of one OpenStax book, the same sample the checks were developed on. They are
development numbers: none of them is a held-out result, and they should not be read as an estimate
for documents in general. Every published result is in [results.md](results.md); the results and
release accounts this page once held are in git ([history.md](history.md)).

The invented-content rate (how much of an output the PDF does not support, for ReadableSTEM
and for other systems) has its own page: [eval-invented.md](eval-invented.md).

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

## Versions of the committed reports

The package version in `pyproject.toml` (0.1.0) is never bumped and is not named anywhere
the product shows (the package's `__version__` was deleted on 2026-12-14, when the review
record still said "ReadableSTEM 0.1.0"). The version a result is measured under is the
**pipeline version**,
`PIPELINE_VERSION` in `src/readablestem/pipeline/run.py` (0.5.35 as of 2026-12-14; its comment lists what
each bump changed). Every report records it as `pipeline_version`, and so does a converted
document (`DocumentResult.pipeline_version`); `eval gate` lists a change of it under the
table. A number in these docs is quoted with the pipeline version that produced it, and a
report from an older version is not edited to look current: it stays labeled with the
version it was made under.

The committed development-set reports:

| File | Run date | Pipeline | Models |
|---|---|---|---|
| `baseline-equations.json`, `baseline-figures.json`, `baseline-headings.json`, `baseline-document.json`, `baseline-tables-local.json` | 2026-10-14 | 0.5.0 | claude-opus-5-5, claude-haiku-5-5 (figure judge: claude-opus-5-5; tables local calls no model) |
| `latest-headings.json`, `latest-tables-local.json` | 2026-12-14 | 0.5.35 | headings: the fake client (`eval pipeline --task headings --fake`; the task calls no model, so the model names in the file are only the defaults of a checkout with no settings); tables local: no model. `make reproduce-rerun` makes both again with no key and compares the headline numbers |
| `latest-equations.json` | 2026-12-08 | 0.5.28 | claude-opus-5-5, claude-haiku-5-5, code defaults (not the production profile), made on a clean tree. Not gated |
| `latest-document.json`, `latest-figures.json` | 2026-12-12 | 0.5.34 | claude-opus-5-5, claude-haiku-5-5 (figure judge: claude-opus-5-5), code defaults (not the production profile; long descriptions off, so the figure report runs `figure.md` only), made on clean trees (figures at `6bf9e2b7`, document at `2c22b805`). Not gated |
| `latest-image-pages.json` | 2026-12-08 | 0.5.28 | page reader claude-opus-5-5 at effort low, 200 dpi (`scripts/typed_scans_check.py run`; docs/eval-image-pages.md, "Made again at 0.5.28"). Not gated |

Equations and document at 0.5.28 (same 30 equations and 3 sections as the 0.5.0 reports they
replace, one run each): equations `exact_lenient` 0.800 (24 of 30; 0.767 at 0.5.0), mean TEDS 0.871,
$0.097; document recall 1.000, matched `exact_lenient` 0.767 (the same), precision 0.732 (0.750: one
more predicted equation; of the 11 predictions the gold has no equation for, 10 are maths the gold
wrote as text and one is another kind, all held by the text layer: 0.968 without the first 10,
1.000 without all 11), 0 axe and 0
static violations, $0.200. `eval gate --require-current` passes both against their baselines.

Made again at 0.5.35 (2026-12-14, headings at `186b4d39`, tables local at `083aba26`, both clean trees). The layout switches are gone (CHANGELOG 0.5.35), so both tasks now read the layout production runs; until now they called `layout.analyze` with its defaults, every switch off, whatever the settings said. Headings: 113 predicted (105 before), precision 0.850 (96 of 113; 0.914 before), recall 0.793 (96 of 121) and level accuracy 0.740 the same, F1 0.821 (0.850). The 8 more are two bold run-in labels of the worked examples, 4 each, all on weak evidence (optional notes 28 to 36, no decision). The cleanup did not make them: the commit before it (`b16462ec`) gives 105 with the eval's old call and 113 when that call is given production's six switches, so production has made these headings since the switch release of 2026-11-23 and this record is the first to measure it. The run-in label rule (`layout/joins.py`, `_mark_run_in_labels`) does not mark them under the production layout; open, briefs/wave-16/OPEN-PROBLEMS.md. The gate passes (the baseline's precision is 0.850). Tables local: one false table fewer (5 to 4), detection precision 0.974 to 0.980, required decisions 200 to 199; every other score the same. `eval gate --require-current` passes for both.

Made again at 0.5.33 (2026-12-12): every headings score and every tables-local score is the same as at 0.5.32 (the label and page-check changes touch only page-reader answers, which neither task reads; only the timing percentiles moved); `eval gate --require-current` passes for both. Made again at 0.5.32 (2026-12-12): every headings score and every tables-local score is the same as at 0.5.31 (the label fix touches only page-reader answers, which neither task reads). Made again at 0.5.31 (2026-12-11): every headings score and every tables-local score is the same as at 0.5.30 (the step 2 changes touch neither task); `eval gate --require-current` passes for both. Made again at 0.5.30 (2026-12-10): every headings score and every tables-local score is
the same as at 0.5.29 (the review-172 cell fixes change no cell of the recorded tables). Made again at 0.5.29 (2026-12-09): every headings score and every
tables-local score is the same as at 0.5.28. Made again at 0.5.28 (2026-12-08, same 3 sections and 45 documents). Headings: detection is the
same as at 0.5.27 (F1 0.850, 96 of 121); the review load is not. Weak evidence for a heading is
an optional note now and no longer a decision,
so the 8 headings that were asked about at 0.5.27 (4 decisions, 6 of the 8 wrong) are accepted:
required decisions 4 to 0, accepted headings 97 to 105 with precision 0.969 to 0.914 (3 wrong to
9), flag recall 0.18 to 0, optional notes 20 to 28. Six wrong headings that a reviewer was asked
about are now shown only as notes. Tables local: detection, structure and header scores are
the same; TEDS is 0.9161 (0.9155 at 0.5.27), TEDS with headers 0.9006 (0.9000), and the same two
with the tables the page found 0.9448 and 0.9289 (0.9442, 0.9283). The whole move is one table of
one document, the grid style of `physics/6-3-rotational-motion` (`tab-002`). Its overbar glyph
(a one-glyph Type 3 font Chromium prints a macron with) was given a box 219 pt tall by MuPDF, which
took the table's `x = v̄t` cell away from it at 0.5.28 (at 0.5.27 the table took two lines of a paragraph
that run past it and said none of their words);
`pipeline/glyph_boxes.py` now keeps a glyph's box at its glyph, and that cell reads again with
its overbar (the table still fails in local mode, `table_not_rebuilt`, either way). The false-table
count stays 5.

**What CI holds a pull request to.** The gate measures the code as it is: a `latest-*.json`
report is held to its baseline only when this pipeline version made it (`eval gate
--require-current` refuses `pipeline X (code: Y)`). Headings and tables-local cost nothing,
so CI's `eval-gate` job gates those two, re-made at 0.5.28. Equations, figures and document
need a paid run, so no PR gate reads them: equations and document were re-made by hand at
0.5.28 (table above), figures is a historical record of the 0.5.0 system. A recording could not
stand in for a paid run: a replay of the recorded answers held none of the requests those three
tasks make (0 of 60, 26 and 114 answered). A paid recording of the three is owed before they can
gate a pull request. The same job replays the corpus against the committed record (`eval burden
--same`, "The replay record, and CI" under `eval burden`) when a change touches the package,
which finds a change of behavior that a version number alone would not.

The dates are when the runs were made, not when the code was last changed: what keeps a
latest report from going stale is the gate's `--require-current` check on the pipeline version, prompt versions,
model ids and switches, and the eval guard on pull requests.

## The idea

OpenStax publishes its textbooks as web pages with expert-written MathML, alt text and a
real heading outline. That makes a page an answer key. The harness:

1. takes the answers from the gold set (`data/gold/`, built by `readablestem gold fetch`),
2. rebuilds the question a user would bring: a PNG of an equation, or the page printed to
   an ordinary PDF (`eval/render.py`),
3. runs the real pipeline code on it,
4. scores the output against the answers.

| Task | Input rebuilt from gold | Code under test | Scored against |
|---|---|---|---|
| `equations` | each equation rendered to a PNG | `equation_step.transcribe` | gold MathML |
| `headings` | each page printed to PDF | `layout.analyze` + `heading_step.heading_fixes` | gold h1-h6 |
| `figures` | each figure's image file | `figure_step.describe` | OpenStax alt text, via an LLM judge |
| `document` | each page printed to PDF | `run.convert_pdf` (everything) | gold equations; HTML checks |
| `tables` | each table gold page printed in three table styles, plus authored documents | `layout.analyze` (tables) and `table_step.rebuild` | gold tables (see "Tables" below) |

## Datasets

### Gold sample (`data/gold/`)

Three sections of OpenStax *Physics* (high school), chapter 2, CC BY 4.0, retrieved
2026-10-06 (archive 20260604.144757). This sample is a pipeline smoke test, not the final
gold set; choosing the final gold-set pages is still open (ADR 0001).

| Kind | n | Notes |
|---|---|---|
| equation | 30 | 17 block, 13 inline; 12 sit inside a note or example box |
| figure | 13 | one image each; all 13 have a non-empty OpenStax alt text, 39 to 980 characters (median 266) |
| heading | 121 | h2: 3 (one section title per page), h3: 74, h4: 43, h5: 1. 50 are the repeated title "Teacher Support"; 20 are outside any box |
| table | 3 | not evaluated (tables are out of the 2026 beta) |
| page | 3 | each prints to 13-16 Letter pages |

`manifest.json` lists every file with its SHA-256; reports record the SHA-256 of the
manifest itself, so two reports can be checked for "same gold data".

### Heading records

Added for the headings eval: every `h1`-`h6` in the page content, in document order,
after the equation, figure and table records (so no earlier record or JSONL line
changed). Headings with no visible text are skipped.

| Field | Meaning |
|---|---|
| `id` | `openstax/<book>/<page>/hd-NNN` |
| `level` | 1-6, as published (OpenStax section titles are h2) |
| `text` | visible text, whitespace collapsed, footnote markers removed |
| `element_id` | the heading's `id` attribute, if any |
| `context` | enclosing box class (`os-teacher`, `worked-example`, ...) or null |

Plus the shared fields every gold record carries (see `docs/development.md`).

### How inputs are rebuilt (`eval/render.py`)

- **Equation PNG.** The gold MathML (annotations dropped, re-serialised from an
  allowlisted tree) is drawn by headless Chromium at device scale 2 (about 40 px per em,
  close to a 200 dpi crop) on white, cropped to the `<math>` box plus 4 px. Cached by the
  SHA-256 of the MathML under `.cache/eval/equations/`.
- **Equation text layer.** Inside `run.convert_pdf`, `layout` puts the PDF text of the
  equation's region on `Element.text`, and `equation_step` uses it twice: inline
  equations with 25 characters or fewer of it start on the cheap model, and the
  transcription is cross-checked against it (a mismatch adds a failed check and lowers
  the confidence, so the fix cannot be accepted). So the equation is also printed to PDF
  by Chromium, and the text of that PDF (control characters dropped, whitespace
  collapsed, as `layout` does) becomes `Element.text`. It looks like the text of the
  printed pages in the document task: math-italic letters, fractions flattened out of
  order (`distance𝑣avg = time`). Cached next to the PNG.
- **Equation context.** `run.convert_pdf` also passes the text around each equation as
  `context_text`. The eval builds the same window from the page's archive XHTML, finding
  the equation by its `index_on_page` (and refusing to go on if the equation there is not
  the gold one): an inline equation inside a paragraph, list item, table cell or heading
  gets up to 300 characters of it either side of `[this equation]`; a display equation
  (or an inline one alone in its paragraph) gets the end of the previous text block and
  the start of the next, one per line. Other equations show as `[equation]`.
- **Page PDF.** The page's archive XHTML (from the `gold fetch` cache, `.cache/openstax/`)
  is turned into plain printable HTML: headings at their published levels, paragraphs,
  lists, tables, MathML, figures with captions, note boxes with a border. Scripts,
  styles, iframes and links are dropped (link text stays). Chromium prints it to Letter
  (or A4) with a running footer ("Access for free at openstax.org. Physics (OpenStax),
  CC BY 4.0. Page N of M") and a full attribution block at the end.
- **The answer key stays out of the PDF.** Images get `alt=""`, Content MathML
  annotations are removed, and the PDF is untagged (no structure tree), so the pipeline
  cannot read OpenStax's alt text or MathML back out of the file. A browser test checks
  that the PDF has no `StructTreeRoot` and that the alt text is not in its text layer.
- **Figure images** are downloaded once from `images[].url` (openstax.org only) into
  `.cache/eval/images/`, converted to PNG and capped at 2048 px on the long side, the
  same cap `layout.crop` uses.
- **Inputs before spend.** A run builds every input first (all PNGs, text layers,
  contexts, page PDFs, figure downloads), then closes its Chromium, then makes the first
  model call. A failed download or render stops the run there with exit 2 and nothing
  spent; rerun it (finished renders and downloads are cached). Closing the browser first
  matters for the document task: Playwright refuses to start a second sync session in a
  thread that has one open, so axe-core (`html_checks.axe_checks`) would fail on every
  page printed in the same run. Inputs are held in memory for the run: a few kB per
  equation, up to a few MB per figure or page.

## Metrics

Conventions for every task:

- A **rate** is a fraction in [0, 1]. Unless stated, the denominator is every item in
  the run, and an item with no proposal counts as wrong.
- **95% CI** for a rate is the Wilson score interval (reliable at small n and near 0
  or 1). Reported as `[low, high]`.
- **Percentiles** use linear interpolation between closest ranks (numpy's default):
  for sorted values x[0..n-1], position (n - 1) * q / 100.
- **Cost** is the sum of `ModelCall.cost_usd` (usage-based, `models/pricing.py`, prices
  checked 2026-10-07). `per_item_usd` is pipeline cost divided by `n`; judge cost is
  reported separately and never included in it. `budget_spent_usd` is what the run's
  spend guard recorded; after a budget stop it can exceed `total_usd`, because the item
  in flight was paid for in part and then dropped (`dropped_usd` is the difference).
- **Latency** per item is the sum of its model calls' `latency_ms` (calls within an item
  run one after another). It excludes rendering and local processing. The document task
  is different: its item is one OpenStax *section* printed to a PDF of 13-16 pages, and
  its latency is `DocumentStats.latency_ms`, the wall-clock time of converting that whole
  PDF. The report's `latency_ms.basis` says which one applies.
- **Cost per page.** For the document task `per_item_usd` is per *section*
  (`per_item_unit` is `section`), not per PDF page, so the report also gives
  `cost.pdf_pages` (the PDF pages converted, from `DocumentStats.pages`; a section the
  layout could not read adds none) and `cost.per_pdf_page_usd`. The first real run cost
  $0.161 for 3 sections of 16, 14 and 13 PDF pages: $0.054 per section but **$0.0037
  per PDF page**. Quote the per-PDF-page figure for anything about running cost; it is
  the one `ops report` gives in production (cost per converted page from the
  aggregates). The gate's `document_cost` still compares `per_item_usd`, which is fine
  for runs over the same sections.

### equations

For each gold equation: render, call `transcribe(element, png, context_text=context)`
with `element.text` = the equation's text layer and `element.display` = the gold
`display` (see "How inputs are rebuilt"), then score the proposed MathML with
`eval.equations.score_mathml`.

**One converter.** A prediction in LaTeX is converted by the product's converter
(`validate.safe_latex_to_mathml`; `eval.equations.latex_to_mathml` calls it), so every equation
score measures what a student receives. The gold of an authored equation (`source: authored`,
the authored documents of dev-v2 and the same generators' check part) is its LaTeX: the loader
(`gold_scoring.as_scored`, behind `iter_gold_records` and `pipeline_eval.load_gold`) makes its
MathML again from the LaTeX by the same converter, and the MathML stored in the file (made by an
older converter, pinned by the manifest and the seal) is not read. OpenStax gold is the book's
own MathML and an arXiv or handwriting equation's gold was made by the product's converter, so
neither is changed.

| Metric | Definition |
|---|---|
| `exact_strict` | share whose normalised MathML equals the gold exactly (see the `eval/equations.py` docstring for the normalisation) |
| `exact_lenient` | same, after lenient normalisation (`mi`/`mn`/`mtext` alike, trailing sentence punctuation dropped) |
| `exact_lenient_ci95` | Wilson 95% interval for `exact_lenient` |
| `exact_printed` | share whose LaTeX and the gold's LaTeX print the same (below); printed beside `exact_lenient` for one release. Only where the gold has LaTeX (the real-world sets; the OpenStax sample is MathML only, so it has none), and absent from a report made before it existed |
| `mean_teds` | mean of TEDS = 1 - TED / max(nodes), Zhang-Shasha tree edit distance on normalised trees; 0 with no proposal |
| `proposal_rate` | share where the step proposed MathML at all |
| `secondary_stream_v2` | the labeled secondary scorer (below): `exact` and `mean_similarity` of the symbol streams. Not a replacement: `exact_lenient` stays the primary number and `wrong` stays defined by it |
| `by_status` | per `Fix.status` (accepted, needs_review, abstained, failed): `n`, `share`, `exact_lenient`, `mean_teds`. Shows whether "accepted" really is more accurate than "needs review" |
| `by_route` | same, per route: `cheap` (cheap model only), `main` (main model only), `escalated` (cheap first, then main: results stored before 2026-12-05), `fallback` (any call made as a fallback), `none` (no call) |
| `by_display` | same, per gold `display` (block, inline) |
| `selective` | for t = 0.50, 0.55, ..., 0.95: keep only proposals with confidence >= t. `coverage` = kept / n; `accuracy` = `exact_lenient` among kept (n/a when none kept); `kept`; `mean_teds` among kept. A useful confidence makes accuracy rise with t |

#### The printed-form score (`exact_printed`)

`exact_lenient` compares the MathML trees of the answer and the gold. Two LaTeX sources that print
the same can have different trees (`\dots` against `\ldots`, braces round a single letter,
`\mathrm{sin}` against `\sin`, `\to` against `\rightarrow`), and on the five development parts of
the real-world set 669 accepted equations were called wrong for that reason or because the gold
was paired with another region. `exact_printed` (`eval/equations_printed.py`) compares the two
LaTeX sources after one spelling is chosen for every notation that prints alike: style commands
(`\rm`, `\bf`, `\mathrm`), spacing and sizing commands, braces that only group, alignment
environment names, dot commands, `\dfrac` and `\frac`, the order of a prime and a subscript, and
a few symbols that have two names.

What it still calls wrong: a different character, a different sign, relation or operator, an
accent on one side only, a prime added or missing, a difference in structure (a fraction against
a slash, a grouping that changes what is under a script), and a bold, script or double-struck
letter against a plain one. Where the two sources set the same letters in the same styles but
spell the style two ways, that is one style, and it scores right. An answer with no LaTeX, or a
gold with none, scores wrong.

A matrix environment is its rows between the brackets its name stands for (`pmatrix` round brackets,
`bmatrix` square, `Bmatrix` braces, `vmatrix` bars, `Vmatrix` double bars, `matrix` none), so it
scores right against `array` or `aligned` rows set between the same `\left` and `\right`. Rows that
are the whole formula score the same with or without the `aligned` round them; an environment that
is only a part of the formula (a matrix between brackets, a row beside another formula) is kept.
Measured at $0 on the recorded development runs (8,003 pairs with a gold reading and an answer's
LaTeX: dev, dev2, fresh, fresh2 and fresh3, one run each): right 7,237 before, 7,242 after; 5 pairs
newly right (each the same rows with and without the environment), none newly wrong. The matrix
names move no pair: no pair of the five parts is wrong only for a matrix name.

A *pairing miss* is a pair that `exact_printed` calls wrong where the answer's letters and digits
equal those of the file's own text for that region and the gold's do not. The gold was matched to
another region, so the pair says nothing about the reading. It is counted in its own number
(`pairing_misses` in the document metrics, `pairing_miss` on each pair) wherever the score is
summed, and it is never counted as right. `matched_exact_printed_without_pairing_misses` takes
them out of the denominator.

Since pairing version 2 a pair is also a pairing miss when the gold is a whole token run of our
element's longer span: the gold's signature (3 characters or more, the sentence punctuation at the
end of ours left out) is found inside the signature of what the element states, and is shorter
than it, and the run starts and ends between two tokens (`10` is not a run of `100`). What an
element states is the answer's MathML, one token for each text node of it; only an element with no
answer, left as text, is read by the file's own text (a token there is a number or one other
character). The file's text is not tried against an element that has an answer: it can hold the
gold (an equation number after it) whatever the answer says, and a wrong answer would then leave
`matched_exact_printed_without_pairing_misses`. The gold piece `R_{*,2}` against our `(R_{*,2})`
is one; the answer is not what is wrong. A pair that is only wrong by style (the same characters
set in `\text`) is not one.

`exact_lenient` stays beside the new score for one release, and every report that printed it
prints both. No gate threshold, target or public figure reads the new score. On the development
parts: 8,035 matched pairs, `exact_lenient` right on 6,556, `exact_printed` right on 7,182, 284
pairing misses among the pairs it calls wrong; and 13 pairs right under the old score and wrong
under the new one, each a real difference in style (a `\text` subscript against a `\textbf` one,
an upright letter against an italic one, `\mathds{1}` against `1`).

`review_load` (see "Review load" below): `required`, `optional`, per item and per
section, the reasons for each tier, `flags` and `flags_excluding_scorer_gaps`
(precision and recall with wrong = not `exact_lenient`), `scorer_gaps` and
`wrong_not_required`. Per item in the JSONL: `review`, `tier_reasons`, `wrong`,
`wrong_not_required`, `scorer_gap`.

Ceiling: scored with known-correct LaTeX for all 30 sample equations, the scorer gives
exact_lenient 0.83 (25 of 30), exact_strict 0.43, mean TEDS 0.87, with the product's converter (`make eval-latex-check`; 5 known
normalisation gaps). A perfect transcriber cannot score higher on this sample until
those gaps are closed.

**Secondary scorer: stream v2** (`eval/equations_v2.py`, backlog T2-12). The gaps above
are packing gaps: the answer key writes `<mtext>time =</mtext>`, `<mn>-5</mn>` or
`<mtext>m/s)(46 s)</mtext>` where a transcription gives text plus `<mo>`, and uses other
code points for the same dash, mu, prime or degree sign. The held-out run could not score
230 of 1,217 matched equations exact for this reason (A4). So the equations and document
tasks, `eval equations` and the reproduce check also score every equation as a *stream of
symbols* and report it beside the primary scorer, labeled `secondary`; it never replaces
it and the primary numbers, the gate and the committed reports do not change. Rules, in
order: the same lenient normalisation as the primary scorer; every token split into atoms
(a number, a letter, one other character; a word is its letters); look-alike characters
unified (every dash and the minus sign, micro sign and mu, apostrophe, right quote and
prime, degree sign and ring operator, middle dots, division slashes, a few relation and
Greek-letter glyph variants; bold and double-struck styles stay); a degree sign or primes
written as a superscript equal the inline character; a decimal point written as its own
token joins its numbers; fractions, scripts, roots and tables stay as open and close
markers, so `a/b` is not `a b`. The score is `exact` (equal streams) and a similarity
(1 - edit distance / longer stream). Everything the primary lenient scorer calls exact is
exact here too. On the 30 sample equations with known-correct LaTeX: primary 25 of 30,
stream v2 30 of 30. On dev-v2's 1,809 gold equations it tells 1,442 distinct streams apart
where the lenient trees give 1,443 (the one pair it merges is the same formula with the
degree sign written inline or as a superscript). In the document task a gold equation
that came out in pieces, or two that came out as one, is credited by
`secondary_stream_v2.end_to_end_exact_with_credit` when the pieces' (or the merged
equation's) streams, in order, equal the gold's (commas, semicolons, points, "and", "or"
between them ignored); `credited_split` and `credited_merged` count those, and the split
or merge is still a layout error in `split_gold_equations` and the detection numbers.
On the 7 wrong dev equations of the recorded document run whose answers are stored
(`data/eval/latest-document.json`, 2026-10-12), 5 are exact under stream v2 (all five are
packing gaps), so that run's matched 0.733 (22 of 30) is 0.900 (27 of 30) on the secondary
scorer; the eighth wrong equation, a required decision, has no stored answer. The two that
stay wrong are real differences: a subscript the answer key sets bold
(`\mathbf{v}_{\text{avg}}` against a bold `avg`), and a comma the model copied from the
text layer.

**The document task reads the output as the student's file states it.** Two things the
equation scorer used to leave out, which made correct output count as "not found" or "wrong"
(`pipeline_eval.document_page_item`, `with_table_maths`, `read_mathml`):

- *Table cells.* A rebuilt table is one TABLE element, but its cells hold formulas, and the
  output HTML a student reads has them inside the table. Every math cell (validated MathML),
  and every cell of text that states math with raised or lowered characters (`x²`,
  `10^(-3)`), is an inline equation of the page that the scorer aligns to the gold. This used
  to be a second reading kept beside the registered one (`table_maths_reading`, read by
  `flag_features.read_items`); it is the one reading now, and items recorded before this change
  keep the old key, which `read_items` still merges.
- *Math written as text with raised or lowered characters.* An equation element the pipeline
  left as text (`Element.script_runs`: `H₂O`, `cm³`) and a text token with Unicode
  superscript or subscript characters or a `^(...)` run are read as scripts, `<msub>` or
  `<msup>` of the atom before the run, as the gold writes them (`equations_v2.read_scripts`,
  `mathml_of_text`), not as the order of their characters. The primary scorer's rules are
  unchanged; an element with no proposal whose text states scripts is scored from that
  reading by every scorer, and one with no raised or lowered characters is still "no proposal".

No numbers in this document change with it: the stored outputs and the answer key of the
374-equation set this was found on are not in the repository or the corpus cache, so the
before and after counts have to be taken by running `eval pipeline` (a replay of stored answers
costs nothing) on that set.

### headings

For each gold page: print to PDF, `layout.analyze`, `heading_step.heading_fixes`. A
predicted heading is a fix with a `heading` whose status is accepted, needs_review or
edited.

Matching: both sides are normalised (NFKC, case-folded, punctuation to spaces, spaces
collapsed) and aligned **in reading order** by a weighted longest-common-subsequence:
pairs need a difflib ratio >= 0.85, may not cross, and the total similarity is
maximised. Order matters because one page repeats "Teacher Support" 22 times (an h3 and an h4 per box).

| Metric | Definition |
|---|---|
| `precision` | matched / predicted headings (micro-averaged over pages) |
| `recall` | matched / gold headings |
| `recall_ci95` | Wilson interval for recall |
| `f1` | harmonic mean of precision and recall |
| `level_accuracy` | among matched pairs, share whose **relative** level agrees: gold level minus the page's top gold level, against predicted level minus the page's top predicted level. A PDF has no levels, and OpenStax pages start at h2, so "two below the top" is what can be compared |
| `precision_by_status` | precision of accepted vs needs_review headings |
| `recall_by_context` | recall per enclosing box (`body` = none); `os-teacher` holds 50 of 121 gold headings |
| `per_page` | precision, recall and counts per page |
| `page_errors` | `LayoutError` codes for pages the pipeline could not read; such a page counts as "found nothing" (recall 0 for it), it does not stop the run |
| `review_load` | see "Review load": decisions per section and per PDF page (`pdf_pages` from `layout.analyze`), optional notes per PDF page, `flags` with wrong = not a gold heading or matched at the wrong relative level, `wrong_not_required` (text, level, status, tier reasons, `why_wrong`: `not_a_gold_heading` or `wrong_level`) |

### figures

For each gold figure: download its image, call `describe(element, png,
context_text=caption)`, then grade the proposed alt text with the judge.

| Metric | Definition |
|---|---|
| `proposal_rate` | share where the step proposed alt text (including decorative) |
| `check_pass_rate` | share with a proposal and no failed error-level `Check` (the step's own deterministic validators) |
| `failed_check_codes` | count per failing check category |
| `with_reference` | figures whose OpenStax alt is non-empty (the judge needs one) |
| `judge_pass_rate` | passes / figures measured. Measured = with a reference and either judged or with no proposal (an abstention gives the reader nothing, so it counts as a fail). Figures whose judge call failed are excluded and counted in `judge_errors` |
| `judge_pass_rate_ci95` | Wilson interval for it |
| `judge_pass_rate_answered` | passes / figures actually judged (abstentions left out) |
| `judge_mean_score` | mean 1-5 judge score over judged figures |
| `judge_factual_error_rate` | share of judged figures where the judge found a factual error |
| `decorative_rate` | share of proposals marked decorative |

**Judge pass** = `conveys_key_information` and not `factual_error`.

The judge (`eval/judge.py`, prompt `models/prompts/judge_figure.md`) uses the main model
(gpt-6.1-sol) with no fallback, so the instrument never changes mid-run. It sees three
texts as fenced data, in this order: the candidate, the OpenStax reference alt, the
caption, and the figure's image (the prompt then treats the image as the ground truth;
without an image it treats the reference as the facts). Nothing tells it which system
wrote which text.
Each text is capped (900 / 800 / 200 characters, marked " [cut]") so the block stays under
the 2000-character fence limit; 2 of the 13 sample references exceed 800 characters.
Output schema: `conveys_key_information` (bool), `factual_error` (bool), `score` (1-5),
`confidence` (0-1).

#### Long descriptions (FEATURE_LONG_DESCRIPTIONS on)

With `FEATURE_LONG_DESCRIPTIONS=true` in the environment, the figures task runs the step
with the options the app would use (`ConversionOptions.from_settings`), so it sends the
long prompt (`figure_long.md`). The gold figures are images, so the step gets no PDF
text from inside the figure: every data table counts as read from the image. A second
judge (`judge.judge_long`, prompt `models/prompts/judge_long_description.md`, a rubric of
its own, main model, no fallback, always with the image) grades every figure that got a
long description or a data table. It sees the long description, the table (one row a
line, cells separated by " | "), the OpenStax alt as a reference (not an answer key) and
the caption, fenced and capped at 1000 / 400 / 250 / 150 characters. Output:
`accurate`, `complete`, `invented_values` (bools), `score` (1-5), `table_values_ok`
(null without a table; true when every value equals a printed one or, read off the
chart, lies within half of the axis's smallest labeled step), `table_wrong_values`,
`confidence`. **Long pass** = accurate and complete and no invented values. The report
gains `metrics.long_descriptions` and a "Long descriptions" table:

| Metric | Definition |
|---|---|
| `described`, `described_rate` | figures with a long description, and their share of proposals |
| `complex_described_rate` | the same over charts and diagrams only (the rest get the notice `long_description_missing`) |
| `mean_chars` | mean length of the long descriptions |
| `judged`, `pass_rate` (+ `_ci95`) | long descriptions the judge graded, and the share that passed |
| `accurate_rate`, `complete_rate`, `invented_values_rate`, `mean_score` | the judge's fields over graded long descriptions |
| `unsure` | long descriptions the model marked unsure (an optional note each) |
| `data_tables`, `table_values_ok_rate`, `table_wrong_values` | data tables proposed; the share whose values were all within tolerance; cells outside it |
| `values_from_text`, `values_printed_unchecked` | tables written as printed: every number held in the PDF text where that text covers the table, or the model's word alone where there is no text layer (the inputs here are images, so all of them); the second counts the chart tables on the model's word alone (the note `values_printed_unchecked`), 0 in reports before 2026-12-12 |
| `colour_only` | figures flagged as telling things apart by color alone |
| `required_decisions`, `tables_offered` | figures needing a decision; data tables read from the image, offered as optional extras (not in the file until a reviewer adds them, never a decision; `required_for_values` in reports before 2026-10-09, when each was a decision) |

The long judge is not calibrated against human labels yet. The 13 gold figures are too few for a
pass-rate claim; a 50-figure set (`data/gold-figures-v2/`, drawn by a written seeded rule from CC BY
sources) and a draft pre-registration with a plan for comparing the judge with a person are in
[eval-figures-long.md](eval-figures-long.md).

### document

For each gold page: print to PDF, `run.convert_pdf`, then align predicted equations with
gold equations.

Alignment: in reading order, by the weighted LCS above with threshold 0.5. A predicted
equation's signature is the token text of its proposed MathML and, as a second chance,
the PDF text of its region (best of the two counts), so a detected but mistranscribed
equation still counts as detected. Gold signature: token text of the gold MathML after
lenient normalisation. Signatures are NFKC, case-folded, spaces removed, U+2212 as "-".

Second pass, pairing version 2 (`metrics.pairing_version`; a report without it was made by
version 1, the pass above alone, and is read as it was). The gold of an arXiv paper lists the
equations of floats, algorithms and captions where the source has them and ours are in page
order, so the weighted LCS, which never crosses, left both sides of a float unpaired. What it
leaves is paired again on the same PDF page (`pdf_page_in_extract` of the gold against the
element's page), most alike first, only at a similarity of 0.9 or more, ties in reading order so a
formula repeated on a page pairs in order. Gold with no page (OpenStax) keeps the first pass
alone. The pairs of the first pass do not change; the second pass's are scored as any pair.

| Metric | Definition |
|---|---|
| `pairing_version` | which pairing made the report: 2 has the second pass above and the longer-span pairing misses (below). Absent: version 1. Compare a run before and a run after only by the same version |
| `detection_precision` | matched / predicted equation elements |
| `detection_recall` | matched / gold equations |
| `detection_recall_by_display` | recall for gold block and inline equations separately |
| `matched_exact_lenient` | `exact_lenient` over matched pairs (no proposal = wrong) |
| `matched_exact_printed`, `end_to_end_exact_printed` | the same two figures under `exact_printed` (above), for one release; a pairing miss is wrong in both. `end_to_end_exact_printed` is over the gold that has LaTeX (`gold_equations_with_latex`), not over all gold: gold with MathML alone cannot be scored by what it prints (before 0.5.28 it was over all gold, so a set with gold lacking LaTeX read too low). Absent from a report made before it existed |
| `pairing_misses`, `matched_exact_printed_without_pairing_misses` | the matched pairs whose answer is what the file says and whose gold is another region's, counted apart; and `matched_exact_printed` without them |
| `matched_mean_teds` | mean TEDS over matched pairs |
| `end_to_end_exact_lenient` | exactly right equations / gold equations: detection and transcription together |
| `unmatched_predicted`, `unmatched_by_reason` | predicted equations with no gold partner, by why: `prose_math` (math OpenStax wrote as HTML text, which has no gold MathML; only with evidence of a formula, see docs/layout.md) or `other` |
| `detection_precision_excluding_prose_math` | matched / (predicted - `prose_math`): an estimate, since the gold cannot confirm those are formulas |
| `unmatched_text_layer_supported`, `unmatched_text_layer_supported_by_reason`, `unmatched_not_supported` | the unmatched predictions the PDF's own text supports: not a fragment, and the transcription uses the same letters, digits and Greek letters as the region's text layer (`text_layer_symbols_differ` is False). That is real math the gold wrote as text (A15: 176 of the 439 unmatched on the held-out run), kept apart from fragments, which agree with their own text trivially and never count as supported. Needs a model run: without proposals (`--fake`) nothing is supported. Per unmatched entry: `text_layer_supported` |
| `detection_precision_excluding_text_layer_supported` | matched / (predicted - supported extras): the detection precision with the artefact taken out, beside the unchanged `detection_precision` and the heuristic `..._excluding_prose_math` |
| `secondary_stream_v2` | the labeled secondary scorer (see "equations"): `matched_exact`, `matched_mean_similarity`, `end_to_end_exact`, `end_to_end_exact_with_credit` (split and merged gold credited) and `credited_split`, `credited_merged` |
| `prose_classes` | only with dev-v2 gold: the scripts, code, glossary and hyphen scorers (see "Extended development set") |
| `split_gold_equations` | gold equations the pipeline found as several pieces |
| `chemistry` | only when the gold has chemistry equations (ids with `chemistry`); report fields beside the scorers, never in their place. `chem_right_excl_times`: `n`, `right`, `rate` of chemically right (`exact_chem`) with the lone multiplication sign gold left out of both (the sentence around it says "times"), `lone_times` (how many were left out) and `chem_right_n`, `chem_right`, `chem_right_rate` with them kept. `silent_harm`: `n`, `n_gold` and `per_100_gold` (counts only: no item ids, so a held-out report names no items) of aligned equations that are wrong on `exact_chem`, not a required decision, and spoken differently from the gold (a reading that lacks only a prefix nuclide's atomic number the page does not show is not harm). Neither number is read by `eval gate`, a floor or a tolerance: they are for reading, not for passing or failing a change. Per pair: `silent_harm`; per page: `chem_lone_times_gold_ids` (`eval/equations_chem.py`) |
| `static_violations` | failed error-level checks from `html_checks.static_checks` on the output HTML, summed over pages (warnings excluded) |
| `axe_violations` | same for `html_checks.axe_checks`, over the pages where axe ran |
| `axe_checked_pages` | pages where axe-core really ran (`axe_violations` is over these) |
| `axe_skipped_pages` | pages where axe could not run: `axe_checks` returned its single "axe" check coded `skipped` (Playwright or Chromium not installed) |
| `axe_error_pages` | pages where axe broke: a single failed "axe" check (WP4 codes it `axe_error`). Neither case counts as zero violations. Rule results are named `axe.<rule>`, so a failure of axe's real `skip-link` rule still counts as a violation |
| `page_errors` | `LayoutError` codes for pages the pipeline could not read; such a page counts as "found nothing", it does not stop the run |
| `review_load` | see "Review load": every kind's decisions per section and per PDF page, optional notes per PDF page, `equation_flags` (matched equations, wrong = not `exact_lenient`; also `equation_flags_excluding_scorer_gaps`), `heading_flags` (the headings task's rule, on the same PDF), `flags` and `flags_excluding_scorer_gaps` (both together), and `wrong_not_required` |

TODO(Harish): document precision is now limited mostly by prose math (in
document-run1, 25 inline formulas OpenStax wrote as HTML, with no gold MathML). Decide
whether to add them to the gold set (hand-written MathML for those spans) or keep
scoring them apart as `detection_precision_excluding_prose_math`; the report gives both
numbers until then.

### Review load (equations, headings, document)

How much the pipeline asks of a person, and whether it asks about the right things.

| Metric | Definition |
|---|---|
| `required_decisions` (`required` for equations) | fixes with `Fix.review == "required"`, a group of repeated headings counted once (`core.triage.units`) |
| `required_per_pdf_page`, `required_per_section` | the same divided by the PDF pages converted, or by the gold sections (the equations task prints no pages: per item and per section only) |
| `optional`, `optional_per_pdf_page` | fixes accepted with an optional note |
| `required_by_reason`, `optional_by_reason` | `core.triage.tier_reasons`: failed check codes, `Fix.reason`, `heading.repeated_label`, `below_accept` |
| `flag_precision` | required *decisions* with at least one wrong member / required decisions (a group of 11 correct headings is one imprecise decision) |
| `flag_recall` | wrong items inside required decisions / all wrong items: the share of real errors a person is asked about |
| `..._excluding_scorer_gaps` | the same without the 5 sample equations whose known-correct LaTeX (`tests/fixtures/sample_latex_predictions.jsonl`) still fails `exact_lenient` (`scorer_gap_ids`): any transcription of them scores wrong |
| `wrong_not_required` | every wrong item that was not required, with its tier and reasons, to read one by one |

Wrong = not `exact_lenient` for an equation (only equations matched to gold in the
document task); not a gold heading, or matched at the wrong relative level, for a
heading. Figures and unmatched equations have no answer key in these tasks: they count
in the load, not in the flags. A gold heading the pipeline missed is not an item a
person could be asked about, so it is not in flag recall (it is in heading recall).

### Speech under screen-reader engines (`--speech`, `scripts/screenreader_speech.py`)

A student hears our MathML through their own screen reader, not through our speech strings
(`pipeline/speech.py`). NVDA 2026.1 and JAWS speak MathML with MathCAT; MathJax and ChromeVox
use Speech Rule Engine (SRE). `eval/speech_oracle.py` runs any pair of MathML (ours and the
gold's) through both and reports where they sound different. Offline, no key, $0.

Engines read: MathCAT 0.7.7 (ClearSpeak and SimpleSpeak, English, Medium verbosity, NVDA's
defaults) and SRE 4.1.5 (`clearspeak` and `mathspeak` domains). Build them once; nothing is
installed system-wide:

```
scripts/speech_oracles/build.sh      # MathCAT at tag v0.7.7 (commit checked), a small batch tool
                                     # built with the toolchain pinned in rust-toolchain.toml,
                                     # SRE from the committed package-lock.json (npm ci
                                     # --ignore-scripts); all under .local/speech-oracles/
                                     # (SPEECH_ORACLES_DIR moves it); versions: versions.env
```

It needs git, node and npm, and about a minute of compile time. Rust comes from an existing
rustup or cargo; if there is none, `build.sh` downloads a pinned `rustup-init`, checks its
SHA-256 against `versions.env`, and installs into `~/.cargo` (no sudo). Without the build, the script
and `--speech` say so (`speech oracles skipped: ... run scripts/speech_oracles/build.sh`) and
produce nothing; the tests that speak MathML skip.

```
# any set whose rows came from `eval pipeline --items` (equations or document task) and gold dir
uv run python scripts/screenreader_speech.py --items items.jsonl --gold data/dev-v2/dev \
  --sections chemistry-atoms-first latex-chemistry --out rows.jsonl --report speech.json
# any other set: JSON lines {id, gold|gold_latex, ours|ours_latex|null, source?, class?}
uv run python scripts/screenreader_speech.py --pairs pairs.jsonl
# one expression
uv run python scripts/screenreader_speech.py --mathml '<math>...</math>'
# in an eval report (equations and document tasks): adds a `speech` block
uv run readablestem eval pipeline --task document --set dev-v2 ... --speech
```

Per equation (`--out`): the spoken strings under each engine for ours and the gold, whether
MathCAT recognized chemistry (`data-chem-formula` or `data-chem-equation` in its canonical
MathML) on each side, a word diff, and a class (`chemistry`, `table or matrix`, `prescripts`,
`limits, accents, arrows`, `fraction`, `root`, `scripts`, `text in math`, `plain`; or the
`class` the input gave). Per set: the share of ours whose speech equals the gold's under each
engine (case, pauses and spacing ignored) with a 95% Wilson interval and n, once counting an
equation with no proposal as different and once over proposals only, the worst classes over
proposals (at least 3 equations), and the most common word-level differences. The report's
`speech` block holds aggregates only: no ids, no speech strings and no per-book numbers. The
script refuses held-out and sealed gold (and rows kept under the cache home), as
`eval pipeline --set heldout` does. An engine that fails reports only its exit code, and each
engine process is killed after 15 minutes.

What it does not show. Equal speech means two markups read the same under that engine; it is
not a listening test and not a statement that the reading is right. The gold's own markup can
read badly (OpenStax sets the minus of `x - 3` inside the number, which MathCAT says as
"negative"), so a difference from the gold can be ours reading better. MathCAT and SRE are the
engines behind NVDA, JAWS, MathJax and ChromeVox; VoiceOver is not covered, and a screen
reader's own settings change what is said. The chemistry flag is MathCAT's own decision and
says only that it treats the input as chemistry.

### Regression gate (`eval gate`)

Compares a current report with a baseline report of the same task.

| Tracked metric | Task | Fails when |
|---|---|---|
| `exact_lenient` | equations | drops by more than 0.02 |
| `mean_teds` | equations | drops by more than 0.02 |
| `cost_per_equation` (`cost.per_item_usd`) | equations | rises by more than 25% (a zero baseline only allows zero) |
| `heading_recall` | headings | drops by more than 0.03 |
| `heading_precision` | headings | drops by more than 0.03 |
| `figure_judge_pass_rate` | figures | drops by more than 0.05 |
| `document_detection_recall` | document | drops by more than 0.02 |
| `document_detection_precision` | document | drops by more than 0.03 |
| `document_matched_exact_lenient` | document | drops by more than 0.03 |
| `document_axe_violations` | document | rises at all (`max_increase`, limit 0) |
| `document_cost` (`cost.per_item_usd`) | document | rises by more than 25% |

The gate also prints `exact_printed`, `matched_exact_printed` and `pairing_misses` of the two
reports as lines under the table. Nothing is gated on them.

Exit 0: all within tolerance. Exit 1: a tracked metric regressed, or is missing from the
current report. Exit 2: not comparable, so no verdict: different task, different gold
manifest, different item selection (e.g. another `--limit`), a partial run on either
side, or a different judge (prompt version or model; `judge_changed`). The judge check
exists because `figures-run2` against `figures-run1` used to pass: the judge had started
seeing the image, and the pass rate went from 0.46 to 0.92 with the same alt texts.
Changed pipeline version, step prompt versions, model ids or client are listed under the
table (they are usually why the gate is being run). With `--require-current` (CI uses
it) the gate also refuses (`stale_report`) a current report produced with other prompts
or models than the code under test, so a prompt change cannot pass on an old committed
`latest-<task>.json`. The pipeline version counts too (`pipeline X (code: Y)`): a report made
by another version than the code's is refused whatever its prompts and models were, and a
`--fake` report has no models to compare.

The switches count as well (`flag NAME X (code: Y)`). A setting or a constant can change what a
model is asked or what a step accepts, sends to review or asks again without moving a prompt, a
model or the version, so a report records the values it was made with (`flags`, one name and
value each, sorted; `eval.gate.guarded_flags` makes the mapping and is its one definition).
In it: the behavior settings of the production profile (`ops/production.profile.toml`) except
those `UNGUARDED_SETTINGS` names with a reason (the model ids, which `models` records; the
colors and the spoken reading in the output page; which file kinds the upload takes in; sharing
and packaging), so a setting added to the profile is guarded from the start; and the module
constants of `GUARDED_CONSTANTS`: the confidence bars and rules that accept or review
an answer (`equation_step.PAGE_AGREE_CONFIDENCE`, `figure_step`, `heading_step.ACCEPT_AT`), and what a request holds (output room,
effort, the crop's padding and resolution, the text sent with it). Not in it: where a line or a
table sits on the page, language and outline rules, parser safety limits, spend, retries,
timeouts, and a number written inside a function; those are what the pipeline version and the
replay of the corpus (`eval burden`) are for. A run uses the settings of its environment (the
code's defaults) unless it is given `--profile production`; the gate compares a report with the
code's defaults, or with the profile's values when the report says it ran under the profile, so a
report made with a setting changed in the environment is refused. Without `--require-current`
the differences are listed under the table, and so are the settings of the report that
production does not use. A report of a run that called no model that has no `flags` is refused
(re-make it with `eval pipeline`; the two commands are in `eval/reproduce.py`); a report of a model run made before the field
existed is not refused for that, since its pipeline version already is. Add a switch of either
kind to the list when a change makes it decide what is asked or accepted. A numeric module constant of a `*_step.py` module,
or of a module `GUARDED_CONSTANTS` already names, that is neither in `GUARDED_CONSTANTS` nor in
`UNGUARDED_CONSTANTS` with its reason fails `tests/test_eval_gate.py`, which reads the modules'
own names with no parser of its own: a new bar is a decision made when it is added. It sees a
constant of a module, not a number written inside a function or a bar held in a dict or tuple.
Every constant that decides a request or a bar is guarded, so adding one to `GUARDED_CONSTANTS` makes the
two committed no-model reports stale until they are made again (`make reproduce-rerun` writes
them, or the two `eval pipeline` commands in `eval/reproduce.py`). Tolerances live in `data/eval/tolerances.json`; an entry with only
`name` and `limit` adjusts a default. The tables task also has absolute floors, checked
with or without a baseline (see "Tables": "Gate").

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

   The command keeps the part of this it can see. `eval order --set NAME --for-release` on a
   held-out set writes the run (pipeline version, source, day) to the list beside the
   registry, `data/gold/layout/NAME.runs.json`, before it reads a document, so a run that was
   started counts; and it refuses a set the list already names for the current version. The
   list is committed with the release: a reviewer reads in it every run made in a tree whose
   list was committed. The command refuses `--for-release` without `--out`: a run that writes
   no record can only be repeated by setting its entry in the list aside in a commit (done once,
   for 0.5.24), so the run is not started. A run made with another `--registry`, or in a tree whose list is then
   put back, is in no list anyone reads; the command cannot see that. The list is a tracked
   file, so writing it changes the tree: the run's record is stamped with the state of the
   source read before the write, and an entry made on a tree that already had changes says
   `changed` (that run was not made on the head that is to be released). A held-out set is
   scored whole: `--only` is refused for it. A run that dies before it gives its totals has
   taught nothing and still counts: the version is raised, the run is made again, and the
   list shows both. Why a version was raised the command cannot know: that part is kept by whoever
   writes the release, and the release's entry in the CHANGELOG says what its changes were
   chosen from.

   The 0.5.20 release is why the rule is written here and not per release:
   `layout-heldout-1` was scored for it twice, with a rule built between the runs in
   knowledge of the first one's totals ("The held-out score", below). The set has been scored
   twelve times since 0.5.18. No page of it was looked at, so it is not spent by rule 4, but
   each run teaches the builders a little more of its totals: a pass on it says that a release
   is no worse than the last one on these pages, and no more than that. A second held-out set,
   `layout-heldout-2`, is scored beside it since 0.5.26.

A report says four things about its run: `split.name` and `split.set_sha256`
(`Split.stamp`), `profile.sha256` and `pipeline_version`.

```bash
uv run readablestem eval bar report.json --measure order.clean --at-least 0.9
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

## Report format

`eval pipeline` writes one JSON report per task (default `data/eval/latest-<task>.json`):

| Field | Content |
|---|---|
| `schema_version`, `task`, `date` | `date` comes from `--date` (default: today, taken in the CLI) |
| `pipeline_version`, `prompt_versions` | `run.PIPELINE_VERSION`; prompt versions as seen on the model calls, module constants when no call ran. 0.3.0 (2026-10-08) changed the review rules (a sign or relation that differs from the text layer is a required decision): reports before 0.3.0 used the old review policy, so compare review-load numbers (required decisions, flags) only between reports of the same pipeline version. 0.4.0 (2026-10-09) added the content features without changing equations, figures or headings while the flags are off, so 0.4.0 and 0.3.0 reports compare. Layout detects tables whatever the flags say, and each data table kept as an image is a required decision of its own; on the document gold it claims no data table (its two ruled key-term grids are claimed as grids of terms and written as lists, `tables.is_term_grid`, with no decision). Chart data tables read from the image are optional extras, never a decision (since 2026-10-09). Which version made each committed `data/eval/latest-*.json`: "Versions of the committed reports" |
| `models`, `models_used`, `client` | configured main/cheap (and judge) ids, ids actually called, and the provider that answered: `openai`, `anthropic` or `fake` |
| `dataset` | `gold_dir`, `manifest_sha256`, `limit`, `unit`, `selection_sha256` (hash of the planned item ids). `gold_dir` is the repository folder whose `manifest.json` was hashed (`data/gold`, `data/dev-v2/dev`), which is how `make reproduce` checks a committed report against its own gold; a part kept outside the repository (the sealed dev-v2 check part, held-out) records a label instead, and such a report is not committed |
| `n_planned`, `n`, `complete`, `stopped_reason` | `stopped_reason` is a budget category (e.g. `budget_job_usd`) when spend ran out |
| `metrics` | per task, as above |
| `cost`, `latency_ms` | as above |
| `provenance` | what made the report: `commit` and `clean` (false when the tree had changes), `pipeline_version`, `render_version` and `tools` (`pandoc`, `latexml`, `pymupdf`, `fonts`: the Noto and Liberation packages the pages are drawn with). One helper makes it (`run_record.provenance`), and every report builder calls it: `eval pipeline` (all tasks), `eval tables`, the measured records (`eval cost`, `speed`, `burden`, `order`, `outputs`), and the ledger. A report made before it has none; the gate reads it as "not stamped" and prints `Made by: ...` to stderr either way. A report copied by `eval promote` keeps the provenance of the run that made it |
| `recording` | a real run only: `run` (`<set>/runs/<timestamp>`), `sha` (commit, `+dirty` when the tree had changes) and `files` kept there: "Runs keep their recordings" |

`--items PATH` also writes one JSON line per item (per page for headings and document),
including predicted LaTeX, MathML or alt text. These come from public OpenStax pages; the
harness never reads anything from `private-inputs/`, except the tables task's
real-document check, which reads `private-inputs/tables/` and reports counts only (see
"Tables").

## How to rerun

Without a key, a network or a browser: `make reproduce` checks the gold files against their
manifests, checks that each committed report was scored against exactly that gold data,
runs the scorer on known-correct LaTeX to show its ceiling, and prints the committed
numbers (`eval/reproduce.py`). `make reproduce-rerun` also re-runs the headings and tables
tasks, which call no model, and compares them with the committed reports. The model tasks
below cost money and differ a little on every run, so they are not part of either.

One-time setup:

```
uv sync --all-groups
uv run playwright install chromium
uv run readablestem gold fetch --book physics --pages 3 --chapter 2 --date 2026-10-06
```

`gold fetch` also fills `.cache/openstax/`, which holds the page XHTML the page PDFs are
printed from and the equation contexts are read from. After that, rendering is offline
except for figure images (downloaded once).

Real runs need `OPENAI_API_KEY` in `.env` (or `ANTHROPIC_API_KEY` with `--provider
anthropic`) and a spend cap. Each model call reserves its
worst case before it is sent (about $0.020 on gpt-6.1-sol, $0.001 on gpt-6-luna, from
`estimate_max_cost_usd`), so the cap must stay above actual spend by at least one
reservation. When a reservation is refused the run stops, keeps what finished, and marks
the report partial.

With `--provider anthropic` (key `ANTHROPIC_API_KEY`) the same run is made with Claude:
`--main-model` and `--cheap-model` choose the models (defaults `claude-opus-5-5` and
`claude-haiku-5-5`; for example `--cheap-model claude-sonnet-5-5`), the report's `client` is
`anthropic` and `models` holds the Claude ids, and `--max-usd` works the same. A reservation is larger because it covers thinking (8,192 tokens above the step's
output limit) and a large image: about $0.29 on claude-opus-5-5, $0.12 on claude-sonnet-5-5
and $0.006 on claude-haiku-5-5 for one image and 1,024 output tokens, so keep `--max-usd`
well above one main-model reservation (the actual cost of a call is far less; a real
equation crop costs a fraction of a cent on haiku). `eval promote` refuses a Claude report
unless `--out-dir` is given, so it cannot replace the OpenAI baselines the CI gate reads;
`eval gate` between a Claude and an OpenAI report prints the differences and notes that
`models` and `client` changed.

Who judges the figures is a choice of its own: `--judge-provider` and `--judge-model` on
`eval pipeline --task figures` and `eval invented judge`. The default is the run's provider: its main model on OpenAI, and
`claude-opus-5-5` on Anthropic whatever the run's main model is, so a run with Sonnet as
main model is still graded by the same judge as one with Opus. The judge has its own client
on the run's budget (one `--max-usd` covers both), the same prompt on both providers, and on
Claude no server-side refusal fallback. The report records it: `models.judge` and
`judge_client` (provider and model); the invented-content judge result has `judge_provider`
and `judge_model`. Figure pass rates graded by an OpenAI judge and
by a Claude judge are two instruments and do not compare (the gate refuses, `judge_changed`).
The chatbot arms of the registered comparison stay on OpenAI.

```
uv run readablestem eval pipeline --task equations --provider anthropic --limit 10 --max-usd 1.00 --out .local/eval/equations-claude.json
```

```
uv run readablestem eval pipeline --task equations --max-usd 0.50 --items data/eval/items-equations.jsonl
uv run readablestem eval pipeline --task headings  --max-usd 0.01
uv run readablestem eval pipeline --task figures   --max-usd 0.50 --items data/eval/judged.jsonl
uv run readablestem eval pipeline --task document  --max-usd 2.00 --items data/eval/items-document.jsonl
```

The figures task with long descriptions on (about $0.13 for the 13 gold figures):

```
FEATURE_LONG_DESCRIPTIONS=true uv run readablestem eval pipeline --task figures --max-usd 1.00 --out .local/eval/figures-long.json --items .local/eval/figures-long.jsonl
```

`--limit N` takes the first N equations or figures, or the first N pages. `--fake` swaps
in the offline `FakeVisionClient` with no recorded answers: every call is refused at zero
real cost, so a fake run checks the plumbing and nothing else (all scores are 0).
`--fake --max-usd X` caps the fake's simulated cost, which exercises the budget stop.

`--sections BOOK/PAGE ...` keeps only the equations, figures or pages whose "book/page" id
contains one of the strings (`--sections latex-matrices 5-2-solve`): a slice of a set for a run
that has to stay small, applied before `--every` and `--limit`; the report's `dataset` records
it.
The real-world set (arXiv papers compiled by their authors, gold from the authors' own LaTeX, a registered
held-out split; `scripts/realworld_*.py`): its report is `eval-realworld.md` in git ([history.md](history.md)).

`--scanned` (document task, development sets) turns every printed page into the image-only PDF
of a degraded scan before it is converted, adds a prose word error rate and, with
`FEATURE_IMAGE_PAGES=true`, the image page numbers; `--scan-seed N` picks the degradation. See
[eval-image-pages.md](eval-image-pages.md).

`--section-workers N` (document task, default 1) converts N sections at once. It shortens a
live run, which waits on a hosted model, and gives the same items in the same order (a
budget stop still ends the run at the first section it stopped, in section order, although
the sections after it may already have been converted and paid for). A section's
`latency_ms` then includes its wait for the others, so a run whose latencies are reported
keeps the default.

Pre-render or inspect inputs:

```
uv run readablestem eval render --equations
uv run readablestem eval render --page 2-2-speed-and-velocity --out /tmp/page.pdf
```

Baselines and the gate: after reviewing a full run, promote it and commit the file
(`promote` refuses partial and fake runs, and for `latest` a report made with other
prompts or models than the code):

```
uv run readablestem eval promote .local/eval/equations-run3.json --as baseline
uv run readablestem eval promote .local/eval/equations-run3.json --as latest
uv run readablestem eval gate --require-current --current data/eval/latest-equations.json --baseline data/eval/baseline-equations.json
```

After a prompt or model change, re-run the task, promote the new report `--as latest`
and commit it with the change; CI's gate fails (exit 2) until you do.

The gate reads only the original development set (`data/gold`); dev-v2 reports go to
`.local/eval/dev-v2/` and are not gated.

Recorded answers, replays and batches (`--answers`, `--batch`; development sets only). A live
run is paid for once. `--answers FILE` keeps every model answer in a JSON-lines file keyed by
the question as it is sent (`models/question.py`): step, model, prompt version, the
instructions as sent, the images by what they show, the nearby text as sent (so the fence
around it and the number of characters kept are part of it), the token limit, the image
detail, the thinking effort the client will send, whether a refusal may go to the fallback
model, and the format the answer is read in. Nothing about the release is in the key: a new
pipeline version that sends the same question finds the same answer, and an edited prompt,
answer format or context limit asks again. A request already in the file is
answered from it, with the recorded tokens and cost, at no charge; any other goes to the model
and is appended. So one baseline recording serves every experiment that asks the same
thing, and an experiment pays only for requests that differ from the baseline's.
`--answers-offline` turns a miss into a refusal instead of a call (a replay that cannot spend),
and `--every N` takes every Nth equation or figure instead of the first few. `--answers` is
refused for the held-out set and the sealed check part.
Each row also holds the parts of its question (`"q"`), so a miss is reported with its reason:
the report's `answers_file.answers_file_missed_because` counts misses by what differs from the nearest
recorded question ("prompt equation-5 recorded, equation-6 asked", "nearby text changed",
"no answer recorded for this picture"). A file recorded before 2026-11-11 is keyed by an
older list (no answer format, no context limit). `--answers-rekey` moves it: a request found
only under the older key is answered from that row, and the row is appended under the new key
with its parts (`answers_file.answers_file_rekeyed` counts them). Run it once, with the code and settings
the file was recorded with, then drop the flag; a request that changed since the recording is
a miss either way.

```
uv run readablestem eval pipeline --task equations --provider anthropic --max-usd 2 --answers .local/answers.jsonl
uv run readablestem eval pipeline --task equations --provider anthropic --answers .local/answers.jsonl --answers-offline
```

`--batch` (with `--answers` and `--provider anthropic`) sends what the file cannot answer to
the Message Batches API, which bills half the price and answers in minutes to an hour. A run
is made in stages (`eval/staged.py`, `models/anthropic_batch.py`): a pass that only collects
the requests it has no answer for, one batch, the same pass again (now reaching the
escalations and the judge calls the first answers led to), until a pass asks for nothing new;
that last pass is the run. The requests are the ones a live call sends (`batch_params`),
less the server-side refusal fallback, which the Batches API does not take; an answer is
recorded at list price, so runs made either way compare, and the cap is charged what the batch
billed. A batch's prompt-cache hits are best effort: cache numbers come from live runs. The
chatbot arms and the figure judge of a proof take `--batch` too
(`proof --add-systems chatbot --provider anthropic --batch`, `proof/chatbot_batch.py`): the
same message per section, `billed_usd` beside `cost_usd` (list price) in each record.

Public demo:

The committed demo is OpenStax *Physics* 2.3 "Position vs. Time Graphs" (13 PDF pages), built
with the real models. It shows the pipeline's proposals as they come, including ones a reviewer
would fix. A `--fake` build is marked as a placeholder and `ops launch-check` flags it.

```
uv run readablestem demo build --page 2-2-speed-and-velocity --max-usd 1.00
```

It prints the page to PDF, converts it, and writes `index.html` (the converted page with a
short note saying it is a precomputed demo of an OpenStax CC BY page, with attribution
and a link to the original), `report.json` (the `DocumentResult` without the HTML) and
`source.pdf` (the exact input) to `src/readablestem/web/demo/`. Pages outside the
gold set are looked up live and pass the same license gate as `gold fetch`.

### Runs keep their recordings

A run that calls a real model leaves its recording behind, so its numbers can be scored again and
its classes replayed without paying twice (the 2026-10-21 chemistry held-out run did not, and its
answers could not be recovered). `eval pipeline` (every task and set) writes

```
~/.cache/readablestem/<set>/runs/<UTC timestamp>/
    answers.jsonl   every model answer (replay with --answers, --answers-offline)
    items.jsonl     the per-item rows
    report.json     a copy of the report
    run.json        the commit the code was at, and whether the tree had changes
```

`<set>` is the set's cache folder: `heldout`, `dev-v2`, `gold` (the repository's `data/gold`), or the folder given to `--heldout-dir` (for example
`chem-heldout`, so its runs are in `~/.cache/readablestem/chem-heldout/runs/`). The report names
the folder and the commit under `recording` (`run`: `<set>/runs/<timestamp>`, `sha`, `files`),
never a home path; the command prints the full path (`kept: ...`). `$XDG_CACHE_HOME` replaces
`~/.cache` as everywhere else.

`--answers FILE` and `--items FILE` still choose other files and are not copied. Nothing is kept
for a `--fake` run, a replay (`--answers-offline`), the tables task in local mode (no model), or
the sealed dev-v2 check part (its items are not listed, by design). A folder is made fresh for
each run, so a held-out run never replays an earlier one. The scripts that already keep an
answers file and items per run (`scripts/realworld_run.py`, `handwriting_eval.py`,
`typed_scans_check.py`) are unchanged.

**Privacy and pruning.** A recording holds the text layers of the evaluated PDFs and the model's
answers: `runs/` and each run folder are mode 0700 and every file in them 0600. Delete old runs
with

```
uv run readablestem eval prune --older-than 90 --dry-run
uv run readablestem eval prune --older-than 90 [--set dev-v2 ...]
```

which removes the runs of `~/.cache/readablestem/<set>/runs/` older than that many days (by the
timestamp in the folder name; any other folder is left alone) and keeps every run a committed
report names under `recording.run` (it reads the tracked `*.json` files of the repository).
`--dry-run` lists what would go. The chemistry block's `chem_right_excl_times` and `silent_harm`
are report fields to read; no gate, floor or tolerance uses them.

### Eval guard (`eval-guard.yml`)

A pull request that changes a setting in `src/readablestem/config.py` that decides what a
model answers (the model ids such as `ANTHROPIC_MAIN_MODEL` or `page_reader_model`, the
`*_effort*` settings, `*max_output_tokens`, thinking and reasoning settings; an explicit list
in `scripts/eval_guard.py`, compared by parsed value, so reformatting is not a change;
timeouts, retries, concurrency and call limits are not on it) or a prompt (a `.md` file under
`src/readablestem/models/prompts/`, subfolders included; a file moved with its content
unchanged is not a change) fails unless it also changes the matching
`data/eval/latest-*.json` report(s). The message points to "How to rerun". The mapping is in
`scripts/eval_guard.py` (tests: `tests/test_eval_guard.py`): a prompt needs the reports of
the tasks that use it (`equation*.md`: equations and document; `figure*.md`: figures and
document; `judge_*`: figures; `check_equation` and `check_figure`: that task; `table.md`:
tables local and document; `image_page*.md`, `IMAGE_PAGES_MODEL` and
`ANTHROPIC_EFFORT_IMAGE_PAGES`: `latest-image-pages.json`, a run of the scanned and handwritten
pages pass (the document task reads typed PDFs and never calls that pass; the committed one is the
36-page typed-scans run of `scripts/typed_scans_check.py`, first made at 0.5.28, docs/eval-image-pages.md;
`page_order.md` and the page order settings: document; `page_reader*.md` and
`PAGE_READER_MODEL`: the replay record `burden-corpus.json`, the one record made under the
production profile, because the `latest-*` reports run at the code defaults, where the page
reader is off); a change to the Claude model pair
needs all four Claude reports (equations, headings, figures, document); the OpenAI pair
needs the tables report, which records it. A prompt or a model setting the tables do not
list fails with the name of the table to add it to (`PROMPT_REPORTS`, `MODEL_REPORTS`): no
report is assumed to send it. Unlisted on purpose, because no report sends them: the `*_facts`
prompts (off everywhere) and `DECISIONS_MODEL`.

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
back, or an edit made and undone, during the run is not seen (a held-out order run, which writes a
tracked file of its own first, sees only a change of commit): don't change the checkout a run
reads from while it goes. `eval ... --records` (and `eval order --set --records`) keeps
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

## Tables (`--task tables`, 2026-10-09)

Code: `eval/tables.py`; the design is in the author's private research notes, which are not in this
repository. The numbers of the model mode, and of the document task with tables on and off, are in
[tables.md](tables.md), "Tables on, on the development sets". The document task's report has a
`table_cell_maths` block (formulas of the gold's table cells found in the output's cells;
`eval/table_maths.py`).


| Set | Where | License | Documents | Data tables | Layout tables |
|---|---|---|---|---|---|
| OpenStax | `data/gold/tables/` (13 pages of *Physics* and *Statistics*, table records only) | CC BY 4.0 | 13 pages x 3 print styles = 39 | 54 x 3 = 162 | 10 x 3 = 30 (the "Key Terms" grids) |
| Authored | `data/authored/tables/` (`README.md` there) | MIT | 6 | 35 (32 source tables; 3 run over two pages) | 3 |

- **OpenStax pages.** `readablestem gold fetch --set tables --date 2026-10-08` fetches them
  (the license and state gates of `gold fetch` apply; `ATTRIBUTION.md` is generated). They
  are table-bench's corrected gold (64 tables, 54 data tables): the committed records are
  line for line the ones table-bench scored. `data/gold/tables` is a gold set of its own
  (its own `manifest.json`); the other tasks do not read it (`gold_scoring.
  iter_gold_records` leaves nested sets out), so their selections are unchanged.
- **Print styles.** `eval.render` takes `table_style`: `grid` (every cell ruled),
  `booktabs` (rules above, below and under the header row only) and `norules`. The three
  prints are table-bench's (same CSS): on this machine they print the same text on the
  same pages, except the attribution line, which now names the authors.
- **Gold pages.** Gold has no table boxes, and a table's page depends on the print, so
  each gold table gets its page from the print (`assign_pages`): the first page from the
  previous table's on whose text holds at least 95% of the most any page holds of its
  words; then, by reading order (longest common subsequence of the table's words in row
  order with a window of the page's words, pages chosen in order), a first-pass page that
  scores under 0.6 moves when another scores at least 0.15 more. That second pass is the
  fix for *Statistics* 4.2, whose small tables (tab-005, tab-006) first landed on page 4,
  which only mentions their words; they are on page 6. `reference_pages.json` records the
  pages on the reference prints; a report gives `pages_differ_from_reference` (0 on this
  machine for all 192 prints).
- **Authored documents** cover what the OpenStax prints lack: LaTeX (Tectonic) and Word
  (exported by LibreOffice) toolchains, explicit row headers, two-level headers, math in
  header cells, tables split across pages (one gold table per page, sharing a `cluster`),
  an unruled LaTeX table, PowerPoint's default table style, a form laid out as a table,
  and table-like traps (a matrix, `align*`, `cases`, multiple choice in two columns).

### Modes

| Mode | What runs | Scored grid | Review load | Spend |
|---|---|---|---|---|
| `local` | `layout.analyze` (detection and the grid from the PDF's own words and lines) | `Element.table` | `table_step.rebuild` with tables off: each table kept as an image, a required decision | none (no `--max-usd`) |
| `model` | the same, then `table_step.rebuild` on each table's crop with tables on (pool of `--concurrency` threads) | `Fix.table.grid`; a table kept as an image scores 0 | the step's own tiers | `--max-usd` caps it (`--fake` for plumbing) |

Detection is matched on the detector's own grid in both modes, so a table the step kept as
an image still counts as found. A step that raises becomes a FAILED fix
(`internal_error`), as in `run`; a spend stop ends the run partial, as in the other tasks.

### Metrics

| Metric | Definition |
|---|---|
| `detection_recall`, `detection_precision` | A predicted data table matches a gold table on the same page by content (gold has no boxes): word-token F1 >= 0.5, or F1 of the letters and digits >= 0.7 for math-heavy tables (ranked on one scale as F1 - 0.2), pairs taken greedily, best first, one to one. A prediction matched to a layout table counts neither way. Predictions the pipeline itself called layout tables (`is_data` False) are not data tables and take no part |
| `teds`, `teds_found` | TEDS (Zhong et al. 2020): 1 - TED / max(nodes) over table -> row -> cell trees. Unit cost to delete or insert a node; relabeling a cell costs 1 for another tag or span, else the normalised Levenshtein distance of its text (`eval/ted.py` relabel hook). Text is NFKC, one delta, one minus, no spaces. `teds` counts a missed table as 0; `teds_found` is over found tables only. Headers are ignored, as in table-bench, so its numbers reproduce |
| `teds_structure` (`_found`) | the same with cell text ignored |
| `teds_with_headers` (`_found`) | the same, with a header cell (and its direction) a different tag from a data cell |
| `headers.column`, `headers.row` | precision, recall and F1 of header cells as (row, column, scope, text), micro-averaged over found tables; `exact`: share of gold tables with such headers whose header texts (a multiset) equal gold's; a missed table is not exact. Header texts are compared after `header_text` (2026-10-09): a raised mark the grid read from the PDF writes "^([1])" counts as "[1]", as gold's text drops the raise |
| `column_header_exact` | `headers.column.exact`: the headline header number (OpenStax marks only column headers, so row headers proposed for an identifying first column are a convention gap, counted apart as `row_headers_where_gold_has_none`). `headers.share_found_without_headers`: found tables given no header cell at all |
| `header_exact` | table-bench's: all header texts equal gold's |
| `data_vs_layout` | `accuracy_on_negatives`: layout tables no data-table prediction matched; `data_called_layout`: missed data tables a layout-table prediction covers |
| `maths` | per gold math cell: best letter/digit F1 of any predicted cell (`letter_digit_f1`, `cells_ok` at >= 0.9), and, when the gold cell is one formula, whether the predicted cell there has MathML equal to gold after the lenient normalisation of `eval/equations.py` (`mathml_match`) |
| `text_fidelity` | cells whose text is gold's (exact after `fidelity_text`, else the same letters and digits); `wrong_cells` per table = max(predicted cells left over, gold cells left over), so a misread number is one, two cells merged into one are two; `wrong_cells_not_flagged`: wrong cells in found tables whose fix is not a required decision. Must be 0. `fidelity_text` (2026-10-09) makes the ways gold and a reader write the same thing one: gold's text drops a superscript's raise ("10–18" for 10⁻¹⁸) while a cell writes 10^-18, 10^{-18} or 10⁻¹⁸; gold's stacked 1/3 reads "13" ("1/3" and ⅓ too); a "____" fill-in blank is an empty cell, however long; a raised mark the grid read from the PDF writes "^([1])" is "[1]"; and a gold footnote row (`<tfoot>`, printed under the table) counts only when the prediction has it. TEDS keeps table-bench's normalisation |
| `by_style`, `by_feature` | recall, precision, TEDS and column headers per print style and authored, and for tables with spans, math or row headers |
| `review_load` | the table fixes' tiers (`core.triage`): `required_decisions`, per table and per PDF page, `optional`, `needs_review_share`, `kept_as_image`, `required_by_reason`; `flags` (precision and recall over found tables, wrong = a wrong cell, another structure, column headers not exact, or kept as an image) and `wrong_not_required` |
| `cost` | `per_table_usd`, `per_pdf_page_usd`, `seconds_per_table_p50`/`p95` (model time), model calls; `latency_ms` is per document, wall clock (layout, crops, the step; printing excluded) |

Statistics: rates get a Wilson interval (`detection_precision_ci95`,
`accuracy_on_negatives_ci95`); numbers over gold tables get a cluster bootstrap over source
tables, so the three prints of one OpenStax table (and the two parts of a split table) are
one draw: `detection_recall_ci95`, `teds_ci95`, `teds_structure_ci95`,
`column_header_exact_ci95`, `header_exact_ci95` (2,000 resamples, seed 0).

The report has the format of the other tasks plus `mode`, `dataset.styles` and
`dataset.authored_sha256` (one hash over the authored index, gold and PDFs). `--items`
writes one row per document with every table's numbers (gold ids, no cell text).

The scorer gives table-bench's own numbers, table by table; `tests/test_eval_tables_bench.py` checks it
on a committed excerpt, and on all 170 tables when `TABLE_BENCH_EVIDENCE` points at the unpacked
research archive.

### Real documents (the gate's second part)

The OpenStax prints cannot show what the research's challenge found on four real lab
manuals (393 pages): vector figures, tables of contents and equations taken for tables
(precision 0.68) and blank worksheet tables cut to their header row (full-extent recall
0.72). So the task also checks detection on a private set of real course PDFs when there
is one: `private-inputs/tables/` (git-ignored; or `--real-dir`) with the PDFs and
`labels.json`:

```
{"schema_version": 1,
 "documents": [{"file": "manual.pdf",
                "pages": [0, 1, 2],
                "tables": [{"page": 2, "bbox": [x0, y0, x1, y1]}]}]}
```

Pages are 0-based; boxes are PDF points in PyMuPDF's page frame (`Element.bbox`'s);
`pages` (optional) limits the check to the pages that were labeled. A page saved sideways with
no /Rotate is read turned, so its labeled boxes are mapped into the turned frame before the
comparison (`labelled_as_read`). A predicted data
table is a real table when it shares at least half of the smaller box with a labeled one;
a labeled table is found at full extent when one prediction covers at least 90% of it and
at least 75% of that prediction lies inside it (not cut short, not merged with a plot).
`metrics.real_documents` holds counts only: documents, pages, labeled, predicted and true
tables, `precision`, `full_extent_recall` (Wilson intervals), `any_extent_recall`, error
codes and the labels file's SHA-256. No file name, page or text leaves the private folder.
The research's four public manuals are copyrighted: use them for local work only, never
commit them or their labels.

`data/real-tables/` is a committed set of the same shape: five openly licensed (CC BY 4.0)
lecture notes, textbook and tutorial extracts, 64 pages, 25 labeled tables, with the floors and
the licenses in its README. Run it with `--real-dir data/real-tables`, free and without a model
(about four minutes). First measured 2026-10-21: precision 1.000 (14 of 14), full-extent recall
0.560 (14 of 25): the recall floor was missed. It is a development set now (the detector was
tuned on it, docs/tables.md "Recall on real documents"): after the fixes precision 1.000 (23 of 23)
and recall 0.920 (23 of 25). `data/real-tables-heldout/` is a fresh set of seven CC BY papers, 58
pages, 39 labeled tables, registered (documents, labels, floors, selection rule) before any
detection ran on it and run once: precision 0.914, full-extent recall 0.744, both under the floors
(docs/tables.md has the table-by-table account). A second fresh set, `data/real-tables-heldout2/`
(ten CC BY documents, 100 pages, 58 tables, registered before the run), gave precision 1.000 (55 of
55) and full-extent recall 0.948 (55 of 58), both floors met, the same on `main` and on the
round-two branch; `data/real-tables-heldout` is a development set from that round on. The committed `latest-tables-*` reports are made
without a real-document directory; check the floors on them with `eval gate --current <a run made
with --real-dir>`. A private `private-inputs/tables/` of your own course PDFs is still the better
test (lab-manual worksheets are not among the twelve papers).

### Gate

`readablestem eval gate --current data/eval/latest-tables-local.json` checks the floors with
no baseline (with `--baseline` it also checks regressions: TEDS, recall and column-header
exact may drop 0.02-0.03, precision 0.03, cost per table rise 25%; a baseline of the
other mode or other authored documents is refused).

| Floor | Mode | Bar |
|---|---|---|
| `table_detection_recall` | both | >= 0.86 |
| `table_detection_precision` | both | >= 0.93 |
| `table_teds_local` | local | >= 0.84 |
| `table_teds_model` | model | >= 0.88 |
| `table_column_header_exact` | both | >= 0.75 |
| `table_wrong_cells_not_flagged` | both | 0 |
| `real_table_precision` | real documents | >= 0.95 |
| `real_table_full_extent_recall` | real documents | >= 0.85 |

The real-document floors apply only when the report measured real documents; otherwise
they show as skipped and do not fail the gate. Exit 0: every floor (and tolerance) met;
1: a metric below its floor, regressed or missing; 2: not comparable. The starting floors
sit a little under table-bench's measurements; `data/eval/tolerances.json` can move them
(`{"floors": [{"name": "table_teds_local", "minimum": 0.85}]}`).

TODO(Harish): after the first full in-repo run (both modes), replace the floors with the
lower ends of its 95% intervals, and decide whether CI gates on the committed
`latest-tables-local.json`.

### How to run

```
uv run readablestem gold fetch --set tables --date 2026-10-08     # only to refresh the gold
uv run readablestem eval pipeline --task tables --mode local   # writes data/eval/latest-tables-local.json
uv run readablestem eval pipeline --task tables --mode model --max-usd 1.00
uv run readablestem eval gate --current data/eval/latest-tables-local.json
```

`--items FILE` also writes the per-document rows as JSONL (the local mode needs none: the
report holds the figures). `--styles grid,norules` prints fewer styles, `--no-authored` leaves the authored documents
out, `--limit N` takes the first N documents (a page's three prints are next to each
other). Printing needs Chromium and the OpenStax page XHTML in `.cache/openstax` (`gold
fetch` fills it); figure images download once into `.cache/eval/images`. A local run
prints 39 pages and reads 6 PDFs, then calls no model. A model run costs about $0.0007
per table on gpt-6-luna (table-bench), more for the tables that escalate: about $0.15
for the 197 data tables if few escalate, under $3 if all went to gpt-6.1-sol.
`data/authored/tables/make_authored.py` rebuilds the two HTML documents and their gold.

### What the table numbers do not show

- **Prints, not course files.** 162 of the 197 data tables are OpenStax web pages printed
  by one browser in three styles: clean text, one font, figures as images, no tables of
  contents. The challenge's real manuals scored far lower on detection. Read the real-
  document part as soon as a private set exists.
- **Header conventions.** OpenStax marks only column headers. Row headers on an
  identifying first column are valid markup but are not in its gold; that is why the
  headline header number is column headers only. Row-header gold: 7 authored tables.
- **Text equality is not meaning.** TEDS weighs a misread digit in a long cell lightly; the
  text-fidelity count and its gate (0 unflagged wrong cells) are what catch it.
- **Matching by content.** Without gold boxes, a prediction that holds half of a table's
  words matches it; a table cut short can still count as found (`teds` then shows it).

## Held-out set (pre-registered 2026-10-13)

The sections above were used to build and tune ReadableSTEM, so their numbers are
development numbers. The held-out set is 15 OpenStax sections that no development step
saw, fixed in a pre-registration before any system ran on them: 3 sections each from
College Physics, Chemistry, Precalculus, Introductory Statistics and Intermediate Algebra,
242 Letter pages, 1,369 equations, 70 figures (69 with OpenStax alt text), 27 tables and
509 headings. The pre-registration (version 2, SHA-256 `d4d3af030b403a84da2c1a6787dc9773775a826cfa4f86edf9b48f7ec3f288ec`)
holds the selection rule, the metrics, the statistics and what counts as a failure, and is
published with the results. The gold manifest's SHA-256 is
`9be8c5650fe492d0c5312199b3040aa6ea741595d5ba97df4b68e816455c9aa3`.

**Retired first editions.** Every live CC BY STEM book (Physics, Statistics) was used in
development, and every current edition of the others is CC BY-NC-SA (`gold licenses`,
2026-10-13). The set therefore comes from retired first editions, which are CC BY 4.0 in
the OpenStax archive and CMS. Whether a retired edition is acceptable ground truth was
answered for this evaluation on 2026-10-13 (`proof/DECISION-retired-editions-2026-10-13.md`,
ADR 0001 question 2), and the ADR as a whole stays open. Fetching needs `--allow-retired`; every record carries
`book_state: retired`. Their MathML and alt text are older in style than the current
editions'.

**The answer key is not in the repository.** The gold, the caches and the reports stay outside
it, by default under `~/.cache/readablestem/heldout`
(`$XDG_CACHE_HOME`, or `--heldout-dir`): the research sweeps read every PDF in
`.cache/eval/pages/`, and `data/eval/` feeds the CI gate, so a held-out file in either
would flow into development or into the gate. The exception is `proof/interim/heldout-2026-10/`:
the printed PDFs and the open parsers' and the headings task's outputs, which sit outside
`data/`, `tests/fixtures/` and the research sweeps' folders (`proof/REGISTERED.md`). `tests/test_heldout.py` checks that no
held-out section is under `data/` or `tests/fixtures/`, and the tests build their own
small synthetic set.

```
uv run readablestem gold fetch --set heldout --allow-retired --date 2026-10-13   # ~25 requests
uv run readablestem gold verify --set heldout
uv run readablestem eval render --set heldout --all            # prints 15 PDFs, counts pages
uv run readablestem eval equations --set heldout --self-check  # plumbing only, always 1.0
uv run readablestem eval pipeline --set heldout --task document --max-usd N
```

- **`gold fetch --set heldout`** writes what `gold fetch` writes for any set: one JSONL per
  section with its equations (MathML), figures (OpenStax alt text, caption, image URL),
  tables and headings, `_book.json` per book, `manifest.json` and `ATTRIBUTION.md`. Each
  book is read from the archive release that was current at registration
  (`20260604.144757`), not the current one, so the files do not change when OpenStax
  publishes a new release. With `--date 2026-10-13` the 22 files are byte for byte the
  registered ones; on another day they differ only in `retrieved_at`, and `gold verify`
  says so. `tests/test_heldout.py -m network` rebuilds them from OpenStax and compares.
- **`gold verify --set heldout`** compares a folder with the registered hashes: the 15
  JSONL files (and, for a mismatch, whether only `retrieved_at` differs), no other gold
  file, `manifest.json`, `ATTRIBUTION.md` and each `_book.json`. It proves the files are the
  registered ones, not that OpenStax's markup is right.
- **`--set heldout` on `eval pipeline`, `eval equations` and `eval render`** takes the gold
  from that folder and stops, naming what differs, unless it is the registered gold. It
  refuses `--fake` (a fake run still runs the layout and heading code on these sections,
  which the pre-registration does not allow before the registered run), `--notation`, the
  tables task, and any `--cache`, `--out`, `--items` or `--report` inside the repository.
  It changes no prompt, model, threshold, rule or scorer: it picks the data and the
  folders. The report gets `set: heldout` and the pre-registration's hash; its
  `dataset.manifest_sha256` is the registered manifest's.
- **`eval render --set heldout --all`** prints the 15 sections (Letter) into the render
  cache under the key the document task looks them up by, so the run converts these very
  files, and as `<book>-<page>.pdf` into `pdfs/` with a `pages.json` of page counts and
  SHA-256 values. It exits 1 if a Letter print has another page count than registered (242
  in all). Printing only counts pages; nothing converts the PDFs.

The run itself (ReadableSTEM, the chatbot recipe, the open parsers), the cluster bootstrap
and the invented-content rate are specified in the pre-registration and happen once, after
its sign-off items. It was made on 2026-10-14: [PROOF.md](../PROOF.md).

## Extended development set (dev-v2, T2-0)

The original development set (`data/gold`: three Physics sections, 30 block equations at the
scorer's ceiling) cannot show the failures the held-out run found: inline stacked fractions
cut apart, systems and determinants cut into rows, exercise numbers glued onto equations,
equations pasted as pictures, chemistry and nuclide notation, flattened sub- and
superscripts, large slide formulas, repeated and sentence-like headings. Fixes found by
looking at held-out errors must be checked on a new held-out set, so the development set
has to contain those classes first (backlog item T2-0). `data/dev-v2/` is that set.
It is a development set: numbers on it say nothing about documents in general, and a rule
tuned against it is not validated until it passes a set nobody tuned against.

**What it holds.** Gold for OpenStax sections and authored documents, with every item
labeled with the Tier 2 classes it belongs to. Items per class (the `summary.md` table;
`readablestem gold devset summary` prints it; Check counts are totals of the sealed part):

| Class | Item | Backlog | Target | OpenStax | Authored | Dev | Check |
|---|---|---|---|---|---|---|---|
| Determinants (`determinant`) | equation | T2-2 | 20 | 81 | 22 | 103 | 45 |
| Large display formulas (slides) (`display_large`) | equation | T1-14 | 20 | 0 | 49 | 49 | 0 |
| Inline stacked fractions (`inline_fraction`) | equation | T2-1 | 40 | 264 | 79 | 343 | 81 |
| Matrices (`matrix`) | equation | T2-2 | 20 | 50 | 23 | 73 | 12 |
| Multi-row equations (unbraced systems, worked steps) (`multirow_equations`) | equation | T2-2 | 20 | 149 | 13 | 162 | 44 |
| Numbered exercises with equations (`numbered_exercise_eq`) | equation | T1-5 | 40 | 295 | 54 | 349 | 98 |
| Piecewise functions with words (`piecewise_words`) | equation | T2-2 | 20 | 9 | 16 | 25 | 14 |
| Systems of equations with a brace (`system_braced`) | equation | T2-2 | 20 | 65 | 28 | 93 | 21 |
| Equations as pictures (`equation_image`) | equation | T2-3 | 20 | 0 | 37 | 37 | 38 |
| Charges on ions (`chem_charge`) | equation | T2-4 | 20 | 69 | 42 | 111 | 58 |
| Chemical equations (`chem_equation`) | equation | T2-4 | 20 | 91 | 57 | 148 | 65 |
| Chemical formulas (`chem_formula`) | equation | T2-4 | 20 | 133 | 78 | 211 | 109 |
| Nuclide notation (stacked prefix scripts) (`nuclide`) | equation | T2-5 | 20 | 59 | 39 | 98 | 36 |
| Chemical subscripts and charges in prose (`prose_chem_script`) | script run | T2-4 | 40 | 113 | 150 | 263 | 165 |
| Nuclide prefix scripts in prose (`prose_nuclide`) | script run | T2-5 | 20 | 24 | 55 | 79 | 57 |
| Other sub- and superscripts in running text (`prose_script_other`) | script run | T2-4 | 40 | 119 | 139 | 258 | 161 |
| Units with superscripts in prose (cm3, m/s2) (`prose_unit_power`) | script run | T2-4 | 40 | 40 | 106 | 146 | 102 |
| Code blocks (`code_block`) | block | - | 20 | 0 | 40 | 40 | 0 |
| Glossary and key terms (`glossary_entry`) | entry | - | 40 | 67 | 59 | 126 | 44 |
| Headings long enough to wrap (`heading_multiline`) | heading | T2-8 | 20 | 33 | 14 | 47 | 5 |
| Repeated heading labels (`heading_repeated_label`) | heading | T2-7 | 40 | 153 | 37 | 190 | 42 |
| Headings that are sentences (bold lines) (`heading_sentence`) | heading | T2-7 | 40 | 80 | 49 | 129 | 33 |
| Words hyphenated at a line end (`hyphen_break`) | line end | T1-9 | 40 | 0 | 198 | 198 | 32 |
| Data tables (`table_data`) | table | - | 20 | 15 | 8 | 23 | 6 |
| Layout tables (`table_layout`) | table | - | 10 | 20 | 7 | 27 | 11 |

An item is an equation (record with `classes`), a sub- or superscript run in a paragraph
(`script` records), a heading, a table, a code block, a glossary entry, or a word hyphenated
at a line end (`hyphen_break` records, authored documents only). "Target" is the least wanted
across the whole set (the math classes 20 to 40).

**Sources and licenses.**

| Part | Source | License | Toolchain |
|---|---|---|---|
| OpenStax sections | Algebra and Trigonometry, College Algebra, Elementary Algebra, Chemistry: Atoms First (retired first editions) | CC BY 4.0, attribution in `ATTRIBUTION.md` and in every record | Chromium print by `eval render` (the document, headings, equations and figures tasks print them as for any gold page) |
| Authored documents | written for this project (`data/dev-v2/authored/build_authored.py`) | MIT | LaTeX built by Tectonic 0.17, Word files made with python-docx and exported by LibreOffice 26.2, HTML printed by Chromium |

Every record carries `license_name`, `license_url` and its source URL. The books are CC BY in
both the archive and the OpenStax catalogue (`check_public_license`); retired first
editions are accepted by the decision of 2026-10-13
(`proof/DECISION-retired-editions-2026-10-13.md`). Figures are referenced by URL, not stored.

**Staying clear of the held-out set.** Three rules, all checked by code:

1. None of the 15 registered sections is used, and no section of a book that has one
   (College Physics, Chemistry, Precalculus, Introductory Statistics, Intermediate Algebra).
   The candidate books are Algebra and Trigonometry, College Algebra, Elementary Algebra,
   Prealgebra, Chemistry: Atoms First and Physics. Those share a text lineage with held-out
   books (Precalculus, Chemistry, College Physics, Intermediate Algebra), so:
2. Every chosen section is measured against the 15 registered sections' text: the share of
   its word 8-grams (visible text, MathML removed; the measure of
   `proof/selection/features.py`, a test checks the two agree) found in the held-out text
   must be below 0.05. The measure does remove siblings: 15 of the 458 numbered sections of
   the candidate books reach 0.05 or more (the highest value kept is 0.048), among them
   Chemistry: Atoms First 19.3 and 14.7 (1.0), Algebra and Trigonometry 7.2 (0.82) and
   Elementary Algebra 5.5 (0.65, a mixture-application section that repeats Intermediate
   Algebra 4.3). The chosen sections' values are in
   `selection.json` (highest: 0.031); `gold devset verify --overlap` recomputes
   them against the held-out folder's archive cache.
3. `gold devset verify` (and a test) fails if a dev file is from a held-out section or book.

The held-out sections' archive pages are read from `~/.cache/readablestem/heldout/openstax` only
to compute these numbers; none is stored in the repository or its caches.

**How the sections are chosen** (`gold/devset.py`, `gold devset select`, deterministic and
pinned to archive 20260604.144757): candidates are the numbered sections of the candidate
books with at least 300 words and overlap below 0.05, not used in earlier development. Each
candidate's items are classified (`gold/devset_classify.py`: MathML shape, the sup and sub
elements of the page, heading text, `dl`/`pre` blocks). A greedy rule takes the section with
the most still-needed items per printed page until the class targets in `selection.json` are
met, prints each winner first (Chromium, as `eval render` does) and drops one longer than
30 Letter pages, the most the pipeline accepts; sections that repeat a chosen section
(8-gram overlap above 0.2) are skipped. Key-terms pages of the chosen chapters supply the
glossary entries. The dev part is 17 sections and one key-terms page of OpenStax (233 Letter pages) and 10 authored documents (105 pages): 28 documents, 338 pages, `manifest.json` SHA-256 `df760b3f59cdebe6c7eda3d6c13663d7ae5535881503f0b12da92fc60ecdf9c6`. The check part is 5 OpenStax sections and 4 authored documents, 101 pages. No section is over the limit (the longest is 30 pages).

**Records.** OpenStax records are the four kinds `gold fetch` writes (equation, figure, table,
heading; ids and fields unchanged) with `classes` added, equations also with
`exercise_number` (the number printed in front of an equation that opens a numbered
exercise) and `appearance`. New kinds: `script` (a paragraph's sub- and superscript runs:
the text with `^{...}` and `_{...}` marks, each run's value, base and class), `code`,
`glossary` (term and definition), and for authored documents `hyphen_break` (left and right
fragments, the intended word, whether the hyphen belongs to it) and `exercise_text` (an
exercise typed as text in Word). Authored records have `source: authored`, the `pdf` that
the eval reads, `toolchain` and `variant`; their equations carry the LaTeX they were set from
and its MathML (`latex_to_mathml`), the pictured ones the PNG as well.
Only what has a scorer today is scored: equations (every class), headings and tables. The
gold for prose sub- and superscripts (T2-4, T2-5) and for words hyphenated at a line end
(T1-9), the code blocks and the glossary entries have scorers of their own (below).

**Two parts.**

- `dev` (`data/dev-v2/dev/`, `manifest.json` with every file's SHA-256 and the class counts)
  is for building. It is what `--set dev-v2` runs by default.
- `check` is small and sealed: `check.sealed.tar.gz`, whose SHA-256 is in `SEAL.json`
  (SHA-256 `09cf01cd0e8f3d0760801c8773a7792b1456d4be478a12b2be7975f35eccdc75`, 689,154 bytes, 927 records in 62 files). Its OpenStax sections are the greedy choice among the 15% of candidates
  whose SHA-256 of `salt:book/slug` falls below 0.15; its authored documents are fresh draws
  from the same generators (the same templates, different numbers, words and terms, so it
  checks plumbing and regressions more than new styles). It was written by the build script
  and not read while the set was built. `SEAL.json` holds counts and hashes and no item
  name. The tests compare hashes and section names (the dev part and the held-out
  sections must not overlap it) without printing anything. `--part check` verifies the
  archive against the seal, extracts it under `~/.cache/readablestem/dev-v2/`, keeps its
  render cache, archive cache and report outside the repository, refuses `--items`, and its
  report holds totals only. The seal is a hash and a rule of use, not secrecy: run it for
  the totals before a merge and do not open it.

**How inputs are rebuilt.** OpenStax sections as for any gold page (`eval/render.py`, page
XHTML from the `gold fetch` cache). Authored documents are the PDFs committed beside their
gold (`eval/devset_media.py`): `DevSetMedia.page_pdf` reads them and `equation_context`
returns the sentence stored with the equation. The PDFs are untagged. Tectonic runs with
`-Z deterministic-mode`; Word and LibreOffice output is rebuilt by the same script but
depends on the installed fonts and hyphenation dictionaries, so the committed PDFs, not a
rebuild, are the inputs.

```
uv run readablestem gold devset summary                  # items per class
uv run readablestem gold devset verify [--overlap]       # manifest, seal, held-out rules
uv run readablestem eval equations --set dev-v2 --self-check
uv run readablestem eval pipeline --task document --set dev-v2 --fake
uv run readablestem eval pipeline --task headings --set dev-v2 --part check --max-usd 2
uv run readablestem eval pipeline --task tables --set dev-v2 --fake
```

The set is committed whole. The command that built it (`gold devset build`) is in git at `bfe933e8`;
the authored part's builder is `data/dev-v2/authored/build_authored.py`.

`--set dev-v2` works on `eval pipeline` (equations, headings, figures, document and tables;
reports go to `.local/eval/dev-v2/` for dev, not to `data/eval/`), `eval equations`
(`--self-check`, dev only) and `eval render` (dev pages). `--fake` is allowed on both
parts: a fake run still prints the sections and runs the layout and heading code, with every
model call refused at zero cost (the cost lines of a fake run are simulated reservations,
not spend).

**Scorers for the classes without an equation or heading scorer** (`eval/prose_classes.py`,
backlog T2-4, T2-5, T2-16, T1-9). Four kinds of dev-v2 gold had no scorer: sub- and
superscript runs in prose (`prose_unit_power`, `prose_chem_script`, `prose_nuclide`,
`prose_script_other`), code blocks, glossary entries and words hyphenated at a line end.
They read the converted HTML of the document task (`DocumentResult.html`) and report
`metrics.prose_classes` there (a per-page `prose_classes` in `--items`; the key is absent
without such gold, so the committed reports are unchanged).

| Class | Results (the first is the right one) |
|---|---|
| script runs, per run class | `sub_sup` (a `<sub>`/`<sup>`) or `math` (a script in inline MathML), together `scripted` and `scripted_rate`; `flattened` (the letters around it are there, the script glued on as plain text: SO42-, cm3); `lost` |
| code blocks | `exact` (a `<pre>` holds it line for line with its indentation), `in_pre` (a `<pre>` with other lines or indentation), `text_only` (the lines are in the page outside a `<pre>`), `missing`; `extra_pre` counts `<pre>` blocks matching no gold block |
| glossary entries | `definition_list` (a `<dt>` with the term, a `<dd>` with the definition), `text_block` (term and definition in one paragraph or list item), `found_apart`, `missing` |
| hyphenated words | `joined` (whole in the output; a compound keeps its hyphen), `kept_hyphen` (still "inves-tigates", or a compound that lost its hyphen), `split_words`, `missing` |

A script run is found by the letters and digits around it (8 before, 4 after, taken from the
gold paragraph's own `^{..}`/`_{..}` text), so a multiplication sign or space does not
matter; a script is credited when an output script of the same kind and value stands at
that place, once each. Hyphenated words are judged by count per word, and a wrong form
anywhere in the page counts against the word, so an unbroken copy elsewhere cannot hide a
broken one. A "lost" script can also be a run inside text the pipeline turned into an
equation that the run could not transcribe (a `--fake` run has none), so read `lost` with
the equation results. **Plumbing run (2026-10-14, `--fake`, no model call).** All five tasks ran with `--fake` on both parts and
finished complete, without page errors: on dev equations 1,809 of 1,809, headings 28 of 28
pages, figures 28 of 28, tables 31 of 31 documents, document 28 of 28 pages (338 Letter pages;
0 static and 0 axe violations); on check equations 508, headings 10 pages, figures 11, tables 14
documents, document 10 pages (101 pages). `eval equations --set dev-v2 --self-check` scores
the 1,809 gold equations against themselves 1.0 with 0 errors. The fake client refuses every
model call, so the model tasks score zero by construction (equations: every one `failed`,
exact_lenient 0.000; document: matched_exact_lenient 0.000) and say nothing about quality. The two
tasks that run no model give a first look at how the layout step does here, on the dev part:
headings precision 0.890, recall 0.917, level accuracy 0.898 over 683 gold headings (28 pages);
tables, local mode, detection recall 0.774 and precision 0.911, TEDS 0.718 (31 documents,
53 gold data tables; 52 of 67 layout tables kept out); document, detection precision
0.647 and recall 0.825 (the unmatched predictions are mostly prose math and fragments).
These are layout-only figures from one run, not a baseline anyone has agreed to; the gold
manifest hashes are in the reports (`df760b3f59cd...` dev, `2cea9ea7f587...` check).

**`symbol_mismatch` on perfect transcriptions (T2-14, 2026-10-14, no model).** The review
found 97 `symbol_mismatch` flags on the held-out run, 40 of them on exactly-correct
equations (A16). With no model to spend, the same question can be asked of dev-v2 by
making the transcriber perfect: run the layout and the alignment of the `--fake` document
task (no proposals), pair each region with its gold equation, and apply
`text_layer_symbols_differ` to the region's text layer and the *gold* MathML. Any flag is
then a region error or a text-layer artefact, never a misreading. Of 1,494 aligned pairs
with a text layer, 458 (30.7%) are flagged. By class: inline fractions 196 of 269, numbered
exercises 227 of 319, braced systems 55 of 89, unbraced multi-row 84 of 152, matrices 24 of
63, determinants 25 of 86, nuclides 20 of 62, chemical formulas, charges and equations
23-27%, slide formulas 2 of 45, unclassified 25 of 591. By what differs: 253 text layers
are cut (the region holds fewer symbols than the equation: a stacked fraction or a script
left in its own region), 189 carry extra symbols (181 of the 458 begin with an exercise
number "NN. "; 173 of those pass once the number is removed: the fraction exercises the
T1-5 rule does not catch, because the rest of the row alone is not a display equation), and
16 are both. None is the check's own doing: gold printed alone by Chromium differs from its
own text layer in 2 of 1,809 cases (both are wide equations clipped by the page edge). So
the check is doing its job and the flags follow T1-5 (exercise numbers) and T2-1, T2-2 and
T2-4 (region cuts); nothing in `symbol_mismatch` is separable from them, and it is left as
it is. Re-measure after those land: the same run should fall towards the 4% of the
unclassified class. The new number and case checks (T2-10, T2-9) on the same data: 1 false
number flag in 1,748 gold equations whose letters agree with their own print (a flattened
fraction whose numerator and denominator digits glue to a different number) and 0 case
flags; on the aligned layout pairs 7 number flags and 0 case flags where the bags agree. On
synthetic errors made in the same gold (two adjacent digits of a number swapped, one
letter's case flipped, the text layer left alone) they find 457 of 481 swaps and 1,438 of
1,438 case flips, none of which `symbol_mismatch` could see by construction.

**What this set does not show.**

- It is a development set built to contain failures. Its rates are not estimates for
  course PDFs, and which classes are covered is a choice: chemistry and algebra dominate
  the OpenStax part (no section of the high-school Physics book was needed to reach the class
  targets within the page limit), and calculus, statistics and scanned pages are not in it.
- The classes are defined by structure (MathML shape, sup/sub markup, heading text), not by
  what a reader sees. An equation counted as "inline fraction" is a fraction in a line of
  MathML; whether the Chromium print stacks it as the held-out PDFs did is checked by the
  tasks, not by the label. The class lists are not exhaustive and one item can be in
  several classes.
- OpenStax gold is Chromium-printed, so layout failures that need TeX or Word output
  (equation numbers at the margin, glyphs built from pieces, Word superscript runs) come
  from the authored documents, which are small and written by the project: they test the
  classes by construction, with the same hand that wrote the code.
- Piecewise functions with words are few in the OpenStax part (9 of 30 wanted;
  the one section that holds them is 43 pages, over the page limit); the authored
  documents supply the rest. In the sealed part the nuclide and piecewise items are all from
  authored documents, and it has no large display formula and no code block (dev has 49 and 40,
  all authored).
- The check part is a regression screen, not a held-out set: its authored documents are
  draws from templates the dev part was built from, and its sections come from the same
  books.
- Gold for the prose sub- and superscripts is the page's own markup. An OpenStax paragraph
  that writes a unit with a plain digit (`cm3`) is not in it.

## Model cost (2026-10-14; T3-22, T3-23, T3-24, T3-29, T2-19, T3-21)

Six cost levers for the Claude path, each a setting, each measured against one shared
baseline on the development sets only (nothing here was run on the held-out set or the sealed
check part). Baseline: `claude-opus-5-5` main at effort medium, `claude-haiku-5-5` cheap at low,
the code and prompts of this branch before the settings (pipeline 0.4.0). Every arm changed one
thing. A model answer was asked once and kept (`--answers`, above), so an arm paid only for
requests the baseline had not asked; the runs were made as Message Batches (T3-21), at half
price. Costs below are at list price, with the instructions read from the prompt cache
(batch and live runs differ in whether a call found the cache warm, which depends on what ran
before it; the "as billed" cost of two arms is not comparable, the cache-warm one is). The
sets: the original development set (30 equations, 13 figures, 43 PDF pages in the document
task), and the dev part of dev-v2 (302 equations, every 6th; 91 of them every 20th; 14 figures,
every 2nd). Spend: about $2.0 of the $6 cap (billed), of which the baseline about $0.75, the
effort arm $0.37, the Sonnet arm $0.39, the other arms under $0.05 each (they reused the
baseline's requests), and the live cache and judge checks about $0.45.

**Headings do not move.** The headings task calls no model, so none of these settings changes
it: original set precision 0.877, recall 1.000, F1 0.934, level accuracy 0.992; dev-v2 dev
precision 0.892, recall 0.917, F1 0.904, level accuracy 0.898 (all arms).

Equations, `exact_lenient` / decisions asked of a person / cost per equation (n in brackets).
"Silent" is a wrong equation (scorer gaps left out) that no one is asked about.

| Arm | Original (30) | dev-v2 dev (302) | silent, dev-v2 | Document task, per PDF page (43 pages) |
|---|---|---|---|---|
| Baseline | 0.767 / 1 / $0.00207 | 0.533 / 21 / $0.00163 | 128 | $0.00430; equations 0.767; 10 decisions |
| Effort low for equations and figures (T3-22) | 0.767 / 0 / $0.00207 | (91) 0.527 / 5 / $0.00187 vs baseline 0.527 / 7 / $0.00189 | (91) 39 vs 37 | $0.00429 |
| Haiku first for display equations (T3-29) | 0.767 / 1 / $0.00050 | 0.520 / 12 / $0.00055 | 135 | $0.00313 (-27%); equations 0.767; 10 decisions |
| Context only on escalation (T3-23) | 0.733 / 1 / $0.00206 | (91) 0.538 / 7 / $0.00191 vs 0.527 / 7 / $0.00189 | (91) 36 vs 37 | not run |
| Sonnet 5.5 as main model (T2-19), bar 0.85 | 0.767 / 8 / $0.00116 | 0.546 / 39 / $0.00090 | 113 | $0.00236 (-45%); equations 0.767; 28 decisions |
| Sonnet 5.5 with a bar of 0.80 for it | 0.767 / 0 / $0.00116 | 0.546 / 12 / $0.00090 | 129 | $0.00236; 12 decisions |
| Figure crops at most 768 px (T3-24) | not run (see below) | not run | | $0.00369 (-14%); equations 0.767; 10 decisions |
| Notice in the system block (T3-23) | 10 sampled: same answers | | | about $0.00405 (-5.6%, computed) |

Figures, judge pass rate / mean judge score / accepted without review / cost per figure:

| Arm | Original (13) | dev-v2 dev (14) |
|---|---|---|
| Baseline | 1.00 / 4.77 / 13 / $0.00352 | 1.00 / 4.50 / 11 / $0.00482 |
| Effort low | 1.00 / 4.77 / 12 / $0.00350 | 1.00 / 4.50 / 13 / $0.00484 |
| Figure crops at 768 px | identical to baseline (all images are smaller than 768 px) | not run |
| Sonnet 5.5 as main model | 1.00 / 4.54 / 6 / $0.00194 | 0.83 / 4.17 / 8 / $0.00258 |
| Notice in the system block (13, live) | 1.00 / 4.77 vs 4.69 / 12 vs 13 / -6.3% | not run |

What each result says:

- **T3-22, lower effort: no saving, leave it off.** The models think very little on these
  crops (an equation answer is about 80 output tokens at medium as at low), so effort does not
  move the bill: 0.0% on the original set, 1% on dev-v2, 0.2% per page. Answers are the same.
  The setting stays (`ANTHROPIC_EFFORT_EQUATION`, `_FIGURE`), unset.
- **T3-23, notice in the system block: kept, on by default.** The fixed notice (61 tokens) is
  cached with the instructions instead of being billed as input in every request. Live, in order
  and with the cache warm: an Opus equation call $0.00239 to $0.00216 (-9.6%), a 13-figure run
  $0.0456 to $0.0427 (-6.3%), cache-read share of a call 87% to 90%, and the same answers (10
  equations: the same correct and wrong ones; 8 of 10 the same LaTeX, as many as two live runs of
  the baseline give; figures judged 13 of 13 either way). The first call of a new prefix writes
  the cache (3,922 tokens at 1.25x); it did so in the baseline too, earlier. Turn off with
  `ANTHROPIC_NOTICE_IN_SYSTEM=false`. The second part, **context only on escalation**, saved
  nothing (a cheap call without the sentence is 100 tokens shorter, and one more equation in
  dev-v2 was re-read), and on the original set one equation of 30 got worse: off.
- **T3-24, figure crops at 768 px: off, needs a test the sets cannot give.** The gold figures
  are OpenStax web images of at most 500 px, so on the figures task the setting changes nothing
  (the requests are the baseline's). In the document task the crops are 200 dpi renders of the
  page: a page costs 14% less, the 13 captioned ones all pass the figure judge
  (mean score 4.77 to 4.69, one figure one point lower), and the status and confidence of every
  figure are the same. No dense chart or slide is in the sets, which is where a smaller picture
  loses text, so it stays off until such a figure is tested; 1,024 is the safer first value.
- **T3-29, Haiku first for display equations: off.** Cost per equation falls 66-76% and per
  page 27%, and accuracy is the same within noise (paired on dev-v2: 4 equations worse, none
  better, of 302; original set identical). What it loses is the review signal: the cheap model
  is confident more often than the main model, so fewer answers fall under the accept bar (12
  decisions against 21) and 7 more wrong equations are not asked about (135 against 128 of 302).
  The main model re-reads what the cheap one is unsure of, but not what it is wrongly sure of.
  It becomes a good trade when a bar for the cheap model's display answers is calibrated.
- **T2-19, Sonnet 5.5 as main model, dev sets only: cheaper and as accurate, but not at the
  common bar, and weaker on figures.** Equations are as accurate (0.546 against 0.533 on dev-v2:
  4 better, none worse), 45% cheaper, and per page $0.00430 to $0.00236. Its confidences sit
  lower (many at 0.80-0.82 where Opus says 0.88-0.95; high or low, they do not separate right
  from wrong in either model), so at the 0.85 bar it asks for 39 decisions instead of 21 on
  dev-v2, 28 instead of 10 on the document task, and 5 of 16 figures need review. With
  `ACCEPT_CONFIDENCE_BY_MODEL='{"claude-sonnet-5-5": 0.80}'` the load is the baseline's or less
  (12 of 302, 12 of 43 pages) and the wrong equations nobody is asked about are 129 against 128.
  Figures are the cost: judge pass 0.83 against 1.00 on dev-v2 and mean score 4.17 against 4.50
  (4.54 against 4.77 on the original set), on 14 and 13 figures, so one or two figures. The page
  crops in the document task passed the judge 13 of 13. So: 0.80 is evidence from three small
  development sets and calibrates nothing; no default changed. The setting
  (`accept_confidence_by_model`) is in and empty, and the main model is the existing
  `ANTHROPIC_MAIN_MODEL`. Not run on any held-out set.
- **T3-21, batches.** The same requests as a live call (`batch_params`), less the refusal
  fallback. Batch against live on the same 10 equations: 8 of 10 the same LaTeX and the same
  correctness for all 10 (two live runs differ as much). A staged run takes several stages of minutes each and half the price; one stage took 45
  minutes when the queue was long. A dropped
  connection while polling lost the results of one batch (about $0.05) before the runner
  retried such calls; it does now.

Sample sizes: 30 equations is 3.3 points per equation, and the 13 and 14 figures are at the
judge's ceiling (1.00), so figure quality moves only when the judge fails one, which makes the
figure comparison weak on both sets. The dev-v2 equation set was chosen to hold failures (its
exact rate is 0.53), so its rates are not course PDFs' rates.

## The test corpus

The workflow tests and the layout evals read one set of files, listed in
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
uv run pytest tests/workflows/test_corpus_manifest.py      # add -m "slow or network" for the rest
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
uv run python scripts/corpus_refresh.py --from OLD.jsonl       # move an older recording to today's keys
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
| bound | the upload request and the job together take no more than the case's time (30 s for a job, 10 s for a refusal), and no process holds more than 600 MB |
| next | the second person's file is converted, from the recording alone, no later than the hostile job's bound plus 15 s |
| planted | a string the builder planted where it could run (a script, a link that runs its target, an open action) is in no page or download and no log line; planted markup is only ever text; no page or download has a handler attribute or a link that runs its target |

The queue is run by a worker in a process of its own, stopped after twice the bound, so a
file that hangs the worker or ends it fails its case and not the run. A LaTeX source runs
once under bubblewrap and once under Landlock, where the machine can start each.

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
- **One slice of waiting.** With one worker the second person waits for the whole hostile
  job. When the queue has slots the `next` check becomes one page slice.

## Reading order (`eval/order.py`)

`src/readablestem/eval/order.py` scores what a listener hears on a page against the gold
blocks of "The test corpus". It takes the output as a list of elements in reading order,
made from a layout dump, from a conversion's element list or from the student HTML, and
never looks at boxes, so the layout step, the finished HTML and any other reader are scored
the same way. Its counts per page:

| Count | Meaning |
|---|---|
| found | at least half of a gold block's words are on the page |
| moved | a block not found on the page, whose words are whole in the paragraph the page next to it keeps across the break (the page's first block and the last eight text elements of the page before, or its last block and the first eight of the page after; three up to version 6; from version 7 the block must end the element before or start the element after) |
| lost | a block neither found nor moved. From version 7 it fails the page (`why` `lost`) and is not scored in the tests below |
| flow | the block's word 4-grams that appear unbroken in the page's word stream |
| broken | a block of 6 or more words with other text inside it, or under 80% of its 4-grams kept (found blocks only, from version 7) |
| neighbors in order | consecutive gold blocks whose places in the stream are in gold order |
| cross-join | an element holding text of two gold blocks that are not neighbors |
| leaked | text that must not be read (a running header, a page number) that is in the output |
| clean page | no broken block, every neighboring pair in order, no cross-join, half the blocks found (from version 7 a lost block does not fail `clean`, it fails `right`, so "clean pages" count differently from version 6) |
| right page | clean, and no margin stamp read inside text, no index entries joined, numbered blanks in order, and (version 7) no lost block |
| stray | a text element none of whose words any gold block accounts for |
| furniture | a stray element that is the page's furniture: the words of a block that must not be read, or of a line printed in the page's margins (a running head, a page number, a stamp) |
| cut | an unbroken block of 6 or more words heard in two or more elements |
| merged | neighboring gold blocks heard in one element; `heading merged` is the part where one of the two is a heading |
| caption wrong | a caption heard with, or nearest to, another picture or table than its own |
| faultless page | a right page with none of the five |
| why | the conditions of a right page that failed, by name: `found_under_half`, `broken`, `order`, `xjoin`, `stamp_in_text`, `entries_joined`, `numbers_out_of_order`, and from version 7 `lost` |
| levels | the gold headings that carry a source level, and `levels_ok`, those read as a heading (`h1` to `h6`) at the document's usual level against the source's; the student page only |

The module text gives the exact rules. A paragraph that layout joins across a page break
(the right reading) is kept in the output on the page where it starts, so the gold block of
its second part is not on its own page. It is `moved`, not `lost`: the paragraph is whole and
read once, and a page only loses a block that is on no page next to it. `moved` does not
change `found`, `clean` or `right`, so a page's right is the same with it or without. A "clean page" is strict: one cut sentence or one
swapped pair fails the page. A right page can still read a running head aloud, cut a
paragraph in two, run two list items together or put a caption on the wrong picture, which
is what the last six rows count, so pages right is never reported alone. Two kinds of gold
are judged differently where they must be. Gold built from a source does not hold every
word of the page (a table's cells, a formula's line), so there a faultless page is one with
no furniture read, in place of no stray text. Gold labeled by hand may hold two paragraphs
in one block, so there only a cut inside a sentence is counted, and a block that ends inside
a sentence is not merged with the one after it.

None of the counts sees a formula missing from a sentence or from a line of its own. The
gold marks the tokens of a block that are not source words, but such a token is also a
drawing's label or another column's word on the same line, so it does not say where a
formula stands. The equations eval counts that.

**How the student page is heard.** `elements_from_html` reads the page as a screen reader
does, cut at the page markers: a block element is one element, a formula's letters and
digits stand side by side as the page prints them ("CH3", not "C H 3"), and the picture of
an equation that was not converted is heard as the PDF's own text of it, which is its alt
text. Text hidden from a voice is not heard. The writer's own words (a note that an equation
was not converted, a label, the title it puts above a document that has no first-level
heading) are not counted as text of any page. In a conversion's element list
(`elements_from_result`) a table is heard as the grid that is written, row by row, and not
as the words the file has in its region.

The scorer is the research scorer (version 4) moved into the package. Before it was
committed it was run next to the research script on every stored output of the layout
studies: 26 runs, 2,133 page rows, every count and every listed fault identical. On the
layout output of the main branch as stored on 2026-11-10, both give 59 clean pages of 78
(30 of 41 on public files, 29 of 37 on files made here) and 6 of 13 on the edge files.
Those numbers describe that stored output, read from a layout dump; they were not measured
under the production profile and are not the registered baseline, which `eval order`
records (below). Version 5 added the five further counts and `faultless`; for the same
elements its other counts are those of version 4. Version 6 (wave 10) added `moved` (and `lost`
now leaves the moved blocks out), a `why` list on every page, and the heading levels; it
changes none of the counts that decide `clean`, `right` and `faultless`. Order records made
before version 6 were scored without these counts: their `lost` includes the blocks version 6
calls moved, they have no `why` for a page they call right, and the bar (`--against`) does
not compare them with a version 6 record, so a development or corpus record is re-made when
the version is raised. The first scorer (version 2) was not
moved: its element-level counts are still reported by this one (`pairs`, `stitched`,
`split`, `lost`).

Version 7 (wave 11) stops scoring blocks the scorer did not find. In version 6 a block that
was `moved` or `lost` was still placed in the page's word stream and tested there, so a
paragraph the page before keeps, or a block whose words stand elsewhere on the page, failed
the page for `order`, `broken` or `xjoin`, faults of text that is not on the page to be read
in order. Version 7 leaves such a block out of those tests and gives a lost block its own
reason, so a page that really loses text is still not right, and says so. The changes, with
what each does to the counts that decide `clean`, `right` and `faultless`:

- **`moved` and `lost` blocks are not scored in the stream stage** (`broken`, `opairs`,
  `xjoin`, `ejoin`). Changes `broken`, `order` (neighbors in order) and `xjoin`, so `clean`.
- **A lost block fails the page: `why` `lost`.** Changes `right` (and so `faultless`): a page
  that version 6 called right with a block missing is not right. A lost block no longer fails
  `clean` (it is not scored there), so the "clean pages" column of a version 7 record is not
  comparable with version 6's; `right` is.
- **Matching** (changes `found`, `moved`, `lost`; so `clean` and `right`). A block is looked
  for by its words as version 6 reads them and by a second reading, and is found if either
  finds it, so no block version 6 found is lost. Only a block that holds a formula has a
  second reading: the formulas' glyph tokens masked as one word and a line to write on left
  out (a 3-gram holding a mask is not matched, and the reading is made only when the block
  has four or more words and a 3-gram without a mask). The output's bold and double-struck
  digits are read as the digits they are (NFKC), so a value printed in bold math digits is
  found. The edge of the neighboring page searched for `moved` is the last (first) eight text
  elements, not three, because a title page's notes follow the paragraph it continues. From
  version 7 the block must end the element on the page before (its last three words, give or
  take two words: a word cut at a line end, a citation) or start the element on the page
  after, since a paragraph read inside another is not the paragraph that runs across, and the
  neighboring page's own text must not go on after it: when the later elements of the page
  before (the earlier ones on the page after), taken together, hold half the 3-grams of one
  of that page's flowing blocks, the paragraph was read in the middle of that page and the
  block is `lost`. A footnote, a note or an address can follow. This needs the neighboring
  page's gold: on a side where the neighboring page has no gold page (gold is sampled), the
  edge stays the last (first) three elements of version 6, and only that edge holds there, so
  up to two paragraphs of that page may still stand after (before) a moved block. A bug of version 6 is fixed: once any block was
  found, the page's first flowing block was no longer the one that can be `moved`, so a
  paragraph kept by the page before was `lost`; and every reading is tried for `found` before
  `moved` is.
- **`broken` for a block with a formula**: a formula is one mask in the gold and as many words
  in the output, so its stretch of the stream is longer than the block's mask count. The words
  between two of its word pairs that stand once on the page are counted. Where a mask lies
  between the pairs, a gap is allowed as long as the formula is heard, plus two words (each
  formula's own glyph words in the gold's text); a longer gap counts, less the formula's own
  words, so a line of text read inside the block, or right before or after its formula
  (another column's line), cuts it. Still not seen: an insertion of a few words right next
  to a formula (up to about seven, beside a formula of three glyph words), which stays under
  the threshold of a cut block. A formula read in many more words than its glyphs (twelve
  words for three) counts as `broken` with nothing inserted. Changes `broken`.
- **`entries_joined` counts an element holding two units only where the scorer placed both
  with confidence.** An index or glossary entry is placed with confidence when it is three
  words or fewer and found once in the page's words and once in the gold, or found in several
  places of which exactly one starts an element (an index entry starts its line), or longer
  and has a 4-gram that stands once in the page and in the gold. An element that holds an
  entry whose place a repeated word decides ("foci:", "vertices:", a short term that is also
  a sentence's word) is not counted as a join. Two entries are twins (the same place) only
  when their whole text matches, a number included: "mass 3" and "mass 7" are two entries, and
  where the entries with the same words stand in several places, an entry is placed where its
  whole text, number included, stands once in the page's words ("mass 7" in "mass 7 matter
  9"). Changes `entries_joined`, so `right`.

Matching rules tried and not kept, because each changes the blocks of fewer than three
documents of `layout-dev-1` and the corpus, and a loose one finds text that is not there:
dropping a leading section or list number (2 documents) and a trailing number (1: "Example 7"
is not a page number), reading a masked block with its masks left out (2 documents, both a
gold that masks a heading's section number "1." or a heading word, which is the gold's fault
and not a matching gap; a third document had a real formula), a second reading of a block
with no formula (no document) and counting a line to write on as found (2 corpus documents).
They were in the first version 7 and were dropped after review.

Three rules that touch fewer than three documents stay, because none of them makes a page
with a fault right: each finds text, or joins, that are there. Reading the output's bold
digits as digits (NFKC, which the word stream already applied) finds one block of one
document (`os_organic_chemistry`, page 20) and changes no page's `right`. Placing an index
entry where the one copy that starts an element stands changes one document (`sm_index_a`,
page 1: `entries_joined` 2 to 3), and counts more joins, not fewer. The two words that may
stand between a moved block and the end of its element (`CUT_SLACK`) change two documents
(`ax_cscv_240306361` and `ax_qbionc_240306496`, page 3 of each), both a real paragraph end
("over-fitting" cut at a line end, a citation). The matching rules that change four documents
are the masked second reading's, and in each the block's words are on the page.

The checks added to version 7 after the second and third reviews (the neighboring page's text
after a moved block, the length allowed across a formula, an entry placed by its whole text,
the merge into the page before) change no page of `layout-dev-1` or the corpus. They tighten
the scorer and close holes found with built cases, so the reason given above for leaving
rules out does not apply to them.

The counts of `furniture`, `stray`, `cut`, `merged` and `caption wrong` (what decides
`faultless` beyond `right`) are those of version 6, with one addition: a page counts a merge
when the paragraph its next page keeps was read at the end of it (the next page's block is
`moved`), in the element that holds this page's last block, which ends a sentence, with none
of this page's own text after it. It changes no page of `layout-dev-1` or the corpus.

**Version 7 stays computable for one release.** The 0.5.26 release bars were registered under
version 7 (`layout-heldout-1`). A record of `eval order` holds both: its `scorer` and figures
are version 8's, and under `bar` (`order.BAR_VERSION`, 7) are the same run's figures scored by
version 7, in the same shape (sources, groups, pages; a held-out set keeps totals and no page,
for both). `render` prints version 7's totals beside version 8's, and the bar (`--against`)
compares the figures of the version the earlier record was scored by: against a version 7
record it reads this record's `bar`. A record scored by any other version cannot be compared
and exits 2. No flag is needed; each document is scored twice from one conversion
(`measure.order_of(..., bar=True)`). Raise `BAR_VERSION` and drop the second scoring once no
registered bar is at version 7. The quality ledger holds an order row to its bar by the bar's
own version: `data/eval/ledger-bars.json` records the scorer a bar was registered under (7 for
`pages.not_right`, `pages.documents_right` and `pages.furniture` since 0.5.26, 6 before), the
row reads the record's figures of that version (`metrics` or `metrics.bar`). A held-out record
with none is refused (exit 2), so a change of scorer alone cannot meet a release bar; any other
record with none is left out of the row. `--replace-bar` and `--register-bars` write a bar under
`VERSION`, and a row holds one bar for each held-out set: the three bars of `layout-heldout-1`
are at version 7 and stay there until they are written again from a held-out run under version 8
at the next release ("The quality ledger"). The committed records (`data/eval/order-*.json`) are
version 7's, with version 6 under `bar`; the next release makes them again. Version 6 is still
reachable with `scorer=6` and is no longer written beside the current one.

**Version 8 (wave 13) hears the student page as a browser shows it.** The scorer joined the
text nodes of a block with a space, so inline markup split a word (`LiR<sub>2</sub>Cu` was
heard "LiR 2 Cu" and did not match its gold block), and heard a definition list's term and its
description as two elements, where the gold holds them as one block. Version 8 joins the nodes
with no space (a line break, a cell, a block or any tag outside a line of text stands between two
words, and the padding the formula and picture paths add on purpose stays), and hears a
`<dd>` with the `<dt>` before it. Nothing else of the scoring changes. The elements are
unchanged. On `layout-dev-1` (60 documents, 267 gold pages, 4,460 gold blocks; 933 page orders
replayed from the recording, 0 missed, $0), in the page a student is given:

| | version 7 | version 8 |
|---|---|---|
| pages right | 217 | 226 |
| faultless | 166 | 173 |
| documents with every gold page right | 35 of 60 | 36 |
| blocks lost | 49 | 41 |
| blocks cut (places; pages) | 128; 35 | 51; 29 |
| `broken` blocks | 21 | 17 |
| blocks run together (pages) | 31 | 31 |

Nine pages become right, seven more are faultless, none is made wrong. Of the 49 blocks lost by
version 7, 8 are heard whole by version 8 (5 split by a `<sub>` or `<sup>`, 1 by a `<span>` that
stacks them, 2 glossary entries heard as a term and a description) and 41 are not on the page
(the labels of figures and the index entries of `sm_index_b` among them). In the glossaries,
81 of 85 terms have the term and the description in one gold block, none in two. The cut places
fall by 77 because a glossary entry is no longer heard as two elements.

**Why a page is not right, and heading levels (version 6).** A page's record in the order
file keeps `found`, `lost`, `moved`, `broken`, `xjoin`, `pairs` and `pairs_ok` (neighboring
blocks and those in gold order), and for a page that is not right, `why`. The reasons are
the conditions of `right` that failed, so every page that is not right has at least one.
Heading levels are scored against the level the source gives a heading in the gold: the
depth of its LaTeXML title (`h1` for the document, `h2` for a section, and so on) or its
OpenStax `h1` to `h6`. Headings the source does not give a level (an abstract, a theorem's
or proof's title, a run-in paragraph title, an index group label) and a block that only
carries a title's note carry none. The page counts the headings that have a level
(`levels`) and those read as a heading at the document's usual difference from the source
(`levels_ok`): a document whose headings are all one level lower than the source's is not
wrong, a heading off that is. The difference is the most common one over the document's
gold pages, read from the same output, so a reader that gets most headings wrong still
scores its most common level right. Only the student page has levels; the pipeline's
elements hold none. Gold made before levels existed scores as before, with no level counts.
Self-made files have none: the unit list that was written next to each file is not kept.

### Gold built from sources (`gold/layout_gold.py`)

Hand labeling cannot supply held-out pages in number: the 78 hand-labeled pages of the
corpus have all been used to build readers. So reading-order gold is also built from a
document's source, with no model. The source gives the units (headings, paragraphs, list
items, captions, footnotes) in order: the HTML LaTeXML makes from a paper's LaTeX, the
archive XHTML of an OpenStax section, or the unit list written next to a file made here.
Every text line of a PDF page is matched to the unit that holds its words. A gold block is
the run of lines of one unit in one column of one page, so a paragraph cut by a page or a
column is two blocks, and a cut anywhere else is a reader's error. The caption of a float is
marked `float` (whole and unjoined is scored, its place is not), a footnote goes to the end
of its page, and a token that is not a word of the source (the glyphs of an inline formula)
is masked for the scorer.

Pages are chosen by rules that look only at the gold's own coverage, fixed before any
reader was scored: a paper gives pages 1 to 3 and two from its middle; a textbook gives the
first three well-covered pages of two section groups, four chapter-end pages and one index
page; a page needs three blocks whose order is scored, and a paper's page needs the source to
account for 0.75 of its prose lines.

A set is a folder outside the repository (`files/<id>.pdf` and `gold/<id>.json`, by default
under `~/.cache/readablestem/layout-gold/<set>/`). The repository keeps the set's registry,
`data/gold/layout/<set>.json`: ids, sources, counts and SHA-256 hashes, and no text.

```bash
uv run readablestem gold layout verify --set layout-dev-1
```

The commands that drew, registered and sampled the sets (`draw-papers`, `draw-books`, `draw-course`,
`register`, `sample`, `agreement`) did their work and were removed; they are in git at `bfe933e8`.

| Set | Documents | Pages | Blocks | Use |
|---|---|---|---|---|
| `layout-dev-1` | 28 arXiv papers, 10 OpenStax books, 22 files made here | 267 | 4,460 | development |
| `layout-heldout-1` | 28 arXiv papers, 8 OpenStax books, 15 course handouts | 256 | 3,811 | held-out |
| `layout-heldout-2` | 28 arXiv papers, 2 OpenStax books, 15 course handouts | 176 | 2,139 | held-out |

`layout-dev-1` was built in the second measuring round of November 2026 by research scripts,
and `layout_gold.py` rebuilt all of it value for value from the kept sources. Half of it
was scored once as a sealed half and its failing pages were then used as cases, so all of it
is development now.

The layout gold cannot see a formula that is missing from the text layer, but the PDF can, and
`eval order` now counts with both. The gold's text is the text layer, so a sentence whose
formula was printed as outlines is "right" with "Solve ." as its gold text. The gold does hold
where each block stands, and the PDF holds the marks, so the formulas of a gold block are the
groups of outlined marks that stand on the rows of its lines where its own text leaves a gap
(`eval/formula_presence.py`, nothing of the layout step in it); the student page's block is the
elements that hold a quarter of the block's words, and its formulas are the math they hold
in the line (MathML, an equation not converted, any inline picture that says an equation). Per
page and set (`formulas` in the metrics): formulas in gold, gold blocks with formulas, and of
those blocks how many have all, some and none of their formulas in the student block
(`fblocks_all`, `fblocks_some`, `fblocks_none`), pages with a formula missing, the masks of the
block's text (`masked`, reported, not judged) and `out_hole` per page (an element of the student
page that matches no gold block, where a formula placed outside its block shows up). It is a
count of presence: it does not say the formula was read right. Only the 10 textbooks of
`layout-dev-1` have formulas drawn this way (53 pages, 512 formulas in 240 blocks); the papers
and the self-made files have none. Answers replayed or rules' order only, at $0, on the 267
pages:

| Textbooks of `layout-dev-1` | Blocks with all | some | none | Pages with a formula missing (of 53) | `out_hole`, replay / rules |
|---|---|---|---|---|---|
| Before wave 13 task 7 (`96811212`) | 44 | 14 | 182 | 47 | 179 / 121 |
| After task 7 (`d013436b`) | 190 | 16 | 34 | 22 | 106 / 86 |
| After the stretch definition | 214 | 8 | 18 | 13 | 82 / 74 |

With the rules' order the three commits have 38, 190 and 214 blocks with all their formulas. Pages
right with the rules' order stay at 210, 209 and 209 and faultless go 106, 106, 109. With answers
replayed, the pages with a recorded answer that still matches fall from 187 to 165 after the
stretch change (its page listing differs on 99 of the 947 pages of the 60 documents), so the
rules' run is the like-for-like one; no answer was recorded. Before wave 13, 474 clusters of
outlined glyphs (1,705 glyphs) in 55 pages were dropped from a line of text with no trace and no
gold page showed it. What no gold covers (a diagram's labels, a mark in a figure) is not measured
by the order scorer.

`layout-heldout-1` was drawn on November 11, 2026 from documents that are in no other set,
by three commands that fetched, built and chose with no model and no person in the loop:

- `draw-papers` walked a pool of openly licensed arXiv papers in an order the seed fixed,
  took four per class family (article, revtex, AMS, IEEE, conference, journal,
  other), downloaded the source, and ran LaTeXML and the PDF build in the repository's
  sandbox (`gold/safe_tex.py`): a downloaded source is a stranger's program. 28 papers were
  taken and 123 passed over, by rule: their family was full, the source did not build, or no
  page met the coverage rule.
- `draw-books` walked the CC BY OpenStax books that are in no other set (8 taken, 6 passed
  over), and `draw-course` walked handouts and notes written in LaTeX in public repositories
  under MIT or CC BY-SA licenses (15 taken, 49 passed over).
- The seed is `layout-heldout-1-2026-11-11`. The registry lists every document taken, with
  its source and license, and names every one passed over.

The rebuilt fetch path was compared with the research set on the papers both can build: 91
of 110 pages and 1,045 of 1,070 blocks are identical. The papers of `layout-dev-1` took
their HTML from ar5iv, which runs another LaTeXML version; the differences are blocks that
version cuts differently.

`layout-heldout-2` was drawn on November 28, 2026 by the same three commands (`register --side
held-out` last) with the seed `layout-heldout-2-2026-11-29`, from documents that are in no other
set. It was made because `layout-heldout-1` had been scored at seven versions, once after a
rule was built in knowledge of its totals (O-473). Papers: 28 taken and 232 passed over (200
because their family was full, 17 whose source is a PDF, 3 that LaTeXML timed out on, 3 with
too few gold pages, 3 outside 6 to 120 pages, 2 that LaTeXML failed on, 2 with no main file, 2
that arXiv no longer serves), 127 pages and 1,323 blocks; the walk stopped at its 200-visit
limit with 27, and a second call with `--visits 500` went on from the record to the 28th.
Books: only 2 are left (129 on the publisher's list, 21 under CC BY in English with a PDF
and not a development book, 2 in no earlier layout set), both taken, 20 pages and 465 blocks.
Course handouts: 15 taken and 50 repositories passed over (tries that did not compile, had no
LaTeX document, gave fewer than 3 gold pages, were over 200 pages or failed in LaTeXML), 29
pages and 351 blocks. 45 documents, 176 pages and 2,139 blocks in all. The registry
(`data/gold/layout/layout-heldout-2.json`) is committed as the first set's was; the files stay
in the cache folder. No page, gold block or picture of the set was opened or printed, and no
reader or `eval order` was run on it. The commands left out the papers of every registered set
already; `draw-books` and `draw-course` did not read the layout registries, so a first-set
book or repository could have been drawn again, and they do now (`registered_sources`).

No page of the held-out set was opened while it was built, and none is while the reader is
worked on: `eval bar` reads its scores, and a failing page is not looked at. What it still
lacks, and what a reading-order bar met on it therefore does not cover yet:

- Word-made documents (at least 20 pages) and hand-labeled pages (at least 20): neither
  source can be built by a rule, so both wait for a person.
- The hand check: `sample` and `agreement` on 1 page in 10 of each kind, by someone other
  than whoever changes the reader. Until it is done, a kind's gold is unchecked.
- Three of the eight books are not science or mathematics (government, psychology,
  economics): the walk takes books in seeded order and does not choose by subject. Their
  pages count as textbook layout, not as mathematics.

### `eval order`

Whether each gold page is read in the order it was written, and what else is wrong on a page
that is.

```bash
uv run readablestem eval order --out data/eval/order-corpus.json
uv run readablestem eval order --out order.json --against data/eval/order-corpus.json
uv run readablestem eval order --set layout-dev-1 --out data/eval/order-layout-dev-1.json
```

**On the corpus** the command is made from the measured replay of the next section: every
corpus file with gold is converted as the worker converts a job, under the production
profile, with the recorded answers in place of the provider. It spends nothing. Two things
are scored against the same gold:

- the **student page**: the HTML a student is given, read as a listener hears it. This is
  the product, and the headline is of it;
- the **element list**: what the pipeline holds before any file is written. Where the two
  differ, writing the page changed what is heard.

The groups are the manifest's (`labels.group`): `real` pages of published documents,
labeled by hand; `self-made` pages built from a source that carries each block's role;
`edge` pages generated to hold one hard case each. A figure "of 78" is of the real and the
self-made pages together. A file whose recording does not hold every answer its conversion
asks for is reported apart and left out of every total: an element whose answer is missing
fails, which is the recording's doing and not the reader's.

**The bar.** With `--against`, no page that was right in the earlier record is not right
now; a page that became right is named too. Two records are compared only when they are of
the same documents and were scored by the same version of the scorer, and every page scored
then must be scored now. Exit code 0: the bar is met, or none was asked; 1: a page was made
wrong; 2: the two records cannot be compared, or nothing could be measured. The record
keeps counts per page and no word of any document.

**The record now kept** (`data/eval/order-corpus.json`, made 2026-11-27 at pipeline 0.5.24,
production profile `4e6db211ccc1`, scorer version 6, the model's page order on with its
recorded answers): 34 documents and 62 gold pages, with 29 pages set apart. The student page; a count is given as its pages and, in
brackets, its places.

| | Pages | Right | Faultless | Furniture read | Stray | Cut | Merged | Heading merged | Caption wrong | Broken blocks | Cross-joins |
|---|---|---|---|---|---|---|---|---|---|---|---|
| edge | 13 | 12 | 9 | 1 (1) | 1 (1) | 0 (0) | 2 (14) | 0 (0) | 0 of 0 | 1 | 0 |
| real | 12 | 10 | 2 | 0 (0) | 1 (1) | 4 (5) | 6 (9) | 0 (0) | 0 of 0 | 3 | 1 |
| self-made | 37 | 36 | 29 | 2 (2) | 5 (5) | 1 (18) | 1 (1) | 0 (0) | 0 of 2 | 0 | 0 |
| real and self-made | 49 | 46 | 31 | 2 (2) | 6 (6) | 5 (23) | 7 (10) | 0 (0) | 0 of 2 | 3 | 1 |
| all | 62 | 58 | 40 | 3 (3) | 7 (7) | 5 (23) | 9 (24) | 0 (0) | 0 of 2 | 4 | 1 |

The element list reads 58 right and 42 faultless, and 30 of the 34 documents have every gold
page right.

**On a layout gold set** (`--set NAME`, the registry `data/gold/layout/NAME.json` and the
set's folder) each file is converted as a job converts it, under production's behavior
settings, with no model: an equation, a picture and a table keep what the file gives, which
is what the reading order is made of. The folder must be the registered one
(`gold layout verify`), and the groups are the registry's kinds of document. A held-out set
(`side` in the registry; a registry with a side that is neither `development` nor `held-out` is refused) is scored only with `--for-release`: once, for a release, and never while the reader is
being changed. Its record keeps totals and names no page, `--records`, `--from` and
`--against` are refused for it, and a failing page is not looked at. The 0.5.20 release
broke the "once" of this rule: `layout-heldout-1` was scored for it twice, with the reader
changed between the two runs ("The held-out score", below); rule 5 of "Development and held-out, and the two bars" above is
the stop rule that stands since, and the command now refuses a second run for a pipeline
version (the set's list of runs, `data/gold/layout/NAME.runs.json`).

**The held-out score.** `layout-heldout-1` was scored first for 0.5.18 (2026-11-23), and once or
more for each release from 0.5.19 to 0.5.27; the record kept is `data/eval/order-layout-heldout-1.json`
and its figures are in the ledger ("Today", below). `layout-heldout-2` joined it with 0.5.26. The
command, run once for a release:

```bash
uv run readablestem eval order --set layout-heldout-1 --for-release --out data/eval/order-layout-heldout-1.json
```

Each run after the first tells less about pages nobody has seen. For 0.5.20 the set was scored twice, with
a rule built between the two runs in knowledge of the first one's totals (arXiv's side stamp left out of
the text): right pages went from 175 to 191 of 247 and pages that read furniture aloud from 37 to 20, and
that gain is fitted to one fault, not evidence about unseen pages. No held-out page was looked at. The
account of each run is in git ([history.md](history.md)).

## What a page costs, how long it takes, what it asks and what its files hold (`eval cost`, `eval speed`, `eval burden`, `eval outputs`)

The four commands are made from one **measured replay** of the test corpus (`eval/measure.py`).
Every upload of the corpus (`corpus.UPLOADS`: each file once, and again with the boxes a
person would tick for it) is converted the way the worker converts a job: production's
behavior settings (`ops/production.profile.toml`), the job's own caps, the conversion in a
process of its own, and the recorded answers in front of the model client. Nothing is sent
and nothing is spent. The database and the web app are not part of it.

Each upload is measured in a fresh process, one at a time by default, so its highest memory
use and its start-up are its own and no cache carries over. What is kept for an upload is
content-free: its pages and the kind of each, its step facts (operations.md, "Step facts and
the step report"), dollars, wall and CPU seconds, peak memory, and each decision it asks of
a reviewer (page, kind and reason codes).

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
  process that called it;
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
`required`, with a group of repeated headings (or of pages kept as pictures for one reason)
as one decision. `core/triage.py` holds it (`units`, `required_decisions`, and `decisions`,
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
  `triage.tier_reasons`: a failed check's code, the fix's own reason, a repeated heading,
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
silent errors (the lane evals), never alone.

**The replay record, and CI.** `data/eval/burden-corpus.json` is also the record CI's eval
gate holds a pull request to. With `--same` the bar is not "no more decisions" but "the
decisions the record has": every upload measured now must ask for exactly the decisions, on
exactly the pages, that the record has, fewer as well as more, because a rule that stops
asking about something wrong is as much a change as one that asks more (and raises the
silent errors the lane evals count). An upload measured now and not in the record is a
difference; an upload the record has and this machine cannot replay is not compared. CI
holds the public files only: the answers for the CC BY-NC-SA files are kept out of the
repository (`corpus.KEPT_OUT`), so CI replays about half the uploads and the box replays
all. The record is made on the box, with the kept-out answers, by this command and never by
hand:

```bash
uv run readablestem eval burden --out data/eval/burden-corpus.json
uv run readablestem eval burden --against data/eval/burden-corpus.json --same   # what CI runs
```

A pull request that changes the pipeline fails the second command when its change moves any
upload's decisions, and passes when the record was re-made in the same pull request. The
eval guard (`eval-guard.yml`) asks for the re-made record when a change touches a rule that
decides acceptance ("Eval guard"); the replay finds the change the guard could not name.

**The record now kept** (`data/eval/burden-corpus.json`, made again 2026-12-14 at pipeline 0.5.35
by `eval burden --out` on a no-key replay at `90d2d736`, production profile, with `CORPUS_CACHE`
as below): 47 uploads, 114 pages, 28 required decisions (0.246 a page), the same decisions on the
same pages as the 0.5.34 record (made at `19835ccd`). Before it was made, one `page_order` answer and
one figure answer of `r20_newsletter_drp` were recorded again (contents entries keep their page
numbers since 0.5.35, which changed the question's text; two capped live refreshes, $0.0426). The 26
kept-out uploads owe 3,233 answers where they owed 3,216: the profile now has `PAGE_READER_SCANS`
on, as production has had since 2026-12-13, so the three `+image_pages` uploads ask the reader for
17 more answers, and a kept-out file is never sent to a model. Route R3 is off in the profile
(`PAGE_READER_NO_MATH_PAGES`), so no upload asks for an R3 page.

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
  transcript's words are compared by their letters. The Listen page reads the first 8 rows
  of a table and says how many more there are; the audit reads the transcript with every
  row, so every row's words are checked.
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

## The quality ledger (`eval ledger`)

Each eval above reports its own lane on its own set. The ledger
(`src/readablestem/eval/ledger.py`) is one list of rows over all of them, led by the rows
that say what a student meets: how often a whole course document reaches them with an error
nobody was asked about. It measures nothing and spends nothing. It reads the records the
evals keep in `data/eval` (`order-*.json`, `burden-*.json`, `outputs-*.json` and
`whole-*.json`), and for every row and every record that feeds the row it prints the counts,
the figure, a bound and a label.

```bash
uv run readablestem eval ledger --out data/eval/ledger.json
uv run readablestem eval ledger --for-release          # the check a release runs
uv run readablestem eval ledger --register-bars        # after the first held-out run
uv run readablestem eval ledger --replace-bar pages.not_right --bar-set layout-heldout-1
```

**The labels.**

| Label | What it says |
|---|---|
| held-out | scored on held-out documents, under the production profile, by this release |
| development score | scored on documents the readers were built on, or under settings that are not the production profile; it guards against going backward and meets no bar |
| earlier release | the record was made by another pipeline version, or under another profile, than the code that prints the ledger; it says nothing of this release, so the evals are run again for every release |
| not measured: proof owed | no record feeds the row; the report says what proof is owed |

**The bound.** A count from a sample allows more than it shows: no error in 237 formulas
still allows about 1.3 in 100. Every figure is printed with a one-sided 95% bound on the
side that matters (the upper one where lower is better): exact for a share
(Clopper-Pearson) and for a rate of events (Poisson), an order statistic for a median. The
bound treats pages as independent. Errors come in clusters by document, so the true bound
is wider, and the rows that count documents are the ones to read for that.

**The two bars.** The goal bar is the figure a lane is built toward, written with the row.
It is met only when the bound is inside it, not when the figure is. A goal of none is met by
a count of none, and the line still prints what that count allows. The release bar is the
figure of the held-out run it was registered from, kept in `data/eval/ledger-bars.json`
with the set it was measured on: the first run of the set, unless the bar was replaced by
name (the three page rows were, at 0.5.20, from the second run of that release; "Today",
below). `--register-bars` writes the bars that are missing; a bar is replaced only by
naming its row (`--replace-bar ROW`), and a figure from a run in which a step stopped early
is no baseline and is not written. A release may not be worse than its release bar, held as
measured, with no bound. Only a held-out line is held against either bar.

A row holds one release bar for each held-out set it was registered from
(`ledger-bars.json` gives a row its one bar as that bar, as before, or a list of bars), and a
held-out line is judged by the bar of its own set; a line of a set the row has no bar on is
held against none. `--register-bars` writes a bar on each set that has none, and
`--replace-bar ROW` replaces the row's bar on every set that has a figure, one bar for each set:
when a set is kept in two records, the record of part of it is left out (named on stderr) and the
record of the whole set gives the bar, and two records of the whole set are refused, naming both,
because the bar would be whichever came last; `--bar-set SET`
(repeat) limits either to those sets. A reading-order bar is always written from the figures
of the current version of the order scorer (`order.VERSION`, 8 since 0.5.27), whatever version
the bar it replaces was written under, and is then held to those figures; a bar of version 7
or later fails a page that loses a block. A bar of version 6 stays as written and is held to version 6's
figures until it is replaced. A record that holds no figures of the version to be written is
refused.

Exit code 0: no held-out line is worse than its release bar. 1: one is, or, with
`--for-release`, a row has a release bar on a set and no held-out figure of this release on
that set. A held-out figure from a run in which a step stopped early (`not_finished` in the
record), or that set uploads apart (`metrics.uploads.answers_missing`), is of part of the
set: it is held against no bar, it cannot pass a release, and it is never written as a bar:
`--register-bars` names it on stderr and leaves it out, and `--replace-bar` naming a row
that has one is refused. 2: refused. A record that does not say its split, its set's hash, the profile's
hash and the pipeline version is not read around: the run stops and names the file.

**The whole-document record** (`whole-<set>.json`) is what the top rows are made of. Its
`metrics` hold one row a document, with no name: `pages`, `silent_errors` (anything wrong in
the student file that carried no required decision), `doubt_false` and `doubt_true` (doubt
flags: a check or a reader disagreed, and the flag turned out false or true) and
`rule_required` (decisions a rule asks for whatever the readers say, by rule). Beside them,
`rule_owners` (who shows on held-out pages what a rule catches) and `hand_sample` (the pages
that passed every check and were read by hand, and how many had a fault). False flags per
true flag is over doubt flags only. A rule-required decision is printed on its rule's line,
with the rule's owner, and in no ratio. The record is written by the run that audits
held-out whole documents and samples the pages it passed. That run needs a recording that
does not exist yet, so no such record is kept and the top rows are not measured.

**The file** (`--out`) holds, per release and row, the figures, their labels, the counts
and both bars, and no word of any document. Its lanes are named as the outcome events name
theirs (`web/events.py`, `LANES`) and its `release` is spelled as a `decision_outcome`
event's, so the admin page can set production's numbers of the same release (false flags
per true flag, edits of things nobody flagged, decisions a page) beside a lane's.

**Today** (`data/eval/ledger.json`, release `0.5.27+4e6db211ccc1`, made 2026-12-03 on a
clean tree at `77d14dae`). The three page rows have a held-out line from the run of
`layout-heldout-1` for 0.5.27 (the model's page order on, live), and each meets its release bar: 56 of 247 pages not right (bar 60), 19 of
49 documents (bar 16), furniture on 13 pages (bar 13, no slack). The bars were written from
the 0.5.26 run under version 7 of the scorer, which fails a page that loses a block, and were
not moved, so these lines are version 7's figures (by version 8, 55 not right). A later release
may not read fewer of these pages right than the bars, give fewer documents with every gold
page right, or read furniture aloud on more pages. Each page row also has a line of
`layout-heldout-2`, its second whole scoring: the ledger holds it against no bar, because the row
has no bar on that set, and none could be registered from this run (one document's steps
stopped on their work budget, as at 0.5.26). The development lines of `layout-dev-1` are
version 8's. The corpus lines leave out the uploads that owe answers: the decisions line is of
49 uploads (24 left out), the reading-order lines of the 36 with gold that hold every answer
(11 left out), and the output lines are a record of 0.5.10 (10 left out). The held-out lines of
the first set are not a first run's: the set has been scored twelve times ("The held-out score",
above). Every other line is a
development score, or a record of an earlier release.

| Row | Set | Figure | Counts | 95% bound | Label | Release bar | Goal bar |
|---|---|---|---|---|---|---|---|
| Required decisions a page, the median document | corpus | 0.00 | 49 documents | 0.17 | development score, 24 uploads set apart (answers owed) | - | at most 1.00 |
| Pages not read right in the student page, by the scorer | layout-heldout-1 | 22.7 per 100 | 56 of 247 pages | 27.5 per 100 | held-out | at most 24.3 per 100: met | - |
| Pages not read right in the student page, by the scorer | layout-heldout-2 | 23.0 per 100 | 40 of 174 pages | 28.8 per 100 | held-out, 2 steps stopped early | not judged: the row has no bar on this set | - |
| Pages not read right in the student page, by the scorer | corpus | 17.6 per 100 | 12 of 68 pages | 27.0 per 100 | development score, 11 uploads set apart (answers owed) | - | - |
| Pages not read right in the student page, by the scorer | layout-dev-1 | 15.0 per 100 | 40 of 267 pages | 19.1 per 100 | development score, 2 steps stopped early | - | - |
| Documents with every gold page right | layout-heldout-1 | 38.8% | 19 of 49 documents | 27.1% | held-out | at least 32.7%: met | - |
| Documents with every gold page right | layout-heldout-2 | 47.7% | 21 of 44 documents | 34.6% | held-out, 2 steps stopped early | not judged: the row has no bar on this set | - |
| Documents with every gold page right | corpus | 69.4% | 25 of 36 documents | 54.5% | development score, 11 uploads set apart (answers owed) | - | - |
| Documents with every gold page right | layout-dev-1 | 60.0% | 36 of 60 documents | 48.6% | development score, 2 steps stopped early | - | - |
| Pages that read a running head, a page number or a stamp aloud | layout-heldout-1 | 5.3 per 100 | 13 of 247 pages | 8.2 per 100 | held-out | at most 5.3 per 100: met | at most 2.0 per 100: not met |
| Pages that read a running head, a page number or a stamp aloud | layout-heldout-2 | 2.3 per 100 | 4 of 174 pages | 5.2 per 100 | held-out, 2 steps stopped early | not judged: the row has no bar on this set | at most 2.0 per 100: not met |
| Pages that read a running head, a page number or a stamp aloud | corpus | 4.4 per 100 | 3 of 68 pages | 11.0 per 100 | development score, 11 uploads set apart (answers owed) | - | at most 2.0 per 100 |
| Pages that read a running head, a page number or a stamp aloud | layout-dev-1 | 6.4 per 100 | 17 of 267 pages | 9.4 per 100 | development score, 2 steps stopped early | - | at most 2.0 per 100 |
| Wrong places in the html file | corpus | 182.9 per 100 | 576 in 315 pages | 195.9 per 100 | earlier release (0.5.10+62b4f1678d36), 10 uploads set apart (answers owed) | - | - |
| Wrong places in the docx file | corpus | 44.4 per 100 | 140 in 315 pages | 51.1 per 100 | earlier release (0.5.10+62b4f1678d36), 10 uploads set apart (answers owed) | - | - |
| Wrong places in the epub file | corpus | 17.8 per 100 | 56 in 315 pages | 22.2 per 100 | earlier release (0.5.10+62b4f1678d36), 10 uploads set apart (answers owed) | - | - |
| Wrong places in the canvas_index file | corpus | 17.8 per 100 | 56 in 315 pages | 22.2 per 100 | earlier release (0.5.10+62b4f1678d36), 10 uploads set apart (answers owed) | - | - |
| Wrong places in the canvas_page file | corpus | 17.8 per 100 | 56 in 315 pages | 22.2 per 100 | earlier release (0.5.10+62b4f1678d36), 10 uploads set apart (answers owed) | - | - |
| Wrong places in the cartridge file | corpus | 17.8 per 100 | 56 in 315 pages | 22.2 per 100 | earlier release (0.5.10+62b4f1678d36), 10 uploads set apart (answers owed) | - | - |
| Wrong places in the transcript file | corpus | 17.8 per 100 | 56 in 315 pages | 22.2 per 100 | earlier release (0.5.10+62b4f1678d36), 10 uploads set apart (answers owed) | - | - |
| Files that could not be built | corpus | 0.0 per 100 | 0 of 441 files | 0.7 per 100 | earlier release (0.5.10+62b4f1678d36), 10 uploads set apart (answers owed) | - | none |

Read with care:

- "Required decisions a page" is the median over documents of a document's decisions a
  page, as production counts it. Its record was made again at 0.5.27 with 49 uploads (152
  decisions on 124 pages; 93 at 0.5.26, and all of the change is r16's formulas drawn as
  outlines, now kept as picture equations, 12 to 71): the 24 uploads that
  owe answers, among them every equation-heavy one, are left out, so the 0.00 is not comparable
  with the 0.25 of 0.5.22 over 73 and says nothing of those documents. Its bound is an order statistic of 49 documents of a set chosen to cover
  kinds of document, not sampled from what people upload.
- The held-out lines of the first set count 247 gold pages of 49 documents; two more documents
  are too long for a job and are not measured (one of the second set's 45). A release bar is
  held as measured, with no bound: 60 of 247 pages not right allows up to 29.2 in 100 at 95%.
- The furniture row meets its release bar and not its goal: 13 of 247 held-out pages read a
  running head, a page number or a stamp aloud, and the goal is 2 in 100. The fall from 36
  to 20 (0.5.19 to 0.5.20) fits arXiv's stamp alone (24 stamps no longer read in the text);
  the fall from 20 to 13 came with the model's page order (0.5.23), which names running heads
  as furniture. Running heads and page numbers are not counted apart.
- `layout-dev-1` has two documents in which a step stopped early (a limit on work, the same
  on every machine), and `layout-heldout-2` one; their lines say so.
- Every gold page is right in 25 of 36 corpus documents (the 11 that owe answers are set
  apart) and 19 of 49 documents of the first held-out set and 21 of 44 of the second, by
  version 7, and in 36 of 60 documents of `layout-dev-1` by version 8. A document's gold pages are the ones labeled,
  which in a layout set is a sample of its pages.
- The output rows are the 0.5.10 record (`eval outputs` has not been run again since). They
  count places, and one fault can be many places: most of the HTML file's are proposals
  still open that the page does not mark (`eval outputs`, above).

Not measured, with the proof each is owed printed by the command: silent errors, documents with no silent error, false flags per true flag, doubt flags only, pages that passed every check and had a fault, read by hand, flags of the page check, and verdicts that change between two runs of one input, formulas whose meaning is wrong, with no flag, boxes that hold the whole formula, formulas inside tables read wrong, private-use or U+FFFD characters on a page with no flag, pages with a text error and no flag, words changed on a print page, wrong tables shown with no decision, wrong stated values on vector charts, drawn structures wrong with no question; and the rule-required decisions by rule.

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

## What the numbers do not show

- **Small samples.** 30 equations: one equation is 3.3 points, and at 0.80 the 95%
  interval is about 0.63 to 0.90. 13 figures: one figure is 7.7 points. The gate's 0.02
  tolerance fails on any single lost equation; that is deliberate while n is this small,
  and it means the gate detects changes, not significance.
- **Clean inputs.** Rendered equations and printed pages are cleaner than real course
  PDFs: one renderer, one set of fonts, single column, no scanning noise, no LaTeX
  (Computer Modern) typesetting, no handwriting, no slides. Expect real documents to
  score lower.
- **Equation inputs are rebuilt, not read.** The equations task gives the step a text
  layer from a Chromium print and a context window built from the page source. Real
  PDFs (LaTeX, Word) have other text layers, sometimes none, and `layout` may cut a
  region or a paragraph differently, so routing, the text-layer cross-check and the
  confidence it scales can differ from a real document. The document task reads both from
  the printed PDF the way the app does.
- **One book.** High-school physics, three sections of one chapter, OpenStax's own
  MathML style. Calculus, chemistry notation, matrices and long derivations are not in the
  sample.
- **The scorer's ceiling.** A perfect transcriber scores exact_lenient 0.83 here (5 known
  normalisation gaps), so equation numbers understate quality by up to 17 points.
  Exact match also ignores how a screen reader speaks the result; two different MathML
  trees can read the same.
- **The judge is a model.** Its pass rate means "agrees with gpt-6.1-sol reading the
  OpenStax alt text", not "helps a blind student". It treats the reference as truth, and
  OpenStax alt texts vary from 39 to 980 characters in length and style. Since it sees
  the image (and the prompt makes the image the ground truth), its numbers are not
  comparable with the earlier text-only runs. It has not been checked against a person's
  labels, so judge numbers are provisional.
- **Headings.** 50 of 121 gold headings are the same two words ("Teacher Support"), so
  overall recall can look better than recall on real section headings; read
  `recall_by_context`. Matching assumes reading order. Relative levels hide an outline
  that is consistently shifted.
- **Automated HTML checks.** Static and axe-core checks find only the problems a machine
  can detect. Zero violations does not mean the output is usable with a screen reader;
  nothing here replaces testing with assistive technology and people who use it.
- **Cost and latency.** Fake runs report fake costs and 1 ms latencies. Real latency
  depends on the provider's load on the day; cost excludes rendering, storage and the
  judge's own calls (reported separately).
- **No conformance claim.** ReadableSTEM assists people making course material accessible.
  None of these numbers establishes conformance with WCAG or any other standard.

## Files

| Path | Role |
|---|---|
| `src/readablestem/eval/render.py` | equation PNGs, printable page HTML and PDF, image cache, demo wrapper |
| `src/readablestem/eval/pipeline_eval.py` | the four tasks, metrics, report, markdown summary |
| `src/readablestem/eval/run_record.py` | the folder a live run keeps its answers, rows and report in, with the commit |
| `src/readablestem/eval/measure.py` | one measured replay of the corpus: each upload converted as a job is, in its own process, with page kinds, step facts, dollars, seconds and memory |
| `src/readablestem/eval/cost.py`, `eval/speed.py`, `eval/burden.py` | `eval cost`, `eval speed` and `eval burden`: the reports made from a measured replay, and the speed and review-load bars |
| `src/readablestem/pipeline/output_audit.py`, `eval/outputs.py` | the output audit (a reader for each file a student is given, and the counts) and `eval outputs`, which builds the files from a measured replay and reports the counts |
| `data/eval/outputs-corpus.json` | the last output-audit record of the corpus (development set) |
| `src/readablestem/eval/pictures.py` | the count of pictures (not converted by reason, content pictures with empty alt, regions called handwriting) from the measured replay, and the reading of those regions against the truth list |
| `data/eval/pictures-corpus.json`, `data/eval/pen-truth.json` | the last pictures record of the corpus, and the regions seen as pen strokes or not |
| `src/readablestem/eval/order.py`, `eval/order_report.py` | the reading-order scorer, and `eval order`: its figures on the measured replay or on a layout gold set, and the bar that no right page is made wrong |
| `data/eval/order-corpus.json`, `data/eval/order-layout-dev-1.json` | the last reading-order records of the corpus and of the layout development set |
| `src/readablestem/eval/ledger.py` | the quality ledger and `eval ledger`: every row from the kept records, with counts, a bound, a label and the two bars |
| `data/eval/ledger.json`, `data/eval/ledger-bars.json` | the last ledger, and the release bars (three page rows, from the 0.5.26 run of `layout-heldout-1`, under scorer version 7; a row may hold a bar for each held-out set) |
| `data/eval/cost-corpus.json` | the last cost record of the corpus (development set). The speed record, `data/eval/speed-corpus.json`, names its machine and is not kept |
| `src/readablestem/eval/equations_chem.py` | the chemistry scorer and the chemistry report fields (`chem_right_excl_times`, `silent_harm`) |
| `src/readablestem/eval/judge.py` | figure judge request, schema, pass rule; the long-description judge (`judge_long`) |
| `src/readablestem/models/prompts/judge_long_description.md` | the long-description and data-table rubric (versioned by hash) |
| `data/eval/figures-long-descriptions.json` | the figures report with long descriptions on (2026-10-09) |
| `data/eval/document-flags-on.json` | the document report with every content flag on (pipeline 0.4.0, 2026-10-12) |
| `src/readablestem/models/prompts/judge_figure.md` | judge instructions (versioned by hash) |
| `src/readablestem/eval/gate.py` | regression gate (comparability, judge and stale-report checks) |
| `src/readablestem/cli/eval_cli.py` | the `eval` commands and `demo build` |
| `src/readablestem/gold/heldout.py` | the pre-registered held-out set: its 15 sections, registered hashes and page counts, pinned fetch, `verify_gold` |
| `src/readablestem/cli/heldout.py` | `--set heldout`: where its files live (outside the repository), the guards |
| `tests/test_heldout.py` | held-out registration, fetch, verification and CLI (offline; one `network` test rebuilds the registered gold) |
| `src/readablestem/gold/devset.py`, `devset_classify.py`, `devset_build.py` | the extended development set: classes, selection against the held-out text, parts, seal, verification, build |
| `src/readablestem/cli/devset.py`, `src/readablestem/eval/devset_media.py` | `gold devset ...`, `--set dev-v2`; authored PDFs as eval inputs |
| `data/dev-v2/` | the extended development set (`README.md` there): dev gold, authored documents and their builder, sealed check archive, seal, selection |
| `tests/test_devset*.py` | classes, selection, seal and the committed set (offline) |
| `src/readablestem/eval/tables.py` | the tables task: documents, page assignment, matching, TEDS, headers, math, fidelity, review load, real documents, report |
| `src/readablestem/eval/ted.py` | tree edit distance with a relabel-cost hook (equations, table TEDS) |
| `data/gold/tables/` | table gold: 13 OpenStax pages (CC BY), `reference_pages.json` |
| `data/authored/tables/` | authored table documents (MIT): sources, PDFs, gold, `make_authored.py` |
| `tests/fixtures/tables/table_bench_excerpt.json` | table-bench predictions and its scores on five documents |
| `data/eval/tolerances.json` | gate tolerances |
| `src/readablestem/eval/invented/` | the invented-content rate for any system's output, with its audit and a planted-inventions check (docs/eval-invented.md); `eval invented ...` |
| `tests/test_eval_*.py` | offline tests; `-m browser` runs the Chromium ones |

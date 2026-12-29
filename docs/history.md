# Older reports and release notes

Finished measurements and old release notes, taken out of the docs in December 2026. Each is in git at
`bfe933e8`, whole and as it was: `git show bfe933e8:docs/<file>`. Registrations, the proof addenda and
some decision records still name these files; this is where to find them. The numbers below were true of
the pipeline they were measured on, not of the current one ([results.md](results.md) has the results).

| File | What it found |
|---|---|
| `changelog-archive.md` | Release notes up to pipeline 0.5.12. Those of 0.5.13 to 0.5.29 are in the old changelog: `git show bfe933e8:CHANGELOG.md` |
| `eval-page-math.md` | The page math pass did not move the primary score on the development sets (0.486 off, 0.482 on); withdrawn and deleted 2026-12-13 ([ADR 0006](decisions/0006-page-math-pass.md)) |
| `eval-parsing-benchmark.md` | The text path, with no model, on a subset of olmOCR-Bench, with the failures by cause. The command is gone |
| `eval-equation-unpaired.md` | What the 164 gold equations are that the scorer paired with nothing. Two causes were built into the document task's pairing |
| `eval-equation-diagnostics.md` | Why math in table cells was missed and why wrong equations were not flagged, from recorded runs, no model |
| `eval-equation-rootcause.md` | The five causes that held back equations on real papers. The fixes shipped; on 15 fresh papers 0.558 became 0.626 |
| `eval-equation-round2.md` | fresh3, 2026-10-23, the third registered set of 15 papers: two more fixes, and the claim to beat both chatbots not met |
| `eval-equation-round3.md` | fresh4, 2026-10-26, 15 papers, 1,600 equations: reading each inline equation with its line, 0.586 to 0.613; the rule for turning it on was met |
| `eval-equation-round5.md` | The page witness on 12 development papers changed no reading; deleted 2026-12-13 |
| `eval-equation-glyph-checks.md` | The replay behind the glyph checks: fewer wrong equations unasked, no more decisions a page |
| `eval-secondary-metrics.md` | The secondary equation scorers, and what they say about the first held-out run |
| `eval-chemistry-round2.md` | A second round of chemistry prompts did not move the score; not shipped |
| `remeasurement-2026-10-21.md` | 0.504 to 0.596 on the same 15 sections, not blind. The result stays in [results.md](results.md#re-measurement-on-the-same-sections-2026-10-21-not-a-blind-result) |
| `eval-realworld.md` | The first arXiv set: how its gold is made, and the held-out result, now in [results.md](results.md#earlier-held-out-and-development-results). Also the page math pass on it, how the units of fresh5 were selected, and the spoken-equal scorer |
| `eval-dev-baseline-2026-11-03.md` | The 25 development papers at pipeline 0.5.3 (0.735), then at 0.5.7, 0.5.8 and 0.5.9, with where the misses were |
| `eval-chemistry-heldout.md` | The registration and result of the chemistry held-out run (0.560 right as chemistry), now in [results.md](results.md#earlier-held-out-and-development-results) |
| `eval.md`, parts cut | The results and release accounts of pipeline 0.4.0 to 0.5.27: each release's development and held-out runs ("The switch release of 2026-11-23" to "The release of 2026-12-03"), the first baselines, the second automated check, judge calibration, the figure spot check, the public parsing benchmark, the weekly live run, "Structure check", "Doubled box headings", "Page types", "Course notation", the first cost, speed, burden and output records, and `eval pictures`. The method [stays](eval.md) |
| `eval.md`, "Reading order" and "The quality ledger" | `eval order`, its layout gold sets and results, and `eval ledger`, the list of release bars over all evals. Both commands, their records, and the headings and tables gates were removed after pipeline 0.5.40 (`git show 19d24f04:docs/eval.md`) |
| `eval.md`, the component evals | How single steps were scored on answer keys (`eval pipeline`, `equations`, `gate`, `promote`, `reproduce`, `tables`, the judge, the batch runs), the gold sets' builders (`gold ...`), the held-out commands and the formats of their files. None of it ran the hosted product. The last commit with all of it carries the tag `evals-component-2026-12`: `git show evals-component-2026-12:docs/eval.md`. The frozen scripts in `scripts/` run there |
| `chemistry.md`, parts cut | The development runs before and after the chemistry work, why the primary score barely moved (outcome classes, the chatbots on the same sections), four ways to write an element symbol compared under two speech engines, speech checked by hand, and the spend. The rules [stay](chemistry.md) |
| `page-reader.md`, "What was measured" | The page reader on three small private sets and on 11 real course PDFs. The conclusions [stay](page-reader.md) |
| `security.md`, "Pre-launch audit: findings" and "Scanners" | The audit of 2026-10-14: nine findings, all fixed or settled, and the triage of the scanners' reports |
| `operations.md`, "What a document stores" | Stored bytes of fourteen documents, and what the page's pictures and the step records cost to load |
| `deploy-railway.md`, parts cut | The first deploy of 2026-10-14 and its checklist, the memory measurements of 2026-11-03 and 2026-11-19, how the sandbox launcher's two faults on Railway were found, and the shape of an off-site backup to R2. The guide [stays](deploy-railway.md) |
| `web.md`, `security.md`, `operations.md` and `deploy.md`, parts cut | How each part of the web app came to be: earlier versions of screens and rules, measurements behind limits, the table of web tests, the CI jobs. `deploy.md` is now part of [deploy-railway.md](deploy-railway.md). The last long versions: `git show 378a19446:docs/web.md`, and the same for the other three |
| `development.md`, "Scorer check on the sample" | The equation scorer on 30 known-correct readings, before and after a fix |
| `steps.md`, parts cut | Replays behind the chemistry check, the letter-style check and course notation, and four sections on removed features: flag policy ([ADR 0011](decisions/0011-flag-policy-withdrawn.md)), page math pass ([ADR 0006](decisions/0006-page-math-pass.md)), page witness, second automated check ([ADR 0005](decisions/0005-decisions-api.md)) |
| `eval-handwriting.md`, parts cut | The wrong readings one by one, the causes behind them, the fixes tried, the spend, "Doubtful symbols: tried, not shipped" and the second reader. The page itself [stays](eval-handwriting.md) |
| `eval-image-pages.md`, parts cut | The review flags by model, the eight real pages with their pictures (`docs/images/`), the spend, the 2026-10-21 decision and "Update: math always required" (withdrawn 2026-12-05). The page itself [stays](eval-image-pages.md) |
| `eval-invented.md` | The invented-content rate: how much of an output the PDF does not support, for ReadableSTEM and other systems, how it is counted and what it cannot see, on development material. The command (`eval invented`) and the proof engine are gone from the code: `bfe933e8` still has them, and the recorded proof run is replayed at the tag `proof-heldout-2026-10` ([proof.md](proof.md)) |
| `eval-figures-long.md` | The draft registration and the drawing rule of a 50-figure set for long descriptions and chart data tables. It was never signed and no model ran on it |
| `layout.md`, parts cut | What each layout rule changed when it was added, by corpus and development set: the region tree off and on, the model's page order (on `layout-heldout-1` 192 pages right against 191, and 140 faultless against 113; also in [ADR 0010](decisions/0010-reading-order-rules-first.md)), repeated labels, code, footnotes, algorithms, inline formulas and display groups. Also "Heading levels from the page order" (tried and removed) and the labeling steps of "Labels for outlined maths". The rules [stay](layout.md) |
| `tables.md`, "Numbers (2026-10-09)" and "Smoke test" | The first detector and structure numbers, the search times behind the search budget (`table-search-seconds.json`), and the first run with real models |
| `tables.md`, "Tables on, on the development sets" | Tables on against off for the tables and document tasks and on real papers, what blocked the switch, and the owner's decision of 2026-10-21. The decision's result [stays](tables.md#grids-and-checks) |
| `tables.md`, the two rounds on real documents | Each missed table with its cause, what was changed, and a check of a table's structure by position that was counted and not built. The held-out results [stay](tables.md#recall-on-real-documents) |

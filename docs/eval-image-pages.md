# Scanned pages read from a picture: measurement of October 2026

What was measured when the app first read scanned pages with a model, on synthetic scans and on real papers made into
scans. The pass measured here (`pipeline/image_page.py` of that time) was later replaced by the page reader, so
these are not figures of the current product; for those see [eval-whole-pages.md](eval-whole-pages.md).
The decision it supported is [ADR 0007](decisions/0007-image-pages.md). Handwriting is in
[eval-handwriting.md](eval-handwriting.md).

**Where the material is.** The scripts (`typed_scans_check.py`, `realworld_scanned.py`, `image_page_omission_replay.py`),
the scan recipe (`eval/scan.py`) and the word error rate (`eval/prose_wer.py`) are at the git tag
`evals-component-2026-12`. The registration of the held-out run is
[data/image-pages/PREREGISTRATION-HELDOUT-SCANS.md](../data/image-pages/PREREGISTRATION-HELDOUT-SCANS.md).

## Development pages

**Set.** Six development documents, 36 pages, 253 equations (116 display) and 76 headings: four OpenStax chemistry
sections and two documents written for the project. The prompt was developed on some of these pages. Each page was
rendered, tilted, shaded, given grain and blur, and saved as a JPEG with no text layer, the same way on every run (seed 0).

**Run.** 2026-10-21, one run for each model, effort `low`, 200 dpi. "Typed" is the same pages as ordinary PDFs through
the pipeline of that day. No intervals were computed for this table.

| | Typed PDF | Haiku 5.5 | Sonnet 5.5 | **Opus 5.5** |
|---|---|---|---|---|
| Equations right end to end, `exact_lenient` (primary), n = 253 | 0.593 | 0.522 | 0.455 | **0.593** |
| Equations right end to end, symbols | 0.830 | 0.715 | 0.692 | **0.834** |
| Detection recall / precision | 0.897 / 0.725 | 0.854 / 0.570 | 0.763 / 0.609 | 0.897 / 0.622 |
| Heading F1 / relative level right | 0.967 / 1.000 | 0.934 / 0.634 | 0.961 / 0.743 | 0.961 / 0.662 |
| Word error rate, all words | n.a. | 0.055 | 0.037 | 0.046 |
| Word error rate, words of 3+ letters | n.a. | 0.024 | 0.031 | 0.034 |
| Required decisions a page | 1.42 | 3.83 | 3.83 | 3.50 |
| Cost a page, reading / whole pipeline | n.a. / $0.022 | $0.003 / $0.015 | $0.050 / $0.061 | $0.095 / $0.106 |

With the feature off, all 36 pages stayed pictures and no equation was read.

**The same pages at pipeline 0.5.28**, 2026-12-08, Opus 5.5, one run (`data/eval/latest-image-pages.json`):

| | Result | Exact 95% interval |
|---|---|---|
| Equations right, `exact_lenient` | 0.628 (159 of 253) | 0.566 to 0.688 |
| Detection recall | 0.905 (229 of 253) | 0.862 to 0.938 |
| Detection precision | 0.500 (229 of 458) | 0.453 to 0.547 |
| Equations right, symbols | 0.830 | |
| Heading F1 / relative level right | 0.961 / 0.649 | |
| Word error rate, all words / 3+ letters | 0.086 / 0.040 | |
| Required decisions a page | 0.11 | |
| Silent wrong equations, symbols / strict | 16 / 67 | |
| Cost a page, reading / whole pipeline | $0.072 / $0.083 | |

Decisions fell from 3.50 a page because equations and tables stopped being required in every case on 2026-12-05
([ADR 0012](decisions/0012-earned-marks.md)); more wrong equations are silent for the same reason.

## Held-out check on real papers as scans

**Set.** 15 arXiv papers the pipeline was never tuned on (71 pages, 1,826 equations), made into scans. Registered before the
run, one run, cap $9, Opus 5.5. **The result is partial:** the cap stopped the run after 9 papers, the first nine by id: 42
pages, 1,147 equations.

| 9 papers, 42 pages, 1,147 equations | Typed PDF | The same pages as scans |
|---|---|---|
| Equations right end to end, `exact_lenient` | 0.619 | **0.664** |
| Equations right end to end, symbols | 0.664 | **0.693** |
| Detection recall / precision | 0.822 / 0.859 | 0.757 / 0.948 |
| Decisions asked a page | 6.4 | 1.7 |
| Prose, recall / precision against the PDF's own words | n.a. | 0.918 / 0.983 |
| Unasked wrong equations per 100, primary / symbols | 9.7 / 5.8 | 5.1 / 3.3 |
| Cost a page, whole pipeline | $0.033 | $0.136 |

The difference on the primary score is +4.5 points, 95% interval -0.7 to +9.6 (cluster bootstrap over the nine papers):
no difference this set can detect. It does not show that scans are read better than typed PDFs. The densest paper cost
$0.33 a page.

## The omission check

A check of the page's ink against the regions the reader accounted for, made because a reader that stops early leaves no
trace. Measured by replaying the recorded answers with the check off and on.

| Pages | Flagged | Extra decisions a page |
|---|---|---|
| 36 development pages | 0 | 0 |
| 59 pages of the held-out papers (the 42 scored and 17 read before the cap) | 5 | +0.085 |
| 7 real photographed or scanned pages | 4 | +0.57 |

By eye, three of the five flagged held-out pages had writing left out (3 of 59 pages, 5%) and two were false. With blocks
removed on purpose, the check found 0.65 (development) and 0.87 (held-out) of those holding more than 12% of the page's ink,
0.23 and 0.30 of those with 6% to 12%, and 0.04 to 0.08 below that. The thresholds were set on the development pages, but
held-out pages had been looked at while it was built.

## What this does not show

- Synthetic scans come from clean printouts. They say little about a photograph of a book.
- One run for each model on six documents. The gap between Haiku and Opus is large; the one between Sonnet and Haiku is not.
- The strict score calls an equation wrong when only its structure differs from the key: 49 of Opus's 113 matched display equations
  failed it with nothing wrong that a reader would see.
- The number of decisions is not the time a reviewer needs, nor how many errors a reviewer lets through.

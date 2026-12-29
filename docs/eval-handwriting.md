# Handwriting: measurement of October 2026

How well the app read real human handwriting with a known answer key: two registered runs, 2026-10-21 and 2026-10-22, on
the pass that read scanned pages then. That pass was later replaced by the page reader, so these are not figures of the
current product; for those see [eval-whole-pages.md](eval-whole-pages.md). The decisions are in
[ADR 0007](decisions/0007-image-pages.md).

**Where the material is.** Registrations, manifests and results are in [data/handwriting](../data/handwriting/).
`scripts/handwriting_eval.py` and `scripts/handwriting_accuracy.py` are frozen by those registrations: do not edit or reformat
them. The code they call (`eval/handwriting_set.py`, `eval/handwriting_vector.py`, `eval/scan.py`) is at the git tag
`evals-component-2026-12`, so run them there. `handwriting_errors.py`, `handwriting_analysis.py`, `handwriting_copy_set.py` and
`handwriting_own.py` are in git at `bfe933e8`.

## The set

Expressions from Google's MathWriting dataset: people copying a shown LaTeX expression by hand on a touchscreen or with a digital
pen. They were drawn on composed pages, some inside typed sentences and some on lines of their own, on plain or ruled
paper, then degraded like a scan and stored without a text layer.

| | Development | Held-out | Fresh held-out |
|---|---|---|---|
| MathWriting split | `valid` | `test` | `test`, nothing used before |
| Documents / pages | 5 / 10 | 12 / 24 | 12 / 24 |
| Equations (display) | 75 (32) | 205 (56) | 192 (57) |

The manifest of the first two parts has the SHA-256 `81dcbe862ec01e10ebf6fdddfac8276d2800d1fe422e612c93af139b6d9f8676`.
**The ink is CC BY-NC-SA 4.0 and none of it is in the repository**, only identifiers and hashes;
`handwriting_eval.py fetch` and `build` make the pages again. Credit is in
[ATTRIBUTION.md](../data/handwriting/ATTRIBUTION.md).

## First run (registered, 2026-10-21)

Opus 5.5 at effort `low`, 200 dpi, one run for each part. Intervals are 95% cluster bootstraps over documents (10,000 resamples).

| | Development (75) | **Held-out (205)** |
|---|---|---|
| Equations right end to end, `exact_lenient` (primary) | 0.587 [0.493, 0.663] | **0.566 [0.515, 0.618]** |
| Equations right end to end, symbols | 0.653 | 0.576 |
| Detection recall / precision | 0.973 / 0.986 | 0.980 / 1.000 |
| Wrong equations nobody was asked about, symbols / strict | 0 / 0 | **0 / 0** |
| Equations missed, not asked about | 2 | 4 |
| Blocks the model called `medium` or `low` | 56 of 64 (0.875) | 133 of 157 (0.847) |
| Required decisions a page | 5.8 | 5.7 |
| Cost a page, reading / whole pipeline | $0.043 / $0.051 | $0.062 / $0.066 |

The registered rule was to advertise handwriting if the primary was at least 0.50 with no silent wrong equation. Both held.
None was silent because the model was unsure of 85% of the blocks and almost everything was asked, not because errors were
found. The four missed equations were on one page whose reader stopped after one line.

No difference between display and inline, ink colours, paper or length was larger than the noise of 12 documents.

## The omission check

Made after that page: it compares the ink with the regions the reader accounted for. Replayed on the recorded answers, it
flagged the known page, none of the 10 development pages, and 2 of the 24 held-out pages, one of them falsely (+0.083 decisions a page). On 7 real
photographs it flagged 3 falsely. The held-out pages had been seen while it was built. It cannot see a wrong reading, or a missing
line close to one that was read.

## Root causes and fixes

**Why equations were wrong.** 199 wrong equations over the three parts, sorted by eye by one person:

| Share | Cause |
|---|---|
| 65% | Ink or a label that cannot be settled from the page (`x` or `X`, `p` or `\rho`) |
| 23% | A notation the label does not use (`\bar` for `\overline`) |
| 8% | Clear ink read wrongly |
| 4% | Left out |

The same model reading each development expression alone from clean ink scored 0.613 to 0.640, against 0.587 to 0.600 for whole
pages, so little of the loss is due to the page or the scan. The model's confidence said little: `medium` was right 57% to 62% of
the time. A second reading by the same model agreed with a wrong one about as often as with a right one (right in 48% of
agreements on the fresh set).

**Fixes.** A numbered line that holds only a formula became a display equation, and ink left out was read again.

**Fresh held-out set** (registered, run once, 2026-10-22). The control's cap stopped it after 10 of 12 documents, so the
comparison is on the 10 both finished.

| | Control, 161 equations | **Fixed, 192 equations** | Fixed, the same 161 |
|---|---|---|---|
| Primary `exact_lenient` | 0.559 [0.477, 0.629] | **0.589 [0.521, 0.654]** | 0.590 |
| Symbols | 0.615 | 0.641 | 0.646 |
| Fixed minus control, primary | | | **+0.031 [-0.024, +0.083]** |
| Fixed minus control, symbols | | | +0.031 [-0.025, +0.090] |
| Silent wrong equations, symbols / strict | 2 / 2 | **2 / 2** | 2 / 2 |
| Required decisions a page | 5.79 | 5.79 | |
| Display equations set as display | 16 of 49 | **56 of 57** | |
| Cost a page, whole pipeline | $0.088 | $0.058 | |

| Registered criterion | Met |
|---|---|
| 1. No silent wrong equation (symbols) | **no**: 2, and 2 for the control |
| 2. Primary at most 0.02 below the control | yes: 0.590 against 0.559 |
| 3. At least 80% of display equations set as display | yes: 98% |
| 4. At most 0.2 more decisions a page than the control | yes: 5.79 against 5.79 |

**The rule was not met, and no gain in accuracy was detected.** The first run's "no silent wrong equation" did not repeat.

## Leftover ink from strokes

A check on handwriting stored as vector strokes: strokes no block accounts for. No model. Thresholds were set on 20 pages (115
expressions) and measured on 54 other pages (318 expressions, a few of them also in the first set) of MathWriting ink drawn
as vectors, one block left out at a time.

| Check | Left-out blocks found | False alarms |
|---|---|---|
| Strokes | 314 of 318 (0.99) | 0 of 54 pages |
| Ink of the page picture, for comparison | 290 of 318 (0.91) | 11 of 54 pages (0.20) |

Lines were 100 pt apart. On a notebook page with lines 25 to 30 pt apart a missing line lies within the check's margin and is not found.
It was not tried on ink exported from a real tablet.

## Kits with no result yet

Two kits were made to collect ink that is not MathWriting's, and neither has produced a number: hand copies of
OpenStax examples by volunteers who consent to it ([data/handwriting-copy](../data/handwriting-copy/README.md)), and a
person's own notes, kept in a private folder outside the repository (`handwriting_own.py`).

## What this does not show

- One source: ink on touchscreens, copied from print, on composed and artificially degraded pages. No photographed
  notebooks, handwritten prose, diagrams, tables, crossings-out or derivations over several lines.
- The label is what the writer was shown, not what they wrote, so a faithful reading can count as wrong.
- One run for each part and 12 documents: the interval is 10 points wide.
- The model may have seen MathWriting in training, which would raise the scores.
- Nothing here tests whether a reviewer who is asked finds the wrong equations.

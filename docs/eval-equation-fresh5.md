# Equations on the fifth fresh split (fresh5): registered result

One registered run on 2026-11-04 of ReadableSTEM against chatbots on equations in documents the system had not seen.

**Verdict, as registered: the claim "ReadableSTEM beats the chatbot baseline on its equation evaluation" is not made.** On the
primary score this set detects no difference between ReadableSTEM and the Opus chatbot. Criteria 2 (silent errors) and 3 (flag recall) failed, 4 and 5
were met, and the chemistry stratum was not a success.

**Where the material is.** Registration `data/realworld/PREREGISTRATION-FRESH5.md`, hashed in `REGISTRATION-fresh5.sha256` and merged
before the first request; all results in `data/realworld/results-fresh5.json`. The scripts (`realworld_run.py`,
`fresh5_report.py`) are in git at `bfe933e8`. The answers are not in the repository.

## What ran

| Arm | What | Units answered |
|---|---|---|
| Candidate | ReadableSTEM 0.5.9 at `949cb1a`, production settings, Opus 5.5 medium and Haiku 5.5 low | 29 of 29 |
| Control | The same with glyph checks, flag policy and glyph reconcile off | 29 of 29 |
| Chatbot, Opus | Purdue's one-sentence prompt, verbatim, on `claude-opus-5-5` | 29 of 29 |
| Chatbot, Opus, strong prompt | The `expert` prompt on `claude-opus-5-5` | 17 of 29, stopped at its cap |
| Chatbot, Haiku | Purdue's prompt on `claude-haiku-5-5` | 29 of 29 |

| Stratum | Documents | Pages |
|---|---|---|
| A | 12 arXiv papers | 52 |
| B | 6 OpenStax sections | 43 |
| C | 8 course documents in LaTeX, 3 of them Beamer decks | 36 |
| D, reported apart | 3 OpenStax chemistry sections, 123 equations | 24 |

A to C together are 26 units, 131 pages and 1,715 gold equations.

## Results, strata A to C

95% intervals, cluster bootstrap over units (10,000 resamples).

| | Candidate | Control | Chatbot, Opus | Opus, strong prompt (17 units, 1,149 equations) | Chatbot, Haiku |
|---|---|---|---|---|---|
| **Spoken the same as the original, end to end (primary)** | **0.840** [0.791, 0.876] | 0.838 [0.793, 0.874] | 0.836 [0.778, 0.878] | 0.817 [0.732, 0.869] | 0.816 [0.750, 0.860] |
| `exact_lenient` | 0.793 [0.736, 0.834] | 0.783 [0.726, 0.824] | 0.770 [0.704, 0.824] | 0.674 [0.561, 0.742] | 0.732 [0.657, 0.793] |
| Silent errors per 100 | 5.02 [3.55, 6.39] | 6.59 [4.11, 9.68] | 9.56 [5.86, 14.55] | 14.27 [8.89, 21.18] | 11.90 [8.36, 16.07] |
| Flag recall | 0.461 [0.309, 0.613] | 0.330 [0.186, 0.506] | 0 | 0 | 0 |
| Required decisions a page | 2.87 [1.74, 4.57] | 2.50 [1.37, 4.26] | 0 | 0 | 0 |
| Unseen loss per 100 | 11.02 [8.34, 14.22] | 12.60 [9.35, 16.50] | 16.44 [12.20, 22.20] | 18.28 [13.10, 26.78] | 18.43 [13.96, 25.02] |
| Detection recall | 0.940 | 0.940 | 0.931 | 0.960 | 0.935 |
| Symbols | 0.840 | 0.829 | 0.827 | 0.782 | 0.776 |
| Cost a page | $0.0222 | $0.0219 | $0.0681 | $0.0980 | $0.0017 |

A silent error is a wrong equation nobody was asked about. Unseen loss adds the equations that were not found.

**Paired differences**, candidate minus the other arm, with the registered 97.5% interval and the sign-flip p:

| Minus | Metric | Estimate | 97.5% interval | p |
|---|---|---|---|---|
| Opus chatbot | primary | +0.004 | [-0.023, +0.036] | 0.44 |
| Opus chatbot | `exact_lenient` | +0.023 | [-0.016, +0.068] | 0.19 |
| Opus chatbot | silent errors per 100 | -4.55 | [-9.91, -0.59] | 0.006 |
| Opus chatbot | unseen loss per 100 | -5.42 | [-11.07, -1.17] | 0.008 |
| Control | primary | +0.001 | [-0.005, +0.005] | 1.00 |
| Control | `exact_lenient` | +0.010 | [-0.002, +0.032] | 0.27 |
| Control | silent errors per 100 | -1.57 | [-4.01, -0.07] | 0.06 |
| Opus, strong prompt (17 units) | primary | +0.007 | [-0.038, +0.056] | 0.57 |
| Opus, strong prompt (17 units) | silent errors per 100 | -8.96 | [-15.95, -3.49] | 0.0002 |
| Haiku chatbot | primary | +0.024 | [-0.024, +0.079] | 0.026 |
| Haiku chatbot | silent errors per 100 | -6.88 | [-11.56, -3.04] | 0.0001 |

The set was made to detect about 3 points on the primary, and every primary difference is smaller.

**Primary by stratum** (point estimates; the strong prompt's units in brackets):

| Stratum | Candidate | Control | Chatbot, Opus | Opus, strong prompt | Chatbot, Haiku |
|---|---|---|---|---|---|
| A, arXiv | 0.848 | 0.845 | 0.860 | 0.878 (6) | 0.848 |
| B, OpenStax | 0.704 | 0.711 | 0.667 | 0.636 (5) | 0.626 |
| C, course LaTeX | 0.896 | 0.894 | 0.880 | 0.853 (6) | 0.857 |

## Criteria

| Criterion | Met | Value |
|---|---|---|
| 1. Primary above the Opus chatbot's: interval excludes 0, p < 0.025, no stratum below -2 points | no | +0.004 [-0.023, +0.036], p 0.44 |
| 2. Silent errors at most 4.0 per 100, at most half the Opus chatbot's, and at most the control's + 0.5 | no | 5.02 is above 4.0 and above 4.78 (half of 9.56); the control part holds (7.09) |
| 3. Flag recall at least 0.60 at no more than 4.0 required decisions a page | no | 0.461 at 2.87 |
| 4. Unseen loss at most the Opus chatbot's | yes | 11.02 against 16.44 |
| 5. Cost at most $0.07 a page | yes | $0.0209 (all 29 units) |

## Stratum D: chemistry

123 equations in 3 sections. Two sections are CC BY-NC-SA, so only totals are published.

| Arm | Chemically right (primary) | Silent harm per 100 | Spoken the same | `exact_lenient` |
|---|---|---|---|---|
| Candidate | 0.333 (41 of 123) | 18.70 (23) | 0.187 | 0.008 |
| Control | 0.333 (41 of 123) | 24.39 (30) | 0.187 | 0.008 |
| Chatbot, Opus | 0.024 (3 of 123) | 3.25 (4) | 0.008 | 0.008 |
| Chatbot, Haiku | 0.016 (2 of 123) | 4.07 (5) | 0.008 | 0.008 |

At least 0.80 right: not met. At least 5 points above the control: not met, they are equal. At most 1 silent harm per 100: not met.
With 123 equations, 0.333 has a 95% interval of about ±0.08.

**The chatbots' chemistry was not measured.** They wrote it as `\ce{...}`, which the registered scorer does not read, so only 7 of the
Opus chatbot's 123 equations could be compared. Do not quote their figures in this table as a result. No chatbot used
`\ce` in strata A to C.

## Departures from the plan

- The Opus chatbot reached its $10 cap after strata A to C. The owner raised it to $12.50 so that it could finish, before any
  ReadableSTEM result had been seen. The registration allows this.
- The strong-prompt arm stopped at its $9 cap; its comparison is on 17 units, none of them in stratum D.
- The rule for choosing Beamer slides was relaxed while the registration was a draft.

The run cost $21.98.

## What it does not show

- Run-to-run variation: each arm ran once.
- A difference of less than about 3 points on the primary, in either direction.
- What a particular screen reader says: "spoken" is ReadableSTEM's own speech.
- Scans, handwriting, Word files, or maths inside figures.

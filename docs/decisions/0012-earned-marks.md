# ADR 0012: A mark asks a person only for a reason that was checked

| Field | Value |
|---|---|
| Status | **Accepted 2026-12-05** |
| Date | 2026-12-05 |
| Decider | the maintainer of the plan (product and build decisions handed over 2026-11-10) |
| Follows | [0011](0011-flag-policy-withdrawn.md), [0007](0007-image-pages.md) point 12 |

## Decision

1. **One closed list.** `core/triage.REASONS` names every reason and every check code that can
   make a fix a required decision, each with a class (the file, the readers, the geometry,
   nothing made, under the line, a source, the layout, unproven, note). Every step asks one
   function (`triage.ask_if_checked`, over `asks` and `asks_check`). A code that is not on the
   list asks (nobody classified it); a test fails until it is a row.
2. **The model's confidence is a reason only for pictures.** For equations, tables and
   image-page readings it decides only whether the answer is read again by the main model.
3. **Notes, not decisions:** `equation.glyph_style_mismatch`, `equation.no_text_layer`, the
   style comparisons, and the headings' weak-evidence and repeated-group checks. They are still
   written and shown as notes.
4. **"Not an equation".** Only the main model's verdict counts. A cheap verdict is read again.
   A verdict the main model could not confirm gets the check `not_equation_unconfirmed`, which
   asks. Where the box holds typed characters the box becomes text, through
   `pipeline/not_equation.to_text`, the one function the reviewer action also calls. A display
   block with no typed characters goes to the figure step. Neither is a decision.
5. **Pictures:** a picture that is under the line after the main model stays a required
   decision.
6. **Unchanged:** `decoration_unproven` (see the result file of the step), the escalation from
   the cheap model to the main model, `single_reading`.

## Why

The decisions a person was asked for were mostly not wrong. On the 28 stored step-0 reports
(counts only) the required decisions fall from 334 to 154 and the share of them that sit on a
fault the readers listed rises from 38.2% to 48.6% (strict). The cost is recall: of the 240
listed faults, 101 sat on a required decision before and 68 sit on one now (42.1% to 28.3%).
A reason a person cannot act on is a note.

## What stays

Stored results keep their stored tiers and still show words for every old code
(`web/messages.py`). `data/eval/burden-corpus.json` must be re-made when the rule is released
(`readablestem eval burden`); that replay was not run here.

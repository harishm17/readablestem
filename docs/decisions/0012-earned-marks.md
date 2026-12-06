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
   list asks (nobody classified it); a test fails until it is a row. The list is closed in
   code too: a step sets the tier `required` only through `triage.required(code, kind)` (and
   `triage.add_source(fix, name, code)`), which refuses a code that is not a row that asks for
   that kind of fix. The test that scrapes the codes finds the modules that can emit one from
   what they contain, not from a list, and checks the code against the kind it is raised on. A
   person's own edit (`web/page_edits.py`) is no step: the person is the decision.
2. **The model's confidence is a reason only for pictures.** For equations, tables and
   image-page readings it decides only whether the answer is read again by the main model.
3. **Notes, not decisions:** `equation.glyph_style_mismatch`, `equation.no_text_layer`, the
   style comparisons (an equation's and a table's `style_mismatch`: a heuristic about a font),
   and the headings' weak-evidence and repeated-group checks. They are still written and shown
   as notes. The one style difference that asks is `course_notation_mismatch`: a letter the
   course's notation memory has settled (what the instructor stated) written in another style
   than the course says. That is held against something the file's owner said.
4. **"Not an equation".** Only the main model's verdict counts. A cheap verdict is read again.
   A verdict the main model could not confirm gets the check `not_equation_unconfirmed`, which
   asks. The verdict is the trigger, and one rule then decides the route (`not_equation.is_prose`,
   stated once in that module): typed characters that are prose (word-like letter runs, lines of
   ordinary length, not mostly symbols) become text, through `pipeline/not_equation.to_text`,
   the one function the reviewer action also calls. A display box with no characters, or with
   characters that are not prose (a drawing's labels, spaced single letters such as `A B C D E`, a scatter of letters), goes to the figure
   step, described by the main model with its characters in reach. Neither is a decision. A box
   that can be neither (a table's cell, a box inside a line with no prose, a mark gone from its
   line, a block of an image page) keeps its decision.
5. **Pictures:** a picture that is under the line after the main model stays a required
   decision.
6. **A reading only the cheap model made is not delivered unconfirmed.** An equation whose last
   reader was the cheap model and that has no second reading to agree with it (page pass,
   witness) is read by the main model before its tier is decided, whether or not the text layer
   was compared with it (that comparison checks symbols, not structure); if the main
   model cannot be asked, the reading carries `fallback_not_reread` and asks. A figure goes to
   the main model first (nothing on the list holds a description against the file), and a
   description only the fallback model wrote asks for the same reason.
7. **Unchanged:** `decoration_unproven` (see the result file of the step), the escalation from
   the cheap model to the main model, `single_reading` (a cheap reading that a second reader
   agrees with and that failed no check).

## Why

The decisions a person was asked for were mostly not wrong. On the 28 stored step-0 reports
(counts only) the required decisions fall from 334 to 154 and the share of them that sit on a
fault the readers listed rises from 38.2% to 48.6% (strict). The cost is recall: of the 240
listed faults, 101 sat on a required decision before and 68 sit on one now (42.1% to 28.3%).
A reason a person cannot act on is a note.

## What stays

Stored results keep their stored tiers and still show words for every old code
(`web/messages.py`). `data/eval/burden-corpus.json` must be re-made when the rule is released
(`readablestem eval burden`); that replay was not run here. It will meet requests that were
never recorded (the main-model readings of point 6, the figure requests of point 4); the replay
counts them as "not recorded", not as a decision (`model_refused`).

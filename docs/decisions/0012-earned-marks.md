# ADR 0012: A mark asks a person only for a reason that was checked

| Field | Value |
|---|---|
| Status | **Accepted 2026-12-05**; the route of point 4 (words or a figure by rule) is superseded 2026-12-29: the page reader's reading stands, or a person decides |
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
   `triage.add_source(fix, name, code)`). What is checked where:
   - *At test time* (`tests/test_web_review_messages.py`): every code the pipeline can emit, as a
     check code or a reason, is a row (the test finds the modules that can emit one from what
     they contain, not from a list), and every call of `required` / `add_source` that names its kind
     (`Kind.EQUATION`, written out) is given a pair that is a row that asks for that kind
     (`triage.reason_of(kind, code)`, `row.asks`): a note, or a code the list does not hold for
     that kind, fails the test. A call whose kind is computed (the fix's own, an element's:
     `ltx_reader.needs_decision`, `notices`, `table_math`, `decoration`) is covered by the codes
     it can receive, which the test states and checks the same way, and a new such call fails
     until it is stated.
   - *At run time*: `required` and `add_source` given a pair the list does not hold, or holds as
     a note, still ask and log an error; `asks` and `asks_check` given a code the list does not
     hold for the kind ask and log it (once a process for each element), and a note is a note.
     Each log carries the kind, the code and the element id and job id where the caller has them
     (ids and codes only). None of them raises out of a step or `source/convert.py`: a job does
     not fail for a reason a person can decide.
   A person's own edit (`web/page_edits.py`) is no step: the person is the decision.
2. **The model's confidence is a reason only for pictures.** For equations, tables and
   image-page readings it decides only whether the answer is read again by the main model.
3. **Notes, not decisions:** `equation.glyph_style_mismatch`, `equation.no_text_layer`, the
   style comparisons (an equation's and a table's `style_mismatch`: a heuristic about a font),
   and the headings' weak-evidence and repeated-group checks. They are still written and shown
   as notes. So is `course_notation_mismatch`, a letter the course's notation memory has settled
   written in another style than the course says. It asked until 0.5.42; the symbol is the same
   one, and the note offers the course's style.
4. **"Not an equation".** Only the main model's verdict counts. The main model reads every
   box first, so a cheap verdict exists only when the main model could not be asked: it gets the
   check `not_equation_unconfirmed`, which asks. The verdict is the trigger, and the page then
   decides the route (`not_equation.is_prose`, stated once in that module): letter shape cannot
   tell `I am a TA` from `AB AC BC`, so layout records whether drawing ink lies in or against the
   box (`Element.ink_near`: a drawn shape or line, or a figure's box, within one text height of
   the box: the line height of its characters, their font size, 30 pt at most. Not drawings: a
   fill that holds the box with room on every side, whatever its size; a line over the box
   along its own direction, such as a header or table rule, an underline or a margin bar; a
   line that is the box's own edge and much longer than it. A short stroke beside the box, or a
   side of a figure drawn as lines, is a drawing). Where it is unclear the box is the drawing's.
   A box with no ink near it that is not two or more single characters set apart (`A B C D E`),
   whose typed characters have letters and are not mostly symbols, becomes text, through
   `pipeline/not_equation.to_text`, the one function the reviewer action also calls. A display
   box with drawing ink at it (a drawing's labels), with no characters, with characters that
   are mostly symbols or have no letters, with two or more single characters, or a scatter of
   short merged lines, goes to the figure step, described by the main model with its characters
   in reach. Neither is a decision. A box that can be neither (a table's cell, a box inside a
   line with no prose, a mark gone from its line, a block of an image page) keeps its decision.
5. **Pictures:** a picture that is under the line after the main model stays a required
   decision.
6. **The main model reads first, everywhere; a reading only the cheap model made asks.**
   Equations, figures, tables and image pages go to the main model first (a tiny figure at low
   image detail); nothing in the marks list asks the cheap model to start, and there is no escalation
   from it. (The layout page order, `page_order.py`, on in production, is decided by the cheap
   model alone, outside the marks list: it can drop lines as furniture, bounded by
   `FURNITURE_SHARE`, and asks nobody.) The
   cheap model reads as the router's fallback when a main call fails, and as a second reader
   (the page math pass, the page witness). A reading only the fallback
   model made, which no second reader of another model agrees with (the cheap model agreeing
   with itself is no check), carries `fallback_not_reread` and asks
   (equations whether or not the text layer was compared: that comparison checks symbols, not
   structure; a figure's, a table's, an image page's whatever its checks say, since nothing on
   the list holds a description, a structure or a page against the file; a "not a data table"
   verdict included). The read the main model owes is not made up for by another call: when the
   budget refuses the main call (`BudgetExceeded`) the element is not read at all, a failed fix
   with a `budget_*` reason, which asks (`NOTHING_MADE_PREFIXES`); when the budget refuses only
   the fallback's call, the same. A resumed job asks the main model again: an answer
   is kept under its own question, which names the model, and the main model gave none
   (`run._CachedClient`).
7. **Unchanged:** `decoration_unproven` (see the result file of the step; since 2026-12-22 a
   note: the picture is written with words instead). Withdrawn: the cheap
   start, the escalation, the skipped second reading (`single_reading`) and `Fix.escalation`,
   which no step writes any more; stored results keep their rows and words.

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

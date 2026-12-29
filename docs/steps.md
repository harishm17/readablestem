# From a read page to decisions

What happens to a document between the page reader's answer and the finished HTML: the order of
a conversion, how equations and figures are checked, and what makes the app ask a person.
How a page is read is in [page-reader.md](page-reader.md), tables are in [tables.md](tables.md), the
file that comes out in [output.md](output.md). The detail of each check is in the docstring
of its module; this page says how they fit together and what must not change.

## The order of a conversion

`pipeline/run.py`, `convert_pdf`. A LaTeX or Word file takes another way ("Word and LaTeX files").

1. **Facts.** `layout/page_facts.py` says what each page is and which pages the page reader takes.
2. **Reading.** `page_reader_pass.read_pages` reads those pages. A page that could not be read is kept
   as a picture with the words the PDF stores, and the pages kept for one reason are one decision.
3. **Comparison with the file.** What the reader wrote is held against the page's own text
   (`page_reader_layer_check`), then paragraphs and lists cut by a page end are joined (`page_joins`).
4. **Steps.** Equations that still need a reading and figures of a source file go to
   `equation_step` and `figure_step`, in a thread pool (`MODEL_CONCURRENCY`).
5. **The whole document.** Characters a font stores wrongly ("Glyph checks"), then decoration, then
   the tiers and labels of the decisions (`core/triage.py`).
6. **Assembly.** `assemble.render_html` writes the file, and a check looks for text of the pages that is
   not in it. With `FEATURE_SECOND_LOOK` on, a second look at the finished pages may add decisions.

Things that hold, whatever you change:

- **Pictures are cut on the calling thread.** PyMuPDF is not thread-safe; only model calls are in the pool.
- **`believe_fonts` comes after every formula has a reading.** It needs the readings of the whole document.
- **The page is rendered again after anything that adds a decision**, so the file and the review agree.
- **A step that raises costs one item, not the document**: its fix is FAILED with `internal_error` (or
  `crop_error`), the picture stays and a person is asked. A configuration error stops the run.
- **At a spending limit nothing more is sent.** The rest is FAILED with `budget_<scope>`, the
  document is still assembled, and the result says what stopped it (`stopped_by`).
- **Paid answers are used once.** Identical questions in one document are asked once
  (`_SharedAnswers`). The web app also keeps usable answers for a rerun (`_CachedClient`), keyed by
  everything that was sent, so a changed prompt or picture is a new question.
- **A progress callback that raises ends the run.** Cancelling works that way.

## Word and LaTeX files

`source/convert.py`. The upload is unpacked into a private temporary folder. LaTeX is read by LaTeXML
and Word through pandoc, both in a sandbox (docs/security.md), and LaTeX one file at a time.
Text, equations and tables come from the file, so no model reads them; only figures go to a model,
in `figure_step`. Every element has page 0, because there are no pages.

A source that cannot be read whole fails with a code and nothing partial is kept: a document with a hole
nobody was told about is worse than none. A result made this way always carries the notice
`source_not_compared`, because there was no printed page to compare it with.

## Equations

### Which equations are read again

On a typed page the reader's LaTeX is used as it is, if it converts. It was read with the
page's text beside it and is compared with that text afterwards. The equation step
(`equation_step.transcribe`) reads a picture of one equation in these cases:

| Case | What the step's reading does |
|---|---|
| A display equation on a page with no text of its own (scan, photo, handwriting) | It checks the reader's reading. Agreement passes the check `equation.page_reading`; disagreement is a required decision that shows both (`reader_crop_mismatch`) |
| A display equation whose LaTeX does not convert | It is the reading |
| A region a reviewer marks as an equation, or a table cell with maths (`web/reread.py`) | It is a proposal. The cost is reserved first, against the job's and the day's limits |

Agreement counts only when the page was read by a different model (`Element.page_model`). One model
reading one picture twice makes the same mistake twice.

An inline formula always takes the page reader's LaTeX. One that does not convert stays in the text as LaTeX in
square brackets, and asks (`inline_math_invalid`).

### The question

The main model (`settings.model_for("equation")`) is asked first and once. If the service gives no
answer, the fallback model is asked; its answer stands as a note, or as a decision
(`fallback_not_reread`) when nothing else holds it.

It gets the picture and about 600 characters of the text around it, marked as document text and not as
instructions. **It never gets the characters the PDF has for the equation**: they are what its answer is
checked against, and a model that has seen them repeats their errors.

LaTeX from a model or a person always goes through `equation_step.read_latex` before
anything else. It writes chemistry (`\ce`) out as plain LaTeX and removes wrappers.

### Making MathML

`pipeline/validate.py`. MathML is made in one place, `safe_latex_to_mathml`, for equations, table cells
and review edits, so all of them are held to the same rules:

- `check_latex` accepts a list of known commands and refuses everything else. The converter
  (latex2mathml) copies a command it does not know as text, turns some into attributes, drops what follows a
  `%`, and does not escape `\text`. None of that raises an error, so an unknown command must not reach it.
- `check_mathml` checks the result: known elements only, the right number of children, no
  leftover LaTeX, no empty token, no lost row.

To allow a new command, add it to the lists in `validate.py`; the conversion test then covers it.

### Comparing with the PDF

`equation_step.layer_checks` compares a reading with the characters the PDF has under the equation. The
same function checks a reviewer's typed edit, so both see the same warnings.

| Compared | Code | Asks? |
|---|---|---|
| Letters, digits, Greek, by count | `symbol_mismatch`, `text_layer_mismatch` | yes |
| Numbers; capital and small letters | `number_mismatch`, `case_mismatch` | yes |
| Minus, plus, relations, arrows (`signs.py`) | `sign_mismatch` | yes |
| Chemical species (`chem_check.py`) | `species_mismatch` | yes |
| Hat, tilde, check, breve | `accent_mismatch` | yes |
| Bold, script, double-struck | see "Letter-style check" | no |

`core.triage.REASONS` decides what asks; if this table and that list differ, the list is right.
The comparison counts characters. It cannot see a structure that is wrong with the right
characters in it, such as a term moved from one side of a fraction to the other.

When there is nothing to compare with, the reading says why: `no_text_layer`, or a passed check
`equation.not_compared` with its cause. That is recorded, so a report can say how many equations were
never checked.

### Letter-style check

Whether a letter is bold, script or double-struck is compared with the PDF's fonts
(`text_layer_style`). A difference is a note (`style_mismatch`, `glyph_style_mismatch`, `style_cosmetic`), never a question:
fonts often do not say what they draw, and most such questions had nothing wrong behind them.

### Glyph checks

Some fonts store the wrong character for what they draw: a journal's font may store "¼" for its
equals sign. Every formula set in it would then differ from the PDF and ask. `believe_fonts` compares
all readings of the document with their fonts. When at least three texts (`text_layer_compare.WITNESSES`)
contradict a font about one character, that character is treated as unknown in the whole document and the
checks are made again. The document gets the notice `signs_misnamed`. Without this rule one bad font
makes every equation a decision.

### Course notation

An instructor can list a course's symbols ("bold d is a vector"; docs/web.md, "Courses and
notation"). `pipeline/notation_memory.py` uses the list in three ways:

- **As a hint to the model**, in the fenced data and never in the instructions, because it is text a user
  wrote. The prompt is then `equation_notation`; without a list the request is unchanged.
- **As evidence about style.** A letter the course always writes bold, read as a plain one where the PDF
  shows no bold at all, gets the note `course_notation_mismatch`.
- **In speech.** A bold d is read "vector d".

A single bold letter in running text becomes `\mathbf{a}` without a model call, course or no course.

### Equations as pictures

An equation that is an image in the PDF has no characters, so nothing in the file confirms the
reading. It is accepted with the note `no_text_layer`, and asks only when the model's own
confidence is under `ABSTAIN_CONFIDENCE`.

## Figures

`figure_step.describe` makes one call for a figure's alt text and, where the picture holds more than that,
a longer description, the data of a chart, or a copy of the writing in it. On a PDF page the page reader describes the figures
itself; this step describes those of Word and LaTeX files. The checks and limits of what is kept
(`figure_details.py`) are the same for both.

- **Exam mode** (the box "this is an exam" at upload) never keeps a trend or a table of values, because they
  can be the answer. Only writing and tables that are printed in the picture are copied.
- **An answer cut off by the output limit** is asked for once more with a higher limit, and after that only
  for the alt text.
- **A tagged PDF's own alt text** is proposed when the model gives none, and asks
  (`source_alt_unchecked`).
- `check_alt` refuses alt text that is empty, too long, a file name, a placeholder or markup. A copy of the
  caption, or a text that begins "image of", is a note.

What asks: the model was unsure what the picture shows, writing in the picture was lost
(`picture_writing_lost`), or the values of a chart cannot be found in the text (`values_not_in_text`).

### Printed or estimated

The numbers of a chart are either printed in it or judged from its axes, and a reader has to be told which.
`figure_details.value_basis` calls them printed only when the model says so and the text of that
region holds them. All others are written as "approximate" or "(estimated)".

## Status and review tier

Every item ends as one `Fix`. The first rule that fits decides:

| What happened | Status | Review |
|---|---|---|
| No usable answer from any model | FAILED, `model_<outcome>` | required |
| The model says it is not an equation | ABSTAINED, `not_equation` | see below |
| The model was too unsure to answer | ABSTAINED, `low_confidence` | required |
| The LaTeX or alt text is invalid | FAILED, `invalid_latex`, `invalid_alt` | required |
| A failed check that asks | NEEDS_REVIEW | required |
| Nothing could be compared and the confidence is under `ABSTAIN_CONFIDENCE` | NEEDS_REVIEW, `below_accept` | required |
| Anything else | ACCEPTED | optional if there are notes, else none |

A figure has one difference: under `ABSTAIN_CONFIDENCE` it still shows its proposal when a copy of the
picture's writing was kept.

FAILED and ABSTAINED items keep their picture in the student's file, marked "Not converted".

"Not an equation" from the main model is believed, unless the page reader has LaTeX for the same box: that
reading then stands and the disagreement asks (`page_reading_mismatch`). A reviewer
can say the same on the review screen (`web/page_edits.py`): the characters go back into the text as words, or the
screen gives the reason it cannot.

### What asks a person

`core/triage.py` holds the only list, `REASONS`: each check code, for each kind of item, with why it asks
or that it is a note. Every counter and the review screen use it.

- **A code that is not on the list asks**, and is logged. A new check can be forgotten without an error being hidden.
- **The model's confidence is almost never a reason.** It counts only where nothing else could check the
  reading. Asking on confidence alone sent reviewers to correct items and passed wrong ones.
- **One cause is one card.** Places on a page with the same doubt share a `group_key`.

## Speech

`speech.mathml_to_speech` turns MathML into words for the review screen and Listen, with no model.

- **A word is said only when the expression itself says it.** `x^2` can only be a power and is "x squared";
  a raised mark that may be a label is "superscript". Two things that are printed differently never sound the same.
- **It is a reviewer's aid, not a screen reader.** It is never put into the file as a label, which would hide the structure of
  the formula from a screen reader (output.md, "Shape for screen readers").
- A stored reading keeps the `SPEECH_VERSION` it was made with and is made again when that changes, unless a
  person wrote it. Raise the version when a change alters what is said.

## Privacy

Checks, reasons, notices and logs hold codes and counts, never words of the document. An exception is
logged by its type only, because its message may quote the file. Keep it so when you add a check: these
records outlive the document.

## Settings

All are in `config.py` with their defaults; production's values are in `ops/production.profile.toml`.

| Setting | What it does |
|---|---|
| `ABSTAIN_CONFIDENCE` | Under it, a reading nothing could check asks a person |
| `MODEL_CONCURRENCY` | Model calls at once in one job |
| `MAX_USD_PER_JOB`, `MAX_MODEL_CALLS_PER_JOB`, `MAX_MODEL_CALLS_PER_PAGE` | Limits of one job |
| `FEATURE_SECOND_LOOK` | The second look at finished pages |
| `FIGURE_MODEL_MAX_EDGE_PX` | Sends figures smaller than they were cut |

## Checking a change

- A prompt is a file in `models/prompts/`. Its version is a hash of its text, so any edit makes
  new questions, which the test corpus has no recorded answers for ([eval.md](eval.md), "Recording and replay").
- `readablestem eval burden --against data/eval/burden-corpus.json --same` converts the corpus from recorded answers, at no cost, and
  names every page whose words or decisions changed.
- The unit tests are named after the modules: `tests/test_steps_*.py`, `test_speech*.py`, `test_signs.py`
  and others. A failed check must be shown to ask, or not, through the status of the fix.

## Known limits

- An equation on a scan, a photo or a handwritten page has nothing in the file to be compared with.
- The sign check counts. A minus sign moved to another term is not seen, nor is one typed as a hyphen between two letters.
- An unusual but correct LaTeX command fails until it is on the list.
- `<`, `>` and `&` inside `\text{}` are refused even where they are right: in a model's answer they are
  more often a mistake or an attempt to inject markup.
- The numbers inside a figure's long description are not checked, only those of its data table.
- Speech does not say "f of x", and reads a reviewer's typed equation without the course's words for its letters.

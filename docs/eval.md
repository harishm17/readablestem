# Evaluation

How a change is checked against the test corpus, how the corpus and its recorded answers are kept,
and what the published numbers leave out.

Two different things are measured:

- **That a change alters only what it was meant to.** The test corpus is converted again from recorded
  model answers, and each page must say the same words and ask for the same decisions as the committed
  record (`eval burden --same`). CI runs it on every pull request that touches the pipeline. It costs nothing and
  does not measure accuracy.
- **How good the output is.** Those are the published results. Each is one run on documents chosen and
  registered beforehand. They are listed in [results.md](results.md); the newest measure of whole pages is
  [eval-whole-pages.md](eval-whole-pages.md).

Older commands scored single steps against answer keys (`eval pipeline`, `eval gate`, the `gold` builders). They and the page that
explained them are at the git tag `evals-component-2026-12`; registrations that cite a heading of this page mean
that version.

| Registered result | Report |
|---|---|
| fresh5, 2026-11-04: 26 documents, 1,715 equations. No difference this set can detect from the Opus chatbot (0.840 against 0.836) | [eval-equation-fresh5.md](eval-equation-fresh5.md) |
| fresh4, 2026-10-26: 15 papers, 1,600 equations; fresh3, 2026-10-23: 15 papers | in git, [history.md](history.md) |
| Real-world held-out part, 2026-10-21: 15 arXiv papers, 1,826 equations | [results.md](results.md#earlier-held-out-and-development-results) |
| First registered result, 2026-10-14: 15 OpenStax sections | [PROOF.md](../PROOF.md) |

## The test corpus

The files are listed in `tests/workflows/corpus/corpus.json` and read through `eval/corpus.py`. An entry is one of
three kinds:

| Kind | What it is |
|---|---|
| `public` | A file on MIT OpenCourseWare or arXiv, fetched into `.cache/corpus/` and refused if its SHA-256 differs |
| `committed` | A file in the repository: made for it, or someone else's under an open license |
| `builder` | A file a script in `tests/workflows/builders/` makes when it is asked for |

Rules for adding a file:

1. Nothing from an instructor's course or a user's upload, ever. The manifest does not load with a local path or
   a URL outside the allowed sites.
2. Someone else's file is committed only under CC BY 4.0, CC0 or public domain, with its credit in the manifest and
   the corpus README. CC BY-NC-SA files are fetched, never committed, **and so are the model's
   answers about them**, because an answer repeats what the file says.
3. An address names one version (arXiv `v1`), so the bytes cannot change under the test.

A gold file gives a page's blocks in reading order with a role each. For someone else's file it
stores positions and hashes instead of text, so a different file or a changed text extraction fails with an error instead of
being scored against the wrong words.

```bash
uv run python -m readablestem.eval.corpus check            # no network
uv run python -m readablestem.eval.corpus check --fetch    # also fetch the public files
uv run python tests/workflows/builders/record.py list      # the built files and what each shows
```

### Recording and replay

The workflow tests (`pytest -m workflow`) upload corpus files to the real app with production's settings
(`ops/production.profile.toml`) and convert them from recorded answers. Nothing is sent to a model. A question the
recording does not hold fails the test and names the step and what changed since: the prompt, the model or the picture.

The answers are in two files, by the license of the file they were read from:

| File | Answers about |
|---|---|
| `tests/workflows/corpus/answers.jsonl.gz`, committed | files made here and openly licensed ones |
| `.cache/corpus/answers.jsonl.gz`, not committed (`CORPUS_CACHE` moves the folder) | the CC BY-NC-SA files |

CI does not have the second file. A test that needs it is skipped there and says why, so **a green CI has not
replayed those files**; run the corpus where the file is before a large change.

How many answers each file still lacks is read from the record of `eval burden` (`harness.OWED`). The test fails when
a file lacks more or fewer than that.

After changing a prompt or anything else that is sent to a model:

```bash
uv run python scripts/corpus_refresh.py --check                # replay; write nothing
uv run python scripts/corpus_refresh.py                        # replay; drop answers nothing read
uv run python scripts/corpus_refresh.py --live --max-usd 0.50  # pay for what is missing
```

Only `--live` spends. It needs `--max-usd`, at most $1.00, and past that a missing answer stays missing.

A workflow test that a known open fault makes false is marked `@harness.finding("F-nnn")`. The mark is strict: the
fix makes the run fail until the mark is removed too.

### The hostile-input set

`tests/workflows/hostile_set.py` lists files made to hurt the app, each with the one way it must end: refused with a
named code, held so that its pages can be chosen, or converted or failed with a named code. For each file
`test_wf49_hostile_input.py` checks that

- it ends that way, within its limits of processor time and memory;
- a second person's document, uploaded behind it, is still converted;
- nothing planted in it runs or reaches a page, a download or a log line.

A source file runs under each sandbox the machine can start. A reader added to the app adds its hostile cases
in the same change. Not covered: whether text in a file that addresses the model steers its answer; the set shows only that the
output is safe.

## `eval burden`

What a page asks of the person who reviews it, and what it says. `eval/measure.py` converts every upload of the corpus as
the worker does, each in its own process, from the recorded answers; `eval/burden.py` makes the report.

```bash
uv run readablestem eval burden --against data/eval/burden-corpus.json --same   # what CI runs, in two halves
uv run readablestem eval burden --only s15_charts_figures                       # one file
uv run readablestem eval burden --out data/eval/burden-corpus.json              # make the record again
```

**A decision is what the review screen counts**: `core.triage.decisions`, a required fix, or a group of them with one
cause. The screen, the document list, the weekly report and this command use that one function. Do not count another way.

The report gives decisions a page for the whole set, for each document and for each kind of page (scan, slide, dense maths, table,
figure, ordinary text), with their reasons. An upload that lacks a recorded answer is left out and named, because its
failed item would be the recording's and not the conversion's.

With `--same`, two things must equal the record:

- each upload asks for exactly the same decisions on the same pages, neither more nor **fewer**, since a rule that stops
  asking about an error is a change too;
- each page says the same (`eval/content.py`): headings, paragraphs, table rows, picture descriptions and
  equations as spoken words. This finds a lost heading or a minus that became a plus.

Without `--same`, the bar is that neither the set nor a kind of page asks for more than the record, and that no
decision of the two highest risk bands has become an optional note.

| Exit | Meaning |
|---|---|
| 0 | The bar is met, or no record was given |
| 1 | It is not; the lines above name each page |
| 2 | Not judged: other documents, or nothing could be measured |

When a change is meant to alter pages, make the record again **on a machine that has both answer files** and commit it with the change. The
difference in the record is then what a reviewer reads. Never edit the record by hand. Fewer decisions is not
better by itself: read it together with what is wrong on the pages.

The corpus was chosen to cover kinds of documents and the pipeline was built while looking at it, so no figure from it
may be published. It has no LaTeX or Word source with recorded answers and no document near the page limit.

## The same file gives the same document

A replay is worth something only if the machine does not matter. The rule (`core.types.NotFinished`):

- A budget counts work, such as items read or cells tried, which is the same everywhere.
- A clock, a memory limit or a spending limit may only **stop** a step, and a step that stops writes a "not finished"
  fact. It never changes a page in silence.

`tests/test_determinism.py` lists every place the conversion reads a clock and why. A new one fails the test until it is
added there. The slow check converts the corpus twice, once held back to a quarter of the speed, and is run by hand
before a release: `uv run pytest -m slow tests/test_determinism.py`.

## Rules for a measurement that will be published

- Split by document, never by page. Prompts, thresholds and rules are tuned on the development side only.
- Write down the documents, the scorer, the settings and what counts as success, and hash it, before any system runs.
- Run it once for a version. If it misses its bar, the bar stays and no held-out page is opened.
- A held-out set that was used to choose between designs is development material from then on.
- Give every number with its sample size and an interval.

## The public demo

The page at `/demo` is OpenStax *Physics* 2.3, converted with the real models and shown as it came out, with its
mistakes. The files are in `src/readablestem/web/demo/`.

```bash
uv run readablestem demo build --page 2-3-position-vs-time-graphs --profile production --max-usd 1.50 --answers FILE
uv run readablestem demo rerender report.json source.pdf index.html   # in that folder: new output, same answers, no cost
```

Only a book under CC BY is accepted. A `--fake` build is marked as a placeholder, and `ops launch-check` reports it.
What to do after a new demo is in [web.md](web.md), "The demo and the public pages".

## What the numbers do not show

- **Small samples.** With 30 equations, one equation is 3.3 points, and a score of 0.80 has a 95% interval of about
  0.63 to 0.90.
- **Clean input.** The OpenStax sets are printed from web pages: one renderer, one column, no noise. Real documents
  score lower.
- **The scorer's ceiling.** The primary equation score compares structure. A perfect transcriber gets 0.83 on the development
  sample, because five correct readings are written another way.
- **The judge of figure descriptions was a model.** It was not checked against people, and says nothing about
  whether a description helps a blind student.
- **Automatic checks of the HTML** find only what a machine can. Zero violations does not mean a page
  works with a screen reader.
- **No conformance claim.** None of these numbers shows conformance with WCAG or any other standard.

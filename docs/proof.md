# One-command reproduction (`make proof`)

`make proof` (or `uv run readablestem proof`) turns the recorded run in `proof/bundles/` into
`PROOF.md`: every table, with its intervals, its limits and the license notices. It needs no
API key, no network (after the one-time table-model download described below) and no money, and it writes the same bytes on every machine that has
the dependency versions in `uv.lock`.

`PROOF.md` states what a machine can measure about ReadableSTEM's output on a set of OpenStax
sections. It does not measure conformance with WCAG or any other standard, and nothing in it
is a claim that a document is accessible. ReadableSTEM assists a person who makes course
material accessible.

## Quick start

```
git clone <this repository> && cd ReadableSTEM
make proof            # replay: uses the recorded run; no key, no network, no cost
make proof-check      # only check the pins and the hashes of the recorded run
make proof-list       # the proof sets in proof/sets/
```

`uv` and Python 3.12 or newer are the only requirements (`uv sync` runs by itself on the
first `make`). A clean machine can use the container instead (see "Container" below).

### Reproduce the published run: the tag

The published `PROOF.md` is the replay of the recorded run with the pipeline as it was when
the run was recorded. That commit carries the tag `proof-heldout-2026-10`. Later commits
change the product (every change to a model request is a request the recording has no
answer for), so the replay is pinned to the tag:

```
git checkout proof-heldout-2026-10
make proof            # writes PROOF.md; `git diff PROOF.md` shows nothing
```

### The table-structure model is an input of the replay

The recording was made with the SLANet-plus table-structure model (7.5 MB, Apache-2.0)
present. The pipeline builds its model requests from the tables that model recognizes. The
file is not in the repository. Without it the pipeline falls back to PyMuPDF's own grid,
asks for different model answers, and the replay stops with exit code 5
(`document.run1: 64 request(s) have no recorded answer`). The command prints
`table structure model not found` just before it fails. A machine that happens to hold the
file in its user cache replays fine, which is why this is easy to miss.

Fetch it once before replaying (the download is checked against the SHA-256 pinned in
`pipeline/table_model.py`, and a different file is refused):

```
git checkout proof-heldout-2026-10
make table-model      # into the user cache, or into $TABLE_MODEL_DIR when that is set
make proof
```

The weekly CI job `replay` (`.github/workflows/proof.yml`) does the same at the tag, with `TABLE_MODEL_DIR` pointing at a
cached copy keyed by that checksum. With the file present, a replay on a clean runner (empty
home and cache, `uv sync --locked --no-dev`, Python 3.12, no browser, no print fonts) gives
the committed `PROOF.md` byte for byte.

On a later commit `make proof` may fail, and when it does it says so and names the tag; that
is not a defect in the proof, and re-recording or editing the bundle is not the fix.
`make proof-check` (the pins and the hashes of the recorded run, nothing replayed) works on
every commit, and CI runs it on the branch head and runs `make proof` at the tag.

## What a proof set is

A proof set is one JSON file in `proof/sets/` (`proof/sets/index.json` names the default). It
holds:

- the OpenStax sections (book slug and page slug) and how to rebuild their answer key from
  the OpenStax archive (`gold fetch`), with the retrieval date, whether retired editions are
  allowed, and optionally the archive release to read;
- the SHA-256 of the answer key's `manifest.json`, which lists the SHA-256 of every answer
  file: a changed or extra answer file stops the run;
- how often each task is repeated (`document`, `equations`, `headings`, `figures`);
- for a held-out set, the pre-registration file and its SHA-256, and the decisions that must
  be made before a live run (`signoff`);
- where the recorded run lives (`bundle`), the limits to print, and a suggested spend cap.

The development sample (`smoke-physics-2`, three Physics sections the pipeline was built on)
is the only set whose bundle is committed in this branch. It shows the command works end to
end. It is not a held-out result, and its report says so on top.

## Two modes

### Replay (default)

```
pins -> recorded run intact -> code identity -> replay every (task, repeat)
     -> compare with the recorded reports -> stages -> PROOF.md
```

The recorded run (the bundle) holds everything the outside world told the pipeline: each
model answer (and, in a recording made before 2026-12-14, each verdict of a second check that is
gone), each axe-core result, the PDFs that were printed,
and the identity of every equation and figure picture. Replay runs the real pipeline and
the real scoring code on those, so the layout analysis, the checks, the review triage, the
HTML assembly and the metrics are computed again from scratch. Then it compares every
metric and every cost with the numbers written when the run was recorded. If any differ,
the code in this checkout is not the code that made the recording, and the run stops
(exit code 4). `--allow-drift` writes the report anyway, with a banner that says so.

Replay refuses to run when:

| Situation | Exit code |
|---|---|
| a pin does not match (answer key, pre-registration copy, bundle hashes, bundle for another set) | 3 |
| the pipeline version, a prompt version, a model name or a setting that changes results differs from the recording | 4 |
| the replayed numbers differ from the recorded ones | 4 |
| the pipeline asks for a model answer the bundle does not hold | 5 |
| bad arguments, an unknown set, a missing cap for a live run | 2 |
| `--require-complete` and a part of the proof is not computed | 1 |

A replay never invents an answer: a request with no recorded answer is counted and stops
the run.

### Live

```
make proof-live MAX_USD=2 ENV_FILE=.env RECORD=proof/bundles/smoke-physics-2
```

Live needs `OPENAI_API_KEY` (read from the environment, or from `ENV_FILE` through
`uv run --env-file`; it is never printed or recorded), a hard spend cap `--max-usd`, and
Chromium for printing the PDFs and for axe-core:

```
uv sync --group browser && uv run playwright install --with-deps chromium
sudo apt-get install -y fonts-noto-core fonts-liberation     # the fonts the print uses
```

A live run can be made with Claude instead: `--provider anthropic` (with `ANTHROPIC_API_KEY`
in place of `OPENAI_API_KEY`; `--main-model` and `--cheap-model` choose the models, default
the Anthropic models in `config.py`). `--out` is then required, so that `PROOF.md`, the
report of the committed OpenAI recording, is not overwritten, and `--record` should name a
folder of its own:

```
make proof-live MAX_USD=2 ENV_FILE=.env RECORD=.local/bundles/claude PROOF_EXTRA="--provider anthropic --out .local/PROOF-claude.md"
```

The recording stores the provider and the models in its code identity (`model_provider`,
the effort settings, `main_model`, `cheap_model`) and in each report (`client`, `models`); a
replay of it needs no flag and takes the provider and models from the recording, whatever
`MODEL_PROVIDER` says. A recording made before the provider existed names none and is an
OpenAI recording. An OpenAI recording made before 2026-12-14 also holds the answers of a second
automated check that is gone (`"t": "verify"` rows); a replay skips them. The chatbot arms follow
the provider too (`--add-systems chatbot --provider anthropic`, "Recording the other systems"
below); without `--provider` they are the OpenAI arms and need `OPENAI_API_KEY`.

The default set (`smoke-physics-2`, three sections) recorded $0.28. A cap below that stops
the run before it finishes and writes nothing, so use `MAX_USD=0.50` or more; there is no
section filter: a live run always covers the whole set.

A live run:

0. sends one small request to the model API before any work, so a missing key, an empty
   balance (HTTP 429, `credit_balance_exhausted`) or a bad key (401) stops it at once and
   names the status and error code. It costs a fraction of a cent;
1. checks the pins; refuses a held-out set unless the checkout is clean, the pinned
   decisions are confirmed with `--confirm-signoff`, and the client is the real one;
2. fetches the answer key if the checkout has no committed copy, prints every section to
   PDF and builds every input before the first model call (a failed print or download stops
   the run with nothing spent);
3. runs every (task, repeat) once with the real models behind one spend cap, with
   `store=False` and no content in the logs, recording each answer;
4. calls the `record` hook of each stage (the chatbot and the parsers are recorded
   afterwards, with `--add-systems`);
5. writes the bundle (to `--record`, by default outside the repository), then replays it, so
   `PROOF.md` is always what `make proof` writes from that bundle.

A run in which any model call failed (the provider did not answer: `api_error` or `timeout`,
after the client's own retries) also stops with exit code 1 and writes no bundle, and the
message gives the HTTP status and error code. A failed call is not the system's answer, and
scoring it as one would turn an outage into a result. A refusal, or an answer that fails the
schema, is the system's answer and is kept. The runs that had finished stay in the `.partial`
folder; run the same command again with `--resume`.

A run that hits the cap stops with exit code 1 and writes no bundle: a budget stop is never
scored as if the document had been converted. With `--keep-finished` the runs that had
finished are kept instead (the one the cap stopped is dropped whole), the bundle says it is
incomplete, and `PROOF.md` opens with a banner saying how many planned runs are missing. `--fake` swaps in the offline fake client to
check the plumbing; its report carries a banner and a held-out set refuses it.

`--section-workers N` (default 1, how every registered run was made) converts N sections of
the document task at once, which shortens a live run (it waits on a hosted model: 8 sections
of 3 pages at 1 s a call took 79 s one after the other and 28 s four at a time, with the
same items; `scripts/bench_runtime.py sections`). The answers and the scores are those of
one after the other; the sections' wall-clock times are not recorded when N is above 1,
because each would include its wait for the others (layout is one PyMuPDF call at a time).
A replay always converts the sections one after the other, so it is the same whatever N the
run was recorded with.

A new live recording will not give the same numbers as the committed one. Model output
varies between runs; this is why the held-out set repeats its tasks and shows each run.

### Checking the sources

```
make proof-sources
```

fetches the answer key from OpenStax again and compares it with the pinned hash, then prints
the PDFs again and compares page counts and the text layer with the recorded PDFs (bytes
differ: Chromium stamps a creation date and fonts differ between machines). Scoring always
uses the recorded PDFs. This needs the network and Chromium (install them as under Live).
The report goes to `proof/PROOF-sources.md` (ignored by git; `OUT=<file>` changes it), not to
`PROOF.md`: the committed report is the replay of the recorded run, and this check's report
has a different body.

## The recorded run (`proof/bundles/<set>/`)

| Path | Content |
|---|---|
| `bundle.json` | set, date, code identity (pipeline and prompt versions, settings, commit), runs, PDFs, spend, and the SHA-256 of every other file |
| `answers/<task>.run<N>.jsonl` | model answers and axe-core results of one run (and, before 2026-12-14, second-check verdicts) |
| `reports/<task>.run<N>.json` | that run's report without per-item rows: the numbers a replay must reproduce |
| `media/pdfs/` | the exact PDF every system was given |
| `media/*.jsonl` | per equation and figure: picture identity, size, text layer, context |
| `systems/<arm>/` | other systems' outputs in the form `readablestem.proof.intermediate` defines |
| `gold/` | optional copy of the answer key (CC BY, with `ATTRIBUTION.md`) |

It holds content derived from CC BY OpenStax sections and nothing else: no keys, host names
or user data. Course material from other sources never goes into a bundle.

## The other systems and the other parts

The ReadableSTEM arm is in the bundle as model answers. Everything else in `PROOF.md` is
computed from files the bundle holds, by stages (`src/readablestem/proof/stages.py`):

| Stage | Module | What it reads |
|---|---|---|
| invented-content rate | `proof/invented.py` | ReadableSTEM's HTML (rebuilt by the replay) and the outputs below, against each PDF's text layer; rules in `eval/invented/` ([eval-invented.md](eval-invented.md)) |
| comparison with the chatbot recipe | `proof/comparison.py` | `systems/chatbot-*/` |
| comparison with open PDF parsers | `proof/parsers.py` | `systems/<parser>/` |
| human labels and judge agreement | `proof/labels.py` | not written: those labels are the author's, and none exist yet; the stage prints "not computed" |

`proof/systems.py` is the shared scorer: each output file is read by one reader
(`eval.invented.read`), its math converted the way ReadableSTEM converts its own model's LaTeX,
aligned to the gold equations by the document task's code, and its headings matched by the
headings task's code. The stages print the claims of preregistration section 8.3 (family A:
the chatbot, 5 comparisons; family B: each parser, 2 comparisons each, Bonferroni-corrected)
and every single-system number. Each claim table also prints the p-value of a paired sign-flip
test on the per-section differences. It is a robustness check, not part of the registered rule:
a "better" the sign-flip test does not support is written "higher by point estimate", and with
fewer than 10 sections no verdict is written ("not tested"), because a bootstrap over so few
sections only returns the sections' own extremes (`stats.sign_flip`,
`systems_tables.final_result`).

### Recording the held-out set

The held-out set (`heldout-2026-10`, registered in `proof/PREREGISTRATION.md`) is recorded in
three steps, each with its own spend cap, by one script:

```
ENV_FILE=/path/to/.env proof/record-heldout.sh     # ReadableSTEM $12, chatbot arms and judge $10
```

`PROVIDER=anthropic` does the same on Claude (Addendum 6: `ANTHROPIC_API_KEY` in the env file;
`A11Y_USD`, `CHAT_USD`, `CHAT_RUNS` and `CHAT_ARMS` set the caps and what the chatbot step
makes). The recorded Claude run was made in steps so that the number of runs of each chatbot arm
could be decided from the spend so far: `proof/record-chat-runs.py` records one arm for a number
of runs into the work folder with the same code, and `--add-systems chatbot --arms ...` then
judges the figure descriptions and adds the arm to the recorded run (Addendum 7).

It needs API credit, a clean checkout, Chromium and `make -C proof/parsers setup`, and nothing
else may call the API while it runs (an empty balance or a rate limit makes calls fail, and a
failed call is not a system's answer). Each step can be interrupted and started again:
`--resume` reads back the ReadableSTEM runs that finished, and the chatbot and parser steps skip
what they already recorded. Copy the result to `proof/bundles/heldout-2026-10/`, make that
set the default in `proof/sets/index.json`, and `make proof` writes `PROOF.md` from it.
The report of the development sample is then written with `make proof SET=smoke-physics-2
PROOF_EXTRA="--out proof/PROOF-development-sample.md"`.

### The part of the held-out run that needs no model

`proof/interim/INTERIM-heldout-2026-10.md` is built by `proof/interim/report.py` from the printed
PDFs, ReadableSTEM's headings task and the parsers' outputs committed under
`proof/interim/heldout-2026-10/`. It exists because the paid parts of the run could not be made
(no API credit); it compares ReadableSTEM's heading detection with the parsers' and scores the
parsers on equations, invented content and coverage, and it claims nothing else. It is not a
recorded run in the sense of the bundles above and does not replace one. It is a record of
what existed before the model runs; the recorded held-out run (on Claude, Addenda 6 and 7) is in
`proof/bundles/heldout-2026-10/` and its report is `PROOF.md`.

The committed report is a registered record (Addendum 5 pins its SHA-256), so, like the recorded
run, it is reproduced at the tag `proof-heldout-2026-10`, not by whatever commit is checked out:

```
make heldout-gold-at-tag                  # the answer key, fetched by the tag's own code (network to OpenStax, no model)
uv run pytest tests/test_proof_interim.py # replays report.py at the tag and compares the bytes
```

The test unpacks the tag, runs its `report.py` with the key the tag's code fetches, and requires
the tag's committed report byte for byte. `proof/verify-rename.py` (Addendum 8) shows that the
file in this branch is the tag's with only the product's name (and the hashes of changed
files) renewed. Without the tag or the key the test skips. `.github/workflows/proof.yml` (job `interim`)
fetches both and runs it, with a missing key a failure, on pull requests that touch `proof/`, the
scorer modules, the dependencies or the test, and weekly.

`make proof-interim` (after `make heldout-gold`) re-scores the same inputs with this checkout
and writes `proof/interim/rebuilt-here.md` (not tracked), never the registered file. It differs
from the registered report for two known reasons, neither of which changes a registered result:

- **The scorer converts each parser's LaTeX with the pipeline's converter**, which later commits
  changed on purpose (chemistry: bracket grouping and element symbols). mineru-basic's exact
  equations go from 238 to 241 of 1,369 (aligned pairs 647 to 649 of 1,179), and the rows,
  intervals and the unflagged count that follow from them move with it. The converter's output,
  not the parser's, is what changed; the other two arms stay at 0.
- **The rename of Addendum 8 changed the parsers' outputs but not the printed PDFs.** The
  outputs carry a footer line naming the product; the PDFs are binary and print the old name.
  Fourteen word 6-grams per section no longer match, so "PDF word 6-grams found in the output" is
  32,696 of 45,467 (was 32,906) for each of the three parsers.

Neither difference comes from a library version or the machine. At the commit that made the
rename, with the locked dependencies, the re-score already shows 32,696 and still 238 equations; the
three equations first appear with the chemistry merge (#17); and the replay at the tag reproduces the
registered file with today's locked dependencies.

### Recording the other systems

They are recorded into a finished bundle, each with its own cap, so a failure in one never
loses another:

```
# the chatbot recipe: one cap for the calls and the figure judge together
readablestem proof --set heldout-2026-10 --add-systems chatbot --max-usd 10
# the open parsers (CPU, hours, resumable; needs `make -C proof/parsers setup` once)
readablestem proof --set heldout-2026-10 --add-systems parsers
```

`--arms` limits them, and `--chat-runs N` makes N runs of each arm instead of the arm's own
number (the recorded run says how many were made, and the report reads that). The arms can be
added in steps, each with its own cap (an arm already in the recorded run is never run again):
`--provider anthropic` records the Purdue prompt on the main model (`chatbot-opus-purdue`,
the primary arm) and on the cheap model (`chatbot-haiku-purdue`), and judges the figure
descriptions with the main model (no refusal fallback), through the Messages API with the
same PDF, page images and prompt (`proof/chatbot.py`). With `--batch` the Claude arms and the figure judge go through the Message Batches API
(half the price, answered when the batch ends; `proof/chatbot_batch.py`): the same message per
section, each record keeping `cost_usd` at list price and adding `billed_usd`. The chatbot recipe repeats `niche/chatbot-runs` of the research
(`proof/chatbot.py`: the PDF as a file and a 150 dpi image of every page, one prompt, no
system instructions, `store=False`, at most 64,000 output tokens). A reply that was cut off
or empty is a failure of the section and is not asked again. The parsers run in
`proof/parsers` (a separate uv project, one pinned environment per tool); a crash, an empty
output or a 30-minute limit also scores the section as found nothing. Parser outputs are the
tools' Markdown exports (images in them cut to a marker). After `--add-systems` the bundle's
manifest is rewritten; a system that is already in it is never overwritten.

## Wording rules

The report builder refuses to write a file in which the words compliant, compliance,
verified, certified, guarantee or "WCAG conformance" appear outside a marked quotation. The
tool assists; the tables report agreement with an answer key and what a machine can detect.

## Container

`proof/Dockerfile` has two targets. `replay` (the default) holds the locked dependencies and
the repository, and needs no browser. `full` adds Chromium and the print fonts for
`--verify-sources` and `--live`.

```
docker build -f proof/Dockerfile -t readablestem-proof .
docker run --rm -v "$PWD/out:/out" readablestem-proof readablestem proof --out /out/PROOF.md

docker build -f proof/Dockerfile --target full -t readablestem-proof:full .
docker run --rm --env OPENAI_API_KEY -v "$PWD/out:/out" readablestem-proof:full \
    readablestem proof --live --max-usd 2 --record /out/bundle --out /out/PROOF.md
```

The container runs as a non-root user and keeps its working files in `/tmp`.

A dev container needs nothing more than a Python 3.12 image with `uv` installed (for
example the `ghcr.io/astral-sh/uv:python3.12-bookworm` image); then run `make proof`.

## Files

- `src/readablestem/cli/proof.py`: the command.
- `src/readablestem/proof/`: `registry` (sets and pins), `bundle`, `replay`, `runner`,
  `engine` (the flow), `stages`, `a11y_tables`, `report`, `document` (PROOF.md), `stats`,
  `goldinfo`, `sources`, `intermediate`; the other systems: `chatbot`, `judging`, `systems`,
  `systems_stage`, `systems_tables`, `invented`, `comparison`, `parsers`.
- `proof/sets/`, `proof/bundles/`: the sets and their recorded runs.
- `tests/test_proof_*.py`: offline tests of all of the above.

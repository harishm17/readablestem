# One-command reproduction (`make proof`)

`make proof`, at the tag `proof-heldout-2026-10`, turns the recorded run in `proof/bundles/` into
[`PROOF.md`](../PROOF.md): every table, with its intervals, its limits and the license notices. It
needs no API key and no money, no network after the one-time model download below, and it writes the
same bytes on every machine that has the dependency versions in that commit's `uv.lock`.

`PROOF.md` states what a machine can measure about ReadableSTEM's output on a set of OpenStax
sections. It does not measure conformance with WCAG or any other standard, and nothing in it
is a claim that a document is accessible. ReadableSTEM assists a person who makes course
material accessible.

## Reproduce the published run

The recording holds the answers to the requests the pipeline made when it was recorded, and later
commits ask the models something else, so only the pipeline of that commit can replay it. The
replay's code lives at the tag too: this branch holds the recorded run and the check of its hashes.

```
git clone <this repository> && cd ReadableSTEM
git checkout proof-heldout-2026-10
make table-model      # 7.5 MB, once: into the user cache, or into $TABLE_MODEL_DIR when that is set
make proof            # about ten minutes; writes PROOF.md, and `git diff PROOF.md` shows nothing
```

`uv` and Python 3.12 or newer are the only requirements (`uv sync` runs by itself on the first
`make`).

`make table-model` is not optional. The recording was made with the SLANet-plus table-structure
model (Apache-2.0) present, and the pipeline builds its model requests from the tables that model
recognizes. Without the file the replay stops with exit code 5
(`document.run1: 64 request(s) have no recorded answer`), after a line saying
`table structure model not found`. The download is checked against a pinned SHA-256.

The weekly CI job `replay` (`.github/workflows/proof.yml`) does the same on a clean runner and fails
when the file it writes is not the committed `PROOF.md`.

The replay runs the pipeline and the scoring code of the tag on the recorded answers, so the layout
analysis, the checks, the HTML and the metrics are computed again from scratch. It then compares
every metric and every cost with the numbers written when the run was recorded, and stops if one
differs. It never invents an answer: a request with no recorded answer stops the run.

## What else runs at the tag

Everything `PROOF.md` and the registration tell a reader to run is there, and
`git show proof-heldout-2026-10:docs/proof.md` is its manual:

| Command at the tag | What it does | Needs |
|---|---|---|
| `make proof SET=smoke-physics-2 PROOF_EXTRA="--out proof/PROOF-development-sample.md"` | the report of the development sample | nothing |
| `make proof-sources` | also fetches the answer key from OpenStax again, prints the PDFs again and compares both with the recording | network, Chromium |
| `make heldout-gold proof-interim` | the interim report of what needed no model (`proof/interim/`) | network |
| `make proof-live MAX_USD=N` | a new recording, with the models asked again; its numbers differ, since model output varies between runs | an API key, Chromium |
| `proof/record-heldout.sh` | how the held-out run was recorded, the chatbot arms and the open parsers included | an API key, Chromium |
| `docker build -f proof/Dockerfile .` | the replay in a container | Docker |

On any other commit `make proof`, `make proof-sources` and `make proof-live` only say that they run
at the tag. `proof/verify-rename.py` (Addendum 8) shows that the registered files in this branch are
the tag's, with only the product's name (and the hashes of changed files) renewed.

## Check the pins here

```
make proof-check                        # the default set
make proof-check SET=smoke-physics-2    # another set of proof/sets/
```

checks, on every commit and without running anything, that the answer key, the preregistration and
every file of the recorded run still have the SHA-256 they were recorded with. CI runs the same check
on every change (`tests/test_proof_committed.py`). Exit code 0: everything that could be checked
matches. 2: an unknown set or a bad argument. 3: a pin or a file does not match.

## What a proof set is

A proof set is one JSON file in `proof/sets/` (`proof/sets/index.json` names the default). It holds:

- the OpenStax sections (book slug and page slug) and how to rebuild their answer key from the
  OpenStax archive, with the archive release to read;
- the SHA-256 of the answer key's `manifest.json`, which lists the SHA-256 of every answer file: a
  changed or extra answer file fails the check;
- how often each task was repeated;
- for a held-out set, the pre-registration file and its SHA-256, and the decisions that had to be
  made before a live run (`signoff`);
- where the recorded run lives (`bundle`) and the limits its report prints.

There are two: `heldout-2026-10`, the registered held-out set and the default, and
`smoke-physics-2`, three Physics sections the pipeline was built on. The second is not a held-out
result, and its report says so on top.

## The recorded run (`proof/bundles/<set>/`)

| Path | Content |
|---|---|
| `bundle.json` | set, date, code identity (pipeline and prompt versions, settings, commit), runs, PDFs, spend, and the SHA-256 of every other file |
| `answers/<task>.run<N>.jsonl` | model answers and axe-core results of one run, and the verdicts of a second check the product no longer has |
| `reports/<task>.run<N>.json` | that run's report without per-item rows: the numbers a replay must reproduce |
| `media/pdfs/` | the exact PDF every system was given |
| `media/*.jsonl` | per equation and figure: picture identity, size, text layer, context |
| `systems/<arm>/` | other systems' outputs, one JSON per system and section |
| `gold/` | optional copy of the answer key (CC BY, with `ATTRIBUTION.md`) |

It holds content derived from CC BY OpenStax sections and nothing else: no keys, host names or user
data. Course material from other sources never goes into a bundle.

## Wording

The report never says compliant, compliance, verified, certified, guarantee or "WCAG conformance"
outside a marked quotation. The tool assists; the tables report agreement with an answer key and what
a machine can detect.

## Files

- `proof/`: the registration and its addenda, the sets, the recorded runs and the interim report.
- `src/readablestem/cli/proof.py`: `readablestem proof --check`.
- `src/readablestem/proof/`: `check`, `registry` (sets and pins), `bundle` (the recorded run's files
  and hashes) and `replay` (recorded model answers, which the eval answers files also use).

# Common tasks. Everything runs through uv; no global installs needed.
.PHONY: site sync test test-fast test-network lint fmt check ci-local gold gold-licenses eval-latex-check \
	table-model fuzz-tables proof proof-check proof-sources proof-live reproduce reproduce-rerun

# Sample gold set: 3 numbered sections of chapter 2 of OpenStax Physics (CC BY 4.0).
# Harish picks the real gold-set pages; override with e.g. make gold GOLD_CHAPTER=5.
GOLD_BOOK ?= physics
GOLD_PAGES ?= 3
GOLD_CHAPTER ?= 2
SAMPLE_PREDICTIONS = tests/fixtures/sample_latex_predictions.jsonl

sync:
	uv sync

# One command for a reader: gold files against their manifests, committed reports against
# the gold they were scored on, the scorer's ceiling, then the committed numbers. No API
# key, no network, no browser; a few seconds (eval/reproduce.py, docs/eval.md).
reproduce:
	uv run python -m readablestem.eval.reproduce

# The same, plus a re-run of the two tasks that call no model (headings, tables in local
# mode) compared with the committed reports. Needs network on the first run, Chromium
# (uv run playwright install chromium) and the fonts in docs/development.md.
reproduce-rerun:
	uv run python -m readablestem.eval.reproduce --rerun-offline

test:
	uv run pytest

# Unit tests only, in parallel (pytest-xdist): no Postgres, browser, network, live-model or
# slow tests. Much faster than `make test`; CI still runs everything.
test-fast:
	uv run pytest -n auto -m 'not postgres and not browser and not network and not live_model and not slow'

test-network:  ## live OpenStax API check (skipped by default)
	uv run pytest -m network

# The SLANet-plus table-structure model (7.5 MB), SHA-256 checked, into
# ~/.cache/readablestem/models (or TABLE_MODEL_DIR). Without it tables use PyMuPDF's grid.
table-model:
	uv run python -m readablestem.pipeline.table_model

# Upgrade check before any PyMuPDF bump: byte mutants of the repo's own fixtures through
# the probe and the table detector; fails if a file passes the probe and then kills the
# table step (docs/tables.md "Upgrade check"). Takes a few minutes.
fuzz-tables:
	uv run pytest -q -s -m slow tests/test_tables_fuzz.py

lint:
	uv run ruff check .
	uv run ruff format --check .
	uv run python scripts/dead_code.py

fmt:
	uv run ruff format .
	uv run ruff check --fix .

check: lint test

# What CI's static and pytest jobs run before you push: the suite on 3.12, the static checks on
# 3.14 too. The 3.14 environment lives in .local/venv-3.14 (ignored), so a file a newer
# interpreter refuses shows up here before CI.
CI_314 = UV_PROJECT_ENVIRONMENT=.local/venv-3.14
ci-local:
	uv sync --locked --group browser
	uv run ruff check .
	uv run ruff format --check .
	uv run ty check src
	uv run python scripts/dead_code.py
	uv run pytest -q --route-coverage
	$(CI_314) uv sync --locked --group browser --python 3.14
	$(CI_314) uv run --python 3.14 ty check src
	$(CI_314) uv run --python 3.14 python -m compileall -q src tests migrations scripts site

gold:
	uv run readablestem gold fetch --book $(GOLD_BOOK) --pages $(GOLD_PAGES) $(if $(GOLD_CHAPTER),--chapter $(GOLD_CHAPTER))

gold-licenses:
	uv run readablestem gold licenses --csv data/openstax-licenses.csv

# Scorer check: known-correct LaTeX for every sample equation must match leniently
# (known gaps are strict xfails). Then prints the summary for the same predictions.
eval-latex-check:
	uv run pytest -q tests/test_gold_sample.py
	uv run readablestem eval equations --gold data/gold --pred $(SAMPLE_PREDICTIONS)

# The pre-registered held-out set (docs/eval.md "Held-out set"). Its files go to
# ~/.cache/readablestem/heldout, never into the repository. heldout-gold rebuilds the
# registered gold byte for byte from OpenStax's pinned archive (retired first editions,
# hence --allow-retired: ADR 0001 question 2) and checks it; no model is called.
.PHONY: heldout-gold heldout-verify heldout-pdfs
heldout-gold:
	uv run readablestem gold fetch --set heldout --allow-retired --date 2026-10-13

heldout-verify:
	uv run readablestem gold verify --set heldout

heldout-pdfs:  ## print the 15 sections and check the page counts (242)
	uv run --group browser readablestem eval render --set heldout --all

# The public proof (docs/proof.md). The recorded run was made with the pipeline as it was at
# PROOF_TAG, and only that pipeline replays it: the commands PROOF.md names run at the tag, and
# here they say so. CI replays it at the tag weekly (.github/workflows/proof.yml, job replay);
# tests/test_proof_pin.py keeps the names equal. `make proof-check` works on every commit.
#   SET=<id>       another proof set of proof/sets/
#   BUNDLE=<dir>   another copy of the recorded run
PROOF_TAG = proof-heldout-2026-10

proof proof-sources proof-live:  ## the replay of the recorded run and its source checks: run at the tag
	@echo "make $@ runs at the commit the recorded run belongs to:" >&2; \
		echo "  git checkout $(PROOF_TAG) && make table-model && make $@$(if $(SET), SET=$(SET))$(if $(MAX_USD), MAX_USD=$(MAX_USD))" >&2; \
		echo "Here, 'make proof-check' checks the pins and the recorded run's hashes (docs/proof.md)." >&2; \
		exit 2

proof-check:  ## check the pins and the recorded run's hashes; run nothing
	uv run readablestem proof --check $(if $(SET),--set $(SET)) $(if $(BUNDLE),--bundle $(BUNDLE))

# The static reviewer demo (docs/site.md): plain HTML written from committed results and
# the app's proof numbers (web/proof_facts.json) into site/_build (OUT=<dir> for another folder). No key, no network, no model
# call, no cost; the same inputs give the same bytes. Opening site/_build/index.html in a
# browser is enough to look at it.
site:  ## build the static demo site into site/_build
	uv run python site/build.py $(if $(OUT),--out $(OUT))

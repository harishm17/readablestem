# scripts/

Maintenance scripts, and the measurement scripts a registration names. The app does not import any
of them. Each script starts with a docstring that says what it does and how to run it. The finished
measurement scripts were removed in December 2026; most are in git at `bfe933e8` (`git show bfe933e8:scripts/<name>.py`),
the last five at the tag `evals-component-2026-12`.

| Files | What they are for | Explained in |
|---|---|---|
| `check_shards.py`, `dead_code.py`, `check_imagemagick_policy.sh`, `tested_on_pr.sh` | Run by CI: every test ran once across the shards, nothing in `src/` is uncalled, the image's ImageMagick policy, and whether a merge was already tested on its pull request | [docs/development.md](../docs/development.md) |
| `dependency_record.py`, `make_glyph_names.py`, `page_dates.py`, `corpus_refresh.py` | Keep generated files and records in step with the code | [docs/development.md](../docs/development.md) |
| `layout_identity.py`, `glyph_ownership.py` | Layout checks: the same output before and after a change, every glyph accounted for | [docs/development.md](../docs/development.md), [docs/layout.md](../docs/layout.md) |
| `brand_icons.py`, `hero_assets.py` | Draw the site's icons and the link-preview image; build the landing page's listening table from the stored demo | [docs/web.md](../docs/web.md) |
| `screenreader_speech.py`, `speech_oracles/` | What a screen reader's speech rules (MathCAT, SRE) say for our MathML and the answer key's | [docs/development.md](../docs/development.md) |
| `fresh5_select.py`, `handwriting_accuracy.py`, `handwriting_eval.py`, `rw_notation_neutral.py`, `rw_spoken.py`, `tables_heldout2.py` | **Frozen: registered measurement.** A registration hashes each of them, so do not edit or reformat them (ruff skips them: `extend-exclude` in `pyproject.toml`). They are kept as the record: they run at the tag `evals-component-2026-12`, which has the code they import | [docs/history.md](../docs/history.md), [docs/eval-handwriting.md](../docs/eval-handwriting.md), [docs/tables.md](../docs/tables.md) |

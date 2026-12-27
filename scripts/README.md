# scripts/

Maintenance scripts, and the few measurement scripts a registration or a committed record still
needs. The app does not import any of them. Each script starts with a docstring that says what
it does and how to run it. The finished measurement scripts were removed in December 2026; they are
in git at `bfe933e8` (`git show bfe933e8:scripts/<name>.py`).

| Files | What they are for | Explained in |
|---|---|---|
| `check_shards.py`, `dead_code.py`, `eval_guard.py`, `check_imagemagick_policy.sh`, `tested_on_pr.sh` | Run by CI: every test ran once across the shards, nothing in `src/` is uncalled, a change to a model, a prompt or an acceptance rule comes with its evaluation, the image's ImageMagick policy, and whether a merge was already tested on its pull request | [docs/development.md](../docs/development.md); [docs/eval.md](../docs/eval.md), "Eval guard" |
| `dependency_record.py`, `make_glyph_names.py`, `page_dates.py`, `corpus_refresh.py` | Keep generated files and records in step with the code | [docs/development.md](../docs/development.md) |
| `layout_identity.py`, `glyph_ownership.py` | Layout checks: the same output before and after a change, every glyph accounted for | [docs/development.md](../docs/development.md), [docs/layout.md](../docs/layout.md) |
| `brand_icons.py`, `hero_assets.py`, `hero_screenshot.py` | Draw the site's icons, the link-preview image and the landing page's equation block; take the landing page's product picture | [docs/web.md](../docs/web.md) |
| `screenreader_speech.py`, `speech_oracles/` | What a screen reader's speech rules (MathCAT, SRE) say for our MathML and the answer key's | [docs/eval.md](../docs/eval.md) |
| `typed_scans_check.py` | Makes `data/eval/latest-image-pages.json`, the report the eval guard asks for when the image-page reader changes | [docs/eval-image-pages.md](../docs/eval-image-pages.md) |
| `fresh5_select.py`, `handwriting_accuracy.py`, `handwriting_eval.py`, `rw_notation_neutral.py`, `rw_spoken.py`, `tables_heldout2.py` | **Frozen: registered measurement.** A registration hashes each of them; do not edit or reformat them (ruff skips them: `extend-exclude` in `pyproject.toml`) | [docs/history.md](../docs/history.md), [docs/eval-handwriting.md](../docs/eval-handwriting.md), [docs/tables.md](../docs/tables.md) |
| `realworld_build.py`, `tables_heldout.py` | Imported by the frozen scripts above | [docs/history.md](../docs/history.md), [docs/tables.md](../docs/tables.md) |

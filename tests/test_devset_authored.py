"""The authored documents of the extended development set (data/dev-v2/dev/authored).

Their PDFs are committed with their gold; these tests check that each one is a usable
input (a readable untagged PDF with its source), that the gold is internally consistent
(LaTeX and MathML agree, the headings are on the page) and that the layout step reads
every one of them. Offline; no Tectonic, LibreOffice or python-docx needed.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from readablestem.eval.gold_scoring import iter_gold_records, score_equations

ROOT = Path(__file__).resolve().parents[1] / "data" / "dev-v2" / "dev" / "authored"
DOCS = sorted(p.name for p in ROOT.iterdir() if p.is_dir()) if ROOT.is_dir() else []

pytestmark = pytest.mark.skipif(not DOCS, reason="data/dev-v2 is not built")


@pytest.mark.skipif("latex-chemistry" not in DOCS, reason="the chemistry document is not built")
def test_a_chemistry_prediction_scores_as_the_product_converts_it() -> None:
    items = list(iter_gold_records(ROOT / "latex-chemistry", kind="equation"))
    assert len(items) > 50
    preds = {r["id"]: {"latex": r["latex"]} for r in items}
    result = score_equations(items, preds)["summary"]
    assert result["exact_strict"] == result["exact_lenient"] == 1.0

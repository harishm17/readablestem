"""The authored documents of the extended development set (data/dev-v2/dev/authored).

Their PDFs are committed with their gold; these tests check that each one is a usable
input (a readable untagged PDF with its source), that the gold is internally consistent
(LaTeX and MathML agree, the headings are on the page) and that the layout step reads
every one of them. Offline; no Tectonic, LibreOffice or python-docx needed.
"""

from __future__ import annotations

import unicodedata
from functools import cache
from pathlib import Path

import pymupdf
import pytest

from readablestem.core.types import Kind
from readablestem.eval.equations import canonical, latex_to_mathml
from readablestem.eval.gold_scoring import iter_gold_records, score_equations
from readablestem.gold import devset as ds
from readablestem.gold import devset_classify as dc
from readablestem.pipeline.layout import analyze
from readablestem.pipeline.validate import safe_latex_to_mathml

ROOT = Path(__file__).resolve().parents[1] / "data" / "dev-v2" / "dev" / "authored"
DOCS = sorted(p.name for p in ROOT.iterdir() if p.is_dir()) if ROOT.is_dir() else []
KINDS = {
    "equation", "heading", "script", "code", "glossary", "table", "hyphen_break", "exercise_text",
}  # fmt: skip
SOURCE = {"tectonic": ".tex", "libreoffice": ".docx", "chromium": ".html"}

pytestmark = pytest.mark.skipif(not DOCS, reason="data/dev-v2 is not built")


@cache
def gold(doc: str) -> list[dict]:
    return ds.parse_jsonl((ROOT / doc / "gold.jsonl").read_bytes())


@cache
def pdf_pages(doc: str) -> tuple[str, ...]:
    with pymupdf.open(ROOT / doc / f"{doc}.pdf") as pdf:
        return tuple(page.get_text() for page in pdf)


_FOLD = str.maketrans(
    {
        "\u2018": "'", "\u2019": "'", "\u201c": '"', "\u201d": '"',
        "\u2010": "-", "\u2011": "-", "\u2012": "-", "\u2013": "-", "\u2212": "-",
    }
)  # fmt: skip


def flat(text: str, *, hyphens: bool = True) -> str:
    """NFKC, typographic quotes and dashes folded, soft hyphens, whitespace and (unless
    `hyphens` is false) hyphens removed: a heading that wraps and breaks inside a word
    still matches its source text."""
    folded = unicodedata.normalize("NFKC", text).replace("\u00ad", "").translate(_FOLD)
    folded = "".join(folded.split())
    return folded.replace("-", "") if hyphens else folded


@pytest.mark.parametrize("doc", DOCS)
def test_records_carry_licence_known_kinds_and_classes(doc: str) -> None:
    records = gold(doc)
    ids = [r["id"] for r in records]
    assert len(ids) == len(set(ids))
    for r in records:
        assert r["kind"] in KINDS and r["source"] == "authored"
        assert r["license_name"] == "MIT License" and r["license_url"].endswith("/MIT")
        assert set(r["classes"]) <= set(dc.CLASS_IDS)
        assert r["id"].startswith(f"authored/{doc}/")
        assert 0 <= r["page"] < len(pdf_pages(doc))


@pytest.mark.parametrize("doc", DOCS)
def test_equation_gold_is_the_latex_it_was_set_from(doc: str) -> None:
    # The gold of an authored equation is its LaTeX: the scorers read it through the product's
    # converter, not the older MathML stored beside it (which the manifest and seal pin).
    read = {r["id"]: r for r in iter_gold_records(ROOT / doc, kind="equation")}
    for r in (r for r in gold(doc) if r["kind"] == "equation"):
        assert read[r["id"]]["mathml"] == safe_latex_to_mathml(r["latex"], r["display"]), r["id"]
        assert latex_to_mathml(r["latex"], r["display"]) == read[r["id"]]["mathml"], r["id"]
        assert r["appearance"] in {"text", "image"}
        if r["appearance"] == "image":
            assert "equation_image" in r["classes"] and (ROOT.parent / r["image"]).is_file()


@pytest.mark.parametrize("doc", DOCS)
def test_headings_and_other_text_gold_is_on_the_page_it_names(doc: str) -> None:
    for r in gold(doc):
        if r["kind"] == "heading":
            needle = flat(r["text"])
        elif r["kind"] == "glossary":
            needle = flat(r["term"])
        elif r["kind"] == "code":
            needle = flat(r["text"].splitlines()[0])
        else:
            continue
        assert needle in flat(pdf_pages(doc)[r["page"]]), r["id"]


@pytest.mark.parametrize("doc", DOCS)
def test_the_layout_step_reads_the_pdf(doc: str) -> None:
    layout = analyze((ROOT / doc / f"{doc}.pdf").read_bytes())
    kinds = {e.kind for e in layout.elements}
    assert Kind.HEADING in kinds or doc == "latex-hyphenation"
    equations = [r for r in gold(doc) if r["kind"] == "equation" and r["appearance"] == "text"]
    if len(equations) > 10:
        assert any(e.kind == Kind.EQUATION for e in layout.elements)


def test_equation_gold_scores_one_against_itself() -> None:
    equations = [r for doc in DOCS for r in gold(doc) if r["kind"] == "equation"]
    summary = score_equations(equations, None)["summary"]
    assert summary["n"] == len(equations) > 200
    assert summary["exact_lenient"] == 1.0


@pytest.mark.skipif("latex-chemistry" not in DOCS, reason="the chemistry document is not built")
def test_a_chemistry_prediction_scores_as_the_product_converts_it() -> None:
    items = list(iter_gold_records(ROOT / "latex-chemistry", kind="equation"))
    assert len(items) > 50
    preds = {r["id"]: {"latex": r["latex"]} for r in items}
    result = score_equations(items, preds)["summary"]
    assert result["exact_strict"] == result["exact_lenient"] == 1.0
    for r in items:
        assert canonical(latex_to_mathml(r["latex"], r["display"])) == canonical(
            safe_latex_to_mathml(r["latex"], r["display"])
        ), r["id"]

"""The document task's honesty metrics: why predicted equations did not match gold, and
which gold equations the layout cut into pieces (pipeline_eval.document_page_item)."""

from __future__ import annotations

from readablestem.core.types import Element, Kind
from readablestem.eval import pipeline_eval as pe
from test_eval_support import equation

# Delta d = d_f - d_0 (OpenStax 2-1) and v = Delta d / Delta t (2-3), as gold MathML.
DISPLACEMENT = (
    '<math display="block"><mi>\u0394</mi><mi mathvariant="bold">d</mi><mo>=</mo>'
    '<msub><mi mathvariant="bold">d</mi><mi>f</mi></msub><mo>\u2212</mo>'
    '<msub><mi mathvariant="bold">d</mi><mn>0</mn></msub></math>'
)
VELOCITY = (
    '<math display="block"><mi mathvariant="bold">v</mi><mo>=</mo><mfrac><mrow><mi>\u0394</mi>'
    '<mi mathvariant="bold">d</mi></mrow><mrow><mi>\u0394</mi><mi>t</mi></mrow></mfrac><mo>=</mo>'
    "<mn>250</mn><mtext>m/s</mtext></math>"
)


def element(index: int, text: str, display: str = "block", parent: str | None = None) -> Element:
    return Element(
        id=f"p1-e{index}",
        kind=Kind.EQUATION,
        page=0,
        bbox=(0, 0, 1, 1),
        order=index,
        text=text,
        display=display,  # type: ignore[arg-type]
        parent_id=parent,
    )


def page(gold: list[dict], predicted: list[Element], fixes=None) -> dict:
    return pe.document_page_item("p", gold, predicted, fixes or {}, [], [])


def test_prose_maths_needs_evidence_of_a_formula_and_quantities_are_other():
    """prose_math was a catch-all for unmatched inline predictions, so precision
    "excluding prose maths" was 1.0 by construction. Bare quantities and lone symbols
    (the fragment false positives of the smoke test) are "other" now."""
    texts = {
        "-49 m": [],
        "\u2212 40 m/s": ["signed number"],
        "2.5": [],
        "(\u0394)": ["math font or symbol"],
        "125m/s": ["italic variable with operator"],
        "9.8 m/s2": ["letter with sub/superscript"],
        "t = 0 s": [],
        "\U0001d42d0": [],  # bold d with subscript 0, as text
        "v f": ["letter with sub/superscript"],
        "x + y": ["italic variable with operator"],
    }
    predicted = [
        element(i, text, "inline", parent="p1-e99").model_copy(update={"reasons": reasons})
        for i, (text, reasons) in enumerate(texts.items())
    ]
    item = page([], predicted)
    reasons = [u["reason"] for u in item["unmatched"]]
    assert reasons == [*["other"] * 6, *["prose_math"] * 4]
    metrics = pe.document_metrics([item])
    assert metrics["detection_precision_excluding_prose_math"] == 0.0  # 0 of 6, not 0 of 0


def test_a_split_inline_equation_needs_its_pieces_in_the_same_paragraph():
    gold = [equation("p-1", 0, '<math display="inline"><mi>x</mi><mo>=</mo><mn>2</mn></math>',
                     "inline")]  # fmt: skip
    same = [element(0, "x = 2", "inline", "p1-e5"), element(1, "x =", "inline", "p1-e5")]
    other = [element(0, "x = 2", "inline", "p1-e5"), element(1, "x =", "inline", "p1-e8")]
    assert page(gold, same)["split_gold_ids"] == [gold[0]["id"]]
    assert page(gold, other)["split_gold_ids"] == []


def on_pdf_page(record: dict, number: int) -> dict:
    return {**record, "pdf_page_in_extract": number}


def test_equations_on_a_page_pair_across_floats_whose_source_order_differs_from_the_page():
    """The gold lists a float's equations where the source has them; ours are in page order.
    The order-preserving alignment cannot cross, so a found equation stayed unpaired."""
    gold = [
        on_pdf_page(equation("p-1", 0, DISPLACEMENT, "block"), 1),
        on_pdf_page(equation("p-1", 1, VELOCITY, "block"), 1),
    ]
    in_page_order = [element(0, "v = ΔdΔt = 250m/s"), element(1, "Δd = df − d0")]
    item = page(gold, in_page_order)
    assert {(p["gold_id"], p["element_id"]) for p in item["pairs"]} == {
        (gold[0]["id"], "p1-e1"),
        (gold[1]["id"], "p1-e0"),
    }
    assert item["missed_gold_ids"] == []
    without_pages = page([equation("p-1", 0, DISPLACEMENT, "block"),
                          equation("p-1", 1, VELOCITY, "block")], in_page_order)  # fmt: skip
    assert without_pages["matched"] == 1  # gold with no page keeps the order-preserving alignment

"""The document task's honesty metrics: why predicted equations did not match gold, and
which gold equations the layout cut into pieces (pipeline_eval.document_page_item)."""

from __future__ import annotations

from readablestem.core.types import Element, Kind
from readablestem.eval import pipeline_eval as pe
from test_eval_support import eq_fix, equation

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


def test_document_metrics_report_the_breakdown_and_precision_without_prose_maths():
    gold = [equation("p-1", 0, DISPLACEMENT, "block"), equation("p-1", 1, VELOCITY, "block")]
    predicted = [
        element(0, "d0", "inline", parent="p1-e9"),
        element(1, "\u0394d = df \u2212 d0"),
        element(2, "v ="),
        element(3, "\u0394d \u0394t = 250 m/s"),
    ]
    fixes = {"p1-e1": eq_fix("p1-e1", r"\Delta \mathbf{d} = \mathbf{d}_f - \mathbf{d}_0")}
    metrics = pe.document_metrics([page(gold, predicted, fixes)])
    assert metrics["unmatched_predicted"] == 2
    assert metrics["unmatched_by_reason"] == {"prose_math": 1, "fragment": 1, "other": 0}
    assert metrics["split_gold_equations"] == 1
    assert metrics["detection_precision"] == 0.5
    assert metrics["detection_precision_excluding_prose_math"] == 2 / 3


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


def test_a_gold_piece_that_is_a_run_of_our_longer_span_is_a_pairing_miss_not_a_wrong_reading():
    """Our element reads `(R_{*,2})` where the gold is `R_{*,2}`: the pair says nothing about
    the reading. A run cut inside a number, or a different formula, is still wrong."""

    def pair_for(mathml: str, text: str) -> dict:
        gold = [equation("p-1", 0, f'<math display="inline">{mathml}</math>', "inline")]
        return page(gold, [element(0, text, "inline", "p1-e9")])["pairs"][0]

    star = "<msub><mi>R</mi><mrow><mo>*</mo><mo>,</mo><mn>2</mn></mrow></msub>"
    assert pair_for(star, "(R*,2)")["pairing_miss"]
    assert not pair_for("<mn>10</mn><mi>x</mi><mi>y</mi>", "100xy")["pairing_miss"]
    assert not pair_for(star.replace("2", "3"), "(R*,2)")["pairing_miss"]

    # The file's text for the region holds the gold and an equation number; our reading is what
    # is judged, so a wrong reading stays in the reading-quality rate.
    gold = [
        equation(
            "p-1",
            0,
            '<math display="block"><mi>E</mi><mo>=</mo><mi>m</mi>'
            "<msup><mi>c</mi><mn>2</mn></msup></math>",
            "block",
        )
    ]
    numbered = element(0, "E = mc2 (1)")
    for latex in ("E = m c^2", "E = n c^2", "E = m c_2"):
        item = page(gold, [numbered], {"p1-e0": eq_fix("p1-e0", latex)})
        assert not item["pairs"][0]["pairing_miss"], latex

    # The text is the gold and the reading adds tokens (a script, a letter, a digit): the extra
    # tokens are our own, a wrong reading and no longer span. So is a reading that spans more
    # than the file prints when the text is longer than the gold only by an equation number
    # (`v = at (3)`). A reading that is the longer text is still the pairing miss, and so is
    # one of an element with no text layer (a picture of an equation), judged by the reading.
    vat = "<mi>v</mi><mo>=</mo><mi>a</mi><mi>t</mi>"
    hat = "<mover><mi>p</mi><mo>^</mo></mover><mo>=</mo><mn>3</mn>"
    x3 = "<mi>x</mi><mo>=</mo><mn>3</mn><mo>+</mo><mi>y</mi>"
    for mathml, text, latex, miss in (
        (vat, "v = at", "v = a t^2", False),
        ("<mi>F</mi><mo>=</mo><mi>m</mi><mi>a</mi>", "F = ma", "F = m a_x", False),
        ("<mi>x</mi><mo>=</mo><mn>2</mn>", "x = 2", "x = 2y", False),
        ("<mi>x</mi><mo>=</mo><mn>2</mn>", "x = 2y", "x = 2y", True),
        (vat, "v = at (3)", "v = a t^2", False),
        (vat, "v = at, (3.1)", "(v = a t)", False),
        (star, "", "(R_{*,2})", True),
        (star, "(R\u2217,2)", "(R_{*,2})", True),  # the file spells the asterisk as an operator
        # the accents of the reading (`^`, `~`, a dot above) and of the file (combining marks,
        # spacing marks, a letter composed with its dot) are spelled alike on both sides
        (hat, "(p\u0302 = 3)", r"(\hat{p} = 3)", True),
        (hat, "(p\u02c6 = 3)", r"(\hat{p} = 3)", True),
        (hat.replace("^", "~"), "(p\u0303 = 3)", r"(\tilde{p} = 3)", True),
        (hat.replace("^", "\u02d9").replace("p", "x"), "(\u1e8b = 3)", r"(\dot{x} = 3)", True),
        # a negation is no accent: a reading that drops the slash of the file's `\u2260` or the
        # `~` of its "not" is a wrong reading, not a longer span
        (x3, "(a \u2260 0, x = 3 + y) for all b", r"(a \neq 0, x = 3 + y)", True),
        (x3, "(a \u2260 0, x = 3 + y) for all b", r"(a = 0, x = 3 + y)", False),
        (x3, "(~p, x = 3 + y) for all b", r"(p, x = 3 + y)", False),
    ):
        gold = [equation("p-1", 0, f'<math display="block">{mathml}</math>', "block")]
        item = page(gold, [element(0, text)], {"p1-e0": eq_fix("p1-e0", latex)})
        assert item["pairs"][0]["pairing_miss"] is miss, (text, latex)

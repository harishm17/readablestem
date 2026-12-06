"""The "symbols" scorer (secondary): tables flattened, scripts as markers. What it forgives
(the concrete cases of the held-out analysis), what it must not, and that it sits beside the
unchanged primary scorer and stream v2."""

from __future__ import annotations

from readablestem.eval import equations_symbols as sym
from readablestem.eval import pipeline_eval as pe
from test_eval_support import eq_fix, equation


def mml(body: str) -> str:
    return f"<math>{body}</math>"


def same(pred: str, gold: str) -> bool:
    return sym.score_symbols(mml(pred), mml(gold)).exact


# ----------------------------------------------------------------------- chemistry


GOLD_H3O = (
    "<msub><mrow><mo>[</mo><msub><mtext>H</mtext><mn>3</mn></msub>"
    "<msup><mtext>O</mtext><mtext>+</mtext></msup><mo>]</mo></mrow><mn>0</mn></msub>"
    "<mo>=</mo><mn>0.100</mn><mi>M</mi>"
)


def test_the_charge_as_text_or_operator_is_the_same_symbol():
    assert same(
        "<msup><mtext>OH</mtext><mtext>−</mtext></msup>",
        "<msup><mi>OH</mi><mrow><mo>-</mo></mrow></msup>",
    )
    assert not same(
        "<msup><mtext>OH</mtext><mtext>−</mtext></msup>",
        "<msup><mtext>OH</mtext><mtext>+</mtext></msup>",
    )


def test_a_wrong_charge_or_subscript_is_still_wrong():
    assert not same(GOLD_H3O, GOLD_H3O.replace("<mn>3</mn>", "<mn>2</mn>"))
    assert not same(GOLD_H3O, GOLD_H3O.replace("<mn>0</mn></msub><mo>=", "<mn>1</mn></msub><mo>="))


# ------------------------------------------------------------------------ tables


def cell(body: str = "") -> str:
    return f"<mtd>{body}</mtd>"


def row(*cells: str) -> str:
    return "<mtr>" + "".join(cells) + "</mtr>"


# ---------------------------------------------------------- what must stay different


def test_an_unparseable_prediction_scores_zero_with_the_error():
    score = sym.score_symbols("<math><mi>x</mi>", mml("<mi>x</mi>"))
    assert not score.exact and score.similarity == 0.0 and score.error


# --------------------------------------------------------------- the document task


def _element(order: int, text: str, display: str = "block", parent: str | None = None):
    from readablestem.core.types import Element, Kind

    return Element(
        id=f"p1-e{order}",
        kind=Kind.EQUATION,
        page=1,
        bbox=(0, 0, 10, 10),
        order=order,
        text=text,
        display=display,  # type: ignore[arg-type]
        parent_id=parent,
    )


def test_a_matched_pair_is_wrong_for_primary_and_v2_and_right_for_symbols():
    gold = [equation("p-1", 0, mml(GOLD_H3O), "inline")]
    fixes = {"p1-e0": eq_fix("p1-e0", r"[\text{H}_3\text{O}^+]_0 = 0.100\ M")}
    item = pe.document_page_item("p", gold, [_element(0, "[H3O+]0 = 0.100 M")], fixes, [], [])
    pair = item["pairs"][0]
    assert pair["exact_lenient"] is False
    assert pair["exact_stream_v2"] is False
    assert pair["exact_symbols"] is True
    metrics = pe.document_metrics([item])
    assert metrics["matched_exact_lenient"] == 0.0  # primary, unchanged
    secondary = metrics["secondary_symbols"]
    assert secondary["matched_exact"] == 1.0 and secondary["end_to_end_exact"] == 1.0
    assert "secondary" in secondary["label"]
    assert metrics["secondary_stream_v2"]["matched_exact"] == 0.0

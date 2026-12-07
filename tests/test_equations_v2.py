"""Scorer v2 (stream comparison, backlog T2-12): what it forgives, what it must not, and
that it sits beside the unchanged primary scorer."""

from __future__ import annotations

from pathlib import Path

import pytest

from readablestem.core.types import (
    Element,
    Kind,
)
from readablestem.eval import equations_v2 as v2
from readablestem.eval import pipeline_eval as pe
from test_eval_support import eq_fix, equation

GOLD = Path(__file__).parent.parent / "data" / "gold"
PREDICTIONS = Path(__file__).parent / "fixtures" / "sample_latex_predictions.jsonl"


def mml(body: str) -> str:
    return f"<math>{body}</math>"


def exact(pred: str, gold: str) -> bool:
    return v2.score_stream(mml(pred), mml(gold)).exact


# ------------------------------------------------------------- what it forgives


def test_packed_mtext_is_split_into_text_and_operator():
    packed = "<mtext>time =</mtext><mfrac><mtext>distance</mtext><mi>v</mi></mfrac>"
    split = "<mtext>time</mtext><mo>=</mo><mfrac><mtext>distance</mtext><mi>v</mi></mfrac>"
    assert exact(split, packed)
    assert v2.stream_of(mml("<mtext>m/s)(46 s)</mtext>")) == [
        "m",
        "/",
        "s",
        ")",
        "(",
        "46",
        "s",
        ")",
    ]


# ----------------------------------------------------- what it must not forgive


@pytest.mark.parametrize(
    ("pred", "gold"),
    [
        ("<mn>36</mn>", "<mn>63</mn>"),
        ('<mi mathvariant="bold">d</mi>', "<mi>d</mi>"),  # a vector is not a scalar
        ("<mfrac><mi>a</mi><mi>b</mi></mfrac>", "<mfrac><mi>b</mi><mi>a</mi></mfrac>"),
    ],
)
def test_real_differences_stay_different(pred, gold):
    assert not exact(pred, gold)


def test_an_unparseable_prediction_scores_zero_with_the_error():
    score = v2.score_stream("<math><mi>x</mi>", mml("<mi>x</mi>"))
    assert (score.exact, score.similarity) == (False, 0.0) and score.error
    assert v2.score_stream_latex(r"\frac{", mml("<mi>x</mi>")).error


# ------------------------------------------------------ pipeline integration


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


PACKED = (
    '<math display="block"><mtext>time =</mtext><mfrac><mtext>distance</mtext>'
    "<mtext>speed</mtext></mfrac></math>"
)


def test_a_matched_pair_is_wrong_for_the_primary_scorer_and_right_for_v2():
    gold = [equation("p-1", 0, PACKED, "block")]
    fixes = {"p1-e0": eq_fix("p1-e0", r"\text{time} = \frac{\text{distance}}{\text{speed}}")}
    item = pe.document_page_item("p", gold, [element(0, "time = distance speed")], fixes, [], [])
    pair = item["pairs"][0]
    assert pair["exact_lenient"] is False and pair["exact_stream_v2"] is True
    metrics = pe.document_metrics([item])
    assert metrics["matched_exact_lenient"] == 0.0  # primary, unchanged
    secondary = metrics["secondary_stream_v2"]
    assert secondary["matched_exact"] == 1.0 and secondary["end_to_end_exact"] == 1.0
    assert "secondary" in secondary["label"]


def test_a_split_gold_equation_is_credited_apart_from_the_exact_pairs():
    gold = [
        equation(
            "p-1",
            0,
            '<math display="inline"><mi>x</mi><mo>=</mo><mn>2</mn><mo>+</mo><mi>y</mi></math>',
            "inline",
        )
    ]
    predicted = [element(0, "x = 2", "inline", "p1-e5"), element(1, "+ y", "inline", "p1-e5")]
    fixes = {"p1-e0": eq_fix("p1-e0", "x = 2"), "p1-e1": eq_fix("p1-e1", "+ y")}
    item = pe.document_page_item("p", gold, predicted, fixes, [], [])
    assert item["split_gold_ids"] == [gold[0]["id"]]
    assert item["stream_credited"]["split"] == [gold[0]["id"]]
    secondary = pe.document_metrics([item])["secondary_stream_v2"]
    assert secondary["end_to_end_exact"] == 0.0
    assert secondary["end_to_end_exact_with_credit"] == 1.0
    assert secondary["credited_split"] == 1 and secondary["credited_merged"] == 0

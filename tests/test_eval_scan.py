"""The synthetic scans and the prose word error rate of the image page evaluation (ADR 0007)."""

from __future__ import annotations

import pytest

from readablestem.core.types import (
    Element,
    Kind,
)
from readablestem.eval import prose_wer

# ------------------------------------------------------------------------------ words


def naive(a: list[str], b: list[str]) -> int:
    row = list(range(len(b) + 1))
    for i, x in enumerate(a, 1):
        new = [i]
        for j, y in enumerate(b, 1):
            new.append(min(row[j] + 1, new[j - 1] + 1, row[j - 1] + (x != y)))
        row = new
    return row[-1]


def test_the_word_error_rate_counts_substitutions_deletions_and_insertions():
    gold = prose_wer.words("the speed of the cart is five")
    score = prose_wer.score(gold, prose_wer.words("the speed of a cart is five metres"))
    assert (score.errors, score.gold_words, score.predicted_words) == (2, 7, 8)
    assert score.wer == pytest.approx(2 / 7)
    assert prose_wer.score([], []).wer is None
    pooled = prose_wer.pooled([score.as_dict(), prose_wer.score(["a"] * 3, ["a"] * 3).as_dict()])
    assert pooled["errors"] == 2 and pooled["gold_words"] == 10 and pooled["wer"] == 0.2


# ------------------------------------------------------------------------- prediction


def element(eid: str, kind: Kind, order: int, **kw) -> Element:
    return Element(id=eid, kind=kind, page=0, bbox=(0, 0, 1, 1), order=order, **kw)


def test_the_bag_of_words_scores_recall_and_precision_without_order():
    score = prose_wer.bag_score(
        ["the", "speed", "of", "the", "cart"], ["cart", "the", "speed", "x"]
    )
    assert score == {"gold_words": 5, "predicted_words": 4, "matched": 3}
    pooled = prose_wer.bag_pooled([score, {"gold_words": 5, "predicted_words": 6, "matched": 5}])
    assert pooled["recall"] == 0.8 and pooled["precision"] == 0.8 and pooled["sections"] == 2
    assert prose_wer.bag_pooled([])["recall"] is None

"""A padded inline crop can show the parenthesis next to the formula, and the model writes it.

"(x = 0.9)" in a sentence: the run is `x = 0.9`, the crop's 2 pt of padding take in half of each
parenthesis, and the reading is `(x = 0.9)` or `x = 0.9\\ (`. On the development set 32 of the
span failures were a pair of parentheses the text layer of the run does not have. The text layer
says what the run holds; a bracket the reading has and the text layer lacks is the neighbour's."""

from __future__ import annotations

import pytest

from readablestem.pipeline.equation_step import drop_neighbour_brackets


@pytest.mark.parametrize(
    ("latex", "text", "expected"),
    [
        (r"(\beta_r)", "βr", r"\beta_r"),
        (r"(x", "(x", r"(x"),
    ],
)
def test_a_bracket_the_text_layer_lacks_is_dropped(latex, text, expected):
    assert drop_neighbour_brackets(latex, text) == expected


def test_without_a_text_layer_nothing_is_dropped():
    assert drop_neighbour_brackets(r"(x = 1)", None) == r"(x = 1)"

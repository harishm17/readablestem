r"""Other readings of a formula as choices on its symbols: the stored data shape
(`core.types.ReadingAlternatives`) and `pipeline.reading_alternatives`, which makes it from named
doubts or from a second reading. No model is called.
"""

from __future__ import annotations

from readablestem.pipeline.reading_alternatives import (
    Doubt,
    resolve_doubts,
)

# ----------------------------------------------------------------------- named doubts


def test_an_option_that_breaks_the_equation_is_dropped_and_none_left_is_none():
    found = resolve_doubts(r"x + \frac{1}{2}", [Doubt("x", 1, [r"\frac{", "X"])])
    assert found is not None and found.symbols[0].options == ["X"]
    assert resolve_doubts("x", [Doubt("x", 1, [r"\frac{"])]) is None


# ---------------------------------------------------------------- the stored data shape

r"""Other readings of a formula as choices on its symbols: the stored data shape
(`core.types.ReadingAlternatives`) and `pipeline.reading_alternatives`, which makes it from named
doubts or from a second reading. No model is called.
"""

from __future__ import annotations

from readablestem.core.types import Element, Kind
from readablestem.pipeline.reading_alternatives import (
    Doubt,
    from_reading,
    resolve_doubts,
)

# ----------------------------------------------------------------------- named doubts


def test_a_doubt_becomes_a_span_of_the_stored_reading():
    found = resolve_doubts(
        r"p = \rho g h", [Doubt("p", 1, [r"\rho", "P"], kind="greek_latin")], "block"
    )
    assert found is not None and found.latex == r"p = \rho g h"
    (only,) = found.symbols
    assert (only.start, only.end, only.symbol, only.kind) == (0, 1, "p", "greek_latin")
    assert found.apply(0, 1) == r"P = \rho g h" and found.choices == 2


def test_a_script_lost_or_added_is_an_option_that_replaces_the_stretch():
    found = resolve_doubts("f(y)", [Doubt("f", 1, ["f^{-1}"], kind="script")])
    assert found is not None and found.apply(0, 0) == "f^{-1}(y)"


def test_an_option_that_breaks_the_equation_is_dropped_and_none_left_is_none():
    found = resolve_doubts(r"x + \frac{1}{2}", [Doubt("x", 1, [r"\frac{", "X"])])
    assert found is not None and found.symbols[0].options == ["X"]
    assert resolve_doubts("x", [Doubt("x", 1, [r"\frac{"])]) is None


# ---------------------------------------------------------------- the stored data shape


def test_an_element_round_trips_with_and_without_alternatives():
    found = from_reading("x", "X")
    plain = Element(id="p1-e0", kind=Kind.EQUATION, page=0, bbox=(0, 0, 10, 10), order=0)
    with_it = plain.model_copy(update={"alternatives": found})
    assert "alternatives" not in plain.model_dump(mode="json")
    assert Element.model_validate_json(with_it.model_dump_json()).alternatives == found
    assert Element.model_validate_json(plain.model_dump_json()).alternatives is None

"""core.notation: one key for a symbol however the instructor or the pipeline spells it."""

from __future__ import annotations

import unicodedata

import pytest

from readablestem.core.notation import (
    MAX_SYMBOL_CHARS,
    canonical_from_parts,
    canonical_symbol,
)

BOLD_D = "\U0001d41d"  # MATHEMATICAL BOLD SMALL D
BOLD_CAPITAL_D = "\U0001d403"
BOLD_OMEGA = "\U0001d6da"  # MATHEMATICAL BOLD SMALL OMEGA
BOLD_ITALIC_OMEGA = "\U0001d74e"
BOLD_CAPITAL_OMEGA = "\U0001d6c0"
REALS = "\u211d"  # DOUBLE-STRUCK CAPITAL R
SCRIPT_L = "\u2112"  # SCRIPT CAPITAL L
BOLD_SCRIPT_L = "\U0001d4db"
FRAKTUR_G = "\U0001d524"
BOLD_ZERO = "\U0001d7ce"
INDICATOR_ONE = "\U0001d7d9"  # MATHEMATICAL DOUBLE-STRUCK DIGIT ONE
ARROW = "\u20d7"  # COMBINING RIGHT ARROW ABOVE
HAT = "\u0302"  # COMBINING CIRCUMFLEX ACCENT


@pytest.mark.parametrize(
    ("spelling", "key"),
    [
        # The spellings the course page must understand (one per line of the spec).
        ("bold d", BOLD_D),
        ("d in bold", BOLD_D),
        ("blackboard bold R", REALS),
        (r"\vec v", "v" + ARROW),
        (r"\omega", "\u03c9"),
        (r"\infty", "\u221e"),
    ],
)
def test_spellings_of_one_symbol_share_a_key(spelling, key):
    assert canonical_symbol(spelling) == key


@pytest.mark.parametrize(
    "spelling",
    [
        "",
        "vector v",  # a meaning, not a spelling: bold or an arrow?
        "bold " + "d" * 70,
    ],
)
def test_anything_else_is_not_understood(spelling):
    assert canonical_symbol(spelling) is None


def test_keys_are_stable_and_fit_the_database_column():
    for spelling in ("bold d", r"\vec{\mathbf{v}}", "bold script L", "c hat"):
        key = canonical_symbol(spelling)
        assert key is not None and len(key) <= MAX_SYMBOL_CHARS
        assert canonical_symbol(key) == key  # a key is its own key
        assert unicodedata.normalize("NFC", key) == key


@pytest.mark.parametrize(
    ("parts", "key"),
    [
        (("d", "bold"), BOLD_D),
        (("v", "bold", "vec"), "\U0001d42f" + ARROW),
    ],
)
def test_parts_from_mathml_give_the_same_keys(parts, key):
    assert canonical_from_parts(*parts) == key


@pytest.mark.parametrize(
    "parts",
    [
        ("dx", "bold"),
        ("", None),
    ],
)
def test_parts_that_are_not_one_symbol_have_no_key(parts):
    assert canonical_from_parts(*parts) is None

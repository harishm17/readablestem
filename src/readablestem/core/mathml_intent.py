"""The one MathML 4 speech attribute our allowlists accept: `intent`, with two fixed values.

`intent` tells a screen reader how to read an element, so an arbitrary value would let markup
say something other than what sighted readers and the reviewer see. The three places that
rebuild MathML from an allowlist (`pipeline.validate`, `pipeline.safe_html`, `web.mathml`) all
ask `intent_allowed`; `pipeline.chem_mathml` is the only code that writes one. MathCAT (NVDA,
JAWS) switches its chemistry reading on for these two values; a reader that does not know
`intent` ignores it.
"""

from __future__ import annotations

# A table cell the writer left empty in the LaTeX (`1&&3`, a row `x&`). It is an entry, not
# spacing: the speech says "blank" for it and counts it. A `data-*` attribute is a global
# attribute in MathML Core, so no renderer or screen reader reads it and none misreads it;
# the converter writes it, and MathML from elsewhere (a book's spacing cells) has none.
TYPED_EMPTY_CELL = "data-typed-empty"

FORMULA_INTENT = ":chemical-formula"
EQUATION_INTENT = ":chemical-equation"
ALLOWED_INTENTS = frozenset({FORMULA_INTENT, EQUATION_INTENT})


def intent_allowed(value: str) -> bool:
    """True only for the two chemistry values, compared exactly (no trimming, no case folding)."""
    return value in ALLOWED_INTENTS

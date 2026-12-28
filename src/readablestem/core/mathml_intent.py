"""The one MathML 4 speech attribute our allowlists accept: `intent`, with two fixed values.

`intent` tells a screen reader how to read an element, so an arbitrary value would let markup
say something other than what sighted readers and the reviewer see. The three places that
rebuild MathML from an allowlist (`pipeline.validate`, `pipeline.safe_html`, `web.mathml`) all
ask `intent_allowed`; `pipeline.chem_mathml` is the only code that writes one. MathCAT (NVDA,
JAWS) switches its chemistry reading on for these two values; a reader that does not know
`intent` ignores it.

Three more values are written and never accepted, each for something the product's own reading
says that the bare markup does not (`pipeline.speech.spoken_hints`): `UNIT_INTENT` on a unit of a
measurement, `SUN_INTENT` on the circled dot of a subscript, and `UNCERTAINTY_INTENT` on a value
with its uncertainty, whose parts carry an `arg` name. `pipeline.safe_html` writes them when it
puts an equation in a page, from that reading alone, so no input can choose them; the allowlists
refuse or drop them on input like any other.
"""

from __future__ import annotations

# A table cell the writer left empty in the LaTeX (`1&&3`, a row `x&`). It is an entry, not
# spacing: the speech says "blank" for it and counts it. A `data-*` attribute is a global
# attribute in MathML Core, so no renderer or screen reader reads it and none misreads it;
# the converter writes it, and MathML from elsewhere (a book's spacing cells) has none.
TYPED_EMPTY_CELL = "data-typed-empty"

# Whether a table is the rows of one equation (`aligned`, `align`, `split`, `gathered`), "true",
# or an entry table (a matrix, an `array`, `cases`), "false". The LaTeX converter writes it for
# every table, from the environment it rewrote; MathML from elsewhere has none, and the guess in
# `pipeline.mathml_shape` fills in "true" for the tables that look like aligned rows.
ALIGNED_ROWS = "data-aligned-rows"

# Whether a table is what the writer called `cases` (a definition by cases), "true"; the LaTeX
# converter writes it from the environment it saw, and a table with no record is not known to be
# one (a brace drawn round an `array`, a book's MathML). The speech reads it; it never guesses
# cases from what the cells say.
CASES = "data-cases"

# Whether the stroke of a `menclose` is a slash that is notation (Feynman's `\slashed{p}`,
# `\not p`), "true", and not work struck out (`\cancel`): the two print alike and are said
# differently.
SLASHED = "data-slashed"

# Private-use characters the converter puts in a `\text{}` of the LaTeX to carry what
# latex2mathml cannot: the first cell of a rewritten alignment environment, the first cell of a
# `cases` environment, and the width of a `\multicolumn` cell. They are taken out of the MathML
# before anything else reads it.
ALIGNMENT_MARK = "\ue000"
SPAN_MARK = "\ue001"
CASES_MARK = "\ue002"

FORMULA_INTENT = ":chemical-formula"
EQUATION_INTENT = ":chemical-equation"
ALLOWED_INTENTS = frozenset({FORMULA_INTENT, EQUATION_INTENT})
# MathCAT says a unit's name for it ("metres", "grams"), not its letters ("m", "g").
UNIT_INTENT = ":unit"
# The circled dot of `M_\odot`: "sun", not "circled dot operator".
SUN_INTENT = "sun"
# `36^{+5}_{-4}`: the value, then the upper and the lower amount ("36 positive 5 negative 4"),
# not a subscript and a power. `_` is MathML's name for a list read with no words of its own. The
# names are those of the value, the lower and the upper script, in the order of `msubsup`.
UNCERTAINTY_ARGS = ("v", "m", "p")
UNCERTAINTY_INTENT = "_($v,$p,$m)"


def intent_allowed(value: str) -> bool:
    """True only for the two chemistry values, compared exactly (no trimming, no case folding)."""
    return value in ALLOWED_INTENTS

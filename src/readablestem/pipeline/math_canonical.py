r"""Are two readings of a formula the same formula? One answer for the whole product.

A reading is LaTeX or MathML (`is_mathml` tells them apart). `compare(a, b)` says which
kinds of sameness hold, strongest first:

- `TREE`: the normalised MathML trees are equal (`pipeline.formula_tree`, lenient).
- `NOTATION`: the same once notation that does not change what is said is written alike
  (`canonical_latex`): `\mathrm{in}`, `\textrm{in}` and `\operatorname{in}` as `\text{in}`;
  `\bm` as `\boldsymbol`; `\left(` as `(` (and `\bigl`, `\Bigr`...); spacing commands and
  spaces; braces around one symbol (`x^{2}`, `{x}`, `{{x}}`); `x^b_a` as `x_a^b`. Only LaTeX
  has notation to fold; for two MathML readings it is `TREE`.
- `SPOKEN`: ReadableSTEM's speech (`pipeline.speech.mathml_to_speech`) says both in the same
  words, so a listener hears one formula (`\mathbf{x}` and `\boldsymbol{x}`: "bold x").
- `SYMBOLS`: the same symbol stream, in the same order, with the same fractions, roots and
  scripts (`pipeline.formula_symbols`, tables flattened), letter styles included.
- `SYMBOLS_UNSTYLED`: the same stream with the style of letters ignored (the comparison
  the equation step makes between the page reader's reading of a span and its own).

The kinds are not strictly nested (two formulas can sound alike with different symbols), so
`Comparison.holds` lists every kind that holds and `kind` is the strongest, in the order above.
When none holds, `reason` is a short code and `detail` says where: "unreadable_a",
"unreadable_b", "empty_a", "empty_b", "order" (the same symbols in another order or
structure) and "symbols" (other symbols). `detail` is "index:a_atom|b_atom" of the first
difference in the symbol streams. It holds formula text: never log it.

Pure functions, no model call, no network.
"""

from __future__ import annotations

import re

from readablestem.pipeline import formula_symbols as sym
from readablestem.pipeline import formula_tree as eq

_STYLE_PREFIX = re.compile(r"^[a-z][a-z-]*:(?=.)")


def _unstyled(stream: list[str]) -> list[str]:
    """The stream without the style that letters carry (`bold:d`): the two readings of a span
    are compared for symbols, and a letter's weight is the text-layer checks' business
    (`equation.text_layer_style`), where the PDF's own glyphs say what it is. The page reader
    reads a bold vector as a plain letter often enough that comparing weight made it
    disagree with a right answer."""
    return [_STYLE_PREFIX.sub("", atom) for atom in stream]


def latex_stream(latex: str) -> list[str] | None:
    """The normalised symbol stream of a LaTeX reading (`pipeline.formula_symbols`)
    without letter styles; None if it does not convert."""
    try:
        return _unstyled(sym.symbols_of_latex(latex))
    except (eq.MathMLError, ValueError, RecursionError):
        return None


_WEIGHT = re.compile(r"^(?:bold-italic|bold|italic|normal|sans-serif|monospace):(?=.)")


def symbols_said(latex: str) -> list[str] | None:
    r"""`latex_stream` with the styles that make another symbol of a letter (`\mathcal{P}`,
    `\mathfrak{g}`) and without those that only set it bold, italic or upright."""
    try:
        return [_WEIGHT.sub("", atom) for atom in sym.symbols_of_latex(latex)]
    except (eq.MathMLError, ValueError, RecursionError):
        return None


def mathml_stream(mathml: str) -> list[str] | None:
    """The same stream for MathML (the equation step's reading)."""
    try:
        return _unstyled(sym.symbols_of(mathml))
    except (eq.MathMLError, ValueError, RecursionError):
        return None


# ------------------------------------------------------------------ notation folding


# --------------------------------------------------------------------- readings


# ------------------------------------------------------------------- comparison

"""The names of functions, in one place.

TeX sets a function name upright and without the spacing of a product: `\\sin x`, `\\max_x f`,
`\\Pr(A)`. The commands that do it are the 32 the LaTeX kernel defines (`TEX_FUNCTIONS`); ten of
them take their limits under the name in display style (`TEX_LIMIT_FUNCTIONS`). A name is also
written as letters (`\\mathrm{max}`, `\\operatorname{max}`), and every module that decides "is this
a function name" (the converter's name pass, the normal form, the speech, the layout step's maths
words, the text-layer comparison, the scorers' printed forms) reads this module, so a name that one
treats as a function is a function for all of them.

`FUNCTION_NAMES` is the 32 plus `mod`: not a TeX function command (`\\bmod` and `\\pmod` are
operators of their own) but the product reads and speaks it as a function name beside the others
(`speech.FUNCTIONS`, the vector reading, the slide rule). A list that means something narrower on
purpose derives from these and says what it adds or removes where it is written. latex2mathml
keeps its own `commands.FUNCTIONS` (the names its tokenizer writes as `<mi>`; it holds some the
LaTeX kernel does not, `\\tg` and `\\sh`, and none of `max`, `min`, `lim`, `det`, `gcd`, `Pr`, which
it writes as operators); the product's normal form makes both spellings the same token.
"""

from __future__ import annotations

TEX_FUNCTIONS: frozenset[str] = frozenset(
    (
        *("arccos", "arcsin", "arctan", "arg", "cos", "cosh", "cot", "coth", "csc", "deg", "det"),
        *("dim", "exp", "gcd", "hom", "inf", "ker", "lg", "lim", "liminf", "limsup", "ln", "log"),
        *("max", "min", "Pr", "sec", "sin", "sinh", "sup", "tan", "tanh"),
    )
)

# The names TeX sets as operators with limits (`\mathop`, limits under in display style).
TEX_LIMIT_FUNCTIONS: frozenset[str] = frozenset(
    ("det", "gcd", "inf", "lim", "liminf", "limsup", "max", "min", "Pr", "sup")
)

# The ones read as an operator over its limit (`\max_x f`, `\lim_{x\to 0}`): `det`, `gcd` and `Pr`
# take limits in TeX too, but are functions of their argument and a script on them is a subscript.
LIMIT_OPERATOR_NAMES: frozenset[str] = TEX_LIMIT_FUNCTIONS - {"det", "gcd", "Pr"}

FUNCTION_NAMES: frozenset[str] = TEX_FUNCTIONS | {"mod"}

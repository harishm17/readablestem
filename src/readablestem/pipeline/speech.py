"""MathML -> plain-English speech text. Deterministic.

Used on the review screen and in the report so a reviewer can read what a screen reader
would roughly say. The output HTML keeps MathML only (screen readers voice it natively);
speech is never injected as aria-label, which would hide the maths structure.

The input goes through the normaliser (`pipeline.formula_tree.normalize`) first, so
OpenStax-style and latex2mathml-style markup read the same: `mstyle` bold becomes a bold
token, math alphanumerics (U+1D41D) become a letter plus `mathvariant`, `mfenced` becomes
explicit fences, and spacing elements disappear. The rules then follow ClearSpeak-style
conventions, kept short:

- fractions: "a over b" when both parts are one or two plain tokens, otherwise
  "the fraction ... over ... end fraction";
- a script above: "x squared", "x to the power n" ("... end power" when compound) where it can
  be nothing but a power, and "F superscript mu nu" where it can be a label or an index;
- a sign: its meaning where the expression proves it ("X is independent of Y", "3 times 4"), and
  otherwise the sign as printed ("a slash b", "u dot v", "G equals with a tilde above H");
- subscripts: "x sub 0", "v sub avg" ("... end sub" when compound);
- a value with its uncertainty: signed amounts of opposite signs above and below a number are
  "36, plus 5, minus 4";
- large operators: "the sum from i equals 1 to n of", "the limit as x approaches 0 of";
- accents: an arrow over a symbol is "vector d", a bold symbol is "bold d";
- course notation: a styled letter the instructor's course gives a meaning reads with the
  meaning in place of its style ("vector d" for a bold d the course calls a vector; see
  `readings` below and `pipeline.notation_memory`);
- tables: "row 1: ...; row 2: ..." (cells of an aligned equation read as one line);
- matrices: a table inside parentheses or brackets reads "the 2 by 2 matrix; row 1: a, b;
  row 2: c, d; end matrix" (bars: "determinant"; a column or row of numbers: "column
  matrix", "row matrix");
- cases: a table after an opening brace reads "cases: case 1: x squared, if x greater than
  0; case 2: 0, otherwise; end cases";
- nuclides: an empty base with mass and atomic number scripts before an element reads
  "carbon 14, atomic number 6" (`speech_nuclides`);
- units: upright letters or text after a number read as a unit, "5 m/s" as "5 meters per
  second" (`speech_units`); an italic letter is a variable and is never a unit;
- text is read verbatim, except words that are a single maths symbol ("=" -> "equals");
- a capital letter is said "cap K" (`CAP`; a Greek capital "cap delta"), so a voice does not read
  "capital" before every letter of a formula; the review screen's own sentences still say
  "capital" (`in_full_words`). An upright word (`\\mathrm{Var}`, `\\text{Hz}`) is one `mi` in
  the normal form (`mathml_shape`) and is read as written, with no "cap"; an element symbol in a
  chemical formula adds none either (`speech_chem`);
- the rules carry a version (`SPEECH_VERSION`): a reading stored by older rules, and not written
  by a person, is made again from its MathML when it is shown (`reading_for`, `refresh_readings`);
- two different prints are never said alike, and one is never the other said up to a trailing
  "end ..." word: a scoped construct (a power, a subscript, a root, an accent, a fraction, a pair
  of bars) that holds more than one thing, or that something follows, says where it ends ("e to
  the power minus x end power plus 1" against "e to the power minus x plus 1 end power"); a
  fraction that follows something says where it starts ("a plus the fraction b over c end
  fraction"); a short fraction that a plain token follows closes itself ("1 over 2 end fraction
  m v squared" for `\\frac{1}{2}mv^2`, "1 over 2 m v squared" for `\\frac{1}{2m}v^2`); paired bars
  read "the absolute value of x" (a pair of double bars "the norm of x"), and a lone bar keeps
  its meaning below;
- a sign is read for what it does in its place: a bar between the arguments of a probability or
  an expectation is "given" and in set braces "such that" (elsewhere "divides"); a centered dot or a
  cross between vectors is "dot" or "cross" (between numbers and scalars "times"); a transpose,
  a star, a dagger and an inverse function are "A transpose", "x star", "A dagger" and "inverse
  sine"; a negated relation is read as its own words ("is not less than or equal to").
"""

# This module is a table of maths symbols; characters that look like Latin letters
# (Greek nu, the multiplication sign, the tilde operator) are the point, not a mistake.
# ruff: noqa: RUF001

from __future__ import annotations

import copy
import re
import unicodedata
import xml.etree.ElementTree as ET
from collections.abc import Callable, Collection, Iterable, Mapping
from contextvars import ContextVar
from functools import cache
from itertools import groupby, pairwise
from typing import Any

import defusedxml
import defusedxml.ElementTree as DET

from readablestem.core.mathchars import is_relation
from readablestem.core.mathml_intent import (
    ALIGNED_ROWS,
    ALLOWED_INTENTS,
    CASES,
    SLASHED,
    SUN_INTENT,
    TYPED_EMPTY_CELL,
    UNCERTAINTY_ARGS,
    UNCERTAINTY_INTENT,
    UNIT_INTENT,
)
from readablestem.core.notation import canonical_from_parts
from readablestem.core.tex_functions import (
    FUNCTION_NAMES,
    LIMIT_OPERATOR_NAMES,
    TEX_FUNCTIONS,
    TEX_LIMIT_FUNCTIONS,
)
from readablestem.core.types import EquationFix
from readablestem.pipeline import speech_chem
from readablestem.pipeline.chem_mathml import shape_chemistry
from readablestem.pipeline.formula_tree import (
    APPLIED,
    CHEMISTRY,
    SOURCE,
    SPACED,
    TIGHT,
    TIMES,
    WIDE,
    WORD,
    normalize,
)
from readablestem.pipeline.hyphens import words
from readablestem.pipeline.mathml_shape import free_scripts, normal_form
from readablestem.pipeline.speech_nuclides import ELEMENTS, nuclide_words
from readablestem.pipeline.speech_units import is_unit_symbol, unit_words

MAX_DEPTH = 64

# The version of these rules. A reading is stored with the version that wrote it
# (`EquationFix.speech_version`); raise this number whenever a rule changes what is said, and
# every older stored reading is made again from its MathML where it is shown (`reading_for`).
# 2: "cap K" for a capital, no word for the letters of a name, a pause after a coefficient.
# 3: scope ends: a power, a subscript, a root, an accent or a fraction that holds more than one
#    thing and is followed by something says where it ends; paired bars read "the absolute
#    value of".
# 4: a bar before an absolute value in set braces is "such that"; a double bar with a script
#    (`\\|A\\|_F`) is a norm; bars around a cross of two things that are not numbers keep
#    "vertical bar".
# 5: an upright word is one token (`\\mathrm{Hz}`, `\\text{min}`) and the speech runs the page's
#    normal form on the MathML it is given (`mathml_shape.normal_form`), so stored, table and
#    book MathML read as the page does; a name applied to an argument (`2\\min(a,b)`,
#    `2\\mathrm{min}\\left(a,b\\right)`; `mathml_shape.applies_to_argument`) is never a unit, and
#    a name that is also an element (`Pr`) is the element only where the chemistry reader reads
#    its row as chemistry on other evidence; a unit after a quantity is the unit when it is a unit
#    word of two letters or more after a variable, an element symbol that is a unit too (`C`, `K`,
#    `Pa`) when a space follows the number (`2\\,\\mathrm{C}`) and the element when tight
#    (`2\\mathrm{C}`); a row is chemistry only with evidence (`speech_chem.is_chem_row`), and "the
#    concentration of" is decided once per expression (a bracket round any species counts for
#    all); a joined upright token is said as a word only when known (function name, unit,
#    lowercase word), otherwise spelled (`AB`, `HA`, `pH`); a `cases` environment (`data-cases`) is
#    cases, a brace round aligned rows a system, round plain values a matrix and round anything
#    else (a relation, text, a word) read as written; a sized null delimiter (`\\Big.`,
#    `\\middle.`) says nothing; a cell the writer left empty in an entry table
#    (`data-typed-empty`) is "blank", book spacing is not said; a table is aligned rows when
#    the converter recorded it (`data-aligned-rows`); a determinant that is not square is a
#    matrix; an augmented matrix says its bar, a ruled table does not; a fill-in blank in maths or
#    text (an underlined space, a run of underscores of its own) is "blank", but an underscore
#    between a letter or digit and another, or in a font group, is the printed underscore, and
#    bold text is said as its own letters.
# 6: a sign is said by where it stands (`x != y` "not equal to", `n! = 6` a factorial, `\exists!`,
#    `\triangleq`, `\bot`, `x^\star`, a complement, a double-struck digit); letters an invisible
#    times parts are not joined into one unit name.
# 7: chemistry is decided once, where the MathML gets its shape (`chem_mathml.has_evidence`), and
#    the reading follows it: a formula typed in one group (`\\mathrm{S_8}`, `\\ce{O2}`) is said as
#    one, "S 8". A bold number (`\\mathbf{0}`) is said "bold 0".
# 8: a value with its uncertainty (`36^{+5}_{-4}`) is "36, plus 5, minus 4", not a subscript and a
#    power; a unit with a Greek letter typed outside its text group (`5\\,\\mu\\text{m}`,
#    `5\\,\\Omega`) is the unit (`mathml_shape`, rule 8); a numbered charge says "charge" ("S O 4
#    charge 2 minus") however its formula is grouped; a circled dot as a subscript is "sun".
#    A script is a power, and a sign has a meaning, only where the expression proves it
#    (`_is_label`, `_mark_rows`): otherwise both are said as printed.
# 9: a procedure's name in capitals (`\\text{PUSH}(S, x)`) is a word, also when its letters could be
#    element symbols.
# 10: the lines of a chemical formula are bonds, a rule of inference is not a fraction, two
#    bars round a value are its absolute value, the columns of an aligned equation are parted by a
#    pause, and a genotype says its capitals.
# 11: quantum states are bras and kets, units with powers below zero are units, shells have electron
#    counts, a charge is said to be one, and a raised label of several tokens says where it ends.
# 13: the lines of a formula in a reaction with an arrow are bonds too.
SPEECH_VERSION = 13


class SpeechError(ValueError):
    """The input is not MathML that can be read. The message never contains the input."""


GREEK = {
    "α": "alpha", "β": "beta", "γ": "gamma", "δ": "delta", "ε": "epsilon", "ϵ": "epsilon",
    "ζ": "zeta", "η": "eta", "θ": "theta", "ϑ": "theta", "ι": "iota", "κ": "kappa",
    "λ": "lambda", "μ": "mu", "ν": "nu", "ξ": "xi", "ο": "omicron", "π": "pi", "ϖ": "pi",
    "ρ": "rho", "ϱ": "rho", "σ": "sigma", "ς": "sigma", "τ": "tau", "υ": "upsilon",
    "φ": "phi", "ϕ": "phi", "χ": "chi", "ψ": "psi", "ω": "omega",
}  # fmt: skip
# A capital letter is "cap K": one syllable, so a formula with many capitals stays quick to hear.
CAP = "cap"


def in_full_words(said: str) -> str:
    """A reading as the review screen's own sentences name a letter ("capital X", not the
    "cap X" a voice says): for the words a person reads, not the ones a voice speaks."""
    return f"capital {said[len(CAP) + 1 :]}" if said.startswith(f"{CAP} ") else said


GREEK.update({ch.upper(): f"{CAP} {name}" for ch, name in list(GREEK.items()) if ch.upper() != ch})

SYMBOLS = {
    # operators
    "=": "equals", "+": "plus", "−": "minus", "-": "minus", "±": "plus or minus",
    "∓": "minus or plus", "×": "times", "·": "times", "⋅": "times", "∗": "star",
    "*": "star", "÷": "divided by", "/": "slash", "∘": "composed with",
    "√": "square root", "!": "factorial", "!=": "not equal to", "%": "percent", "′": "prime",
    "″": "double prime",
    "↯": "contradiction", "⊏": "square subset of", "⊐": "square superset of",
    "⊑": "square subset of or equal to", "⊒": "square superset of or equal to",
    "‴": "triple prime", "°": "degrees", "∠": "angle", "∂": "partial", "∇": "nabla",
    "∞": "infinity", "ℏ": "h bar", "ℓ": "script l", "∅": "the empty set",
    "…": "dot dot dot", "⋯": "dot dot dot", "⋮": "vertical dots", "⋱": "diagonal dots",
    "&": "ampersand",
    # relations
    "<": "less than", ">": "greater than", "≤": "less than or equal to",
    "≥": "greater than or equal to", "⩽": "less than or equal to",
    "⩾": "greater than or equal to", "≠": "not equal to", "≈": "approximately equals",
    "≃": "similar or equal to", "≅": "equals with a tilde above", "∼": "tilde sign",
    "≍": "is asymptotic to",
    "≲": "less than or approximately equal to", "≳": "greater than or approximately equal to",
    "≐": "equals with a dot above",
    "≡": "is equivalent to", "∝": "proportional to", "≪": "much less than",
    "≫": "much greater than", "∈": "is an element of", "∉": "is not an element of",
    "⊂": "is a subset of", "⊆": "is a subset of or equal to", "⊃": "is a superset of",
    "⊥": "perp", "∥": "parallel", "∣": "vertical bar", "∴": "therefore",
    "∵": "because", "∀": "for all", "∃": "there exists", "¬": "not", "∧": "and",
    "∨": "or", "∪": "union", "∩": "intersection", "∖": "set minus", "⧵": "set minus",
    "\\": "backslash",
    "~": "tilde sign", "†": "dagger", "‡": "double dagger", "⊤": "top", "⊢": "turnstile",
    "∁": "the complement of", "§": "section", "℧": "mhos",
    "⊨": "double turnstile", "⊧": "double turnstile",
    "⇀": "right harpoon", "↪": "right arrow with a hook", "↠": "double-headed right arrow",
    "≺": "precedes", "≻": "succeeds", "≼": "precedes or equals",
    "≽": "succeeds or equals", "∤": "does not divide", "∄": "there does not exist",
    "⊇": "is a superset of or equal to", "∋": "contains the member", "⟂": "perp",
    "⊲": "is a normal subgroup of", "⊳": "contains as a normal subgroup",
    "⊴": "is a normal subgroup of or equal to", "⊵": "contains as a normal subgroup or equal to",
    "⊩": "forces", "≜": "is defined as", "≝": "is defined as", "⋆": "star", "△": "triangle",
    "⪯": "precedes or equals", "⪰": "succeeds or equals", "≦": "less than or equal to",
    "≧": "greater than or equal to", "⊊": "is a proper subset of",
    "⊋": "is a proper superset of", "⫅": "is a subset of or equal to",
    "⫆": "is a superset of or equal to", "↾": "restricted to", "∎": "end of proof",
    "□": "square", "◻": "square", "■": "filled square", "◼": "filled square",
    "▽": "down-pointing triangle", "▿": "down-pointing triangle", "▵": "triangle",
    "ı": "i", "ȷ": "j", "⋉": "semidirect product", "⋊": "semidirect product",
    "‰": "per mille", "#": "number sign",
    # arrows
    "→": "right arrow", "⟶": "right arrow", "←": "left arrow", "⟵": "left arrow",
    "↔": "left right arrow", "⟷": "left right arrow", "⇒": "implies", "⟹": "implies",
    "⇐": "is implied by",
    "⇔": "if and only if", "⟺": "if and only if", "↦": "maps to", "↑": "up arrow",
    "↓": "down arrow", "⇌": "equilibrium arrow",
    # fences and punctuation
    "(": "open parenthesis", ")": "close parenthesis", "[": "open bracket",
    "]": "close bracket", "{": "open brace", "}": "close brace", "|": "vertical bar",
    "‖": "double vertical bar", "│": "vertical bar", "║": "double vertical bar",
    "⟨": "open angle bracket", "⟩": "close angle bracket",
    "⟦": "open double bracket", "⟧": "close double bracket",
    "⨌": "quadruple integral", "⨏": "average integral",
    "⌊": "open floor", "⌋": "close floor", "⌈": "open ceiling", "⌉": "close ceiling",
    ",": "comma", ";": "semicolon", ":": "colon", ".": "period", "?": "question mark",
    "‥": "dot dot",
    # large operators (as plain symbols; with limits they read as "the sum from ...")
    "∑": "sum", "∏": "product", "∐": "coproduct", "∫": "integral",
    "∬": "double integral", "∭": "triple integral", "∮": "closed integral",
    "∯": "closed surface integral", "∰": "closed volume integral",
    "⋃": "union", "⋂": "intersection", "⨁": "circled plus", "⨂": "circled times",
    "⋁": "big vee", "⋀": "big wedge",
}  # fmt: skip

# What each function name is said as: the words of every name in
# `core.tex_functions.FUNCTION_NAMES` (`arg` and `hom` have no other word: they are said as the
# word they are written, "arg" and "hom"). A name missing here fails at import, so the list
# and the words cannot drift.
_FUNCTION_WORDS = {
    "sin": "sine", "cos": "cosine", "tan": "tangent", "cot": "cotangent", "sec": "secant",
    "csc": "cosecant", "arcsin": "arc sine", "arccos": "arc cosine",
    "arctan": "arc tangent", "sinh": "hyperbolic sine", "cosh": "hyperbolic cosine",
    "tanh": "hyperbolic tangent", "coth": "hyperbolic cotangent", "log": "log", "lg": "l g",
    "ln": "natural log", "exp": "exponential", "det": "determinant", "dim": "dimension",
    "ker": "kernel", "gcd": "greatest common divisor", "deg": "degree", "mod": "mod",
    "Pr": "probability", "arg": "arg", "hom": "hom", "lim": "limit", "max": "maximum",
    "min": "minimum", "sup": "supremum", "inf": "infimum", "limsup": "limit superior",
    "liminf": "limit inferior",
}  # fmt: skip

# Operators that take limits ("the sum from ... to ... of").
LARGE_OPERATORS = {
    "∑": "sum", "∏": "product", "∐": "coproduct", "∫": "integral", "∬": "double integral",
    "∭": "triple integral", "∮": "closed integral", "⋃": "union", "⋂": "intersection",
    "⨌": "quadruple integral", "⨏": "average integral",
    "⨁": "circled plus", "⨂": "circled times", "⋁": "big vee", "⋀": "big wedge",
    "∯": "closed surface integral", "∰": "closed volume integral",
}  # fmt: skip
# The function names that take their limits as "the maximum over x of f" and "the limit as x
# approaches 0 of" (`core.tex_functions.LIMIT_OPERATOR_NAMES`).
LIMIT_OPERATORS = {name: _FUNCTION_WORDS[name] for name in sorted(LIMIT_OPERATOR_NAMES)}
# The names that take their limits as "the arg max over x of f": `\argmax`,
# `\operatorname{argmax}`, and `\arg\max` (the row marks the `max`, `_mark_signs`).
_ARG_OPERATORS = {
    "arg max": "arg max", "argmax": "arg max", "arg min": "arg min", "argmin": "arg min",
}  # fmt: skip
# The other function names: the TeX names (less the limit operators) and `mod`.
FUNCTIONS = {name: _FUNCTION_WORDS[name] for name in sorted(FUNCTION_NAMES - set(LIMIT_OPERATORS))}
# Two that TeX has no command for, and the spaced names `\liminf` and `\limsup` print.
FUNCTIONS |= {"sech": "hyperbolic secant", "csch": "hyperbolic cosecant"}
LIMIT_OPERATORS |= {"lim inf": "limit inferior", "lim sup": "limit superior"}
LIMIT_OPERATORS |= {"inj lim": "direct limit", "proj lim": "inverse limit"}

# mover accents: character -> (template); "{}" is the base.
OVER_ACCENTS = {
    "→": "vector {}", "⃗": "vector {}", "^": "{} hat", "ˆ": "{} hat", "̂": "{} hat",
    "¯": "{} bar", "―": "{} bar", "‾": "{} bar", "̄": "{} bar", "_": "{} bar",
    "˙": "{} dot", "̇": "{} dot", "¨": "{} double dot", "̈": "{} double dot",
    "⃛": "{} triple dot",
    "~": "{} tilde", "˜": "{} tilde", "̃": "{} tilde", "←": "{} with left arrow above",
    "↔": "{} with left right arrow above", "⏞": "{} with overbrace", "ˇ": "{} check",
    "˚": "{} ring", "̊": "{} ring", "·": "{} with dot above", "⋅": "{} with dot above",
}  # fmt: skip
UNDER_ACCENTS = {
    "_": "{} underlined", "―": "{} underlined", "‾": "{} underlined", "¯": "{} underlined",
    "⏟": "{} with underbrace", "→": "{} with right arrow below",
}  # fmt: skip

VARIANT_PREFIX = {
    "bold": "bold", "bold-italic": "bold", "bold-sans-serif": "bold",
    "sans-serif-bold-italic": "bold", "double-struck": "double-struck", "script": "script",
    "bold-script": "bold script", "fraktur": "fraktur", "bold-fraktur": "bold fraktur",
}  # fmt: skip

_TRAILING_PUNCT = ".,;"
_TOKENS = {"mi", "mn", "mo", "mtext", "ms"}


# ------------------------------------------------------------------------ parsing


def _parse(mathml: str) -> ET.Element:
    """defusedxml parse, depth-capped, then the scorer's normalisation."""
    try:
        root = DET.fromstring(
            mathml.strip(), forbid_dtd=True, forbid_entities=True, forbid_external=True
        )
    except (ET.ParseError, defusedxml.DefusedXmlException) as exc:
        raise SpeechError(f"MathML could not be parsed ({type(exc).__name__})") from None
    return _prepare(root)


def _prepare(root: ET.Element) -> ET.Element:
    """A parsed `math` tree, depth-capped, in the normal form and the scorer's normalisation."""
    stack = [(root, 1)]
    while stack:
        elem, depth = stack.pop()
        if depth > MAX_DEPTH:
            raise SpeechError("MathML nested too deeply")
        stack.extend((child, depth + 1) for child in elem)
    _restore_upright_symbols(root)
    _retag_operator_glyphs(root)
    free_scripts(root)
    for row in list(root.iter()):
        _mark_words(row)
        _part_from_signs(row)
        _join_numbers(row)
    # The reading is made from the normal form the page has (words joined into one token, a
    # name applied to an argument marked, `Pr` the element or the function), whichever way the
    # MathML arrived: a stored reading, a table's, Listen's and a book's are not in it until it
    # is asked, so the alt text and the page cannot disagree about a name.
    shape_chemistry(root, carry=True)
    _restore_upright_symbols(root)
    normal_form(root)
    normalized = normalize(root, for_speech=True)
    # "The concentration of" is decided once for the whole expression, not bracket by bracket.
    speech_chem.mark_concentrations(normalized)
    speech_chem.mark_arrow_labels(normalized)
    for row in filter(_is_row, normalized.iter()):
        _join_dots(row)
        _join_slanted_fractions(row)
        _join_double_bars(row)
        _join_names(row)
    return normalized


_SLASHES = frozenset({"/", "∕"})


def _name_minutes(row: ET.Element, i: int) -> None:
    r"""`min` raised to minus one, or under a line or after a slash with nothing after it to be the
    least of (`\mathrm{\mu mol/min}`), is the minute, a word: a minimum has no inverse and has
    something it is taken of. Beside a `max` it is the least value."""
    kid = row[i]
    inverse = _local_name(kid) == "msup" and _text_of(kid[1]) in {"-1", "−1"}
    word = kid[0] if inverse else kid
    while _local_name(word) == "mrow" and len(word) == 1:
        word = word[0]
    if _local_name(word) not in {"mi", "mo"} or _text_of(word) != "min":
        return
    after = row[i + 1] if i + 1 < len(row) else None
    ends = after is None or (_mark_of(after) or "(") not in {*_OPENERS, _FUNCTION_APPLICATION}
    under = i > 0 and (_local_name(row) == "mfrac" or _text_of(row[i - 1]) in _SLASHES)
    if inverse or (under and ends and not any("max" in _text_of(k) for k in row[:i])):
        word.tag = word.tag.removesuffix(_local_name(word)) + "mtext"


def _mark_of(node: ET.Element) -> str | None:
    """`_mo_text` of a node that still has its namespace."""
    return _text_of(node) if _local_name(node) == "mo" else None


def _mark_words(row: ET.Element) -> None:
    r"""`\text{In }\mathrm{NH_3}`: an English word and a space before a formula, and no element."""
    for text, after in pairwise(row):
        word = text.text or ""
        if (
            _local_name(text) == "mtext"
            and word[-1:].isspace()
            and word.strip() in ELEMENTS
            and word.strip().lower() in words()
            and "".join(after.itertext()).strip()[:1].isalnum()
        ):
            text.set(WORD, "true")


def _part_from_signs(row: ET.Element) -> None:
    """What TeX groups by its place and not by its meaning: a sign alone in braces is the sign,
    and `<t>` as a whole script is in angle brackets."""
    for i, kid in reversed(list(enumerate(row))):  # (before the names lose their namespace)
        name = _local_name(kid)
        _name_minutes(row, i)
        signs = [_mark_of(part) for part in kid]
        if name == "mrow" and len(kid) == 1 and signs[0] in {"=", "≡", "−", "-"}:
            kid[0].set(TIGHT, "true")
            row.remove(kid)
            row.insert(i, kid[0])
        elif i and _local_name(row) in _SCRIPTS and (signs[:1], signs[1:][-1:]) == (["<"], [">"]):
            kid[0].text, kid[-1].text = "⟨", "⟩"


def _join_dots(row: ET.Element) -> None:
    """Dots typed as three full stops (`1, ..., N`) are the one sign they print, and so are the two
    of a range (`P[i..j]`, `P[1..9]`, whose second dot a number took as its point)."""
    for before, kid in pairwise(list(row)):  # `192.168.1.0`, a number to the reader of TeX twice
        if before.tag == kid.tag == "mn" and re.fullmatch(r"\.\d+", _text_of(kid)):
            kid.text = f"{_text_of(before)}{_text_of(kid)}"
            row.remove(before)
    kids = list(row)
    i = 0
    while i + 1 < len(kids):
        dots = 0
        while i + dots < len(kids) and _mo_text(kids[i + dots]) == ".":
            dots += 1
        after = kids[i + dots] if i + dots < len(kids) else None
        if dots == 1 and after is not None and re.fullmatch(r"\.\d+", _text_of(after)):
            after.text = _text_of(after)[1:]
            kids[i].text = "‥"
        elif dots in {2, 3}:
            kids[i].text = "‥" if dots == 2 else "…"
            for kid in kids[i + 1 : i + dots]:
                row.remove(kid)
        i += max(dots, 1)


def _join_slanted_fractions(row: ET.Element) -> None:
    r"""A small raised number, a slash and a small lowered one (`{}^1/_2`) print a fraction. The
    lowered one hangs on nothing or, after `\!/`, on the slash."""
    kids = list(row)
    for i, upper in enumerate(kids[:-1]):
        if not (upper.tag == "msup" and len(upper) == 2 and _no_base(upper[0])):
            continue
        slash = [kids[i + 1]] if _mo_text(kids[i + 1]) in _SLASHES else []
        lower = kids[i + 1 + len(slash)] if i + 1 + len(slash) < len(kids) else None
        if lower is None or lower.tag != "msub" or len(lower) != 2:
            continue
        if _no_base(lower[0]) if slash else _mo_text(lower[0]) in _SLASHES:
            parts = [upper[1], lower[1]]
            for child in list(upper):
                upper.remove(child)
            upper.tag = "mfrac"
            upper.extend(parts)
            for used in [*slash, lower]:
                row.remove(used)


def _plain(node: ET.Element) -> str:
    """A token's text without its style (a bold number's digits)."""
    return unicodedata.normalize("NFKC", node.text or "")


_THOUSANDS = re.compile(r"[1-9]\d{0,2}(?:,\d{3})*")
_GROUP = re.compile(r"\d{3}(?:\.\d+)?")
# A comma that can only be a decimal one: after a nought, or before any number of digits but three.
_DECIMAL_COMMA = re.compile(r"0,\d+|\d+,(?:\d{1,2}|\d{4,})")


def _join_numbers(row: ET.Element) -> None:
    """A number typed with a comma in it is one number: the comma in braces of its own (`30{,}000`,
    how TeX is told so; `validate` writes `30,000` that way). It stands between thousands, or is a
    decimal comma (`0{,}5`, `31{,}42`: `_DECIMAL_COMMA`)."""
    i = 0
    while i + 2 < len(row):
        first, comma, group = row[i : i + 3]
        if (
            _local_name(first) == _local_name(group) == "mn"
            and _local_name(comma) == "mrow"
            and len(comma) == 1
            and _text_of(comma[0]) == ","
            and (
                (_THOUSANDS.fullmatch(_plain(first)) and _GROUP.fullmatch(_plain(group)))
                or _DECIMAL_COMMA.fullmatch(f"{_plain(first)},{_plain(group)}")
            )
        ):
            first.text = f"{first.text},{group.text}"
            row.remove(comma)
            row.remove(group)
        else:
            i += 1


def _join_double_bars(row: ET.Element) -> None:
    """A norm typed with single bars (`||x||`) is the norm `\\|x\\|` prints. Two bars side by
    side open one only where the next bars are two as well (`|a||b|` is two absolute values)."""
    runs: list[list[ET.Element]] = []
    after_bar = False
    for kid in row:
        base = kid[0] if kid.tag in _SCRIPTED and len(kid) else kid
        if bar := _mo_text(base) == "|":
            if after_bar:
                runs[-1].append(kid)
            else:
                runs.append([kid])
        after_bar = bar and base is kid
    at = 0
    while at + 1 < len(runs) and len(runs[at]) == len(runs[at + 1]) in {1, 2}:
        for first, second in (run for run in runs[at : at + 2] if len(run) == 2):
            row.remove(first)
            (second[0] if second.tag in _SCRIPTED else second).text = "‖"
        at += 2


def _join_names(row: ET.Element) -> None:
    r"""`\mathbf{Pr}(X)`, `\mathsf{GREEDY}(x)`: a name set in a font is written letter by letter.
    The letters are one word where they spell a function's name, or, three or more, where they
    spell an English word (`\mathbf{rank}\,P`), are written as a name is (`\mathbf{Exp}`) or a
    bracket follows them. The parts of a name
    written with underscores (`\mathrm{MAKE\_SET}`) are one word too."""
    _join_underscored(row)
    _join_parts_of_a_number(row)
    kids = list(row)
    i = 0
    while i < len(kids):
        end = i
        font = _font_letter(kids[i]) or "none"
        while end < len(kids) and _font_letter(kids[end]) == font:
            end += 1
            # (a printed hyphen inside a name: `\mathsf{RED\text{-}BLACK}`)
            if [_text_of(k) for k in kids[end : end + 1] if k.tag == "mtext"] == ["-"]:
                end += [_font_letter(k) for k in kids[end + 1 : end + 2]] == [font]
        name = "".join(_text_of(kid) for kid in kids[i:end])
        called = end < len(kids) and _mo_text(kids[end]) == "("
        base = kids[i][0] if kids[i].tag in _SCRIPTED and len(kids[i]) else kids[i]
        opens = [_mo_text(k) for k in kids[i + 1 : i + 2]] in (["("], ["["])
        shape = i > 0 and _text_of(kids[i - 1]) in {"∠", "△"}  # (three points of a figure)
        if (
            base.tag == "mi"
            and opens
            and not shape
            and speech_chem.is_capital_name(_text_of(base), called=True)
        ):
            base.set(APPLIED, "true")  # written in one piece: `\mathrm{GET}(x)`
        named = name.istitle() and not set(name[1:]) <= set("ijkmnxyz")  # (`\mathbf{Rxy}`)
        word = called or named or name.lower() in words()
        if len(name) > 1 and (name in FUNCTION_NAMES or (len(name) > 2 and word)):
            kids[i].text = name
            kids[i].set(APPLIED, "true")
            for kid in kids[i + 1 : end]:
                row.remove(kid)
        i = max(end, i + 1)


def _join_parts_of_a_number(row: ET.Element) -> None:
    r"""`\mathfrak{Re}[z]`, `\mathbb{I}\mathbb{m}\{z\}`: the name in a font, before its argument."""
    kids = list(row)
    for first, second, after in zip(kids, kids[1:], kids[2:], strict=False):
        name = unicodedata.normalize("NFKC", _text_of(first) + _text_of(second))
        styled = all(n.tag == "mi" and n.get("mathvariant") for n in (first, second))
        styled = styled or _text_of(first) in {"ℜ", "ℑ", "ℝ", "𝕀"}
        if name in _PARTS and styled and _mo_text(after) in _OPENERS:
            first.text = name
            first.attrib.pop("mathvariant", None)
            row.remove(second)


def _font_letter(node: ET.Element) -> str | None:
    """The font of one letter of a font group whose letters stay apart, else None."""
    text = _text_of(node)
    font = node.get("mathvariant") if node.tag == "mi" else None
    letter = len(text) == 1 and text.isascii() and text.isalpha()
    return font if letter and font in {"bold", "sans-serif"} else None


def _join_underscored(row: ET.Element) -> None:
    """A run of upright letters, or of letters of one font, with an underscore inside it."""

    def part(node: ET.Element) -> bool:
        text = _text_of(node)
        font = _font_letter(node) is not None or len(text) > 1 or text == "_"
        return node.tag in {"mi", "mo"} and font and re.fullmatch(r"[A-Za-z_]+", text) is not None

    kids = list(row)
    i = 0
    while i < len(kids):
        end = i
        while end < len(kids) and part(kids[end]):
            end += 1
        name = "".join(_text_of(kid) for kid in kids[i:end])
        if end - i > 2 and "_" in name.strip("_") and name.strip("_") == name:
            kids[i].text = name
            kids[i].attrib.pop("mathvariant", None)
            for kid in kids[i + 1 : end]:
                row.remove(kid)
        i = max(end, i + 1)


def _drop_trailing_punctuation(node: ET.Element) -> None:
    """Sentence punctuation at the very end of the equation is not read."""
    while len(node):
        last = node[-1]
        if last.tag in {"math", "mrow", "mtable", "mtr", "mtd"}:
            _drop_trailing_punctuation(last)
            return
        if last.tag not in _TOKENS:
            return
        text = last.text or ""
        if text and all(ch in _TRAILING_PUNCT or ch.isspace() for ch in text):
            node.remove(last)
            continue
        if last.tag == "mtext" and text[-1:] in _TRAILING_PUNCT:
            last.text = text.rstrip(_TRAILING_PUNCT).rstrip()
        return


# ------------------------------------------------------------------------- tokens


SOLIDUS_OVERLAY = "\u0338"
# How a relation's words read once it is struck through. Anything not here gets "is not" before
# a phrase that ends in a preposition ("is not a subset of") and "not" before the rest.
_NEGATED_WORDS = {
    "equals": "is not equal to", "approximately equals": "is not approximately equal to",
    "precedes": "does not precede", "succeeds": "does not succeed",
    "precedes or equals": "does not precede or equal",
    "succeeds or equals": "does not succeed or equal",
    "implies": "does not imply",
    "maps to": "does not map to", "is implied by": "is not implied by",
    "if and only if": "is not equivalent to", "forces": "does not force",
    "less than or equal to": "is neither less than nor equal to",
    "greater than or equal to": "is neither greater than nor equal to",
    "is a subset of or equal to": "is neither a subset of nor equal to",
    "is a superset of or equal to": "is neither a superset of nor equal to",
    "contains the member": "does not contain the member",
    "contains as a normal subgroup": "does not contain as a normal subgroup",
    "contains as a normal subgroup or equal to":
        "does not contain as a normal subgroup or equal to",
    "approaches the limit": "does not approach the limit",
}  # fmt: skip
_ARROW_WORDS = frozenset(
    {"right arrow", "left arrow", "left right arrow", "up arrow", "down arrow"}
)


def _struck_base(text: str) -> str | None:
    """The relation under a negation slash: `≰` -> `≤`, `⟂` + U+0338 -> `⟂`, else None."""
    if len(text) == 2 and text[1] == SOLIDUS_OVERLAY:
        return text[0]
    if len(text) == 1:
        decomposed = unicodedata.normalize("NFD", text)
        if len(decomposed) == 2 and decomposed[1] == SOLIDUS_OVERLAY:
            return decomposed[0]
    return None


def _negated_words(text: str) -> str | None:
    """Words for a relation with a slash through it, built from the words of the relation, or
    None when `text` is not one."""
    base = _struck_base(text)
    if base is None:
        return None
    words = _char_words(base)
    if words in _ARROW_WORDS:
        return f"{words} with stroke"
    if words in _NEGATED_WORDS:
        return _NEGATED_WORDS[words]
    if words.startswith("is "):
        return f"is not {words[3:]}"
    return f"is not {words}" if words.split()[-1] in {"than", "to", "of"} else f"not {words}"


def _char_words(ch: str) -> str:
    if ch in GREEK:
        return GREEK[ch]
    if ch in SYMBOLS:
        return SYMBOLS[ch]
    negated = _negated_words(ch)
    if negated is not None:
        return negated
    if ch.isascii() and ch.isalpha():
        return f"{CAP} {ch}" if ch.isupper() else ch
    if ch.isascii():
        return ch
    name = unicodedata.name(ch, "").removeprefix("VULGAR FRACTION ")  # (½ is "one half")
    if not name:
        return ch
    # Letterlike symbols (U+211D double-struck R): "double-struck cap R".
    base = unicodedata.normalize("NFKC", ch)
    words = [CAP if w == "capital" else w for w in name.lower().split()]
    if len(base) == 1 and base.isascii() and base.isalpha() and words[-1] == base.lower():
        words[-1] = base
    return " ".join(words)


def _symbol_text(text: str) -> str | None:
    """Words for a token that is one known symbol (or Greek letter), else None."""
    if text in SYMBOLS:
        return SYMBOLS[text]
    if len(text) == 1 and text in GREEK:
        return GREEK[text]
    return None


# Course readings for the call in progress (`mathml_to_speech(readings=...)`): notation
# key -> the word read in place of the letter's style ("vector").
_READINGS: ContextVar[Mapping[str, str] | None] = ContextVar("speech_readings", default=None)


def _course_reading(text: str, variant: str | None) -> str | None:
    """The course's word for a one-letter token ("vector" for a bold d), if it has one."""
    readings = _READINGS.get()
    if not readings or len(text) != 1:
        return None
    key = canonical_from_parts(text, variant)
    return readings.get(key) if key is not None else None


# Two-letter words an upright subscript is (`T_\\mathrm{in}`, `x_\\mathrm{or}`).
_SHORT_WORDS = frozenset({"if", "in", "on", "or", "of", "to", "at", "by", "is", "as", "an", "no"})
_SYLLABLES = re.compile(
    r"[bcdfghjklmnpqrstvwxz]{0,3}[aeiouy]+(?:[bcdfghjklmnpqrstvwxz]{1,3}[aeiouy]+)*"
    r"[bcdfghjklmnpqrstvwxz]{0,3}"
)


def _is_known_word(node: ET.Element, text: str) -> bool:
    """Is an upright token of letters a word a voice says the same everywhere: a name applied to
    an argument, a unit, or a word of lower case (or one capital then lower case) with syllables
    (`rank`, `Profit`, `if`)? Anything else is the letters it is written with: `AB`, `HA`,
    `CPI`, `pH`, `sgn`, `aq`, `NFAtoGNFA` are spelled, capitals as capitals, so every engine says
    them alike and `AB = BC` reads alike on both sides."""
    if not (text.isascii() and text.isalpha()):
        return True  # not letters only (`SHA-256`, a Greek name): as written
    if node.get(APPLIED) or is_unit_symbol(text):
        return True
    if speech_chem.is_capital_name(text):
        return True
    if not (text.islower() or text.istitle()):
        return False
    if len(text) < 3:
        return text in _SHORT_WORDS
    return _SYLLABLES.fullmatch(text.lower()) is not None


def _speak_mi(node: ET.Element) -> list[str]:
    text = node.text or ""
    if not text:
        return []
    if node.get(_MARK):  # a "~" read as "is distributed as"
        return [node.get(_MARK, "")]
    variant = _course_reading(text, node.get("mathvariant")) or VARIANT_PREFIX.get(
        node.get("mathvariant", "")
    )
    if text == "%":
        variant = None  # a bold "25%": the number says it is bold
    if text in FUNCTIONS and not (text in ELEMENTS and not node.get(APPLIED)):
        words = FUNCTIONS[text]  # `Pr` is the Prandtl number or an element until it has an argument
    elif node.get(_ARG):
        words = node.get(_ARG, "")
    elif text in LIMIT_OPERATORS:
        words = LIMIT_OPERATORS[text]
    elif len(text) == 1:
        words = _char_words(text)
    else:
        symbol = _symbol_text(text)
        spelled = symbol is None and not _is_known_word(node, text)
        letters = map(_char_words, text) if speech_chem.in_pairs(text) else text
        words = symbol if symbol is not None else " ".join(letters) if spelled else text
    return [variant, words] if variant else [words]


def _speak_mo(node: ET.Element) -> list[str]:
    text = node.text or ""
    if not text:
        return []
    if node.get(_MARK):  # a reading the row gave it ("given", "dot"; see `_mark_row`)
        return [node.get(_MARK, "")]
    for table in (SYMBOLS, FUNCTIONS, LIMIT_OPERATORS):
        if text in table:
            return [table[text]]
    if len(text) == 1:
        return [_char_words(text)]
    return [_negated_words(text) or text]


def _speak_mtext(node: ET.Element) -> list[str]:
    """Text verbatim, except words that are exactly one maths symbol or Greek letter, and capitals
    that spell element symbols (`NO`, `CO`), which are said as the letters. A word of only
    underscores is a blank to fill in, said "blank" (as `inline_text` says one in a paragraph),
    unless it is typewriter text (`\\texttt{x \\_ y}`), where it is printed."""
    text = (node.text or "").strip()
    if node.get(_MARK):  # "the real part of"
        return [node.get(_MARK, "")]
    if speech_chem.capital_symbols(text):
        return [" ".join(text)]
    if (
        len(text) == 1 and text.isupper()
    ):  # a letter alone is a name (`T_{\\text{F}}`), as a `mi` is
        return [_char_words(text)]
    words = []
    printed = node.get("mathvariant") == "monospace"
    for word in (node.text or "").split():
        symbol = BLANK if not word.strip("_") and not printed else _symbol_text(word)
        words.append(symbol if symbol is not None else word)
    return words


def _speak_mn(node: ET.Element) -> list[str]:
    r"""A number, with its style when it has one, as a styled letter is: `\mathbb{1}` (the
    indicator) is "double-struck 1". A decimal comma is said as the point is (`0{,}5`, "0.5"):
    "0 comma 5" is heard as two numbers."""
    if not node.text:
        return []
    decimal = _DECIMAL_COMMA.fullmatch(_plain(node))
    text = node.text.replace(",", ".") if decimal else node.text
    variant = VARIANT_PREFIX.get(node.get("mathvariant", ""))
    return [variant, text] if variant else [text]


# --------------------------------------------------------------------- structures


def _text_of(node: ET.Element) -> str:
    return "".join(node.itertext()).strip()


_NAME_SYMBOLS = frozenset("∞∂∇∅ℏℓ")


def _is_plain_token(node: ET.Element) -> bool:
    r"""A letter, a number or a word. The converter leaves some relations and operators as `mi`
    (`\geqslant`, `\pm`): a sign is not a token a short form can run into."""
    if _blank_underline(node):
        return True  # a blank to fill in is one word, as the text token it replaced was
    text = _text_of(node)
    if node.tag == "mi" and not (text[:1].isalnum() or text[:1] in _NAME_SYMBOLS):
        return False
    return node.tag in {"mi", "mn", "mtext"} and text not in FUNCTIONS


def _starts_plain(node: ET.Element) -> bool:
    """A plain token, or a script on one (`b^2` after `a_a` can be taken for the rest of its
    subscript)."""
    while node.tag in {"msub", "msup", "msubsup"} and len(node):
        node = node[0]
    return _is_plain_token(node)


def _starts_factor(node: ET.Element) -> bool:
    r"""What can be taken for the rest of the denominator of a short fraction before it: anything
    but a sign or words (`\frac{2}{3}\log n`, `\frac{1}{h}\sqrt{x}`, `\frac{1}{n}(a+b)`)."""
    text = _mo_text(node)
    if text is not None:
        return text in _OPENERS or (text in _ABSOLUTE and node.get(_BAR_ROLE) != "close")
    return node.tag not in {"mtext", "mspace"} and _text_of(node) != ""


# Signs after which a new expression starts. A script, a root or an absolute value before one is
# not followed by more of its expression, and a fraction after one is the first thing of the next.
_EXPRESSION_SIGNS = frozenset("=<>≤≥⩽⩾≠≈≃≅≡∝≪≫∈∉∋⊂⊆⊃⊇⊥∥∣∴∵∼~≺≻≼≽⪯⪰≦≧⊊⊋⫅⫆⊢⊨⊩⊲⊳⊴⊵∤∄⟂→⟶←⟵↔⟷⇒⟹⇐⇔⟺↦⇌,;:")
_SCRIPTED = frozenset({"msub", "msup", "msubsup"})
_OVER_UNDER = frozenset({"munder", "mover", "munderover"})
_INNER_ROWS = frozenset({"msqrt", "menclose"})  # their children are read as one row
_STATE = "state"  # set on a bar of a bra or a ket, which is no absolute value's
_BAR_ROLE = "bar"  # set on a bar that pairs with another: "open" or "close"
_BAR_COMPOUND = "bar-compound"  # set on a closing bar whose content is more than one thing


def _is_expression_sign(text: str) -> bool:
    return text in _EXPRESSION_SIGNS or _struck_base(text) in _EXPRESSION_SIGNS


def _is_row(node: ET.Element) -> bool:
    """Is the node's content read in order, as a row of signs and operands?"""
    return node.tag not in _HANDLERS or node.tag in _INNER_ROWS


def _ends_expression(node: ET.Element) -> bool:
    """A sign or a closing bracket after which nothing of the expression before it continues."""
    text = _mo_text(node)
    if not text:
        return False
    if text in _BARS:  # an unpaired bar is "given", "such that" or "divides"
        return node.get(_BAR_ROLE) != "open"
    return _is_expression_sign(text) or text in _CLOSERS


def _starts_expression(node: ET.Element) -> bool:
    """A sign or an opening bracket after which a new expression starts: a fraction there is the
    first thing in its expression."""
    text = _mo_text(node)
    if not text:
        return False
    if text in _BARS:
        return node.get(_BAR_ROLE) != "close"
    return _is_expression_sign(text) or text in _OPENERS


# Nodes a plain token follows directly in the call in progress (`_mark_followed`). A short
# fraction there says where it ends, or `\frac{1}{2}mv^2` and `\frac{1}{2m}v^2` would be said
# alike.
_FOLLOWED: ContextVar[frozenset[int]] = ContextVar("speech_followed", default=frozenset())
# Nodes something follows in their expression, whatever it is. A script, a root or an absolute
# value there says where it ends, or `e^{-x}+1` and `e^{-x+1}` would differ only by their last word.
_CONTINUED: ContextVar[frozenset[int]] = ContextVar("speech_continued", default=frozenset())


def _mark_followed(root: ET.Element) -> tuple[frozenset[int], frozenset[int]]:
    """The ids of the nodes a plain token follows directly, and of the nodes something follows in
    their expression: the next sibling is one, or the node ends a row (`mrow`) that one follows.
    A relation, a comma or a closing bracket after a node ends its expression: nothing follows it
    there. What stands inside a script, a fraction, a root, an enclosure or a pair of bars is
    followed by the word that ends it ("end power", "over", "end root"), so a root last in a root
    says so too. A short fraction counts any factor after it as a plain token (`_starts_factor`)."""
    plain: set[int] = set()
    anything: set[int] = set()
    stack = [(root, False, False, False)]
    while stack:
        node, after_plain, after_factor, after_any = stack.pop()
        kids = list(node)
        row = _is_row(node)
        transparent = node.tag in {"math", "mrow"}
        for k, kid in enumerate(kids):
            f = False
            if row and k + 1 < len(kids):
                after = kids[k + 1]
                p, f = _starts_plain(after), _starts_factor(after)
                a = not _ends_expression(after) or after.get(_BAR_ROLE) == "close"
            elif row:
                p, a = (after_plain, after_any) if transparent else (False, node.tag in _INNER_ROWS)
                f = after_factor and transparent
            elif node.tag in _SCRIPTED:
                p, a = k == 0 and len(kids) > 1 and _starts_plain(kids[1]), True
            elif node.tag in _OVER_UNDER:
                p, a = False, k == 0
            else:
                p = node.tag == "mfrac" and k == 0 and kid.tag == "mfrac"
                a = node.tag in {"mfrac", "mroot"}
            if p or (f and kid.tag == "mfrac"):
                plain.add(id(kid))
            if a:
                anything.add(id(kid))
            stack.append((kid, p, f, a))
    return frozenset(plain), frozenset(anything)


# Fractions that are not the first thing in their expression in the call in progress: a sign, a
# factor or a function stands before them (`a+\frac{b}{c}`, `a\frac{b}{2}`). They take the long
# form, so `a+\frac{b}{c}` and `\frac{a+b}{c}`, `a\frac{b}{2}` and `\frac{ab}{2}` are not said
# alike.
_PRECEDED: ContextVar[frozenset[int]] = ContextVar("speech_preceded", default=frozenset())


def _mixed_number(prev: ET.Element, node: ET.Element) -> bool:
    r"""`2\frac{1}{2}`: a whole number before a fraction of whole numbers below one."""
    parts = [kid.tag for kid in node]
    if prev.tag != "mn" or node.tag != "mfrac" or parts != ["mn", "mn"]:
        return False
    whole, top, bottom = _text_of(prev), _text_of(node[0]), _text_of(node[1])
    return whole.isdecimal() and top.isdecimal() and bottom.isdecimal() and int(top) < int(bottom)


def _mark_preceded(root: ET.Element) -> frozenset[int]:
    """The ids of the nodes that are not the first thing in their expression: something other than
    a relation or an opening bracket stands before them. A first node in a row follows what the
    row follows; a denominator, a script and a root's index follow their base."""
    found: set[int] = set()
    stack = [(root, False)]
    while stack:
        node, inherited = stack.pop()
        kids = list(node)
        row = _is_row(node)
        transparent = node.tag in {"math", "mrow"}
        for k, kid in enumerate(kids):
            if not row:
                before = k > 0
            elif k == 0:
                before = inherited and transparent
            else:
                before = not (_starts_expression(kids[k - 1]) or _mixed_number(kids[k - 1], kid))
            if before:
                found.add(id(kid))
            stack.append((kid, before))
    return frozenset(found)


def _is_simple(node: ET.Element) -> bool:
    """One or two plain tokens (no operators): safe to read without "end" markers."""
    if node.tag == "mrow":
        return 0 < len(node) <= 2 and all(_is_plain_token(child) for child in node)
    return _is_plain_token(node)


def _is_one_thing(node: ET.Element) -> bool:
    """One plain token: only this can end without its "end" marker where nothing follows. "B sub s
    c" is heard as B sub s, times c."""
    return _is_simple(node) and (node.tag != "mrow" or len(node) == 1)


def _is_signed_token(node: ET.Element) -> bool:
    """A token, a minus/plus sign plus a token (`10^{-3}`), or a token plus a sign: the
    charge of an ion (`SO_4^{2-}`, `Fe^{3+}`)."""
    if node.tag == "mrow" and len(node) == 2 and node[0].tag == "mo":
        return _text_of(node[0]) in {"−", "-", "+"} and node[1].tag in _TOKENS
    if node.tag == "mrow" and len(node) == 2 and node[1].tag == "mo":
        return _text_of(node[1]) in {"−", "-", "+"} and node[0].tag in {"mn", "mi"}
    return node.tag in _TOKENS


def _one_below(num: ET.Element, den: ET.Element) -> bool:
    r"""Is what stands below the line one thing to hear: a token, or a differential under another
    (`\frac{dy}{dx}`, `\frac{\Delta d}{\Delta t}`)? `\frac{a}{bc}` is heard as a over b, times c."""
    row = list(den) if den.tag == "mrow" else [den]
    above = num[0] if num.tag == "mrow" and len(num) else num
    differential = len(row) == 2 and _text_of(row[0]) in {"d", "∂", "Δ", "δ"}
    return _is_simple(den) and (
        len(row) == 1 or (differential and _text_of(above) == _text_of(row[0]))
    )


def _speak_fraction(node: ET.Element) -> list[str]:
    if len(node) != 2:
        return _speak_children(node)
    num, den = node[0], node[1]
    if node.get("linethickness") == "0":
        return [*_speak(num), node.get(_MARK, "choose"), *_speak(den)]
    measured = _unit_fraction(num, den)
    if measured is not None:
        return measured
    if node.get(_INFERS):
        above = _speak(num) if _text_of(num) else ["no premises"]
        return ["the inference from", *above, ", infer", *_speak(den), "end inference"]
    # The short form is for a fraction with nothing before or after it to run into: where the
    # end has to be said (`\frac{a}{b}+c`), the start is too, or "end fraction" ends nothing.
    beside = _PRECEDED.get() | _CONTINUED.get() | _FOLLOWED.get()
    if _is_simple(num) and _one_below(num, den) and id(node) not in beside:
        return [*_speak(num), "over", *_speak(den)]
    return ["the fraction", *_speak(num), "over", *_speak(den), "end fraction"]


# The names with an inverse (`\sin^{-1}`): the TeX names less the ones that take limits and
# `arg`, `deg`, `dim`, `hom`, `ker`, that is the trigonometric, hyperbolic, logarithmic and
# exponential functions (`coth` too: `\coth^{-1}` is said as `\sinh^{-1}` is).
_INVERTIBLE = TEX_FUNCTIONS - TEX_LIMIT_FUNCTIONS - {"arg", "deg", "dim", "hom", "ker"}
_BOLD_VARIANTS = frozenset({"bold", "bold-italic", "bold-sans-serif", "sans-serif-bold-italic"})


def _inverts(base: ET.Element, sup: ET.Element) -> bool:
    r"""`\sin^{-1}`: a named function to the power minus one is its inverse, not a power."""
    return (
        base.tag == "mi"
        and _text_of(base) in _INVERTIBLE
        and sup.tag == "mrow"
        and len(sup) == 2
        and _mo_text(sup[0]) in {"−", "-"}
        and sup[1].tag == "mn"
        and _text_of(sup[1]) == "1"
    )


def _transposable(base: ET.Element) -> bool:
    """A matrix or a vector by its print: a capital letter, a bold letter or number, either
    under an accent, or a bracketed expression with one of those (or a table) inside. A
    double-struck letter, and the letter after "is an element of", is a space, and a T on it its
    dimension (`x \\in \\mathbf{R}^T`)."""
    if base.tag in _OVER_UNDER and len(base):
        return _transposable(base[0])
    if base.tag in {"mi", "mn"}:
        text, variant = _text_of(base), base.get("mathvariant")
        if (variant == "double-struck" and base.tag == "mi") or base.get(_SPACE):
            return False
        bold = variant in _BOLD_VARIANTS or variant == "double-struck"
        return len(text) == 1 and text.isascii() and text.isalnum() and (text.isupper() or bold)
    if base.tag == "mrow" and len(base) > 1 and base[0].tag != "mo":
        return _transposable(base[-1])  # `\\boldsymbol{BB}^T` is printed as `BB^T`
    if base.tag == "mrow" and len(base) > 2:
        bracketed = _mo_text(base[0]) in {"(", "["} and _mo_text(base[-1]) in {")", "]"}
        inside = base.iterfind(".//*")  # below the brackets: `iter()` would start at `base`
        # (the tokens decide: asking each bracket inside again would double with each level)
        return bracketed and any(
            n.tag == "mtable" or (n.tag in {"mi", "mn"} and _transposable(n)) for n in inside
        )
    return False


def _is_transpose(sup: ET.Element, base: ET.Element, *, multiplied: bool = False) -> bool:
    r"""`A^\top` (the top sign, which over anything is a transpose), and a T alone over a matrix
    or a vector: over what is one by its print (`_transposable`), over any letter when the T is
    set upright (`x^{\mathsf{T}}`), and over a plain letter (`x^T y`): a small Latin one, or a
    Greek one that multiplies the letter after it (`\theta^T x`; alone, `\gamma^T` is as often
    a power)."""
    text = _text_of(sup)
    if text in {"⊤", "⊺"} and sup.tag in {"mi", "mo"}:
        return True
    variant = sup.get("mathvariant")
    if sup.tag != "mi" or text != "T" or variant in {"double-struck", *_SCRIPT_VARIANTS}:
        return False
    if _transposable(base):
        return True
    while base.tag in _OVER_UNDER and len(base):
        base = base[0]
    letter, printed = _text_of(base), base.get("mathvariant")
    if base.tag != "mi" or len(letter) != 1 or letter == "e" or base.get(_SPACE):
        return False
    if printed == "double-struck":
        return False
    return letter.isascii() or bool(variant) or printed in _BOLD_VARIANTS or multiplied


_SCRIPT_VARIANTS = frozenset({"script", "bold-script", "fraktur", "bold-fraktur"})
_ORDINALS = frozenset({"st", "nd", "rd", "th"})


_INDEX_LETTERS = frozenset("ijμν")  # letters that number things more often than they raise them
_INDICES = frozenset("ijklμνρσλκ")  # and those that stand beside them
_PRIMES = frozenset("′″‴")
_ANGLES = frozenset("abcnwxyzαβγθϑφϕψω")  # letters a degree sign gives the unit of
# Set on a letter with a superscript: an argument in brackets follows it, or an element it is the
# isotope of.
_BEFORE = "before"


def _per_degree(base: ET.Element, after: ET.Element) -> bool:
    """A unit before the degree sign of a temperature: `\\text{J/g}^\\circ\\text{C}`."""
    unit = base.tag == "mtext" or any(map(_upright, base.iter()))
    scale = after.tag == "mtext" or any(map(_upright, after.iter()))
    return unit and scale and _text_of(base)[-1:].islower() and _text_of(after)[:1] in set("CFK")


def _upright(node: ET.Element) -> bool:
    return node.get("mathvariant") == "normal"


def _is_label(
    sup: ET.Element, base: ET.Element, *, subscripted: bool = False, before: str | None = None
) -> bool:
    r"""Is the script anything but a sure power of its base? A number is an exponent on anything
    (but 0 and 1, and minus one on a function, `K^0`, `C^1`, `f^{-1}(V)`), and so is what starts
    with a sign and an amount, n, and any formula on a number, on `e`, on a small letter or on a
    bracket. A sign alone (`x^{+}`), a word, an upright letter, something in brackets, and letters
    on what is named by its print (`_named`: `F^{\mu\nu}`, `L^p`, `Y_l^m`, `w^{l+1}`) number or
    name it as often as they raise it: those are said as printed, "superscript"."""
    row = list(sup) if sup.tag == "mrow" else [sup]
    if not row or all(kid.tag == "mo" for kid in row):
        return True
    if _mo_text(row[-1]) in _AMOUNT_SIGNS or {_mo_text(kid) for kid in row} & {"•"}:
        return True  # a charge, a radical
    accented = base.tag in _OVER_UNDER
    while base.tag in {*_OVER_UNDER, "mrow"} and len(base) and not _ends_bracket(base):
        base = base[-1 if base.tag == "mrow" else 0]  # (`\dot{q}^A`, `\mathrm{NP}^A`)
    text, first = _text_of(sup), row[0]
    letters = [kid for kid in row if kid.tag in {"mi", "mtext"} and _text_of(kid).isalpha()]
    alone = len(letters) == len(row) == 1
    if base.tag == "mn":
        return alone and len(text) == 1 and _upright(sup)
    if _text_of(base) == "e" and not subscripted:
        return False  # (`e_j^m` is an error at a step, no exponential)
    double_struck = base.get("mathvariant") == "double-struck"
    if _text_of(base) in ({"ℙ", "ℍ"} | (set("SDTB") if double_struck else set())):
        return True  # a sphere, a projective space, a disk: its dimension
    commas = [i for i, kid in enumerate(row) if _mo_text(kid) == ","]
    if commas and not any(_mo_text(kid) in _OPENERS for kid in row[: commas[0]]):
        # (`C^{0,\beta}`: a list is no amount; `n^{\max(p, q)}` is one)
        return True
    if before == "index" or first.tag in _OVER_UNDER:
        return True
    if before == "power":
        return False
    if {kid.tag for kid in row} == {"mi", "mover"}:  # `u^{i\bar{j}}`, not `\theta^{n\bar{x}}`
        return {_text_of(_base_of(kid)) for kid in row} <= _INDICES
    if base.get(_SPACE) and _is_capital(base):  # what something is an element of is no amount
        return text not in {"2", "3"} or base.get("mathvariant") != "double-struck"
    named = accented or subscripted or _named(base)
    if first.tag == "mn":
        if len(row) > 1 or (_ends_bracket(base) and not subscripted):
            return False
        if text in {"2", "3"} and before != "element":
            return False
        return before == "element" or text == "1" or (named and text == "0") or subscripted
    if _mo_text(first) in _AMOUNT_SIGNS:
        inverse = _text_of(row[1]) == "1" and len(row) == 2
        return inverse and (_text_of(base) in {"f", "g", "h"} or (named and before == "bracket"))
    if _mo_text(first) in _OPENERS:
        return _matching(row, 0) == len(row) - 1 and _ends_bracket(sup)
    if speech_chem.is_star(first) or any(_is_word(kid) for kid in letters):
        return True
    if base.tag == "mo" and not _ends_bracket(base):
        return True  # (`\le_m^p`)
    if alone and len(text) == 1:
        if sup.tag == "mtext" or _upright(sup) or text in "μν":
            return True
        if text.isupper():
            return base.tag == "mi" or _ends_bracket(base)
        if before == "bracket" and (text in GREEK or text in {"i", "j"}):
            return _text_of(base) in set("fghuv")  # (`v^\pi(s)`)
        if text == "c" and _ends_bracket(base):
            return any(map(_is_capital, base.iter()))
        if text in _INDEX_LETTERS and base.tag == "mi" and not _text_of(base).isascii():
            return True
    if len(letters) == len(row) and _INDEX_LETTERS & set(text) and set(text) <= _INDICES:
        return named or len(text) > 1
    if not named or _base_of(first).tag not in {"mi", "mtext"} or not text[:1].isalpha():
        return False
    if text[0] != "n":
        return True
    return _text_of(base) in _SPACES or base.get("mathvariant") == "double-struck"


_SPACES = frozenset("ℝℂℕℤℚ")


def _is_word(node: ET.Element) -> bool:
    text = _text_of(node)
    return len(text) > 1 and text not in FUNCTIONS and text not in LIMIT_OPERATORS


def _named(base: ET.Element) -> bool:
    """A symbol that is a name by its print: a capital, a Greek letter, a styled letter or a word,
    where a small plain letter is a variable."""
    if base.tag != "mi":
        return base.tag == "mo" and not _ends_bracket(base)
    text = _text_of(base)
    return len(text) > 1 or not text.isascii() or text.isupper() or bool(base.get("mathvariant"))


def _is_capital(base: ET.Element) -> bool:
    text = _text_of(base)
    return base.tag == "mi" and len(text) == 1 and unicodedata.normalize("NFKC", text).isupper()


def _power_words(
    sup: ET.Element,
    base: ET.Element | None = None,
    *,
    followed: bool = False,
    multiplied: bool = False,
    subscripted: bool = False,
    before: str | None = None,
) -> list[str]:
    text = _text_of(sup)
    if shell := sup.get(_SHELL):  # `1s^2 2s^2`: "1 s 2, 2 s 2"
        return [text, shell]
    if sup.tag == "mn" and before == "index" and base is not None:
        return ["superscript", text, *(["end superscript"] if followed else [])]
    first = _text_of(sup[0]) if sup.tag == "mrow" and len(sup) > 1 else ""
    if first in _PRIMES | _DEGREE_SIGNS:  # `x'^2`, `G^{\circ\prime}`: a mark, then its script
        rest = sup[1] if len(sup) == 2 else ET.Element("mrow")
        if rest is not sup[1]:
            rest.extend(sup[1:])
        circle = "standard" if before == "standard" else "superscript circle"
        said = [SYMBOLS[first]] if first in _PRIMES else [circle]
        after = {"multiplied": multiplied, "subscripted": subscripted, "before": before}
        return [*said, *_power_words(rest, base, followed=followed, **after)]
    if sup.tag == "mn" and text == "2":
        return ["squared"]
    if sup.tag == "mn" and text == "3":
        return ["cubed"]
    if text in {"′", "″", "‴"} and sup.tag in _TOKENS:
        return [SYMBOLS[text]]
    letter_o = text == "o" and base is not None and base.tag == "mn"  # `120^o`, typed for the ring
    if (text in _DEGREE_SIGNS or letter_o) and sup.tag in _TOKENS:
        # A set's interior, a standard state (`A^\\circ`, `\\mu^\\circ`) are no number of degrees.
        letter = "" if base is None or _ends_bracket(base) else _text_of(_base_of(base))
        angle = letter in _ANGLES or not letter[:1].isalpha()
        if before == "standard":
            return ["standard"]
        angle = (angle and (base is None or base.tag not in _OVER_UNDER)) or before == "unit"
        one = base is not None and base.tag == "mn" and _text_of(base) == "1"
        return [("degree" if one else "degrees") if angle else "superscript circle"]
    if before == "transpose" or (
        base is not None and before != "index" and _is_transpose(sup, base, multiplied=multiplied)
    ):
        return ["transpose"]
    mark = _script_mark(sup)
    if mark is not None:  # ("A dot" is the letter with a dot above it)
        # `f^* g` and `f * g` are not said alike.
        raised = mark == "dot" or (mark == "star" and followed and base is not None)
        ends = raised and mark == "star" and multiplied and base is not None
        ends = ends and (base.tag != "mo" or _ends_bracket(base))
        return ["superscript", mark, *(["end superscript"] if ends else [])] if raised else [mark]
    if sup.tag == "mrow" and text and set(text) <= {"*", "∗"}:
        return ["star"] * len(text)  # the second dual `X^{**}`
    if sup.tag in {"mo", "mi"} and text in {"†", "‡"}:
        return [SYMBOLS[text]]
    if base is not None and text in _ORDINALS and sup.tag != "mo":
        return [text]  # "the n th"
    if base is not None and _is_label(sup, base, subscripted=subscripted, before=before):
        marks = all(kid.tag == "mo" for kid in (sup if sup.tag == "mrow" else [sup]))
        bracketed = sup.tag == "mrow" and len(sup) > 0 and _mo_text(sup[0]) in _OPENERS
        ends = followed or not (_is_one_thing(sup) or _is_signed_token(sup) or marks or bracketed)
        return ["superscript", *_speak(sup), *(["end superscript"] if ends else [])]
    # A token or a signed token ends only where something follows (`e^{-x}+1`, `e^{-}x`); a longer
    # exponent always ends.
    ends = followed or not _is_signed_token(sup)
    return ["to the power", *_speak(sup), *(["end power"] if ends else [])]


# Signs that are a mark when they are a script: `x^*`, `x_\star` are "x star", `V^\perp` "V perp",
# `A^\complement` "A complement".
_SCRIPT_MARKS = {
    "*": "star", "∗": "star", "⋆": "star", "⊥": "perp", "⟂": "perp", "∁": "complement",
    "·": "dot", "⋅": "dot", "∙": "dot", "∥": "parallel",
}  # fmt: skip


# The circled dot (and the sun's own sign) below a letter is the sun: `M_\\odot` is the solar mass.
# Between two terms, and raised, it keeps its operator name.
_SUN_SIGNS = frozenset("⊙☉")
_SUN = "sun"


def _script_mark(script: ET.Element) -> str | None:
    """The word for a script that is one of `_SCRIPT_MARKS` alone, else None."""
    return _SCRIPT_MARKS.get(_text_of(script)) if script.tag in {"mo", "mi"} else None


def _sub_words(sub: ET.Element, *, followed: bool = False) -> list[str]:
    """ "sub i", and "sub i end sub" when something follows (`x_i y` and `x_{iy}`, `x_i+1` and
    `x_{i+1}` are not said alike); a long subscript always ends."""
    mark = _SUN if _mark_suns(sub) else _script_mark(sub)
    if mark is not None:
        return ["sub", mark, *(["end sub"] if followed and mark != _SUN else [])]
    ends = followed or not (_is_one_thing(sub) or _is_signed_token(sub))
    said = _speak(sub)
    if said and said[0].startswith("script"):  # "sub script cap A" is heard as "subscript cap A"
        said = ["the", *said]
    return ["sub", *said, *(["end sub"] if ends else [])]


def _mark_suns(sub: ET.Element) -> bool:
    """Mark each circled dot of a subscript that joins no two terms (`M_\\odot`, `L_{\\odot,1}`,
    not `x_{a\\odot b}`) to be said "sun". True when it is all the subscript holds."""
    row = [sub] if sub.tag in _TOKENS else list(sub) if sub.tag == "mrow" else []
    for i, kid in enumerate(row):
        if _mo_text(kid) not in _SUN_SIGNS:
            continue
        joins = 0 < i < len(row) - 1 and not any(_mo_text(row[k]) for k in (i - 1, i + 1))
        if not joins:
            kid.set(_MARK, _SUN)
            _hint(kid, SUN_INTENT)
    return len(row) == 1 and row[0].get(_MARK) == _SUN


_TOWARD = frozenset("→⟶↦↑↓↗↘⇒")


def _limit_words(node: ET.Element, name: str) -> list[str]:
    r"""What stands below `lim`, `max` and the like. A limit is taken "as x approaches 0" where an
    arrow takes something somewhere. Any other is "over" what is printed: a set, a map
    (`\max_{f : X \to Y}`), an arrow with nothing before it (`\lim_{\to I}`, a direct limit)."""
    tends = any(_mo_text(kid) in _TOWARD for row in node.iter() for kid in row[1:])
    if not tends or ("limit" not in name and "∞" not in _text_of(node)):
        return ["over", *_speak(node)]
    return ["as", *("approaches" if w == "right arrow" else w for w in _speak(node))]


# A line over or under the operator itself: the integrals of Darboux, a limit superior.
_LINES = frozenset("_―‾¯")
_LINED = {
    ("integral", "munder"): "lower integral",
    ("integral", "mover"): "upper integral",
    ("limit", "munder"): "limit inferior",
    ("limit", "mover"): "limit superior",
}


def _is_line(script: ET.Element | None) -> bool:
    return script is not None and script.tag == "mo" and _text_of(script) in _LINES


def _lined_operator(node: ET.Element) -> list[str] | None:
    r"""An operator with a line over or under it (`\overline{\int}`), or over it and its limits
    (`\overline{\int_a^b}`)."""
    base = node[0]
    if not _is_line(node[1]):
        return None
    if len(base) < 2 or base.tag not in _SCRIPTS | _OVER_UNDER:
        return _with_limits(node, None, None)
    lined = ET.Element(node.tag)
    lined.extend([base[0], node[1]])
    lower = None if base.tag in {"msup", "mover"} else base[1]
    upper = None if base.tag in {"msub", "munder"} else base[-1]
    return _with_limits(lined, lower, upper)


def _operator_kind(base: ET.Element) -> tuple[str, str] | None:
    """("large", "sum") / ("limit", "limit") when `base` takes limits, else None."""
    if base.tag in {"munder", "mover"} and len(base) == 2 and _is_line(base[1]):
        family, name = _operator_kind(base[0]) or ("", "")
        lined = _LINED.get((name, base.tag))
        return (family, lined) if lined else None
    text = base.get(_ARG) or _text_of(base)
    if base.tag not in {"mo", "mi"}:
        return None
    if text in _ARG_OPERATORS:
        return "limit", _ARG_OPERATORS[text]
    if text in LARGE_OPERATORS:
        return "large", LARGE_OPERATORS[text]
    if text in LIMIT_OPERATORS:
        return "limit", LIMIT_OPERATORS[text]
    return None


def _with_limits(
    base: ET.Element, lower: ET.Element | None, upper: ET.Element | None
) -> list[str] | None:
    kind = _operator_kind(base)
    if kind is None or _is_line(lower) or _is_line(upper):
        return None
    family, name = kind
    if family == "limit":
        words = [f"the {name}"]
        if upper is not None:  # `\max^2 f`, `\sup^{*} f`: a script on the name is said, not lost
            words += _power_words(upper, None, followed=True)
        if lower is not None:
            words += _limit_words(lower, name)
        return [*words, "of"]
    words = [f"the {name}"]
    if lower is not None and upper is not None:
        words += ["from", *_speak(lower), "to", *_speak(upper)]
    elif lower is not None:
        words += ["over", *_speak(lower)]
    elif upper is not None:
        words += ["to", *_speak(upper)]
    return [*words, "of"]


def _no_base(base: ET.Element) -> bool:
    """A script with nothing to hang on: the scripts before a nuclide's symbol."""
    return (base.tag == "mrow" and len(base) == 0) or (base.tag == "mi" and not _text_of(base))


def _pre_script(word: str, script: ET.Element, *, followed: bool = False) -> list[str]:
    """A script before its base, read as "superscript 14" ("... end superscript" when long, or
    when it is a letter something follows: `t_{2g}{}^x e_g{}^y`)."""
    if _text_of(script) in _DEGREE_SIGNS:  # a standard state, `\Delta H_{vap}{}^\circ`
        return ["degrees"] if followed else [word, "circle"]  # (`{}^\\circ C^{-1}`)
    mark = _text_of(script)
    if mark in _PRIMES:
        return [SYMBOLS[mark]]
    upright = mark == "T" and script.get("mathvariant") in {"normal", "sans-serif"}
    top = mark in {"⊤", "⊺"} and script.tag in {"mi", "mo"}
    if word == "superscript" and (upright or top):
        return ["transpose"]  # (set after a subscript)
    letter = followed and script.tag in {"mi", "mtext"}
    if not letter and (_is_simple(script) or _is_signed_token(script)):
        return [word, *_speak(script)]
    return [word, *_speak(script), f"end {word}"]


def _speak_msub(node: ET.Element) -> list[str]:
    if len(node) != 2:
        return _speak_children(node)
    chemical = speech_chem.scripted_words(node, _speak)
    if chemical is not None:
        return chemical
    base, sub = node[0], node[1]
    if _no_base(base):
        return _pre_script("subscript", sub, followed=id(node) in _CONTINUED.get())
    limits = _with_limits(base, sub, None)
    if limits is not None:
        return limits
    return [*_speak(base), *_sub_words(sub, followed=id(node) in _CONTINUED.get())]


def _speak_msup(node: ET.Element) -> list[str]:
    if len(node) != 2:
        return _speak_children(node)
    chemical = speech_chem.scripted_words(node, _speak)
    if chemical is not None:
        return chemical
    base, sup = node[0], node[1]
    if _no_base(base):
        return _pre_script("superscript", sup, followed=id(node) in _CONTINUED.get())
    limits = _with_limits(base, None, sup)
    if limits is not None:
        return limits
    if _inverts(base, sup):
        return ["inverse", FUNCTIONS[_text_of(base)]]
    return [*_speak(base), *_upper_words(node, sup, base)]


def _upper_words(node: ET.Element, sup: ET.Element, base: ET.Element) -> list[str]:
    """The upper script of `node`, read with what comes after `node`."""
    followed, multiplied = id(node) in _CONTINUED.get(), id(node) in _FOLLOWED.get()
    multiplied = multiplied and node.get(SPACED) != WIDE
    after = {"followed": followed, "multiplied": multiplied, "before": node.get(_BEFORE)}
    return _power_words(sup, base, subscripted=len(node) == 3, **after)


_AMOUNT_SIGNS = {"+": "plus", "−": "minus", "–": "minus", "-": "minus"}
_ARITHMETIC = frozenset("+−-×·⋅*/()%")


def _amount_sign(script: ET.Element) -> str | None:
    """The sign of a script that is a sign and an amount (`+5`, `-0.4`, `\\text{+5}`); None for a
    sign alone (`0^{+}`) or anything else. The amount is not said to find out: what is said to
    decide and said again to read takes twice the time for each level of nesting."""
    if script.tag == "mrow" and len(script) >= 2:
        return _AMOUNT_SIGNS.get(_mo_text(script[0]) or "")
    text = _text_of(script) if script.tag in {"mn", "mtext"} else ""
    return _AMOUNT_SIGNS.get(text[:1]) if text[1:].strip()[:1].isdigit() else None


def _amount_words(script: ET.Element, sign: str) -> list[str]:
    """The words of a script that `_amount_sign` found a sign in, the sign first."""
    return [sign, *(_speak(script)[1:] if script.tag == "mrow" else [_text_of(script)[1:].strip()])]


def _can_have_uncertainty(base: ET.Element, sub: ET.Element, sup: ET.Element) -> bool:
    """Is `base` a value: a number, or a product or a bracket of numbers? A letter is one only
    when both amounts are decimals: whole signed numbers on a letter are indices (`T^{+1}_{-1}`,
    a spherical tensor), and on a bar or a square bracket they are limits."""
    tokens = [node for node in base.iter() if node.tag in _TOKENS]
    if any(node.tag == "mn" for node in tokens):
        return all(node.tag == "mn" or _text_of(node) in _ARITHMETIC for node in tokens)
    letter = base[0] if base.tag in _SCRIPTS and len(base) else base
    numbers = [[n for n in script.iter() if n.tag == "mn"] for script in (sub, sup)]
    return (
        letter.tag == "mi"
        and len(_text_of(letter)) == 1
        and _text_of(letter).isalpha()
        and all(found and all("." in _text_of(n) for n in found) for found in numbers)
    )


def _uncertainty_words(node: ET.Element) -> list[str] | None:
    """A value with the amounts it may be over and under by, `36^{+5}_{-4}`: "36, within plus 5
    and minus 4", which is no sum. The amounts are signed and their
    signs are opposite. On an empty base (`36\\,^{+5}_{-4}`) they are those of what stands before.
    None when the scripts are something else."""
    base = node[0] if len(node) == 3 and not _no_base(node[0]) else None
    under, over = _amount_sign(node[-2]), _amount_sign(node[-1])
    if under is None or over is None or under == over:
        return None
    if base is None:
        if id(node) not in _PRECEDED.get():
            return None
    elif not _can_have_uncertainty(base, node[-2], node[-1]):
        return None
    else:
        _hint(node, UNCERTAINTY_INTENT)
    most, least = _amount_words(node[-1], over), _amount_words(node[-2], under)
    amounts = [",", "within", *most, "and", *least]
    words = [*(_speak(base) if base is not None else []), *amounts]
    return [*words, *([","] if id(node) in _CONTINUED.get() else [])]


def _speak_msubsup(node: ET.Element) -> list[str]:
    # The scripts of a space (`36\\,^{+5}_{-4}`) are two children: the space is not kept.
    uncertain = _uncertainty_words(node) if len(node) in {2, 3} else None
    if uncertain is not None:
        return uncertain
    if len(node) != 3:
        return _speak_children(node)
    chemical = speech_chem.scripted_words(node, _speak)
    if chemical is not None:
        return chemical
    base, sub, sup = node[0], node[1], node[2]
    if _no_base(base):  # a nuclide's mass number over its atomic number: {}^{14}_{6}C
        followed = id(node) in _CONTINUED.get()
        upper = _pre_script("superscript", sup, followed=followed)
        return [*upper, *_pre_script("subscript", sub, followed=followed)]
    limits = _with_limits(base, sub, sup)
    if limits is not None:
        return limits
    if _ends_bracket(base) and any(_mo_text(kid) == "=" for kid in sub):
        # The run of a sequence, `\{x_i\}_{i=1}^{n}`: its limits, no script and no power.
        end = ["end sequence"] if id(node) in _CONTINUED.get() else []
        return [*_speak(base), "from", *_speak(sub), "to", *_speak(sup), *end]
    if node.get(_LIMITS) or _runs(base, sub):
        end = ["end limits"] if id(node) in _CONTINUED.get() else []
        return [*_speak(base), "from", *_speak(sub), "to", *_speak(sup), *end]
    return [*_speak(base), *_sub_words(sub, followed=True), *_upper_words(node, sup, base)]


_LIMITS = "limits"  # set on a bar or bracket whose scripts are the limits of an evaluation


def _runs(base: ET.Element, sub: ET.Element) -> bool:
    """An operator over a range (`\\oplus_{j=1}^{2}`): its scripts are where it starts and ends."""
    return base.tag == "mo" and any(_mo_text(kid) == "=" for kid in sub)


def _mark_limits(kids: list[ET.Element]) -> None:
    r"""The limits an antiderivative is evaluated between, below and above the bar or the square
    bracket that ends it (`F(x)\Big|_a^b`, `\left[\frac{x^2}{2}\right]_0^1`): not a subscript and
    a power. A bracket round one symbol (`[A]_0^2`), and one raised to a mark or squared at a
    letter (`[X+Y]^T_1`, `[X+Y]_i^2`), keep both."""
    for i, kid in enumerate(kids):
        if kid.tag != "msubsup" or len(kid) != 3 or _script_mark(kid[2]) is not None:
            continue
        sub, sup = _text_of(kid[1]), _text_of(kid[2])
        row = list(kid[0]) if kid[0].tag == "mrow" else [*kids[:i], kid[0]]
        text = _mo_text(row[-1]) if row else None
        unpaired = text == "}" and not any(_mo_text(n) == "{" for n in row)
        # (a bar that closes one before it is an absolute value's or a norm's: `|a - b|_w^2`)
        closes = sum(_mo_text(n) in {"|", "∣"} for n in row[:-1]) % 2 == 1
        if unpaired or (text in {"|", "∣"} and not closes and not row[-1].get(_BAR_ROLE)):
            kid.set(_LIMITS, "1")
        elif text == "]" and sup not in {"T", "⊤", "′"} and not (sup == "2" and sub.isalpha()):
            opens = max((k for k, n in enumerate(row) if _mo_text(n) == "["), default=len(row))
            inside = row[opens + 1 : -1]
            if opens == len(row) or len(inside) > 1 or (inside and inside[0].tag not in _TOKENS):
                kid.set(_LIMITS, "1")


def _ends_bracket(node: ET.Element) -> bool:
    """A closing bracket, or a row that ends in one."""
    last = node[-1] if node.tag == "mrow" and len(node) else node
    return _mo_text(last) in _CLOSERS


def _accent_base(base: ET.Element) -> list[str]:
    """What an accent is over. More than one thing is "the quantity ... end quantity", or
    `\\bar{a+b}` and `a+\\bar{b}`, `\\vec{AB}` and `\\vec{A}B` are said alike."""
    words = _speak(base)
    whole = base.tag in _TOKENS or base.tag in _OVER_UNDER  # (`\underbrace{a+b}` under its label)
    whole = whole or bool(base.get(SLASHED))
    return words if whole else ["the quantity", *words, "end quantity"]


def _label_end(node: ET.Element, word: str) -> str:
    """ "above" or "below", with a pause before what follows: "right arrow with f above, cap Y"."""
    return f"{word}," if id(node) in _CONTINUED.get() else word


_UNDERLINES = frozenset(mark for mark, said in UNDER_ACCENTS.items() if said == "{} underlined")
_EDGE_TOKENS = frozenset({"mi", "mn", "mtext", "ms"})


def _only_space(node: ET.Element) -> bool:
    """Nothing but space: an `mspace`, a token of whitespace, or a row of those (an empty one
    too)."""
    if node.tag == "mspace":
        return True
    if node.tag in _TOKENS:
        return not "".join(node.itertext()).strip()
    return node.tag in {"mrow", "mstyle", "mpadded"} and all(_only_space(kid) for kid in node)


def _blank_underline(node: ET.Element) -> bool:
    """An underlined space (`\\underline{\\ }`, `\\underline{\\hspace{2cm}}`, or a book's
    `munder` of an empty row over `_`, `\u203e` or `\u00af`): the line left to fill in."""
    return (
        node.tag == "munder"
        and len(node) == 2
        and _only_space(node[0])
        and node[1].tag == "mo"
        and _text_of(node[1]) in _UNDERLINES
    )


def _underscores(node: ET.Element) -> bool:
    """A token of only underscores that stands for itself: not in a font group (`\\mathrm{a\\_b}`
    is an `mi` with a `mathvariant`, a printed underscore)."""
    text = "".join(node.itertext()).strip()
    return (
        node.tag in {"mi", "mo", "mtext", "ms"}
        and bool(text)
        and not text.strip("_")
        and node.get("mathvariant") is None
    )


def _edge_is_alphanumeric(node: ET.Element, end: int) -> bool:
    text = _text_of(node) if node.tag in _EDGE_TOKENS else ""
    return bool(text) and text[end].isalnum()


def _blank_at(kids: list[ET.Element], i: int) -> tuple[list[str], int] | None:
    """A fill-in blank at `kids[i]`, said once whatever made the markup: an underlined space, or
    a run of tokens of only underscores. Between a letter or digit and another (`x\\underline{~}1`,
    `max\\_iter`) it is a printed underscore and is said as the underscore it is."""
    if _blank_underline(kids[i]):
        end = i + 1
    elif _underscores(kids[i]):
        end = i + 1
        while end < len(kids) and _underscores(kids[end]):
            end += 1
    else:
        return None
    glued = (
        i > 0
        and end < len(kids)
        and _edge_is_alphanumeric(kids[i - 1], -1)
        and _edge_is_alphanumeric(kids[end], 0)
    )
    return (["_"] * (end - i), end - i) if glued else ([BLANK], end - i)


def _speak_munder(node: ET.Element) -> list[str]:
    if _blank_underline(node):
        return [BLANK]
    if len(node) != 2:
        return _speak_children(node)
    base, under = node[0], node[1]
    limits = _lined_operator(node) or _with_limits(base, under, None)
    if limits is not None:
        return limits
    template = UNDER_ACCENTS.get(_text_of(under)) if under.tag == "mo" else None
    if template:
        return template.format(" ".join(_accent_base(base))).split()
    return [*_accent_base(base), "with", *_speak(under), _label_end(node, "below")]


def _speak_mover(node: ET.Element) -> list[str]:
    if len(node) != 2:
        return _speak_children(node)
    base, over = node[0], node[1]
    limits = _lined_operator(node) or _with_limits(base, None, over)
    if limits is not None:
        return limits
    if _only_space(over):  # an arrow with nothing written on it
        return _speak(base)
    template = OVER_ACCENTS.get(_text_of(over)) if over.tag == "mo" else None
    if template:
        return template.format(" ".join(_accent_base(base))).split()
    if base.get(_MARK) == _DISTRIBUTED:  # `\overset{iid}{\sim} N`: said with its label
        return [*_speak(base), "with", *_speak(over), "above,"]
    return [*_accent_base(base), "with", *_speak(over), _label_end(node, "above")]


def _speak_munderover(node: ET.Element) -> list[str]:
    if len(node) != 3:
        return _speak_children(node)
    base, under, over = node[0], node[1], node[2]
    limits = _with_limits(base, under, over)
    if limits is not None:
        return limits
    if _only_space(over):
        if _only_space(under):
            return _speak(base)
        return [*_accent_base(base), "with", *_speak(under), _label_end(node, "below")]
    above, below = _speak(over), _speak(under)
    if _text_of(base) in _REACTS:  # as printed, and as an arrow with one label over the other
        labels = [*above, "above and", *below, _label_end(node, "below")]
    else:
        labels = [*below, "below and", *above, _label_end(node, "above")]
    return [*_accent_base(base), "with", *labels]


def _is_token(node: ET.Element) -> bool:
    return node.tag in _TOKENS or _blank_underline(node)


def _is_compound(node: ET.Element) -> bool:
    return len(node) > 1 or (len(node) == 1 and not _is_token(node[0]))


def _speak_msqrt(node: ET.Element) -> list[str]:
    words = ["the square root of", *_speak_children(node)]
    return [*words, "end root"] if _is_compound(node) or id(node) in _CONTINUED.get() else words


def _speak_mroot(node: ET.Element) -> list[str]:
    if len(node) != 2:
        return _speak_children(node)
    base, index = node[0], node[1]
    index_text = _text_of(index)
    if index_text == "2":
        words = ["the square root of"]
    elif index_text == "3":
        words = ["the cube root of"]
    else:
        words = ["the root of index", *_speak(index), "of"]
    words += _speak(base)
    return [*words, "end root"] if not _is_token(base) or id(node) in _CONTINUED.get() else words


def _speak_menclose(node: ET.Element) -> list[str]:
    notation = node.get("notation", "")
    if node.get(SLASHED):  # `\slashed{p}`: notation, not work struck out
        return ["slashed", *_speak_children(node)]
    if "strike" in notation:
        prefix = "crossed out"
    elif "box" in notation:
        prefix = "boxed"
    else:
        prefix = "enclosed"
    return [prefix, *_speak_children(node), "end enclosure"]


def _aligned(table: ET.Element) -> bool:
    """Is this table the rows of one equation? The converter recorded it from the environment it
    rewrote (`ALIGNED_ROWS`), and `mathml_shape.normal_form` guesses it for MathML with no
    record (a book's, one stored before the record), so the speech never decides it itself."""
    return table.get(ALIGNED_ROWS) == "true"


# What an empty cell of a matrix, a table or a case is said as: a listener counts the cells of a
# row, so `1&&3` is not "1, 3" (the word Speech Rule Engine says in both its styles). Whether an
# empty cell is an entry is in the markup, not guessed from what is left: the LaTeX converter
# marks every cell the writer left empty (`TYPED_EMPTY_CELL`), and a marked cell is said and
# counted in any table. An unmarked empty cell (book MathML puts one after every entry) is said
# only inside the columns that have entries, and a whole row or column of them is spacing: neither
# said nor counted.
BLANK = "blank"
_BAR_WORDS = "vertical line"


def _filled(cell: ET.Element) -> bool:
    """A cell with anything to read; one holding only empty rows, spaces or a table of empty
    cells (the book's layout wrappers) is empty."""
    return bool(_text_of(cell))


def _entry(cell: ET.Element) -> bool:
    """A cell that is an entry of its table: it has something to read, or the writer left it
    empty on purpose (the converter marked it)."""
    return _filled(cell) or cell.get(TYPED_EMPTY_CELL) == "true"


def _span(cell: ET.Element) -> int:
    try:
        return max(1, min(int(cell.get("columnspan", "1")), 64))
    except ValueError:
        return 1


def _width(cells: list[ET.Element]) -> int:
    """The columns a row covers: a cell with a `columnspan` covers several."""
    return sum(_span(cell) for cell in cells)


def _table_cells(
    node: ET.Element, *, empty: bool = False, whole: bool = False
) -> list[list[ET.Element]]:
    """The cells of each row of an mtable (a row label is skipped): the entries (filled or
    marked), or with `empty=True` every cell except the spacing (a column in which no row has an
    entry); `whole=True` keeps the spacing columns too. A row with no entry is spacing and is
    left out of all of them."""
    rows = [
        row[1:] if row.tag == "mlabeledtr" else list(row)
        for row in node
        if row.tag in {"mtr", "mlabeledtr"}
    ]
    rows = [cells for cells in rows if any(_entry(cell) for cell in cells)]
    if not empty:
        return [[cell for cell in cells if _entry(cell)] for cells in rows]
    if whole:
        return rows
    used = {i for cells in rows for i, cell in enumerate(cells) if _entry(cell)}
    return [[cell for i, cell in enumerate(cells) if i in used] for cells in rows]


def _row_words(cells: list[ET.Element]) -> list[str]:
    """What each cell of a row says: its words, or `BLANK` for an empty cell. A lone dash on
    either side of the others draws the row on (`— a_1^T —`): it takes nothing away."""
    said = [" ".join(_speak(cell)) if _filled(cell) else BLANK for cell in cells]
    signs = {"-", "−", "—", "–", "---", "+", "±", "0"}
    texts = ["".join(cell.itertext()).strip() for cell in cells]
    drawn = len(cells) > 2 and texts[0] == texts[-1] and texts[0] in signs - {"+", "±", "0"}
    if drawn and not any(text in signs for text in texts[1:-1]):
        said[0] = said[-1] = "dash"
    return said


def _column_starts(table: ET.Element) -> dict[int, tuple[int, int]]:
    """For each cell of the table (by id), the first and last column it covers."""
    where: dict[int, tuple[int, int]] = {}
    for row in table:
        column = 0
        for cell in row[1:] if row.tag == "mlabeledtr" else row:
            where[id(cell)] = (column, column + _span(cell) - 1)
            column += _span(cell)
    return where


def _bars(table: ET.Element, lines: str = "columnlines") -> set[int]:
    """The gaps (after column 0, 1, ...) that carry a drawn line (`array{cc|c}`), or with
    "rowlines" the gaps between rows."""
    return {
        gap for gap, line in enumerate(table.get(lines, "").split()) if line in {"solid", "dashed"}
    }


def _lined_row_words(cells: list[ET.Element], bars: set[int], where: dict) -> list[str]:
    """The words of a row of a matrix, with the bar of an augmented matrix said where the
    column changes."""
    words: list[str] = []
    for k, (cell, spoken) in enumerate(zip(cells, _row_words(cells), strict=True)):
        if k and any(g in bars for g in range(where[id(cells[k - 1])][1], where[id(cell)][0])):
            words.append(_BAR_WORDS)
        words.append(spoken)
    return words


def _edge_sign(cell: ET.Element, end: int) -> bool:
    """Is what the cell starts with (`end` 0) or ends with (-1) an operator, which goes on with the
    cell beside it (`x &+ 2y &- z`)? A bracket, a bar, a prime and "!" are parts of an operand."""
    leaves = [leaf for leaf in cell.iter() if not len(leaf) and _text_of(leaf)]
    sign = _mo_text(leaves[end]) if leaves else None
    return sign is not None and sign not in {*_OPENERS, *_CLOSERS, *_MATRIX_FENCES, *_POSTFIX}


def _speak_mtable(node: ET.Element, line: str = "line") -> list[str]:
    """Rows as "row N: ..." (only when there are several). The rows of one equation (`_aligned`:
    the converter's record) are its lines, "line N: ..." (`line`), and the cells of each read as
    one, with a pause where a new pair of columns starts (`x &= 2 & y &= 3`); matrix cells are
    comma-separated.
    """
    cells_by_row = _table_cells(node)
    if node.get(_CONVERSION):
        products = [
            " times ".join(_row_words([c for c in cells if _filled(c)])) for cells in cells_by_row
        ]
        if len(products) == 1:
            return products
        return ["the fraction", products[0], "over", products[1], "end fraction"]
    aligned = _aligned(node)
    where = _column_starts(node)
    spoken_rows = []
    for filled in cells_by_row:
        # A row of half-reaction cells with an arrow in a cell of its own reads as one row. A
        # ruled or value table says its cells, not its lines: a bar is said inside a fenced matrix.
        row = speech_chem.row_parts(filled, _speak, _mark_row)
        parts = row if row is not None else _lined_row_words(filled, set(), where)
        if aligned and row is None:
            for k in range(1, len(filled)):
                apart = where[id(filled[k])][0] % 2 == 0  # (a new pair of columns)
                if apart and not (_edge_sign(filled[k - 1], -1) or _edge_sign(filled[k], 0)):
                    parts[k - 1] += ","
        spoken_rows.append((" " if aligned else ", ").join(p for p in parts if p))
    if len(spoken_rows) == 1:
        return [spoken_rows[0]] if spoken_rows[0] else []
    line = line if aligned else "row"  # (a table's rows have their own number before these)
    return ["; ".join(f"{line} {i}: {text}" for i, text in enumerate(spoken_rows, 1))]


# ------------------------------------------------------------ matrices and cases

_MATRIX_FENCES = {"(": ")", "[": "]", "{": "}", "|": "|", "‖": "‖", "∣": "∣"}
_BARS = {"|", "‖", "∣"}
_CASE_WORDS = {"if", "for", "when", "otherwise", "else", "elsewhere", "where", "unless"}


def _mo_text(node: ET.Element) -> str | None:
    return _text_of(node) if node.tag == "mo" else None


def _speak_matrix(table: ET.Element, fence: str) -> list[str] | None:
    """ "the 2 by 2 matrix; row 1: a, b; row 2: c, d; end matrix" for a fenced table, or
    None when it is not a matrix (an aligned equation, or a single cell). An augmented matrix
    says its bar where the column changes, and one ruled between its rows too is a matrix of
    blocks, which says both; a determinant is square, so a column of book spacing that was dropped
    is counted back. A typed cell is never guessed away: a trailing `&` is read as the blank it
    typed, and bars round a table that is not square make a matrix."""
    cells_by_row = _table_cells(table)
    if not cells_by_row or _aligned(table):
        return None
    every_cell = _table_cells(table, empty=True)
    rows, columns = len(every_cell), max(_width(r) for r in every_cell)
    if fence in _BARS and columns != rows:
        whole = _table_cells(table, empty=True, whole=True)
        if max(_width(r) for r in whole) == len(whole):
            every_cell, columns = whole, len(whole)
    if rows * columns < 2:
        return None
    bars, where = _bars(table), _column_starts(table)
    lined = fence not in _BARS and any(
        g in bars
        for r in every_cell
        for k in range(1, len(r))
        for g in range(where[id(r[k - 1])][1], where[id(r[k])][0])
    )
    ruled = {gap for gap in _bars(table, "rowlines") if gap < rows - 1 and fence not in _BARS}
    # A determinant is square; a pair of bars round a table that is not is a matrix.
    kind = "determinant" if fence in _BARS and rows == columns else "matrix"
    braces = " in braces" if fence == "{" else ""
    if kind == "matrix" and columns == 1:
        kind = "column matrix"
    elif kind == "matrix" and rows == 1:
        kind = "row matrix"
    elif lined and not ruled:
        kind = "augmented matrix"
    spoken = [
        ", ".join(p for p in _lined_row_words(cells, bars, where) if p) for cells in every_cell
    ]
    body = "; ".join(
        f"row {i + 1}: {text}{'; horizontal line' if i in ruled else ''}"
        for i, text in enumerate(spoken)
    )
    end = "end determinant" if kind == "determinant" else "end matrix"
    # `a_1 … a_n` stands for as many columns as n says.
    dotted = any(_text_of(cell) in {"…", "⋯", "⋮", "⋱"} for cells in every_cell for cell in cells)
    size = "" if dotted else f"{rows} by {columns} "
    return [f"the {size}{kind}{braces}; {body}; {end}"]


def _speak_cases(table: ET.Element) -> list[str] | None:
    """ "cases: case 1: x squared, if x greater than 0; case 2: 0, otherwise; end cases"
    for a table after an opening brace. A condition gets an "if" only when it states one
    (`_states`) and does not start with printed words ("if", "otherwise", `\text{si }`); a cell
    that starts with a relation (`\\in A`) goes on with the value ("x sub 1 is an element of
    cap A"); any other cell, plain values or text, is read as written."""
    cases = []
    for index, cells in enumerate(_table_cells(table, empty=True), 1):
        spoken = [text for text in _row_words(cells) if text]
        value, condition = spoken[0], " ".join(spoken[1:])
        if condition:
            first = next((c for c in cells[1:] if _filled(c)), None)
            stated = any(_states(cell) for cell in cells[1:] if _filled(cell))
            if first is not None and _starts_with_relation(first):
                value += " " + condition
            else:
                worded = _case_word(condition) is not None or _starts_with_words(first)
                value += (", if " if stated and not worded else ", ") + condition
        cases.append(f"case {index}: {value}")
    return [f"cases: {'; '.join(cases)}; end cases"] if cases else None


def _starts_with_words(cell: ET.Element | None) -> bool:
    """`\text{si } x > 0`, but not a quantity with a name (`\text{temp} > 0`)."""
    leaves = [] if cell is None else [n for n in cell.iter() if n.tag in _TOKENS and _text_of(n)]
    if not leaves or leaves[0].tag != "mtext" or len(_text_of(leaves[0])) < 2:
        return False
    return len(leaves) == 1 or not is_relation(_text_of(leaves[1]))


def _case_word(text: str) -> str | None:
    """The word a condition starts with when it is one of `_CASE_WORDS` ("if", "otherwise")."""
    first = text.split()[0].lower().rstrip(",.;:") if text.split() else ""
    return first if first in _CASE_WORDS else None


_OPENS_WITH = "opens-with"  # attribute on a cell: what `_cell_word` found


def _cell_word(cell: ET.Element) -> str | None:
    """The word of `_CASE_WORDS` a cell starts with, found once in a reading and kept on the cell.
    To find it the whole cell is said, with every table inside it: asked at each saying, that
    would multiply the time with each level of nesting."""
    word = cell.get(_OPENS_WITH)
    if word is None:
        word = _case_word(" ".join(_speak(cell))) or ""
        cell.set(_OPENS_WITH, word)
    return word or None


def _has_relation(cell: ET.Element) -> bool:
    """Does the cell hold an operator of the relation class (`=`, `<`, `\\in`, `\\mid`, ...)? The
    operator's class decides (`core.mathchars.is_relation`), not a list of signs. A relation in a
    script or a limit (`\\sum_{k=1}^n`, `x_{i=1}`) belongs to its base, not to the cell."""
    if cell.tag == "mo":
        return is_relation(_text_of(cell))
    children = list(cell)[:1] if cell.tag in _OVER_UNDER | _SCRIPTS else list(cell)
    return any(_has_relation(child) for child in children)


def _starts_with_relation(cell: ET.Element) -> bool:
    """Does the cell start with a relation (`\\in A`, `= 2`): it goes on with what stands before it
    and is no condition of its own."""
    for node in cell.iter():
        if node.tag in {"mo", "mi", "mn", "mtext"} and _text_of(node):
            return node.tag == "mo" and is_relation(_text_of(node))
    return False


def _word_after_variable(cell: ET.Element) -> bool:
    """A word after a variable (`n\\ \\mathrm{even}`, `x \\text{ rational}`) is a condition on it; a
    text on its own ("no service", "undefined") is a value."""
    seen = False
    for node in cell.iter():
        text = _text_of(node) if node.tag in {"mi", "mtext"} else ""
        if node.tag == "mi" and len(text) == 1:
            seen = True
        elif (
            seen
            and text.isalpha()
            and len(text) > 1
            and not node.get(APPLIED)
            and (node.tag == "mtext" or text not in FUNCTIONS)
        ):
            return True
    return False


def _is_value(cell: ET.Element) -> bool:
    """A value cell of a braced table is anything with no operator of the relation class and no
    condition word: numbers, letters, arithmetic, `|x|`, `\\sum`, `e^{-|x|}` and a text
    ("no service")."""
    return not _has_relation(cell) and _cell_word(cell) is None and not _word_after_variable(cell)


def _states(cell: ET.Element) -> bool:
    """Does the cell state a condition: a relation, a condition word ("if", "otherwise"; "where"
    only introduces what follows it) or a word after a variable?"""
    return (
        _has_relation(cell) or _cell_word(cell) not in {None, "where"} or _word_after_variable(cell)
    )


def _states_conditions(table: ET.Element) -> bool:
    """Is a braced table with no environment recorded a piecewise definition as typed? Every
    row's first cell is a value (`_is_value`) and some later cell states a condition (`_states`).
    Labelled rows of equations ("2x + 3y = 5, (1)") are not."""
    rows = _table_cells(table, empty=True)
    if not rows or any(len(cells) < 2 or not _is_value(cells[0]) for cells in rows):
        return False
    return any(_states(cell) for cells in rows for cell in cells[1:] if _filled(cell))


def _takes_values(node: ET.Element) -> bool:
    """Is this an operator that picks from what the braces after it list: `min`, `max`, `gcd`?"""
    base = _base_of(node)
    kind = _operator_kind(base)
    return (kind is not None and kind[0] == "limit" and kind[1] != "limit") or (
        _text_of(base) == "gcd"
    )


def _fenced_table(kids: list[ET.Element], i: int) -> tuple[list[str], int] | None:
    """A matrix or cases at kids[i] (an opening fence, an mtable, then the closing fence
    for a matrix): the words and how many siblings they cover. A braced column right after `min` and
    the like is the values it picks from."""
    opener = _mo_text(kids[i])
    if opener is None or i + 1 >= len(kids) or kids[i + 1].tag != "mtable":
        return None
    table = kids[i + 1]
    closer = _mo_text(kids[i + 2]) if i + 2 < len(kids) else None
    if opener == "{" and i > 0 and _takes_values(kids[i - 1]):
        rows = _table_cells(table)
        stated = any(_text_of(cells[-1]).startswith(("subject to", "s.t.")) for cells in rows)
        if len(rows) > 1 and not stated and all(len(cells) == 1 for cells in rows):
            of = [] if kids[i - 1].tag in _SCRIPTS | _OVER_UNDER else ["of"]
            values = _speak_mtable(table)
            words = [*of, "the values,", *values[:-1], f"{values[-1]};", "end values"]
            return words, 3 if closer in {"}", "", "."} else 2
    if opener in _MATRIX_FENCES:
        if closer != _MATRIX_FENCES[opener]:
            return _cases_at(table, opener, closer)
        words = _speak_matrix(table, opener)
        return (words, 3) if words else None
    return None


# What a cell of a braced table may hold and still be a matrix of values: numbers, letters,
# and the arithmetic, punctuation and dots operators between them. A relation, text or an
# upright word is not a value, and nothing outside this list is guessed to be one.
_VALUE_OPERATORS = frozenset(
    "+-\u2212\u00b1\u2213\u00d7\u00b7\u22c5\u2217*\u00f7/,;.!\u2032()[]\u22ef\u22ee\u22f1\u2026"
)


def _plain_values(table: ET.Element) -> bool:
    """Does `table` (or one cell) hold only values: numbers, single letters, function names and
    the operators of `_VALUE_OPERATORS`? Then a brace round it is a matrix's; a relation, text
    or an upright word is not a value."""
    for node in table.iter():
        text = _text_of(node) if node.tag in {"mo", "mi", "mtext"} else ""
        if node.tag == "mtext" and text.strip():
            return False
        if node.tag == "mo" and text and not set(text) <= _VALUE_OPERATORS:
            return False
        if node.tag == "mi" and len(text) > 1 and text not in FUNCTIONS:
            return False
    return True


def _cases_at(table: ET.Element, opener: str, closer: str | None) -> tuple[list[str], int] | None:
    """A lone opening brace, then the table (an empty or "." closing fence belongs to the
    brace). What the author typed decides, never a list of signs: `cases` (`data-cases`, the
    converter's record) is cases, unless the record says its rows are aligned equations (a
    system, "row 1: ..."). A brace round a table with no `cases` record is a system when
    aligned; cases when each row is a value and a stated condition (`_states_conditions`); a
    matrix when every cell holds a plain value; otherwise read as written ("brace, row 1: ...",
    never "matrix", never "cases")."""
    if opener != "{":
        return None
    if _aligned(table) or _width(next(iter(_table_cells(table, empty=True)), [])) < 2:
        rows = _speak_mtable(table, "row")
        words = ["system:", *rows[:-1], f"{rows[-1]};", "end system"] if rows else []
    elif table.get(CASES) == "true" or _states_conditions(table):
        words = _speak_cases(table) or []
    elif _plain_values(table):
        words = _speak_matrix(table, opener) or []
    else:
        words = [f"brace, {w}" for w in _speak_mtable(table)]
    return (words, 3 if closer in {"", "."} else 2) if words else None


# ------------------------------------------------------------- nuclides and units

_SCRIPTS = {"msub", "msup", "msubsup"}


def _is_empty(node: ET.Element) -> bool:
    return not _text_of(node) and all(_is_empty(child) for child in node)


def _letters(node: ET.Element) -> str | None:
    """The letters of a token or a row of tokens, else None."""
    if node.tag in {"mi", "mtext"}:
        return _text_of(node)
    if node.tag == "mrow" and len(node) and all(c.tag in {"mi", "mtext"} for c in node):
        return "".join(_text_of(c) for c in node)
    return None


def _number_text(node: ET.Element | None) -> str | None:
    """An integer printed as one mn, or a sign and an mn ("-1"); else None."""
    if node is None:
        return None
    if node.tag in {"mn", "mtext"}:
        return _text_of(node) or None
    if node.tag == "mrow" and len(node) == 2 and _mo_text(node[0]) in {"+", "-", "−"}:
        inner = _number_text(node[1])
        return f"{_text_of(node[0])}{inner}" if inner else None
    return None


def _mass_text(node: ET.Element) -> str | None:
    """A mass number, with the m of a metastable state (`{}^{99m}\\mathrm{Tc}`)."""
    if node.tag == "mrow" and [_text_of(kid) for kid in node][1:] == ["m"]:
        return f"{_text_of(node[0])}m" if node[0].tag == "mn" else None
    return _number_text(node)


def _script_numbers(node: ET.Element) -> tuple[str | None, str | None] | None:
    """(mass, atomic number) from the scripts of an empty-based msub/msup/msubsup."""
    if node.tag == "msubsup" and len(node) == 3:
        return _mass_text(node[2]), _number_text(node[1])
    if node.tag == "msup" and len(node) == 2:
        return _mass_text(node[1]), None
    if node.tag == "msub" and len(node) == 2:
        return None, _number_text(node[1])
    return None


def _nuclide(kids: list[ET.Element], i: int) -> tuple[list[str], int] | None:
    """A nuclide at kids[i]: scripts on an empty base, then the element's letters (one
    sibling "Fe" or "C", or two "H" "e"). The words and the siblings they cover."""
    node = kids[i]
    if node.tag not in _SCRIPTS or not len(node) or not _is_empty(node[0]):
        return None
    numbers = _script_numbers(node)
    if numbers is None:
        return None
    for used in (2, 1):
        siblings = kids[i + 1 : i + 1 + used]
        excited = bool(siblings) and _is_excited(siblings[-1])
        if excited:  # the star hangs on the last letters: `Ni^*`, `H` then `e^*`
            siblings = [*siblings[:-1], siblings[-1][0]]
        lowered = siblings[-1] if used == 1 and siblings and siblings[-1].tag == "msub" else None
        if lowered is not None and len(numbers[0] or "") > 1:  # (`{}^3H_4` is an atom's state)
            siblings = [lowered[0]]
        parts = [_letters(k) for k in siblings]
        if len(parts) < used or any(p is None for p in parts):
            continue
        words = nuclide_words("".join(p for p in parts if p), *numbers, excited=excited)
        if words is not None:
            sub = _sub_words(lowered[1], followed=len(kids) > i + 2) if lowered is not None else []
            return [words, *sub], used + 1
    return None


def _is_excited(node: ET.Element) -> bool:
    """`Ni^*`: letters with an asterisk as the only superscript."""
    return (
        node.tag == "msup"
        and len(node) == 2
        and speech_chem.is_star(node[1])
        and _letters(node[0]) is not None
    )


def _speak_multiscripts(node: ET.Element) -> list[str]:
    """`mmultiscripts` with prescripts on an element ("C" with 6 below and 14 above) reads
    as a nuclide; any other use is read child by child."""
    kids = list(node)
    tags = [k.tag for k in kids]
    if tags.count("mprescripts") == 1 and tags[-3:-2] == ["mprescripts"] and len(kids) == 4:
        base, sub, sup = _letters(kids[0]), _number_text(kids[2]), _number_text(kids[3])
        words = nuclide_words(base, sup, sub) if base else None
        if words is not None:
            return [words]
    return _speak_children(node)


_UNIT_CHARS = frozenset("/·⋅*()")


def _unit_string(node: ET.Element, *, first: bool) -> str | None:
    """`node` as a piece of a unit string ("kg", "/", "s^2"), or None if it cannot be one.
    Italic single letters are variables, so only upright letters and text count. A name the
    markup applied to an argument (`2\\min(a,b)`) is a function, never a unit."""
    if node.get(APPLIED):
        return None
    tag, text = node.tag, _text_of(node)
    # a space after a unit, or the invisible times, is a product ("kg m", "m s")
    gap = " " if node.get(SPACED) or node.get(TIMES) else ""
    if tag == "mi":
        upright = node.get("mathvariant") == "normal" or len(text) > 1
        return text + gap if upright and text.replace("°", "").isalpha() else None
    if tag == "mtext":
        allowed = all(ch.isalpha() or ch in _UNIT_CHARS or ch in "° -−" for ch in text)
        return text + gap if text and allowed else None
    if tag == "mo":
        return text if text in _UNIT_CHARS and not (first and text != "(") else None
    if tag == "msup" and len(node) == 2:
        base, power = _unit_string(node[0], first=first), _number_text(node[1])
        return f"{base}^{power}" if base and power and power.lstrip("+-−").isdigit() else None
    if tag == "mfrac" and len(node) == 2:
        top, bottom = _unit_string(node[0], first=True), _unit_string(node[1], first=True)
        return f"({top})/({bottom})" if top and bottom else None
    if tag == "mrow":
        parts = [_unit_string(child, first=first and k == 0) for k, child in enumerate(node)]
        return "".join(p for p in parts if p) if all(parts) and parts else None
    return None


def _after_number(prev: ET.Element) -> str | None:
    """The number just before a unit, as text, or None when `prev` is not a number."""
    if prev.tag == "mn":
        return _text_of(prev)
    if prev.tag in {"msup", "msubsup"} and len(prev) and prev[0].tag == "mn":
        return "10"  # 3 x 10^8 m/s reads in the plural
    return None


def _join_pieces(pieces: list[str]) -> str:
    """The pieces as one unit string. Two units side by side are a product where one of them has
    a negative power: after a power ("m^-3", "s^-1") always, after letters in a chemistry rate or
    molar quantity ("mol", "L^-1"). Other letters typed together stay together ("ms^-1")."""
    chemical = any(re.search(r"(?<![^\W\d_])[mkμµn]?mol(?![^\W\d_])", p) for p in pieces)
    if not any("^-" in p or "^−" in p for p in pieces):
        return "".join(pieces)
    out = pieces[0]
    for piece in pieces[1:]:
        ends = out[-1].isdigit() or (chemical and (out[-1].isalpha() or out[-1] == ")"))
        side_by_side = ends and (piece[0].isalpha() or piece[0] == "(")
        out += ("*" if side_by_side else "") + piece
    return out


def _starts_element_after_space(before: str, piece: str) -> bool:
    """Does a unit run stop here? A space then a bare one-letter element symbol (`g C`,
    `mol C`, `g H`) is the unit and then the substance: the coulomb and the henry are not what
    was written. The compound units that read across a space (`N m`, `Pa s`, `kW h`, `V A`,
    `A h`, `W s`, `N s`) all end in a letter that is not an element symbol, so none of them
    stops here. Inside the parentheses of a quotient (`J/(mol K)`, `L atm/(mol K)`) it does
    not stop: the product of the two is what the parentheses say (`_unit_run`). Nor does the
    kelvin of a quotient written without them (`J/mol K`), but `mg/L K` is potassium: an amount
    of substance over something is an amount of a substance."""
    if not (before.endswith(" ") and len(piece.strip()) == 1 and piece.strip() in ELEMENTS):
        return False
    above = before.partition("/")[0].strip()
    return not (piece.strip() == "K" and "/" in before and not above.endswith(("g", "mol")))


# A unit and the substance it is of, typed as one text ("mol K", "g C").
_UNIT_THEN_ELEMENT = re.compile(r"([^\W\d_]+)\s+([A-Z][a-z]?)")


def _unit_run(kids: list[ET.Element], i: int, count: str) -> tuple[list[str], int] | None:
    """A unit at kids[i:] after the number `count`: the longest run of siblings that
    reads wholly as one unit ("kg", "·", "m", "/", "s^2"). The words and the siblings. A run of
    upright letters typed together (`speech_chem.run_bounds`: `\\mathrm{CO}` is two `mi`) is a unit
    whole (`\\mathrm{MW}`) or none of it: a unit never ends inside it."""
    whole = _UNIT_THEN_ELEMENT.fullmatch(_text_of(kids[i])) if kids[i].tag == "mtext" else None
    if whole is not None and whole[2] in ELEMENTS:  # `\text{mol K}`: moles of potassium
        words = unit_words(whole[1], count)
        if words is not None:
            symbol = ET.Element("mi", {"mathvariant": "normal"})
            symbol.text = whole[2]
            return [words, *_speak(symbol)], 1
    pieces: list[str] = []
    for k, node in enumerate(kids[i:]):
        piece = _unit_string(node, first=k == 0)
        inside = "".join(pieces).count("(") > "".join(pieces).count(")")  # `J/(mol K)`
        if piece is None or (
            pieces and not inside and _starts_element_after_space("".join(pieces), piece)
        ):
            break
        pieces.append(piece)
    for used in range(len(pieces), 0, -1):
        if speech_chem.run_bounds(kids, i + used - 1)[1] > i + used:
            continue  # the unit would end inside letters typed together: whole or not at all
        words = unit_words(_join_pieces(pieces[:used]), count)
        if words is not None:
            return [words], used
    return None


_PROOF_BOXES = frozenset("□◻■◼")
_DEGREE_SIGNS = {"°", "∘", "º", "˚"}  # (the ordinal sign and the ring are typed for it)
_TEMPERATURE_SCALES = {"C", "F"}


def _degrees(kids: list[ET.Element], i: int) -> tuple[list[str], int] | None:
    """A temperature at kids[i]: a number with a degree superscript then the scale
    (`25^\\circ C`), or the degree sign after a number that was already read
    (`25 ^\\circ C`, `25 °C` as three tokens), or a difference (`\\Delta^\\circ C`)."""
    node = kids[i]
    scale = _letters(kids[i + 1]) if i + 1 < len(kids) else None
    if scale not in _TEMPERATURE_SCALES:
        return None
    raised = node.tag == "msup" and len(node) == 2
    if raised and _text_of(node[0]) in {"Δ", "∆"} and _text_of(node[1]) in _DEGREE_SIGNS:
        return [*_speak(node[0]), unit_words(f"°{scale}", "") or scale], 2
    own_number = raised and node[0].tag == "mn"
    if own_number:
        count, sign = _text_of(node[0]), _text_of(node[1])
    else:
        count = _after_number(kids[i - 1]) if i > 0 else None
        sign = _text_of(node[0] if node.tag == "msup" and len(node) == 1 else node)
        if node.tag not in {"msup", "mi", "mo"}:
            return None
    unit = unit_words(f"°{scale}", count) if count is not None else None
    if unit is None or sign not in _DEGREE_SIGNS:
        return None
    return ([count or "", unit] if own_number else [unit]), 2


def _quantity(kids: list[ET.Element], i: int) -> str | None:
    """What kids[i-1] says of the quantity a unit at kids[i] measures: a number is its text
    (the plural follows "1"); a space then a variable or a constant (`n\\,\\mathrm{mol}`,
    `2\\pi\\,\\mathrm{rad}`) is any amount, "" (plural). Anything else is not a measurement."""
    if i == 0:
        return None
    prev = kids[i - 1]
    number = _after_number(prev)
    if number is not None:
        return number
    letter = _text_of(prev)
    variable = prev.tag == "mi" and len(letter) == 1 and prev.get("mathvariant") != "normal"
    return "" if variable and letter.isalpha() and prev.get(SPACED) else None


def _is_unit_word(node: ET.Element) -> bool:
    """Does the unit at `node` start with a word of two letters or more (`mol`, `kg`, `Hz`, the
    `cm` of `\\mathrm{cm}^2`)? After a variable that is all that says a unit: one upright letter
    is as likely a constant (`n\\,\\mathrm{F}\\,E` is the Faraday constant, `p\\,\\mathrm{V}` a
    product), so it is read as a letter."""
    while node.tag in _SCRIPTS | {"mrow"} and len(node):
        node = node[0]
    return node.tag in {"mi", "mtext"} and sum(ch.isalpha() for ch in _text_of(node)) >= 2


_REACTS = speech_chem.FORWARD | speech_chem.BACKWARD | speech_chem.EQUILIBRIUM


def _counts_a_compound(node: ET.Element, scheme: Callable[[], set[str]]) -> bool:
    r"""Is the capital `node` a compound's letter in a scheme (`2\,\mathrm{A} \to \mathrm{B}`)
    and the number before it how many of it? Not all the names of the row's `scheme`
    (`_scheme_names`) are this letter (`2 A` to `3 A` is a current)."""
    letter = _text_of(node)
    if not (len(letter) == 1 and letter.isascii() and letter.isupper()):
        return False
    return bool(scheme() - {letter})


def _scheme_names(kids: list[ET.Element]) -> set[str]:
    """The names in a row that can be a scheme, or none: it has an arrow and only upright letters
    (an italic one is a quantity that goes to a value)."""
    arrows = {id(kid) for kid in kids if _text_of(_base_of(kid)) in _REACTS}
    others = [kid for kid in kids if id(kid) not in arrows and kid.tag in _TOKENS | _SCRIPTS]
    names = [kid for kid in map(_base_of, others) if kid.tag in {"mi", "mtext"}]
    names = [kid for kid in names if any(ch.isalpha() for ch in _text_of(kid))]
    upright = all(
        kid.tag == "mtext" or len(_text_of(kid)) > 1 or kid.get("mathvariant") == "normal"
        for kid in names
    )
    return {_text_of(kid) for kid in names} if arrows and upright else set()


def _base_of(node: ET.Element) -> ET.Element:
    while node.tag in _SCRIPTS | _OVER_UNDER | {"mrow"} and len(node):
        node = node[0]
    return node


def _divides_on(kids: list[ET.Element], i: int) -> bool:
    r"""Is there a unit left over at kids[i], to a power below zero (`\text{mg}\,\text{kg}^{-1}\,
    \text{ha}^{-1}`)? After "per kilogram" it would be heard above the line."""
    if i == len(kids) or kids[i].tag != "msup" or len(kids[i]) != 2:
        return False
    upright = kids[i][0].tag == "mtext" or _upright(kids[i][0]) or _is_word(kids[i][0])
    return upright and (_number_text(kids[i][1]) or "")[:1] in {"-", "−"}


def _names_a_direction(kids: list[ET.Element], i: int) -> bool:
    r"""A letter after degrees (`34^\circ\,\text{N}`) or money (`\$750\text{K}`) is no unit."""
    prev = kids[i - 1]
    raised = _text_of(prev[-1]) if prev.tag in _SCRIPTS and len(prev) else ""
    money = i > 1 and _text_of(kids[i - 2]) in {"$", "€", "£", "¥"}
    letter = len(_text_of(_base_of(kids[i]))) == 1
    return letter and (money or raised in _DEGREE_SIGNS | _PRIMES)


def _numbers_a_name(kids: list[ET.Element], i: int, count: str) -> bool:
    r"""Is the letter at kids[i], tight against a whole number, part of a name with it? An electron
    shell (`4\text{s}^2`, `3\text{d}^5`), a mass or a matrix (`2\mathrm{M}`) and, as a whole
    script, any one letter (the orbitals `t_{2\text{g}}`, the symmetry `D_{3\text{h}}`): a
    measurement is typed with a space, or its unit is no single letter."""
    letter = _text_of(_base_of(kids[i]))
    if kids[i - 1].get(SPACED) or not count.isdigit() or len(letter) != 1:
        return False
    script = bool(kids[i].get(_IN_SCRIPT)) and len(kids) == 2
    return script or (letter in {"s", "d"} and count in "1234567") or letter == "M"


_COUNTED = frozenset({"C", "F", "H", "N", "S"})  # unit letters that count atoms as often


def _measured_unit(
    kids: list[ET.Element], i: int, scheme: Callable[[], set[str]]
) -> tuple[list[str], int] | None:
    """A unit at kids[i] after a quantity (`_quantity`), the words and the siblings it covers.
    Units are whole tokens (`\\mathrm{mol}` is one `mi`), so "Fe" is never an F and an e, and a
    unit never ends inside letters typed together (`_unit_run`: `2\\,\\mathrm{CO}` is no coulombs).
    After a number any unit is one; after a variable only a word of two letters or more is.

    A token that is an element symbol too (`C`, `K`, `Pa`, `Mg`) is the unit when a space
    separates it from the quantity (`2\\,\\mathrm{C}` is two coulombs) and chemistry when it is
    tight against a whole number and one that formulas count (`_COUNTED`: `2\\mathrm{C}` is two
    carbon); in a row that is chemistry without it (`2K + 2H_2O`) it stays a species, and in any
    other it is a unit (`10\\mathrm{V}`). After a decimal number ("0.0592 V") it is a unit
    unless a formula goes on: a species symbol, a count or a charge follows it.
    `scheme`: the row's `_scheme_names`."""
    count = _quantity(kids, i)
    if count is None or (kids[i].tag == "mo" and _text_of(kids[i]) in {"(", "["}):
        return None  # a bracket round the unit (`g\\ (\\text{m/s}^2)`) is read, not dropped
    if _numbers_a_name(kids, i, count) or _names_a_direction(kids, i):
        return None
    if _counts_a_compound(kids[i], scheme):
        return None
    if not count and not _is_unit_word(kids[i]):
        return None  # after a variable only a word of a unit is one: `-n\\,\\mathrm{F}\\,E`
    found = _unit_run(kids, i, count)
    if found is None or _divides_on(kids, i + found[1]):
        return None
    if not speech_chem.is_element(kids[i]):
        return found
    if "." not in count:
        if found[1] == 1 and _text_of(kids[i]) == "H" and _counts_hydrogens(kids, i):
            return None
        divided = any(_mo_text(kid) == "/" for kid in kids[i : i + found[1]])  # `1\text{N/m}^2`
        apart = divided or bool(kids[i - 1].get(SPACED)) or _text_of(kids[i]) not in _COUNTED
        rest = kids[:i] + kids[i + found[1] :]
        return found if apart and not speech_chem.is_chem_row(rest) else None
    following = kids[i + found[1]] if i + found[1] < len(kids) else None
    if following is not None and (
        following.tag in _SCRIPTS or speech_chem.starts_species(kids, i + found[1])
    ):
        return None
    return found


_LONGEST_UNIT = 12  # siblings: a long row is not searched to its end from each of its places


def _bare_unit(kids: list[ET.Element], i: int) -> tuple[list[str], int] | None:
    r"""A unit named without a number, as the heading of a column or an axis does
    (`\text{J mol}^{-1}\,\text{K}^{-1}`, `\text{cm}^{-1}`). A power below zero and a unit of two
    letters or of a small one say it is one; `\mathrm{A}^{-1}\mathrm{B}`
    are matrices, `\text{M L T}^{-2}` dimensions and `\text{h}^{-1}(x)` a function's inverse. In
    single letters what is multiplied comes first, and once (`\mathrm{h}^{-1}\mathrm{g}` and
    `\mathrm{g h g}^{-1}` are elements of a group).
    After a bracket (`(1/4 - 1/9)\ \text{s}^{-1}`) a space says it too."""
    if kids[i].tag == "mo" or _unit_string(kids[i], first=True) is None:
        return None
    found = _unit_run(kids[i : i + _LONGEST_UNIT], 0, "")
    if found is None or _divides_on(kids, i + found[1]):
        return None
    if i and kids[i - 1].tag in {"mn", "mi", "mtext"} | _SCRIPTS:
        return None
    run = kids[i : i + found[1]]
    inverse = any(
        node.tag == "msup" and (_number_text(node[1]) or "")[:1] in {"-", "−"}
        for kid in run
        for node in kid.iter()
    )
    after = kids[i + found[1]] if i + found[1] < len(kids) else None
    goes_on = after is not None and after.tag in {"mi", *_SCRIPTS}
    if after is not None and _mo_text(after) == "(":
        return None
    written = [_text_of(_base_of(kid)) for kid in run]
    named = any(len(text) > 1 for text in written)
    names = " ".join(written).split()
    three = {"M", "L", "T"} & set(names)  # dimensions, beside K or A too
    if set(names) == three or (len(three) > 1 and all(len(name) == 1 for name in names)):
        return None
    groups = len(list(groupby(names)))
    signs = [node.tag == "msup" and (_number_text(node[1]) or "")[:1] in {"-", "−"} for node in run]
    if all(len(name) == 1 for name in names) and (
        goes_on or signs != sorted(signs) or groups > len(set(names))
    ):
        return None
    small = any(name.islower() for name in names)
    apart = i > 0 and _bracket(kids[i - 1]) in _CLOSERS and bool(kids[i - 1].get(SPACED))
    return found if inverse and (small or apart or named) else None


def _counts_hydrogens(kids: list[ET.Element], i: int) -> bool:
    r"""Is the H at kids[i] after a whole number as likely the hydrogens of a signal as henrys, so
    that the letter is said? Alone (`9\,\mathrm{H}`) and as an item of a list
    (`J = 7\ \mathrm{Hz}, 3\ \mathrm{H}`) it is. In a sum, a fraction or after an equals sign, in
    a list that begins so or holds ohms, volts or amperes, and in brackets that multiply others
    (`(2\,\mathrm{H})(3\,\mathrm{A})`), it is a quantity."""
    if kids[i - 1].tag != "mn" or kids[i].get(_IN_FRACTION):
        return False
    around = [kids[k] for k in (i - 2, i + 1) if 0 <= k < len(kids)]
    equal = any(
        _mo_text(kids[k]) in {"=", "≈"} and _text_of(kids[k + 2]) == "H" for k in range(i - 1)
    )
    circuit = any(a.tag == "mn" and _text_of(b) in {"Ω", "V", "A"} for a, b in pairwise(kids))
    beside = [_mo_text(_base_of(kids[k])) for k in (i - 3, i + 2) if 0 <= k < len(kids)]
    alone = [_mo_text(_base_of(kid)) for kid in around] in (["(", ")"], ["[", "]"])
    if equal or circuit or (alone and any(text in {*_OPENERS, *_CLOSERS} for text in beside)):
        return False
    return all(_mo_text(kid) in {"(", ")", "[", "]", ",", ";"} for kid in around)


def _unit_fraction(num: ET.Element, den: ET.Element) -> list[str] | None:
    """A measurement over a unit (`\\frac{2\\,\\mathrm{m}}{\\mathrm{s}}`) is one measurement:
    "2 meters per second". None when the numerator is not a number and a unit or the
    denominator is not a unit."""
    kids = list(num) if num.tag == "mrow" else [num]
    count = _after_number(kids[0]) if len(kids) > 1 else None
    pieces = [_unit_string(kid, first=k == 0) for k, kid in enumerate(kids[1:])]
    bottom = _unit_string(den, first=True)
    if count is None or bottom is None or not all(pieces):
        return None
    words = unit_words(f"{_join_pieces([p for p in pieces if p])}/({bottom})", count)
    return [_text_of(kids[0]), words] if words else None


# ------------------------------------------------- a sign read for what it does in its row

_MARK = "speak"  # attribute a row sets on a sign: the words to say in place of its own
_IN_SCRIPT = "in-script"  # on what a script holds
_IN_FRACTION = "in-fraction"  # on what a fraction holds
_CONVERSION = "conversion"  # on a table: a unit conversion (`_mark_conversions`)
_ARG = "arg-of"  # attribute `_mark_signs` sets on the `max` of `\arg\max`: "arg max"
_OPENERS = {"(": ")", "[": "]", "{": "}", "⟨": "⟩"}
_CLOSERS = frozenset(_OPENERS.values())
_DOTS = frozenset({"·", "⋅", "∙"})
_VECTOR_ARROWS = frozenset({"→", "⃗"})


_BAR_AS_PRINTED = SYMBOLS["|"]
_DISTRIBUTED = "is distributed as"
# The parts of a complex number, before an argument that can be nothing else (`_mark_signs`).
_PARTS = {"Re": "the real part of", "Im": "the imaginary part of"}
_SPACE = "space"  # set on the letter after "is an element of" or "is a subset of"


def _identifier(node: ET.Element) -> bool:
    """A letter or a name a bracket can follow like a call: P, E, p_X, Var."""
    base = node[0] if node.tag in _SCRIPTS and len(node) else node
    text = _text_of(base)
    return base.tag == "mi" and bool(text) and text[0].isalpha()


def _is_function(name: ET.Element) -> bool:
    """A function's own name (`max`, `Pr`), whose argument in braces is a set."""
    base = name[0] if name.tag in _SCRIPTS and len(name) else name
    return len(_text_of(base)) > 1


def _is_probability(name: ET.Element) -> bool:
    """P, Pr or E: the names whose arguments stand in braces too (`P\\{X = 1 \\mid Y > 1\\}`)."""
    base = name[0] if name.tag in _SCRIPTS and len(name) else name
    return _text_of(base) in {"P", "Pr", "E"}


def _kets(kids: list[ET.Element]) -> dict[int, int]:
    """The kets of a row (`|n\\rangle`), as the index of the bar and of the angle bracket that
    closes it: a bar in no open angle bracket, with no other bar before the closing one."""
    kets: dict[int, int] = {}
    opened: list[str] = []
    bras = _bras_alone(kids)
    for i, kid in enumerate(kids):
        text = _mo_text(kid) or ""
        if text in _OPENERS:
            opened.append(text)
        elif opened and _OPENERS[opened[-1]] == text:
            opened.pop()
        elif text in {"|", "∣"} and opened[-1:] == ["⟨"]:
            if i in bras:
                opened.pop()
        elif text in {"|", "∣"}:
            for j in range(i + 1, len(kids)):
                inner = _mo_text(kids[j])
                if inner == "⟩":
                    kets[i] = j
                if inner in {"⟩", "⟨", "|", "∣", "{", "}"}:
                    break
    return kets


def _bras_alone(kids: list[ET.Element]) -> set[int]:
    r"""The bars that, in an open angle bracket, end a bra that stands alone. One does when nothing
    closes the angle bracket before the brackets round it close or another opens, or when a comma
    or a relation stands before the bar of the next ket (`\langle n|, |n\rangle`). Found in one
    pass from the row's end."""
    found: set[int] = set()
    beyond = True  # the answer where the brackets of this depth do not close again
    depth = 0
    alone: dict[int, bool] = {}  # depth -> the answer for a bar that stands there
    barred: set[int] = set()  # the depths with a bar further on
    for i in range(len(kids) - 1, -1, -1):
        text = _bracket(kids[i])
        if text in {"⟩", "⟨"}:
            beyond, depth, alone, barred = text == "⟨", 0, {}, set()
        elif text in _CLOSERS:
            depth += 1
            alone[depth] = True
            barred.discard(depth)
        elif text in _OPENERS:
            depth -= 1
        elif text in {"|", "∣"}:
            if alone.get(depth, beyond):
                found.add(i)
            barred.add(depth)
        elif text in {"=", ",", ";", "→"} and depth in barred:
            alone[depth] = True
    return found


def _say_state(kids: list[ET.Element], start: int, end: int, name: str) -> None:
    """The signs of a ket or a bra say its name, and its end where it holds more than one thing or
    a script that what follows could belong to (`|\\phi^a\\rangle - E`)."""
    kids[start].set(_MARK, name)
    closing = _base_of(kids[end])
    after = kids[end + 1] if end + 1 < len(kids) else None
    runs_on = kids[start + 1].tag in _SCRIPTS and after is not None
    runs_on = runs_on and (after.tag != "mo" or _mo_text(after) in {"+", "−", "-", *_OPENERS})
    closing.set(_MARK, " " if end - start == 2 and not runs_on else f"end {name}")
    for sign, role in ((kids[start], "open"), (closing, "close")):
        if _mo_text(sign) in {"|", "∣"}:
            sign.set(_BAR_ROLE, role)
            sign.set(_STATE, "1")


def _mark_bras(kids: list[ET.Element], kets: Mapping[int, int]) -> None:
    r"""The angle brackets with a bar in them are the states of quantum mechanics: a bra alone
    (`\langle n|`), with a ket (`\langle m|n\rangle`), and with an operator between them
    (`\langle m|X|n\rangle`). A group given by generators and relations
    (`\langle a, b \mid a^2 = e\rangle`) is none: it states an equation, or a power of a letter
    that stands before the bar, or the bar is a separator (`\mid`) with more than one symbol
    beside it (`\langle\phi\mid\psi\rangle` is a state), stands between two capitals
    (`\langle S|R\rangle`) or has a bracket after it (`\langle a, b|[a, b]\rangle`). Nor is a bar
    after a comma or a sign, which opens a size (`\langle x, |y|z\rangle`)."""
    for i, kid in enumerate(kids):
        if _mo_text(kid) != "⟨":
            continue
        bars, end = [], None
        for j in range(i + 1, len(kids)):
            text = _bracket(kids[j])
            if text in {"⟩", "⟨"} or j in kets:
                end = j if text == "⟩" else None
                break
            if text in {"|", "∣"}:
                bars.append(j)
        held = kids[i + 1 : end] if end is not None else []
        size = bars and _mo_text(kids[bars[0] - 1]) in {",", ";", "+", "−", "-"}
        if size and (bars[0] > i + 2 or _mo_text(kids[bars[0] - 1]) in {",", ";"}):
            continue
        if any(_mo_text(k) in {"=", "∈", "≤", "≥", "<", ">"} for k in held):
            continue
        if end is None and bars and bars[0] > i + 1:
            _say_state(kids, i, bars[0], "bra")
        elif end is not None and len(bars) in {1, 2} and i + 1 < bars[0] and bars[-1] + 1 < end:
            left = {_text_of(k) for k in kids[i + 1 : bars[0]] if k.tag == "mi"}
            powers = {_text_of(k[0]) for k in kids[bars[0] : end] if k.tag == "msup"}
            sides = kids[i + 1], kids[bars[0] + 1]
            separates = _mo_text(kids[bars[0]]) == "∣" and end != i + 4
            group = separates or _text_of(sides[1]) in {"[", "∅"}
            capitals = {_text_of(side) for side in sides if _is_capital(side)}
            group = group or (end == i + 4 and len(capitals) == 2 and "".join(capitals).isascii())
            if len(bars) == 1 and (left & powers or group):
                continue
            _say_state(kids, bars[-1], end, "ket")
            kid.set(_MARK, "bra")
            if len(bars) == 2:
                kids[bars[0]].set(_MARK, ",")
                kids[bars[0]].set(_BAR_ROLE, "open")
                kids[bars[0]].set(_STATE, "1")


def _bracket(node: ET.Element) -> str | None:
    """The sign at this place of a row; a closing bracket is one with a script on it too."""
    if node.tag in _SCRIPTED and len(node) and _mo_text(node[0]) in _CLOSERS:
        return _mo_text(node[0])
    return _mo_text(node)


def _matching(kids: list[ET.Element], start: int, kets: Collection[int] = ()) -> int | None:
    """The index of the closing bracket of the one at `start`, with a script or not, or None.
    `kets`: the closing brackets a bar opened."""
    depth = 0
    for j in range(start, len(kids)):
        if j in kets:
            continue
        text = _bracket(kids[j])
        if text in _OPENERS:
            depth += 1
        elif text in _CLOSERS:
            depth -= 1
            if depth == 0:
                return j
    return None


def _all_matching(kids: list[ET.Element], kets: Collection[int] = ()) -> list[int | None]:
    """`_matching` for each place of the row, found in one pass from its end."""
    signs = [None if j in kets else _bracket(kid) for j, kid in enumerate(kids)]
    depth = sum((sign in _OPENERS) - (sign in _CLOSERS) for sign in signs)
    closing: dict[int, int] = {}  # depth after a closing bracket -> the nearest such bracket
    out: list[int | None] = [None] * len(kids)
    for j in range(len(kids) - 1, -1, -1):
        if signs[j] in _CLOSERS:
            closing[depth] = j
            depth += 1
        elif signs[j] in _OPENERS:
            depth -= 1
        out[j] = closing.get(depth)
    return out


def _mark_bars(kids: list[ET.Element]) -> None:
    """A bar between the arguments of a call ("P(A \\mid B)", "E[X \\mid Y]", "P\\{A \\mid B\\}")
    is "given", between set braces "such that", inside angle brackets "vertical bar". After a
    number a `\\mid` "divides" (`3 \\mid n`), and anywhere else it is "vertical bar". A plain `|` is
    marked only when it is the one bar of its brackets (two are the absolute value) and has
    something before it (the bar of `(1 - |x|^2)` opens a pair)."""
    kets = _kets(kids)
    for bar, end in kets.items():
        _say_state(kids, bar, end, "ket")
    _mark_bras(kids, kets)
    ends = _all_matching(kids, set(kets.values()))
    for i, kid in enumerate(kids):
        opener = _mo_text(kid)
        if opener not in _OPENERS or (end := ends[i]) is None:
            continue
        called = kids[i - 1] if i > 0 and _identifier(kids[i - 1]) else None
        if opener in {"(", "["} or (called is not None and _is_probability(called)):
            word = "given" if called is not None else None
        else:
            word = {"{": "such that", "⟨": "vertical bar"}[opener]
            if opener == "{" and called is not None and not _is_function(called):
                word = "vertical bar"  # `c\\{2|1\\}`: an argument, no set
        if word is None:
            continue
        depth, bars = 0, []
        stated = {_mo_text(kid) for kid in _before_a_bar(kids[i + 1 : end])}
        if opener == "{" and ":" in stated and not stated & {"→", "⟶"}:
            continue  # `{n : 3 | n}`: the colon is "such that"
        for j in range(i + 1, end):
            if j in kets or j in kets.values():
                continue
            inner = kids[j]
            text = _bracket(inner)
            if text in _OPENERS:
                depth += 1
            elif text in _CLOSERS:
                depth -= 1
            elif depth == 0 and text in {"∣", "|"}:
                bars.append(inner)
        # In "{n \mid 3 \mid n}" the first bar is "such that" and the second divides.
        if opener == "{":  # `\\{|f(x)| \\mid x \\in K\\}`: the plain bars are the value's
            bars = [bar for bar in bars if _mo_text(bar) == "∣"] or bars
        for bar in bars[:1] if opener == "{" else bars:
            if bar.get(_MARK):  # (of a bra and a ket)
                continue
            alone = len(bars) == 1 and not _no_operand_before(kids, kids.index(bar))
            if _mo_text(bar) == "∣" or alone:
                bar.set(_MARK, word)
        if opener == "{" and len(bars) % 2 and len(bars) > 1:
            _mark_set_builder_bar(kids, bars, word)


def _before_a_bar(kids: list[ET.Element]) -> list[ET.Element]:
    bars = [i for i, kid in enumerate(kids) if _mo_text(kid) in {"∣", "|"}]
    return kids[: bars[0]] if bars else []


def _mark_set_builder_bar(kids: list[ET.Element], bars: list[ET.Element], word: str) -> None:
    """`\\{x | |x|<1\\}`: an odd number of plain bars in set braces. The bar that is "such that"
    stands after something it can end and has an even number of bars before it, so the bars on
    both sides of it pair among themselves (`\\{|x| | x \\in S\\}` takes the third, which follows
    a closing bar)."""
    if any(_mo_text(bar) != "|" for bar in bars):
        return
    for n, bar in enumerate(bars):
        j = kids.index(bar)
        if n % 2 == 0 and j > 0 and (_bar_operand(kids[j - 1]) or kids[j - 1] is bars[n - 1]):
            bar.set(_MARK, word)
            return


def _is_nabla(node: ET.Element) -> bool:
    return node.tag in {"mi", "mo"} and _text_of(node) == "∇"


def _vector_like(node: ET.Element) -> bool:
    """A vector by its print: a bold letter, a letter with a vector arrow, nabla; either under a
    script or another accent (`\\mathbf{E}_0`, `\\hat{\\vec{L}}`)."""
    base = node
    while base.tag in {*_SCRIPTS, "mover"} and len(base):
        if base.tag == "mover" and _text_of(base[-1]) in _VECTOR_ARROWS:
            return True
        base = base[0]
    if base.tag == "mrow" and len(base):
        return all(_vector_like(child) for child in base)
    if base.tag == "mi" and base.get("mathvariant") in _BOLD_VARIANTS:
        return True
    return _is_nabla(base)


def _bold_number(node: ET.Element) -> bool:
    shown = _text_of(node)
    bold = node.get("mathvariant") in _BOLD_VARIANTS or any("𝟎" <= ch <= "𝟗" for ch in shown)
    return node.tag == "mn" and bold and unicodedata.normalize("NFKC", shown) != "0"


def _operand(kids: list[ET.Element], i: int, step: int) -> ET.Element | None:
    """The operand before (step -1) or after (+1) the sign at `i`: brackets are skipped on the
    way, and after the sign a unary minus and a differential `d` too (F . d r)."""
    j = i + step
    while 0 <= j < len(kids):
        text = _mo_text(kids[j])
        if text in _OPENERS or text in _CLOSERS or (step > 0 and text in {"−", "-"}):
            j += step
        else:
            break
    if not 0 <= j < len(kids):
        return None
    differential = kids[j].tag == "mi" and _text_of(kids[j]) in {"d", "δ"}
    if step > 0 and differential and j + 1 < len(kids) and _vector_like(kids[j + 1]):
        return kids[j + 1]
    return kids[j]


def _factors(kids: list[ET.Element], i: int, step: int) -> list[ET.Element]:
    """The factors written together before (step -1) or after (+1) the sign at `i`, up to the
    next sign."""
    j = i + step
    while 0 <= j < len(kids) and (kids[j].tag != "mo" or _is_nabla(kids[j])):
        j += step
    return kids[j + 1 : i] if step < 0 else kids[i + 1 : j]


_AXES = frozenset("ijkıȷxyzrnesθφϕρ")
_HATS = frozenset({"^", "ˆ", "\u0302"})


def _unit_vector(node: ET.Element) -> bool:
    r"""A hat on the letter of an axis (`\hat{\imath}`, `\hat{x}`, `\hat{\theta}`)."""
    return _under_a_hat(node) in _AXES


def _under_a_hat(node: ET.Element) -> str:
    while node.tag in _SCRIPTS and len(node):
        node = node[0]
    hatted = node.tag == "mover" and len(node) == 2 and _text_of(node[1]) in _HATS
    return _text_of(node[0]) if hatted else ""


def _vector_beside(kids: list[ET.Element], i: int, step: int) -> bool:
    """Is the product before (step -1) or after (+1) the sign at `i` a vector: is one of its
    factors, or a term in one of its brackets that no dot or bar makes a number?"""
    j = i + step
    while 0 <= j < len(kids):
        held = [kids[j]]
        if kids[j].tag == "mo" and not _is_nabla(kids[j]):
            end = _matching(kids, j) if step > 0 else _opening(kids, j)
            if end is None or end == j:
                return False
            held = kids[min(j, end) + 1 : max(j, end)]
            j = end
            if any(_mo_text(kid) in {*_DOTS, "|", "‖", "∥"} for kid in held):
                held = []
        if any(_vector_like(kid) or _unit_vector(kid) for kid in held):
            return True
        if held and held[0].tag == "mfrac" and _is_vector_fraction(held[0]):
            return True
        j += step
    return False


def _mark_products(kids: list[ET.Element]) -> None:
    """A centered dot between vectors (or after or before nabla) is "dot"; a cross with a vector or
    nabla in the product on either side (`\\nabla U \\times A`) is "cross", beside a number only
    when both sides are vectors (`3\\hat{x} \\times 2\\hat{y}`); between numbers and scalars both
    stay "times". The vector test is the one `signs.py` uses on the text layer: a
    bold letter or a vector arrow. A bold number after the cross (`\\mathbf{N \\times 2p}`)
    says the product is in bold as a whole: its letters are no vectors for that."""
    for i, kid in enumerate(kids):
        text = _mo_text(kid)
        word = "dot" if text in _DOTS else "cross" if text == "×" else None
        if word is None:
            continue
        left, right = _operand(kids, i, -1), _operand(kids, i, 1)
        if left is None or right is None:
            continue
        if text == "×":
            signed = i + 2 < len(kids) and _mo_text(kids[i + 1]) in {"−", "-"}
            behind = i + 1 if signed else i  # (`\\hat{k} \\times -r\\hat{\\imath}`)
            factors = [*_factors(kids, i, -1), *_factors(kids, behind, 1)]
            drawn = any(node.tag == "mover" for factor in factors for node in factor.iter())
            if _bold_number(right) and not drawn:
                continue
            vectors = any(map(_vector_like, factors))
            meant = vectors and not (_number_like(left) or _number_like(right))
            meant = meant or (_vector_beside(kids, i, -1) and _vector_beside(kids, behind, 1))
        else:
            meant = _is_nabla(left) or _is_nabla(right)
            meant = meant or (_vector_like(left) and _vector_like(right))
        if meant:
            kid.set(_MARK, word)


def _distribution_follows(kids: list[ET.Element], start: int, end: int) -> bool:
    """A name with an argument list after the sign: `N(0,1)`, `\\mathrm{Bin}(n,p)`, `U[0,1]`. The
    letters and words from `start` on go to `end`."""
    word = ""
    for j in range(start, end):
        node = kids[j]
        word += _text_of(node[0] if node.tag in _SCRIPTS and len(node) else node)
        if len(word) > 1:
            break  # (no more of it is asked for)
    if word.startswith("χ"):  # `\\chi^2_p`
        return kids[start].tag in _SCRIPTS and "2" in "".join(kids[start].itertext())
    named = bool(word) and (word[0].isupper() or len(word) > 1)
    return named and end < len(kids) and _mo_text(kids[end]) in {"(", "["}


_BEFORE_ROUGHLY = frozenset("=≈≤≥<>(,")


def _mark_tilde(kids: list[ET.Element]) -> None:
    """`x \\sim N(0,1)` is "is distributed as", one between triangles "is similar to", a tilde
    that starts a number (`\\sim 5`, `= {\\sim}2.3`) "approximately", one between two
    numbers their range ("1 to 10"). Any other is "tilde sign": it says similar, equivalent, of
    the order of or distributed as."""
    figures = any(_text_of(kid) in {"△", "▵"} for kid in kids)
    ends = [len(kids)] * (len(kids) + 1)  # where the letters and words from each place on end
    for i in range(len(kids) - 1, -1, -1):
        ends[i] = ends[i + 1] if kids[i].tag in {"mi", "mtext", *_SCRIPTS} else i
    for i, node in enumerate(kids):
        # (`\overset{iid}{\sim}`, `{\sim}2.3`)
        kid = node[0] if len(node) and (node.tag in _OVER_UNDER or len(node) == 1) else node
        if kid.tag not in {"mi", "mo"} or _text_of(kid) not in {"~", "∼"}:
            continue
        starts = i == 0 or _mo_text(kids[i - 1]) in _BEFORE_ROUGHLY
        if starts and i + 1 < len(kids) and _number_like(kids[i + 1]):
            word = "approximately"
        elif _distribution_follows(kids, i + 1, ends[i + 1]):
            word = _DISTRIBUTED
        elif i + 1 < len(kids) and kids[i - 1].tag == kids[i + 1].tag == "mn":
            word = "to"
        else:
            word = "is similar to" if figures else SYMBOLS["∼"]
        kid.set(_MARK, word)


# Two bars that enclose something are an absolute value (two double bars a norm).
_ABSOLUTE = {"|": ("the absolute value of", "end absolute value"), "‖": ("the norm of", "end norm")}
_POSTFIX = frozenset("!′″‴%°")
# Signs that make what a pair of bars holds a set or a pair of groups: the bars are then a size
# or an index, not an absolute value.
_SET_SIGNS = frozenset("∪∩∖⧵:∶")


def _bar_operand(node: ET.Element) -> bool:
    """Can a bar after this node close what it ends (a letter, a number, a closing bracket)? An
    operator with its limits (`\\sum_k`) ends nothing."""
    base = node[0] if node.tag in _SCRIPTED | _OVER_UNDER and len(node) else node
    if _operator_kind(base) is not None or _text_of(node) == "¬":
        return False
    text = _mo_text(node)
    return node.tag != "mo" or text in _CLOSERS or text in _POSTFIX


def _encloses(kids: list[ET.Element], start: int, end: int) -> bool:
    """Can the bars at `start` and `end` only be a pair around what stands between them? Not when
    a bracket between them opens or closes outside them (`|a⟩⟨b|`), and not when each bar stands
    between two operands, where it can be a sign of its own (`a|b, c|d`, `⟨a|H|b⟩`)."""
    depth = 0
    for kid in kids[start + 1 : end]:
        text = _bracket(kid)
        depth += (text in _OPENERS) - (text in _CLOSERS)
        if depth < 0:
            return False
    if depth:
        return False
    if kids[start + 1].get(_MARK) == "bra":
        return True  # (`\frac{2\pi}{\hbar} |\langle f|V|i\rangle|^2 \rho`)
    before = start > 0 and _bar_operand(kids[start - 1])
    after = end + 1 < len(kids) and (
        kids[end + 1].tag != "mo" or _mo_text(kids[end + 1]) in _OPENERS
    )
    return not (before and after)


def _size_or_determinant(inside: list[ET.Element]) -> bool:
    """Do single bars around this give a set's size, a determinant or a subgroup index as
    often as an absolute value? A set or a group in its own brackets (`|\\{1, 2\\}|`,
    `|\\langle a \\rangle|`), a row with a set sign or a colon (`|G:H|`), or anything with a
    capital letter in it, as sets and matrices are named (`|S|`, `|A - \\lambda I|`), or one
    name that starts with a capital (`|Perm(n)|`). A bra with its ket is a number."""
    if inside and inside[0].get(_MARK) == "bra":
        return False
    if inside and (_mo_text(inside[0]), _mo_text(inside[-1])) in {("{", "}"), ("⟨", "⟩")}:
        return _matching(inside, 0) == len(inside) - 1
    bases = [kid[0] if kid.tag in _SCRIPTED and len(kid) else kid for kid in inside]
    if any(map(_is_capital, (leaf for base in bases for leaf in base.iter()))):
        return True
    name = _text_of(inside[0]) if inside and inside[0].tag in {"mi", "mtext"} else ""
    whole = len(inside) == 1 or _matching(inside, 1) == len(inside) - 1
    if len(name) > 1 and name.isalpha() and name[0].isupper() and name not in _PARTS and whole:
        return True
    return any(_mo_text(kid) in _SET_SIGNS for kid in inside)


def _bar_of(node: ET.Element) -> ET.Element:
    """The bar a closing bar with a script is made of: a double bar with any (`\\|A\\|_F` writes its
    second bar as the base of the subscript), a single one with a power (`|x|^2`; below it a
    value may stand, `f|_0`); any other node is itself."""
    if node.tag in _SCRIPTED and len(node):
        bar = _mo_text(node[0])
        if bar == "‖" or (bar == "|" and node.tag == "msup"):
            return node[0]
    return node


def _number_like(node: ET.Element) -> bool:
    return (node[0] if node.tag in _SCRIPTED and len(node) else node).tag == "mn"


def _cross_of_names(inside: list[ET.Element]) -> bool:
    """A cross between two things that are not numbers (`|A \\times B|`): a size, a magnitude or
    a determinant-like value, and the notation does not say which. A cross between numbers
    (`|3 \\times 10^{-5}|`) is a product."""
    return any(
        _mo_text(kid) == "×" and not _number_like(inside[k - 1]) and not _number_like(inside[k + 1])
        for k, kid in enumerate(inside)
        if 0 < k < len(inside) - 1
    )


def _pair_bars(kids: list[ET.Element]) -> None:
    """Pair the bars of a row that enclose something, and say so on them (`_BAR_ROLE`, the opening
    words in `_MARK`). A bar closes when something it can enclose stands before it (a letter, a
    number, a closing bracket or another closed bar); otherwise it opens. "The absolute value of"
    says what the bars mean, so it is said only where the row's bars can mean nothing else: every
    bar has its partner and every pair can enclose (`_encloses`). In any other row (`a|b, c|d`,
    a bra and a ket) every bar stays "vertical bar", as does a bar already read another way
    (`_mark_bars`), and so does a pair of single bars around a capital letter or a row with
    a set sign, which is a size, a determinant or an index as often as an absolute value
    (`_size_or_determinant`)."""
    if speech_chem.is_chem_row(kids):
        return  # the phase boundaries of a cell: `Zn|Zn^{2+}||Cu^{2+}|Cu`
    stack: list[int] = []
    pairs: list[tuple[int, int]] = []
    operand = False
    for i, kid in enumerate(kids):
        bar = _bar_of(kid)
        text = _mo_text(bar)
        if text in _ABSOLUTE and not bar.get(_MARK):
            if operand and stack and _mo_text(kids[stack[-1]]) == text:
                pairs.append((stack.pop(), i))
            elif bar is kid:
                stack.append(i)
                operand = False
            else:  # a script on a bar that closes nothing: it stays as it is
                operand = True
        else:  # (a dot straight after a bar stands for an argument: `\\|\\cdot\\|`)
            operand = _bar_operand(kid) or (text in _DOTS and stack[-1:] == [i - 1])
    if stack or not all(_encloses(kids, start, end) for start, end in pairs):
        return
    # `|5| = 6`: nobody writes the absolute value of a number without a sign, but an order or a size
    counts = pairs and all(b - a == 2 and kids[a + 1].tag == "mn" for a, b in pairs)
    for start, end in pairs:
        inside = kids[start + 1 : end]
        opener, closer = kids[start], _bar_of(kids[end])
        printed = counts or _size_or_determinant(inside) or _cross_of_names(inside)
        if _mo_text(opener) == "|" and printed:
            for bar, role in ((opener, "open"), (closer, "close")):
                bar.set(_BAR_ROLE, role)
                bar.set(_MARK, _BAR_AS_PRINTED)
            continue
        opener.set(_BAR_ROLE, "open")
        opener.set(_MARK, _ABSOLUTE[_mo_text(opener) or ""][0])
        closer.set(_BAR_ROLE, "close")
        if len(inside) > 1 or (inside and inside[0].tag not in _TOKENS):
            closer.set(_BAR_COMPOUND, "1")


_FUNCTION_APPLICATION = "\u2061"


def _no_operand_before(kids: list[ET.Element], i: int) -> bool:
    return i == 0 or not _bar_operand(kids[i - 1])


def _repeats(node: ET.Element) -> bool:
    r"""Digits under a line or a dot, the block of a decimal that repeats (`0.\overline{36}`)."""
    return node.tag == "mover" and len(node) == 2 and _text_of(node[0]).isdigit()


def _no_operand_after(kids: list[ET.Element], i: int) -> bool:
    after = _mo_text(kids[i + 1]) if i + 1 < len(kids) else None
    return i + 1 == len(kids) or after in _CLOSERS or after in {",", ";"}


def _arg_of(kids: list[ET.Element], i: int) -> ET.Element | None:
    r"""The `max` or `min` name after the `arg` at `i` (`\arg\max_x`), or None."""
    j = i + 1
    while j < len(kids) and _mo_text(kids[j]) == _FUNCTION_APPLICATION:
        j += 1
    if j == len(kids):
        return None
    node = kids[j]
    base = node[0] if node.tag in _SCRIPTS and len(node) else node
    return base if base.tag == "mi" and _text_of(base) in {"max", "min"} else None


def _mark_signs(kids: list[ET.Element]) -> None:
    r"""Signs read for what they are in their row rather than as the operator they also are: `!`
    after "there exists" is "unique", and with nothing before it "not" (`!=` grouped as one sign,
    `x != y`, is "not equal to"); a centered dot with an operand missing is a placeholder, "dot"
    (`f(\cdot)`); `\arg\max` is one name, "the arg max over x of". `Re` and `Im` before braces, or
    both in one row before any bracket, are the parts of a complex number (`Re(4000)` is a Reynolds
    number, `Im(T)` an image)."""
    parts = {_text_of(kid) for kid in kids if kid.tag in {"mi", "mtext"}} & set(_PARTS)
    chemistry = any(kid.get(CHEMISTRY) for kid in kids)
    for i, kid in enumerate(kids):
        text = _mo_text(kid)
        after = _mo_text(kids[i + 1]) if i + 1 < len(kids) else None
        if _text_of(kid) in parts and (after in {"{", "["} or (len(parts) > 1 and after == "(")):
            kid.set(_MARK, _PARTS[_text_of(kid)])
        if i > 0 and _mo_text(kids[i - 1]) in {"∈", "∉", "⊂", "⊆"}:
            (kid[0] if kid.tag in _SCRIPTS and len(kid) else kid).set(_SPACE, "1")
        if kid.tag == "mi" and _text_of(kid) == "arg":
            name = _arg_of(kids, i)
            if name is not None:
                name.set(_ARG, f"arg {_text_of(name)}")
                kid.set(_MARK, " ")
        elif text in {"⇄", "⇆", "⇋"} and chemistry:
            kid.set(_MARK, SYMBOLS["⇌"])
        elif text == "⊮" and (
            after in {"⊗", "⊕", "+", "−", "-", "=", "×", "·"}
            or (_no_operand_before(kids, i) and _no_operand_after(kids, i))
        ):
            kid.set(_MARK, "double-struck 1")  # what `\mathbb{1}` prints in the AMS fonts
        elif text == "!" and i > 0 and _mo_text(kids[i - 1]) == "∃":
            kids[i - 1].set(_MARK, "there exists a")
            kid.set(_MARK, "unique")
        elif text == "!" and _no_operand_before(kids, i):
            kid.set(_MARK, "not")
        elif text == "!" and _mo_text(kids[i - 1]) == "!":
            kids[i - 1].set(_MARK, "double factorial")
            kid.set(_MARK, " ")
        elif text in {"→", "⟶"} and i + 1 < len(kids) and _to_infinity(kids, i + 1):
            kid.set(_MARK, "to" if i > 0 and _number_like(kids[i - 1]) else "approaches")
        elif after in {"⊥", "⟂"} and (text or "")[:1] == after and not kid.get(_IN_SCRIPT):
            kid.set(_MARK, "is independent of" if text == after else "is not independent of")
            kids[i + 1].set(_MARK, " ")
        elif text == "∀" and (after is not None or i + 1 == len(kids) > 1):
            if after not in _OPENERS:
                kid.set(_MARK, "inverted cap A")  # (a volume)
        elif kid.tag == "mtext" and _text_of(kid) in _HYPHENS and 0 < i < len(kids) - 1:
            kid.set(_MARK, _HYPHENS[_text_of(kid)])
        elif (
            text == "∧"
            and _text_of(kids[i + 1] if after is None and i + 1 < len(kids) else kid) == "d"
        ):
            kid.set(_MARK, "wedge")
        elif kid.tag == "mfrac" and kid.get("linethickness") == "0":
            fences = (_mo_text(kids[i - 1]) if i > 0 else None, after)
            kid.set(_MARK, "choose" if fences == ("(", ")") else "above")
        elif kid.tag in {"msup", "msubsup"} and i + 1 < len(kids):
            if kid.get(_BEFORE) in {"index", "transpose", "power", "standard"}:
                continue
            if _text_of(kid[-1]) in _DEGREE_SIGNS and _per_degree(kid[0], kids[i + 1]):
                kid.set(_BEFORE, "unit")
                continue
            if after in {"(", "[", "{"}:
                kid.set(_BEFORE, "bracket")
            elif (
                _text_of(kid[0]) in set("δΔε")  # (or a symbol: `\mathrm{C^{18}O}`)
                or (kid.get(CHEMISTRY) and _text_of(kid[0]) in ELEMENTS)
            ) and _text_of(_base_of(kids[i + 1])) in ELEMENTS:
                kid.set(_BEFORE, "element")
        elif text == "." and i + 1 < len(kids) and _repeats(kids[i + 1]):
            if _no_operand_before(kids, i) or _text_of(kids[i - 1]).isdigit():
                kid.set(_MARK, "point")
        elif text in _DOTS and (_no_operand_before(kids, i) or _no_operand_after(kids, i)):
            kid.set(_MARK, "dot")
        elif text in _AMOUNT_SIGNS and _alone_after_relation(kids, i):
            kid.set(_MARK, "positive" if text == "+" else "negative")
        elif _text_of(kid) in {"□", "◻"} and _boxes(kids, i):
            kid.set(_MARK, "box")
        elif text == "≃" and any(
            kid.tag == "mn" and _text_of(kid) != "0"
            for kid in (*kids[max(i - 1, 0) : i], *kids[i + 1 : i + 2])
        ):
            kid.set(_MARK, "approximately equals")
        elif text == "∋" and any(_mo_text(k) in _STATES for k in kids[i + 1 :]):
            kid.set(_MARK, "such that")  # `\\{x \\ni f(x) = 0\\}`
        elif (
            _text_of(kid) == "⌟"
            and not (_no_operand_before(kids, i) or _no_operand_after(kids, i))
            and not any(_text_of(k) == "⌞" for k in kids[:i])  # (nor the end of a pair)
        ):
            kid.set(_MARK, "interior product")


def _alone_after_relation(kids: list[ET.Element], i: int) -> bool:
    r"""A sign that is all a quantity is said to be (`\Delta S = -,\ \Delta H = +`)."""
    before = _mo_text(kids[i - 1]) if i > 1 else None
    after = kids[i + 1] if i + 1 < len(kids) else None
    return before in {"=", ">", "<"} and (after is None or _mo_text(after) in {",", ";", ")", "."})


_MODAL = frozenset({"□", "◻", "◇"})


def _boxes(kids: list[ET.Element], i: int) -> bool:
    r"""Is the square at kids[i] the operator before a statement or a field (`\Box\varphi`), not a
    blank to fill in (`3 + \square = 5`) or a figure's sign (`\square ABCD`)?"""
    after = kids[i + 1] if i + 1 < len(kids) else None
    before = [_text_of(kid) for kid in kids[max(i - 2, 0) : i]]
    said = before[-1:] and (before[-1] in _MODAL or before[0] in {"∀", "∃"})
    if after is None or not (said or _no_operand_before(kids, i)):
        return False
    corners = [_is_capital(kid) for kid in kids[i + 1 : i + 4]]
    operand = (
        _text_of(after) in _MODAL
        or after.tag in {"mi", *_SCRIPTS, *_OVER_UNDER}
        or _mo_text(after) in {"(", "¬"}
    )
    return operand and not (len(corners) == 3 and all(corners))


def _mark_dots(root: ET.Element, rows: list[list[ET.Element]]) -> None:
    r"""A centered dot is said as printed, "dot", unless the expression multiplies amounts with it
    (`_an_amount`) or has a letter with a dot above it, which is said "x dot" too. Where letters
    are joined by both a dot and a cross, the two are a vector's products."""
    signs = [
        (kids, i)
        for kids in rows
        for i, kid in enumerate(kids)
        if 0 < i < len(kids) - 1 and not kid.get(_MARK)
    ]
    dots = [(kids, i) for kids, i in signs if _mo_text(kids[i]) in _DOTS]
    dotted = any(node.tag == "mover" and _text_of(node[-1]) in {"˙", "̇"} for node in root.iter())
    dotted_rows = {id(kids): kids for kids, _ in dots}
    ends = {key: _all_matching(kids) for key, kids in dotted_rows.items()}
    if dotted or any(
        _an_amount(kids, i, step, ends[id(kids)]) for kids, i in dots for step in (-1, 1)
    ):
        return
    for kids, i in dots:
        kids[i].set(_MARK, "dot")
    crosses = [kids[i] for kids, i in signs if _mo_text(kids[i]) == "×"]
    if dots and not any(node.tag == "mn" for kids, i in signs for node in kids):
        for cross in crosses:
            cross.set(_MARK, "cross")


def _is_vector_fraction(fraction: ET.Element) -> bool:
    r"""Is the value of the fraction a vector: a vector over the line that no dot product or bars
    make a number, or a derivative by a vector (`\frac{\partial U}{\partial \vec{r}}`)? The
    projection `\frac{u \cdot v}{v \cdot v}` is a number."""
    if len(fraction) != 2:
        return False
    over, under = (list(part) if part.tag == "mrow" else [part] for part in fraction)
    if len(under) == 2 and _text_of(_base_of(under[0])) in {"d", "∂"} and _vector_like(under[1]):
        return True
    numbers = any(_mo_text(kid) in {"⋅", "·", "|", "‖", "∥"} for kid in over)
    return not numbers and any(map(_vector_like, over))


def _an_amount(kids: list[ET.Element], i: int, step: int, ends: list[int | None]) -> bool:
    """Is the operand on this side of the sign at kids[i] a number, a fraction, a root, a function's
    value, a word or a bracket with a number in it (but no list, `(1,2) \\cdot (3,4)`)? `ends`:
    where the bracket at each place of the row closes (`_all_matching`)."""
    j = i + step
    if step > 0 and _mo_text(kids[j]) in {"−", "-"} and j + 1 < len(kids):
        j += step
    node = kids[j]
    if (text := _mo_text(node)) in _OPENERS or text in _CLOSERS:
        start = next((k for k in range(j) if ends[k] == j), None) if step < 0 else j
        end = ends[start] if start is not None else None
        inside = kids[start + 1 : end] if start is not None and end is not None else []
        numbers = any(map(_number_like, inside))
        return numbers and not any(_mo_text(kid) == "," for kid in inside)
    base = _base_of(node)
    if base.tag == "mfrac" and _is_vector_fraction(base):
        return False
    if base.tag in {"mn", "mfrac", "msqrt", "mroot"} or (base.tag == "mtext" and _is_word(base)):
        return True
    return _text_of(base) in FUNCTIONS or _operator_kind(base) is not None


_HYPHENS = {"-": "hyphen", "–": "dash", "--": "dash", "—": "dash", "---": "dash"}
_LOGIC = frozenset("¬⇒⟹⇔⟺↔⟷∀∃⊢⊨≡→⊤⊕")
_ALGEBRA = frozenset("+−-⋅·⊗Λd") | {"sup", "inf", "max", "min"}


def _mark_by_kin(rows: list[list[ET.Element]]) -> None:
    r"""Signs the rest of the expression gives a meaning: a wedge and a vee are "and" and "or"
    between statements, and "wedge" and "vee" in an algebra (`d\alpha \wedge \beta`,
    `v \wedge w = -w \wedge v`); ≅ is "is congruent to" between figures; a double arrow "implies"
    between statements, and is a double arrow in a derivation (`S \Rightarrow aSb`)."""
    kids = [kid for row in rows for kid in row]
    signs = {_text_of(kid) for kid in kids if kid.tag in {"mi", "mo"}}
    relates = any(sign in _STATES for sign in signs) or bool(signs & (_LOGIC - {"⇒", "→"}))
    states = (
        relates or signs & {"∧", "∨", "⊂", "⊆", "∣", "≈"} or any(k.tag == "mtext" for k in kids)
    )
    figures = signs & {"△", "▵", "∠"} or any(
        kid.tag == "mover" and re.fullmatch("[A-Z]{2,}", _text_of(kid[0])) for kid in kids
    )
    for row in rows:
        sides = [""]
        for kid in row:
            sides += [""] if _mo_text(kid) in {"∧", "∨"} else []
            sides[-1] += _text_of(kid)
        stated = all(_STATES & set(side) for side in sides)  # `x > 0 \wedge y + 1 < 3`
        algebra = signs & _ALGEBRA and not signs & _LOGIC and not stated
        for i, kid in enumerate(row):
            sign = _mo_text(kid)
            if sign in {"∧", "∨"} and algebra:
                kid.set(_MARK, "wedge" if sign == "∧" else "vee")
            elif sign == "≅" and figures:
                kid.set(_MARK, "is congruent to")
            elif sign == "⇒" and i > 0 and not states:
                kid.set(_MARK, "double right arrow")


def _mark_by_numbers(rows: list[list[ET.Element]]) -> None:
    """A star between operands, one of them a number, is "times", and a `\\mid` after a number, or
    beside a `\\nmid`, is "divides"; so is every other in the expression (`q = C * T = 4 * 8.4`)."""
    struck = any(_mo_text(kid) == "∤" for kids in rows for kid in kids)
    for sign, word in (("*", "times"), ("∣", "divides")):
        found = [
            (kids, i)
            for kids in rows
            for i, kid in enumerate(kids)
            if _mo_text(kid) == sign and not kid.get(_MARK)
        ]
        proven = any(_number_acts(kids, i, both=sign == "*") for kids, i in found)
        if proven or (struck and sign == "∣"):
            for kids, i in found:
                if sign == "∣" or 0 != i != len(kids) - 1:
                    kids[i].set(_MARK, word)


_STATES = frozenset("=≠<>≤≥∈∉")  # what makes a condition of the words after "such that"


def _number_acts(kids: list[ET.Element], i: int, *, both: bool) -> bool:
    """Is the sign at kids[i] between two operands, the first (with `both`, either) a number?"""
    if i == 0 or i + 1 >= len(kids) or (not both and kids[i].get(_IN_SCRIPT)):
        return False
    before, after = kids[i - 1], kids[i + 1]
    if not _bar_operand(before) or not (after.tag != "mo" or _mo_text(after) in _OPENERS):
        return False
    return _number_like(before) or (both and _number_like(after))


def _to_infinity(kids: list[ET.Element], i: int) -> bool:
    """Infinity at kids[i], under a sign or not: what a variable goes to, never a set."""
    if _mo_text(kids[i]) in {"+", "−", "-"} and i + 1 < len(kids):
        i += 1
    return _text_of(kids[i]) == "∞"


def _mark_angles(kids: list[ET.Element]) -> None:
    r"""In a row with a number of degrees on no temperature scale (`A^\circ + B^\circ = 90^\circ`)
    the circle on a letter is degrees too, not a standard state."""
    following: list[ET.Element | None] = [*kids[1:], None]
    raised = [
        (kid, after)
        for kid, after in zip(kids, following, strict=False)
        if kid.tag == "msup" and len(kid) == 2 and _text_of(kid[1]) in _DEGREE_SIGNS
    ]
    if any(
        kid[0].tag == "mn" and (after is None or _letters(after) not in _TEMPERATURE_SCALES)
        for kid, after in raised
    ):
        for kid, _ in raised:
            if kid[0].tag == "mi":
                kid.set(_BEFORE, "unit")


def _mark_row(kids: list[ET.Element]) -> None:
    _mark_bars(kids)
    _mark_products(kids)
    _mark_tilde(kids)
    _mark_signs(kids)
    _mark_typed_times(kids)
    _mark_conversions(kids)
    _mark_angles(kids)


def _mark_typed_times(kids: list[ET.Element]) -> None:
    r"""An x typed for the times sign (`4.350\text{X}10^{-5}`): it stands between two numbers,
    where algebra writes no letter. An upright one stands after a unit or between brackets that
    hold numbers too (`368\ \text{atm}\text{X}760`)."""
    typed = False
    upright: list[ET.Element] = []
    for i, (before, kid, after) in enumerate(zip(kids, kids[1:], kids[2:], strict=False)):
        if _text_of(kid) not in {"x", "X"}:
            continue
        number = after[0] if after.tag == "msup" and len(after) else after
        if before.tag == number.tag == "mn":
            kid.set(_MARK, "times")
        elif kid.tag == "mtext" or _upright(kid):
            measured = before.tag == "mtext" and i > 0 and _number_like(kids[i - 1])
            held = _mo_text(after) == "(" and i + 3 < len(kids) and kids[i + 3].tag == "mn"
            left = measured or _mo_text(before) == ")"
            typed = typed or (left and (held or number.tag == "mn"))
            upright.append(kid)
    for kid in upright if typed else []:
        kid.set(_MARK, "times")


def _mark_conversions(kids: list[ET.Element]) -> None:
    r"""A ruled grid of quantities set equal to something is a unit conversion: each column is a
    factor, the second row what the first is divided by."""
    for kid, after in pairwise(kids):
        if kid.tag != "mtable" or not _bars(kid) or _mo_text(after) not in {"=", "≈"}:
            continue
        rows = [filter(_filled, cells) for cells in _table_cells(kid)]
        if len(rows) <= 2 and all(_holds_a_quantity(cell) for row in rows for cell in row):
            kid.set(_CONVERSION, "1")


def _holds_a_quantity(cell: ET.Element) -> bool:
    """A number and words beside it, with no sign that relates or adds in the cell."""
    tags = {node.tag for node in cell.iter()}
    signs = {_mo_text(node) for node in cell.iter("mo")}
    return {"mn", "mtext"} <= tags and signs <= {"(", ")", "[", "]", "/", "⋅", "·", "×", "−"}


def _mark_rows(root: ET.Element) -> None:
    """Read every row's signs before anything is said: a script or a root is followed by
    something, or not, according to how its row's bars pair."""
    for node in root.iter():
        if node.tag in _SCRIPTS:
            for script in list(node)[1:]:
                for part in script:
                    part.set(_IN_SCRIPT, "1")
        elif node.tag == "mfrac":
            for part in node.iter():
                part.set(_IN_FRACTION, "1")
    rows = [list(node) for node in root.iter() if _is_row(node)]
    for kids in rows:
        _mark_row(kids)
        _pair_bars(kids)
    bars = [kid for kids in rows for kid in map(_bar_of, kids) if _mo_text(kid) == "|"]
    _agree_on_bars([bar for bar in bars if not bar.get(_STATE)])
    _mark_by_numbers(rows)
    _mark_dots(root, rows)
    _mark_by_kin(rows)
    _mark_indices(root, rows)
    _mark_transposes(root, rows)
    _mark_bottoms(root, rows)
    _mark_discharged(root)
    _mark_inferences(root)
    for kids in rows:
        _mark_limits(kids)
    for node in root.iter():  # a sign with a script or a label is not the word its plain form is
        labelled = node.tag in {*_SCRIPTS, *_OVER_UNDER} and len(node) > 0
        if labelled and _mo_text(node[0]) == "∀":
            node[0].set(_MARK, "inverted cap A")
        if labelled and (sign := _mo_text(node[0])) in _LABELLED:
            node[0].set(_MARK, _LABELLED[sign])
            if sign in _DOTS:
                node.set(_BEFORE, "index")


# Signs that join statements. A complement (`|\neg D|`) and an arrow (a decay, a transition, a
# limit) stand in amounts too, and a wedge can be the lesser of two numbers: what else is there
# decides those.
_PROVES = frozenset("⊢⊨⊩⇒⟹⇓¬⊥∀∃")
_ENTAILS = frozenset("⊢⊨⊩⇒⟹⇓∀∃")  # never in an amount
_SIGNS_OF_AMOUNTS = frozenset("|∣‖∥#%+−-/·⋅×∩∪∑∏∫<>≤≥∞Δ")
_INFERS = "infers"  # on a fraction that is one


def _outside_brackets(part: ET.Element) -> list[ET.Element]:
    """What stands in a part of a fraction, through its rows and tables but in no bracket."""
    kids = list(part) if part.tag in {"mrow", "mtable", "mtr", "mtd"} else [part]
    out: list[ET.Element] = []
    depth = 0
    for kid in kids:
        text = _bracket(kid)
        depth -= text in _CLOSERS
        if depth <= 0:
            out += _outside_brackets(kid) if kid.tag in {"mrow", "mtable", "mtr", "mtd"} else [kid]
        depth += text in _OPENERS
    return out


def _is_amount(node: ET.Element) -> bool:
    """Is it part of an amount and not of a statement: a number, a size, a sum, a function?"""
    text = _text_of(_base_of(node))
    return node.tag == "mn" or text in _SIGNS_OF_AMOUNTS or text in FUNCTION_NAMES


def _mark_inferences(root: ET.Element) -> None:
    r"""Mark the fractions that are a rule of inference, premises over a conclusion, by what stands
    in no bracket (`\frac{P(\neg A)}{P(B)}` is a quotient): a sign that is never in an amount, or,
    where nothing in it is an amount (`_is_amount`), a denial, an implication in the conclusion
    alone, or a connective in premises that are set apart. A fraction that is a premise of one, or
    has one as a premise, is one too."""
    parts = {
        node: [_outside_brackets(part) for part in node]
        for node in root.iter("mfrac")
        if len(node) == 2 and node.get("linethickness") != "0"
    }
    found: set[int] = set()
    for node, (above, below) in parts.items():
        signs = [{_text_of(_base_of(kid)) for kid in part} for part in (above, below)]
        if (signs[0] | signs[1]) & _ENTAILS:
            found.add(id(node))
        elif not any(map(_is_amount, (*above, *below))):
            wide = any(kid.get(SPACED) == WIDE for kid in above[:-1])
            apart = wide or "," in signs[0] or any(kid.get(SPACED) for kid in above[:-1])
            words = any(" " in _text_of(kid) for kid in (*above, *below) if kid.tag == "mtext")
            arrows = [bool(s & {"→", "⟶"}) for s in signs]
            if (
                (signs[0] | signs[1]) & {"¬", "⊥"}
                or (wide and (any(arrows) or (signs[0] | signs[1]) & {"∧", "∨"}))
                or (not words and (arrows[1] > arrows[0] or (apart and arrows[0])))
            ):
                found.add(id(node))
    grown = -1
    while found and grown != len(found):
        grown = len(found)
        for node, (above, _) in parts.items():
            premises = {id(kid) for kid in above if kid.tag == "mfrac"}
            if id(node) in found:
                found |= premises
            elif premises & found:
                found.add(id(node))
    for node in parts:
        if id(node) in found:
            node.set(_INFERS, "1")


def _mark_discharged(root: ET.Element) -> None:
    r"""The number on a bracket that holds a statement is the label it is discharged by
    (`[\varphi \to \psi]^1`), no power. A wedge makes one of square brackets only: `(u \wedge v)^2`
    is an amount."""
    for row in map(list, root.iter()):
        ends = [i for i, kid in enumerate(row) if kid.tag == "msup" and _ends_bracket(kid[0])]
        openings = _openings(row) if ends else []
        for i in ends:
            node = row[i]
            grouped = node[0].tag == "mrow"
            held = list(node[0])[1:-1] if grouped else row[openings[i] + 1 : i]
            signs = {_text_of(kid) for kid in held}
            square = _mo_text(node[0][-1] if grouped else node[0]) == "]"
            if signs & (_PROVES | {"→"}) or (square and signs & {"∧", "∨"}):
                node.set(_BEFORE, "index")


def _mark_bottoms(root: ET.Element, rows: list[list[ET.Element]]) -> None:
    r"""`\bot` that relates nothing, for want of an operand on one side, is "bottom": alone (above
    a line too), after a sign (`\neg\bot`), under a script of its own (`\bot_I`). In a script it is
    a direction, "perp" (`E_{1\bot}`), unless a relation is before it (`x \ne \bot`)."""
    scripts = [part for n in root.iter() if n.tag in _SCRIPTS for part in list(n)[1:]]
    scripted = {id(node) for part in scripts for node in part.iter()}
    lone = [[part] for n in root.iter("mfrac") for part in n if part.tag == "mo"]
    for kids in [*rows, *lone]:
        for i, kid in enumerate(kids):
            sign = kid[0] if kid.tag in _SCRIPTS and len(kid) else kid
            if _mo_text(sign) != "⊥" or sign.get(_MARK):
                continue
            before = _mo_text(kids[i - 1]) if i > 0 else None
            stated = is_relation(before or "") and before != "⊥"
            missing = _no_operand_before(kids, i) or _no_operand_after(kids, i)
            missing = missing or kid.get(SPACED) == WIDE
            if stated or (missing and id(kid) not in scripted):
                sign.set(_MARK, "bottom")


_LABELLED = {
    "⇒": "double right arrow",
    "⟹": "double right arrow",
    "∧": "wedge",
    "∨": "vee",  # (`\vee_{i} X_i`, a sum of spaces)
    **dict.fromkeys(_DOTS, "dot"),  # (`3^{3^{\cdot^{\cdot^{3}}}}`, a tower's dots)
}


_SHELL = "shell"  # set on the count of a shell's electrons: what is said after it
_NOBLE_GASES = frozenset({"He", "Ne", "Ar", "Kr", "Xe", "Rn"})
_SHELLS = {"s": (1, 2), "p": (2, 6), "d": (3, 10), "f": (4, 14)}  # the first n; how many it holds


def _shells(rows: list[list[ET.Element]]) -> list[tuple[ET.Element, ET.Element | None]]:
    r"""The shells of an electron configuration, each with what follows it. One shell stands right
    beside the next (`1s^2 2s^2`), after a comma (`1s^2, 2s^2`) or behind a noble gas
    (`[Ar] 3d^5`): the terms of a polynomial in s or p have a sign between them
    (`2s^3 + 3s^2`)."""
    found, known = [], False
    for row in rows:
        last = -2
        for i in range(1, len(row)):
            count, node = row[i - 1], row[i]
            letter = _text_of(node[0]) if node.tag == "msup" else ""
            if letter not in _SHELLS or count.tag != "mn" or node[-1].tag != "mn":
                continue
            n, held = _text_of(count), _text_of(node[-1])
            first, most = _SHELLS[letter]
            if not (n.isdecimal() and held.isdecimal()):
                continue
            if not (first <= int(n) <= 7 and int(held) <= most):
                continue
            found.append((node, row[i + 1] if i + 1 < len(row) else None))
            core = [_text_of(kid) for kid in row[max(i - 4, 0) : i - 1]]
            core = len(core) == 3 and core[0] + core[2] == "[]" and core[1] in _NOBLE_GASES
            listed = last == i - 3 and _mo_text(row[i - 2]) == ","
            known = known or core or listed or last == i - 2
            last = i
    return found if known else []


def _is_term(node: ET.Element, after: ET.Element) -> bool:
    r"""The shell and the multiplicity before an atom's term, whose half number says it is one
    (`5^2S_{1/2}`): 5 is not squared."""
    if node.tag != "msup" or node[0].tag != "mn" or node[1].tag != "mn" or after.tag != "msub":
        return False
    half = "".join(_text_of(leaf) + "/" * (leaf.tag == "mfrac") for leaf in after[1].iter())
    return "/" in half and half.endswith("2") and _text_of(after[0]) in {"S", "P", "D", "F", "G"}


def _mark_indices(root: ET.Element, rows: list[list[ET.Element]]) -> None:
    r"""Mark each superscript the rest of the expression shows to be an index: i, j or a Greek
    letter that is lowered elsewhere (`v^i v_i`, `g^{\alpha\beta} g_{\beta\gamma}`), stands on
    what a `d` is before (`dx^\alpha`), on a letter that is the whole formula ("the coordinates
    `x^\alpha`") or on one with its lower index after it (`a^i{}_j`); the letter a family runs
    over (`(u^n)_{n \ge 0}`), which counts its members as often as it raises them; one that is a
    label on another letter (`w^l` beside `\delta^l`); a number where another letter has a 1,
    which nobody writes as a power (`\mathbf{W}^2 \mathbf{h}^1`; the terms of a sum in one small
    letter are powers, `x^0 + x^1 + x^2`); and the electrons of a shell (`1s^2\,2p^6`)."""
    raised = [
        node
        for node in root.iter()
        if node.tag in {"msup", "msubsup"} and len(node) > 1 and not _no_base(node[0])
    ]
    raised = [node for node in raised if _base_of(node[0]).tag == "mi"]
    lowered = {
        _text_of(leaf)
        for node in root.iter()
        if node.tag in {"msub", "msubsup"} and len(node) > 1
        for leaf in node[1].iter("mi")
    }
    after_d = {id(b) for row in rows for a, b in pairwise(row) if _text_of(a) == "d"}
    staggered = {
        id(a) for row in rows for a, b in pairwise(row) if b.tag == "msub" and _no_base(b[0])
    }
    beside = {id(b): c for row in rows for b, c in pairwise(row)}
    for row in rows:
        for i, node in enumerate(row):
            if node.tag not in {"msup", "msubsup"} or len(node) < 2:
                continue
            script = _text_of(node[-1])
            composed = False
            if script in {"-1", "−1"} and _ends_bracket(node[0]):
                inside = [*row[_opening(row, i) : i], *node[0]]
                composed = any(_mo_text(kid) == "∘" for kid in inside)
            if composed or (i + 1 < len(row) and _is_term(node, row[i + 1])):
                node.set(_BEFORE, "index")
            changes = i > 0 and _text_of(_base_of(row[i - 1])) in {"Δ", "∆"}
            amount = _is_capital(node[0]) and _text_of(node[0]) != "T"  # (`\Delta T^\circ C`)
            if changes and script[:1] in _DEGREE_SIGNS and amount:
                node.set(_BEFORE, "standard")  # (`\Delta G^\circ`: no set's interior)
    for node, after in _shells(rows):
        node.set(_BEFORE, "index")
        node[-1].set(_SHELL, "," if after is not None and after.tag == "mn" else " ")
    for node in raised:
        letters = [_text_of(leaf) for leaf in node[-1].iter() if leaf.tag in _TOKENS]
        greek = letters and all(a in GREEK or a in {"i", "j"} for a in letters)
        named = len(letters) == 1 and (id(node) in staggered or _text_of(node) == _text_of(root))
        if greek and (lowered & set(letters) or id(node) in after_d or named):
            node.set(_BEFORE, "index")
    for row in rows:
        lowering = [(i, kid[0]) for i, kid in enumerate(row) if kid.tag in {"msub", "msubsup"}]
        ends = [i for i, base in lowering if _ends_bracket(base)]
        openings = _openings(row) if ends else []
        for i in ends:
            node = row[i]
            counter = _text_of(_base_of(node[1]))
            family = {id(n) for part in [*row[openings[i] : i], node[0]] for n in part.iter()}
            for member in raised:
                if id(member) in family and _text_of(member[-1]) == counter:
                    member.set(_BEFORE, "index")
    steps = [node for node in raised if len(node) == 3 and _text_of(node[2])[:1] == "n"]
    stepped: dict[str, set[str]] = {}
    for node in steps:
        stepped.setdefault(_text_of(node[0]), set()).add(_text_of(node[2])[1:])
    for node in steps:  # the step of a time grid (`U_j^{n+1} = U_j^n`), a sign's own (`S_+^n`)
        near = stepped[_text_of(node[0])] & {"", "+1", "−1", "-1"}
        if len(near) > 1 or _mo_text(node[1]) in _AMOUNT_SIGNS:
            node.set(_BEFORE, "index")
    said: set[str] = set()
    for node in raised:
        subscripted, before = len(node) == 3, node.get(_BEFORE)
        label = _is_label(node[-1], node[0], subscripted=subscripted, before=before)
        if label and _text_of(node[-1])[:1].isalnum():  # (`x^\top` is no index)
            said.add(_text_of(node[-1]))
    # What else a capital carries, a capital letter or a sign, names it (`X^N X^n`, two alleles).
    named = {
        _text_of(node[0])
        for node in raised
        if _is_capital(node[0]) and len(name := _text_of(node[-1])) == 1 and name not in {"T", "H"}
        if name.isupper() or name in _AMOUNT_SIGNS
    }
    counted = [node[0] for node in raised if _text_of(node[-1]).isdigit()]
    series = len(set(map(_text_of, counted))) == 1 and not _named(counted[0])
    series = series and any(_mo_text(sign) == "+" for sign in root.iter("mo"))
    if any(_text_of(node[-1]) == "1" and _is_component(node, beside) for node in raised):
        said.add("1")  # (`v^1 e_1 + v^2 e_2`)
        series = False
    for node in raised:
        if node.get(_BEFORE) == "unit":
            continue
        text = _text_of(node[-1])
        number = text.rstrip("†")  # (`\gamma^{2\dagger}` beside `\gamma^{1\dagger}`)
        numbered = "1" in said and number.isdigit() and not series
        allele = text == "n" and _text_of(node[0]) in named
        if series and number.isdigit():
            node.set(_BEFORE, "power")
        elif ({text, text[:1]} & said and not text[:1].isupper()) or numbered or allele:
            node.set(_BEFORE, "index")
    _agree_on_inverses(raised, beside)


def _is_component(node: ET.Element, beside: Mapping[int, ET.Element]) -> bool:
    """Is the number on a letter lowered on what it multiplies (`v^1 e_1`)?"""
    after = beside.get(id(node))
    lowered = after is not None and after.tag == "msub" and _text_of(after[1])
    return lowered == _text_of(node[-1])


def _agree_on_inverses(raised: list[ET.Element], beside: Mapping[int, ET.Element]) -> None:
    r"""One symbol's inverse is said one way in an expression, before a bracket or not: a power
    where it multiplies a symbol (`\Sigma^{-1} x` beside `\Sigma^{-1}(x + y)`), else as printed,
    which a function's inverse is too."""
    said: dict[str, list[tuple[ET.Element, bool]]] = {}
    for node in raised:
        if _text_of(node[-1]).replace("-", "−") == "−1":
            subscripted, before = len(node) == 3, node.get(_BEFORE)
            label = _is_label(node[-1], node[0], subscripted=subscripted, before=before)
            said.setdefault(_text_of(node[0]), []).append((node, label))
    for nodes in said.values():
        if len({label for _, label in nodes}) > 1:
            factors = [beside.get(id(node)) for node, _ in nodes]
            multiplies = any(kid is not None and kid.tag != "mo" for kid in factors)
            for node, _ in nodes:
                node.set(_BEFORE, "power" if multiplies else "index")


def _mark_transposes(root: ET.Element, rows: list[list[ET.Element]]) -> None:
    r"""Mark each raised T the rest of the expression shows to be a transpose, or none. It is one
    on a bold letter or a bracket that holds one or a table, where the T is set upright, and
    where the same stands beside it, a product a vector makes only with its transpose
    (`(x - \mu)(x - \mu)^T`). Unless T is an amount elsewhere (`\gamma^T V(s_T)`,
    `X^T = (X_1, \dots, X_T)`), it is one on a capital, on a small letter a factor follows
    (`w^T x`), on a bracket with a product or an inverse of a capital in it (`(X\beta)^T`), and
    where another T is one."""
    raised = [
        node
        for node in root.iter()
        if node.tag in {"msup", "msubsup"} and node[-1].tag == "mi" and _text_of(node[-1]) == "T"
        if node[0].tag != "mo" or _ends_bracket(node[0])  # (`\prod_{t=1}^T`: a count)
    ]
    if not raised:
        return
    scripts = {id(node[-1]) for node in raised}
    amount = any(
        id(leaf) not in scripts and _text_of(leaf) == "T" and not leaf.get("mathvariant")
        for leaf in root.iter("mi")
    )
    beside = {
        id(node): (row, i, start)
        for row in rows
        for i, (node, start) in enumerate(zip(row, _openings(row), strict=True))
    }
    sure, open_ = False, []
    for node in raised:
        base, (row, i, start) = node[0], beside.get(id(node), ([node], 0, 0))
        bracket, letter = _ends_bracket(base), _text_of(base)
        roman = node[-1].get("mathvariant") in {"normal", "sans-serif"}
        plain = base.tag == "mi" and not base.get("mathvariant") and not roman
        if not bracket and not _is_transpose(node[-1], base, multiplied=True):
            continue
        lowered = [node[1]] if node.tag == "msubsup" else []  # `x_i x_i^T`
        here = "".join(map(_text_of, [*row[start:i], base, *lowered]))
        doubled = "".join(map(_text_of, row[:start])).endswith(here)
        doubled = doubled or "".join(map(_text_of, row[i + 1 :])).startswith(here)
        after = row[i + 1] if i + 1 < len(row) else None
        factor = after is not None and (after.tag != "mo" or _mo_text(after) in _OPENERS)
        held = [*row[start:i], *([base] if start == i else [])]
        certain = doubled or _holds_an_array(held) or not (bracket or plain)
        if amount and not certain:
            node.set(_BEFORE, "index")
            continue
        likely = _holds_a_product(held) if bracket else letter.isupper() or factor
        proven = certain or likely
        sure = sure or proven
        if proven:
            node.set(_BEFORE, "transpose")
        else:
            open_.append(node)
    for node in open_:
        node.set(_BEFORE, "transpose" if sure else "index")


def _holds_an_array(nodes: list[ET.Element]) -> bool:
    """Does a table or a bold letter stand in it?"""
    return any(
        leaf.tag == "mtable" or (leaf.tag == "mi" and leaf.get("mathvariant") in _BOLD_VARIANTS)
        for node in nodes
        for leaf in node.iter()
    )


def _holds_a_product(nodes: list[ET.Element]) -> bool:
    """Does a product with a capital or a capital's inverse stand in a bracket that adds no plain
    number to it (`X\\beta`, not the growth factor `1 + Rh`)?"""
    inside = [leaf for node in nodes for leaf in node.iter()]
    rows = [nodes, *(list(leaf) for leaf in inside if leaf.tag == "mrow")]
    sums = {"+", "-", "−", *_OPENERS, *_CLOSERS}
    for kids in rows:
        around = zip([None, *kids], kids, [*kids[1:], None], strict=False)
        if any(
            kid.tag == "mn" and all(k is None or _mo_text(k) in sums for k in (before, after))
            for before, kid, after in around
        ):
            return False
    bases = [[k[0] if k.tag in _SCRIPTED and len(k) else k for k in kids] for kids in rows]
    return any(
        leaf.tag == "msup" and _is_capital(leaf[0]) and _text_of(leaf[1]) in {"-1", "−1"}
        for leaf in inside
        if len(leaf) == 2
    ) or any(
        _is_capital(a) and b.tag == "mi" and len(_text_of(b)) == 1
        for kids in bases
        for a, b in pairwise(kids)
    )


def _openings(row: list[ET.Element]) -> list[int]:
    """For each place of the row the index of the opening bracket of the closing one there, or
    its own index, found in one pass."""
    waiting: list[int] = []  # the brackets still open
    out = []
    for i, sign in enumerate(map(_bracket, row)):
        if sign in _OPENERS:
            waiting.append(i)
        out.append(waiting.pop() if sign in _CLOSERS and waiting else i)
    return out


def _opening(row: list[ET.Element], end: int) -> int:
    """The index of the opening bracket of the closing one at `end`, or `end`."""
    depth = 0
    for j in range(end, -1, -1):
        sign = _bracket(row[j])
        depth += (sign in _CLOSERS) - (sign in _OPENERS)
        if depth <= 0:
            return j if depth == 0 else end
    return end


def _agree_on_bars(bars: list[ET.Element]) -> None:
    """One expression says its single bars one way: where a pair is said "vertical bar", so is
    every other (`|x| + |S|`), or a listener takes them for two different signs."""
    printed = (bar.get(_MARK) or (None if bar.get(_BAR_ROLE) else _BAR_AS_PRINTED) for bar in bars)
    if _BAR_AS_PRINTED in printed:
        for bar in bars:
            if bar.get(_BAR_ROLE):
                bar.set(_MARK, _BAR_AS_PRINTED)


def _close_bars(root: ET.Element, continued: frozenset[int]) -> None:
    """A closing bar says where the absolute value ends when something follows it or the bars
    enclose more than one thing; otherwise it says nothing (`|x|`)."""
    for node in root.iter():
        if node.get(_BAR_ROLE) == "close" and not node.get(_MARK):
            ends = node.get(_BAR_COMPOUND) or id(node) in continued
            node.set(_MARK, _ABSOLUTE[_mo_text(node) or ""][1] if ends else " ")


def _speak_children(node: ET.Element) -> list[str]:
    words: list[str] = []
    kids = list(node)
    _mark_row(kids)
    chemistry = speech_chem.is_chem_row(kids)
    lines = speech_chem.line_words(kids, chemistry=chemistry)
    names = _listed_names(kids)
    scheme = cache(lambda: _scheme_names(kids))
    dotted = cache(lambda: speech_chem.has_dotted_symbol(kids))
    i = 0
    while i < len(kids):
        if i == len(kids) - 1 and _ends_a_proof(kids):
            words += [",", "end of proof"]
            break
        found = _blank_at(kids, i) or _fenced_table(kids, i) or _nuclide(kids, i)
        found = found or _degrees(kids, i)
        if found is None:
            found = _measured_unit(kids, i, scheme) or _bare_unit(kids, i)
            if found:
                _note_units(kids[i : i + found[1]], " ".join(found[0]))
        if (
            found is None
            and chemistry
            and i + 1 < len(kids)
            and _measured_unit(kids, i + 1, scheme)
        ):
            found = _speak(kids[i]), 1  # the number of a measurement is not a coefficient
        if found is None and i in lines:
            found = [lines[i]], 1
        elif found is None and chemistry:
            found = speech_chem.read_at(kids, i, _speak, dotted)
        elif found is None:
            found = speech_chem.capital_run_words(kids, i)
        said, count = found or (_speak(kids[i]), 1)
        if i > 0 and _mixed_number(kids[i - 1], kids[i]):
            words.append("and")
        if said == ["dot"] and words and words[-1].endswith("dot"):
            words.append(",")  # `\\dot{r} \\cdot v`: a dot above, then the product's
        if i > 0 and _dotted(kids[i - 1]) and (_vector_like(kids[i]) or _under_a_hat(kids[i])):
            words.append("times")  # `\\dot{x}\\hat{\\imath}` is no dot product
        words += said
        i += count
        apart = i < len(kids) and (kids[i - 1].get(SPACED) == WIDE or i in names)
        if apart and _pause_between(kids, i):
            words.append(",")
    return words


def _dotted(node: ET.Element) -> bool:
    return node.tag == "mover" and _text_of(node[-1]) in {"˙", "̇"}


def _listed_names(kids: list[ET.Element]) -> set[int]:
    r"""The places after the spaces that part a list of names, one of them spelled by its letters
    (`\mathit{vg}\ b\ \mathit{pr}`, three genes). Said without a pause they are one run of
    letters."""
    names = [kid[0] if kid.tag in _SCRIPTS and len(kid) else kid for kid in kids]
    listed: set[int] = set()
    start = 0
    for end in range(1, len(kids) + 1):
        together = end < len(kids) and kids[end - 1].get(SPACED)
        if together and names[end - 1].tag == names[end].tag == "mi":
            continue
        if end - start > 1 and any(
            name.get("mathvariant") == "italic"
            and len(_text_of(name)) > 1
            and not _is_known_word(name, _text_of(name))
            for name in names[start:end]
        ):
            listed.update(range(start + 1, end))
        start = end
    return listed


def _ends_a_proof(kids: list[ET.Element]) -> bool:
    r"""Is the last sign the box that ends a proof (`= \Theta(n \log n).\ \square`)? It stands
    apart from a finished formula: after a space or a full stop, and not after a sign that
    wants an operand (`a + \square`, a blank)."""
    if len(kids) < 2 or len(kids[-1]) or _text_of(kids[-1]) not in _PROOF_BOXES:
        return False
    before = kids[-2]
    ended = _text_of(before).strip() in {".", ","}
    return ended or (bool(before.get(SPACED)) and _bar_operand(before))


def _pause_between(kids: list[ET.Element], i: int) -> bool:
    r"""Is the wide space before kids[i] a pause (`A \quad B`)? Not beside a sign that is one,
    nor before the modulus of a congruence (`1 \pmod 2`)."""
    pauses = {",", ";", ":", "."}
    if any(_text_of(kid) == "mod" for kid in kids[i + 1 : i + 2]):
        return False
    return _mo_text(kids[i - 1]) not in pauses and _mo_text(kids[i]) not in pauses


_HANDLERS: dict[str, Callable[[ET.Element], list[str]]] = {
    "mi": _speak_mi,
    "mo": _speak_mo,
    "mn": _speak_mn,
    "mtext": _speak_mtext,
    "ms": _speak_mtext,
    "mfrac": _speak_fraction,
    "msub": _speak_msub,
    "msup": _speak_msup,
    "msubsup": _speak_msubsup,
    "munder": _speak_munder,
    "mover": _speak_mover,
    "munderover": _speak_munderover,
    "msqrt": _speak_msqrt,
    "mroot": _speak_mroot,
    "menclose": _speak_menclose,
    "mtable": _speak_mtable,
    "mmultiscripts": _speak_multiscripts,
}


def _speak(node: ET.Element) -> list[str]:
    return _HANDLERS.get(node.tag, _speak_children)(node)


_SPACE_BEFORE_PUNCT = re.compile(r"\s+([;:,])")
_REPEATED_PAUSE = re.compile(r",(?:\s*,)+")


def _restore_upright_symbols(root: ET.Element) -> None:
    """A formula or reaction that carries `intent` has its element symbols as plain `mi` (the
    shape Speech Rule Engine reads without "normal", `pipeline.chem_mathml`); the chemistry
    reading tells a symbol from an italic variable by its upright style, so put it back."""
    if root.get("intent") not in ALLOWED_INTENTS:
        return
    for node in root.iter():
        if node.tag.rsplit("}", 1)[-1] != "mi":
            continue
        text = node.text or ""
        if len(node) == 0 and node.get("mathvariant") is None and (text in ELEMENTS or text == "e"):
            node.set("mathvariant", "normal")


_OPERATOR_GLYPHS = frozenset("|‖∣∥⟂⟨⟩±∓:…•")


def _retag_operator_glyphs(root: ET.Element) -> None:
    r"""The converter writes `\vert`, `\Vert`, `\pm` and `\langle` as `mi` and `|`, `\|` as `mo`
    (gold LaTeX is converted without `mathml_shape`). One print is one reading: they are
    operators in the speech whichever way they arrive."""
    for node in root.iter():
        local = node.tag.rsplit("}", 1)[-1]
        if local == "mi" and len(node) == 0 and (node.text or "") in _OPERATOR_GLYPHS:
            node.tag = node.tag[: -len("mi")] + "mo"


def course_readings(applied: Iterable[Any] | None) -> dict[str, str]:
    """The course's words for its styled letters ("vector" for a bold d), from the symbols a
    stored result says the conversion was handed (`DocumentResult.notation_applied`): what
    `mathml_to_speech(readings=...)` needs to say a stored equation as it was first said."""
    from readablestem.pipeline import notation_memory

    return notation_memory.readings(applied or ())


def reading_for(equation: EquationFix, readings: Mapping[str, str] | None = None) -> str:
    """The reading of a stored equation as the rules in force say it. A reading made by older
    rules (`EquationFix.speech_version`) is made again from its MathML, at no model cost, so
    the page, the EPUB and Word file, Listen and the review screen say the same words; one a
    person wrote (a negative version) and one the rules cannot read stay as they are."""
    version = equation.speech_version
    if version < 0 or version >= SPEECH_VERSION or not equation.mathml.strip():
        return equation.speech
    try:
        said = mathml_to_speech(equation.mathml, readings=readings)
    except Exception:
        # Not only `SpeechError`: this runs on stored documents each time one is shown, and a
        # fault in the rules on one equation must leave the page with the reading it has.
        return equation.speech
    return said or equation.speech


def refresh_readings(result: Any) -> None:
    """Make every stored reading in a `DocumentResult` that older rules wrote again, in place
    (`reading_for`, with the course's words from the result). A file is written again from a
    stored result through this, so the page, and the EPUB and Word file made from it, say what
    the rules in force say. A reading already current, and one a person wrote, is not touched."""
    readings = course_readings(result.notation_applied)
    for fix in result.fixes:
        equation = fix.equation
        if equation is None or not 0 <= equation.speech_version < SPEECH_VERSION:
            continue
        equation.speech = reading_for(equation, readings)
        equation.speech_version = SPEECH_VERSION


def mathml_to_speech(mathml: str, *, readings: Mapping[str, str] | None = None) -> str:
    """Plain-English reading of presentation MathML. Raises SpeechError on unreadable input.

    `readings` (notation key -> word, from the course notation) reads a styled letter by
    its meaning: {"\U0001d41d": "vector"} makes a bold d "vector d" instead of "bold d"."""
    return _printed_signs(_say(_parse(mathml), readings))


def _printed_signs(text: str) -> str:
    """The underscore of a name (`FIND_SET`), said: speech is words, and a reading that holds
    one is taken for LaTeX (`listening.speakable`)."""
    return " ".join(text.replace("_", " underscore ").split()) if "_" in text else text


def spoken_hints(root: ET.Element) -> dict[int, dict[str, str]]:
    """What the reading of `root`, a `math` tree, takes some of its elements for, as the MathML 4
    attributes that tell a screen reader the same (`core.mathml_intent`), by the `id` of the
    element: a unit of a measurement (`_measured_unit`: the `g` of `4.7\\,\\mathrm{g}`, the `m` and
    `s` of `9.81\\,\\mathrm{m\\,s^{-2}}`), a value with its uncertainty (`_uncertainty_words`), the
    sun (`_mark_suns`). The page writes them, so a screen reader and Listen agree. None in a
    chemical formula or equation, and none when the reading fails: the page keeps what it has."""
    if root.get("intent") in ALLOWED_INTENTS or not _may_hint(root):
        return {}
    nodes = [node for node in root.iter() if _local_name(node) in _HINTED]
    if not nodes:
        return {}
    marked = copy.deepcopy(root)
    for index, node in enumerate(n for n in marked.iter() if _local_name(n) in _HINTED):
        node.set(SOURCE, str(index))
    found: dict[int, str] = {}
    hints = _HINTS.set(found)
    try:
        _say(_prepare(marked), None)
    except Exception:  # a fault in a rule leaves the page as it was
        return {}
    finally:
        _HINTS.reset(hints)
    out: dict[int, dict[str, str]] = {}
    for index, intent in found.items():
        out.setdefault(id(nodes[index]), {})["intent"] = intent
        if intent == UNCERTAINTY_INTENT:  # its parts, by the names the value calls them
            for part, arg in zip(nodes[index], UNCERTAINTY_ARGS, strict=True):
                out.setdefault(id(part), {})["arg"] = arg
    return out


def _local_name(node: ET.Element) -> str:
    return node.tag.rsplit("}", 1)[-1]


_HINTED = frozenset({"mi", "mtext", "mo", "msubsup"})
# The hints of the reading in progress (`spoken_hints`), by `SOURCE`; None when no one is asking.
_HINTS: ContextVar[dict[int, str] | None] = ContextVar("speech_hints", default=None)


# What the normal form joins to a letter or sets upright (`\\mu\\text{m}`, `\\Omega`), and the sun.
_HINT_SIGNS = frozenset("\u00b5\u03bc\u03a9\u2126\u00b0") | _SUN_SIGNS


def _may_hint(root: ET.Element) -> bool:
    """Can the reading of `root`, a `math` tree in the normal form, take anything in it for what
    `_hint` notes? Most equations hold no unit, sun or uncertainty, and a page is drawn without
    reading those. It may say yes for nothing, never no for something: a rule that gives a token
    on the page another text, or notes something new, is a case here too.

    A unit is a token that names one by itself (`_note_units`), and a single letter is one only
    when upright (`_unit_string`). The reading changes no more of such a token than its spaces,
    its last punctuation and letters that are not ASCII."""
    for node in root.iter():
        name = _local_name(node)
        if name == "msubsup" and "+" in _text_of(node):
            return True
        if name == "msubsup" or name not in _HINTED:
            if node.get("mathvariant") is not None:
                return True  # a style that the letters inside may take
            continue
        text = _text_of(node)
        if len(node) or not _HINT_SIGNS.isdisjoint(text):
            return True
        elif name == "mi" and len(text) == 1 and node.get("mathvariant") is None:
            continue  # a variable
        elif any(map(str.isalpha, text)) and (
            not text.isascii() or unit_words(text.strip(".,; "), "1") is not None
        ):
            return True
    return False


def _hint(node: ET.Element, intent: str) -> None:
    """Note what the reading took `node` for. What is noted here has a case in `_may_hint`."""
    found, source = _HINTS.get(), node.get(SOURCE) or ""
    if found is not None and source.isdigit():
        found[int(source)] = intent


def _note_units(nodes: Iterable[ET.Element], said: str) -> None:
    """Note the tokens of `nodes` whose unit name the reading `said`: in "0.12 moles K" (moles of
    potassium) the `mol`, not the `K`, which MathCAT would then call kelvins."""
    if _HINTS.get() is None:
        return
    heard = said.lower()
    for node in nodes:
        for token in node.iter():
            name = unit_words(_text_of(token), "1") if token.tag in {"mi", "mtext"} else None
            if name and name.lower() in heard:
                _hint(token, UNIT_INTENT)


def _say(root: ET.Element, readings: Mapping[str, str] | None) -> str:
    _drop_trailing_punctuation(root)
    _mark_rows(root)
    plain, continued = _mark_followed(root)
    _close_bars(root, continued)
    token = _READINGS.set(readings or None)
    followed = _FOLLOWED.set(plain)
    after_any = _CONTINUED.set(continued)
    preceded = _PRECEDED.set(_mark_preceded(root))
    try:
        words = _speak(root)
    finally:
        _PRECEDED.reset(preceded)
        _CONTINUED.reset(after_any)
        _FOLLOWED.reset(followed)
        _READINGS.reset(token)
    text = _SPACE_BEFORE_PUNCT.sub(r"\1", " ".join(" ".join(words).split()))
    return _REPEATED_PAUSE.sub(",", text)  # one pause, not two

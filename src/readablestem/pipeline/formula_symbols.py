# ruff: noqa: RUF001
# (look-alike signs, bars and brackets are what this module unifies)
r"""A formula as a stream of symbols: are the same symbols there, in the same reading order?

`pipeline.math_canonical` compares two readings of a formula by it when their normalised trees
(`pipeline.formula_tree`) differ only in how the markup is cut. It starts from the same lenient
tree and forgives, on top:

1. **Token packing.** Every token is split into atoms: a number (`3.5`, `1,000`), a letter, or
   one other character, so `-5` is two atoms and a word is its letters. A decimal point that is
   a token of its own between two numbers joins them.
2. **Look-alike characters.** Dashes and the minus sign, the micro sign and mu, primes, degree
   signs, dots, slashes, bars and brackets, and the slanted forms of a few signs are one atom
   each. Bold, double-struck and other `mathvariant` styles stay: they change the meaning.
3. **Tables are flattened.** The stream of every non-empty cell, row by row. The price: a 2x3
   matrix and a 3x2 matrix with the same entries in row-major order are equal here.
4. **A script is a marker, not a container.** `base _ sub ^ sup` is written in reading order
   whether the script hangs on one symbol or on a bracketed group that ends in that symbol. A
   slot holding more than one atom is a group (`<g>...</g>`), so `x^{ab}` and `x^a b` differ.
   Limits under and over an operator are scripts, and a degree sign or primes written as a
   superscript are the characters written inline.
5. **A fraction with no bar is a stack**, as a one-column table between brackets is.
6. **An upright element symbol is an `mtext` one** (docs/chemistry.md, "MathML shape"); an
   upright `d` stays different from a plain one.
"""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET

from readablestem.pipeline.formula_tree import latex_to_mathml, normalize
from readablestem.pipeline.speech_nuclides import ELEMENTS

_ATOM = re.compile(
    r"(?:\d{1,3}(?:,\d{3})+(?:\.\d+)?)"  # 1,000 or 1,000.5
    r"|(?:\d+(?:\.\d+)?)"  # 36, 9.81
    r"|(?:\.\d+)"  # .5
    r"|(?:[^\W\d_])"  # one letter (Latin, Greek, ...): a word is its letters
    r"|\S"  # any other single character
)
_NUMBER = re.compile(r"\d+(?:\.\d+)?|\.\d+")

# Look-alike characters, mapped to one representative.
_MINUS = "−"
_MAP: dict[str, str] = {
    # dashes and minus signs
    **dict.fromkeys(
        "-‐‑‒–—―﹘﹣－➖", _MINUS
    ),  # hyphen..horizontal bar, small hyphen-minus, fullwidth hyphen-minus
    # micro sign -> Greek small letter mu
    "µ": "μ",
    # primes: apostrophes, right single quote, modifier prime, acute accent
    **dict.fromkeys("'’ʹ´ʹ", "′"),
    # degrees: degree sign, ring operator, ring above, masculine ordinal
    **dict.fromkeys("°∘˚º", "°"),
    # middle dots
    **dict.fromkeys("·⋅∙‧", "⋅"),
    # division slash, fraction slash
    "∕": "/",
    "⁄": "/",
    # asterisk operator
    "*": "∗",
    "∗": "∗",
    # relation glyph variants
    "⩽": "≤",
    "⩾": "≥",
    "∶": ":",
    "⟶": "→",
    "⟵": "←",
    # ellipses
    "⋯": "…",
    # Greek letter glyph variants (\epsilon/\varepsilon, \phi/\varphi, \theta/\vartheta)
    "ϵ": "ε",
    "ϕ": "φ",
    "ϑ": "θ",
    # fullwidth forms of the signs maths uses
    "＋": "+",
    "＝": "=",
    "（": "(",
    "）": ")",
    "，": ",",
}
_PRIMES = {"′"}
_MULTI_PRIME = {"″": 2, "‴": 3, "⁗": 4}
_DEGREE = "°"
_DECIMAL_POINT = "."

GROUP_OPEN = "<g>"
GROUP_CLOSE = "</g>"
_MARKERS = {GROUP_OPEN, GROUP_CLOSE}

# Bars, brackets and angle brackets that are one symbol written with several code points.
_EXTRA_MAP: dict[str, str] = {
    **dict.fromkeys("∣❘｜", "|"),
    **dict.fromkeys("∥‖", "‖"),
    **dict.fromkeys("〈〈", "⟨"),
    **dict.fromkeys("〉〉", "⟩"),
}

# Elements that put a symbol above, below or beside a base.
_SUB = {"msub", "munder"}
_SUP = {"msup", "mover"}
_SUBSUP = {"msubsup", "munderover"}
_SCRIPT_TAGS = _SUB | _SUP | _SUBSUP


def _split_text(text: str) -> list[str]:
    """Split one token's text into atoms (module docstring, step 2) and unify look-alikes."""
    text = text.replace("...", "…")
    out: list[str] = []
    for match in _ATOM.finditer(text):
        atom = match.group()
        if atom in _MULTI_PRIME:
            out.extend(["′"] * _MULTI_PRIME[atom])
        else:
            out.append(_MAP.get(atom, atom))
    return out


def _is_word(atom: str) -> bool:
    return any(ch.isalnum() for ch in atom)


def _leaf(elem: ET.Element) -> list[str]:
    """Atoms of one token leaf; letters and digits carry the leaf's `mathvariant`."""
    variant = elem.get("mathvariant")
    atoms = _split_text(elem.text or "")
    if variant:
        return [f"{variant}:{a}" if _is_word(a) else a for a in atoms]
    return atoms


def _upright_symbol(atom: str) -> str:
    """`normal:H` -> `H` for an element symbol. An `mtext` is upright by nature and carries no
    style atom, a single-letter `mi` set upright does; both are the same upright symbol (what
    `pipeline.chem_mathml` writes beside other maths, where it keeps `mathvariant="normal"` to
    tell a symbol from an italic variable). Only element symbols and the electron `e`: an upright
    `d` stays one."""
    head, sep, tail = atom.partition(":")
    return tail if sep and head == "normal" and (tail in ELEMENTS or tail == "e") else atom


def _atoms(elem: ET.Element) -> list[str]:
    return [_EXTRA_MAP.get(a, a) for a in map(_upright_symbol, _leaf(elem))]


def _plain(stream: list[str]) -> list[str]:
    """The atoms of a stream, without group markers."""
    return [a for a in stream if a not in _MARKERS]


def _slot(elem: ET.Element) -> list[str]:
    """The stream of an element that fills a slot: a group when it holds several atoms."""
    return _grouped(_walk(elem))


def _grouped(stream: list[str]) -> list[str]:
    """`stream`, as a group when it holds several atoms."""
    return [GROUP_OPEN, *stream, GROUP_CLOSE] if len(_plain(stream)) > 1 else stream


def _walk(elem: ET.Element) -> list[str]:
    tag = elem.tag
    if tag in {"tok", "mo"}:
        return _atoms(elem)
    children = list(elem)
    if tag == "mtable":
        out: list[str] = []
        for row in children:
            cells = list(row) if row.tag == "mtr" else [row]
            for cell in cells:
                out += _walk(cell)
        return out
    if tag == "mmultiscripts" and children:
        return _multiscripts(children)
    if tag in _SCRIPT_TAGS and len(children) in (2, 3):
        base, script = _walk(children[0]), _walk(children[1])
        if tag in _SUP and len(children) == 2:
            bare = _plain(script)
            if bare and all(a == _DEGREE or a in _PRIMES for a in bare):
                return [*base, *bare]  # 90^\circ is 90°, f^\prime is f′
        out = list(base)
        if tag in _SUB:
            out += ["_", *_grouped(script)]
        elif tag in _SUP:
            out += ["^", *_grouped(script)]
        else:
            out += ["_", *_grouped(script), "^", *_slot(children[2])]
        return out
    if tag == "mfrac" and len(children) == 2 and _no_bar(elem):
        # A binomial coefficient (`\binom`, a fraction with no bar) is two entries one over the
        # other: the same symbols as a one-column table between brackets.
        return [a for child in children for a in _walk(child)]
    if tag == "mfrac" and len(children) == 2:
        return ["<frac>", *_slot(children[0]), "|", *_slot(children[1]), "</frac>"]
    if tag == "msqrt":
        return ["<sqrt>", *[a for c in children for a in _walk(c)], "</sqrt>"]
    if tag == "mroot" and len(children) == 2:
        return ["<root>", *_slot(children[0]), "|", *_slot(children[1]), "</root>"]
    out = []
    for child in children:
        out += _walk(child)
    return out


def _multiscripts(children: list[ET.Element]) -> list[str]:
    """`mmultiscripts` (what a screen reader's chemistry rules want for a nuclide, `pipeline.
    chem_mathml`) in the stream the answer key's shape gives: the prefix scripts first (`_`
    below, `^` above), then the base, then its own scripts. An empty (`none`) script adds
    nothing."""
    base, rest = children[0], children[1:]
    names = [c.tag for c in rest]
    split = names.index("mprescripts") if "mprescripts" in names else len(rest)
    post, pre = rest[:split], rest[split + 1 :]

    def scripts(items: list[ET.Element]) -> list[str]:
        out: list[str] = []
        for sub, sup in zip(items[0::2], items[1::2], strict=False):
            if sub.tag != "none":
                out += ["_", *_slot(sub)]
            if sup.tag != "none":
                out += ["^", *_slot(sup)]
        return out

    return [*scripts(pre), *_walk(base), *scripts(post)]


def _no_bar(frac: ET.Element) -> bool:
    """A fraction drawn with no bar (`linethickness` zero)."""
    value = (frac.get("linethickness") or "").strip().lower()
    match = re.fullmatch(r"([0-9.]+)\s*[a-z%]*", value)
    return bool(match) and float(match.group(1) or 1) == 0.0


def _join_decimals(stream: list[str]) -> list[str]:
    """`3`, `.`, `5` -> `3.5` when the point stands alone between two plain numbers."""
    out: list[str] = []
    i = 0
    while i < len(stream):
        atom = stream[i]
        if (
            atom == _DECIMAL_POINT
            and out
            and i + 1 < len(stream)
            and _NUMBER.fullmatch(out[-1])
            and "." not in out[-1]
            and re.fullmatch(r"\d+", stream[i + 1])
        ):
            out[-1] = f"{out[-1]}.{stream[i + 1]}"
            i += 2
            continue
        out.append(atom)
        i += 1
    return out


def symbols_of(source: str | ET.Element) -> list[str]:
    """The comparable symbol stream of a MathML tree (module docstring)."""
    root = normalize(source, lenient=True)
    return _join_decimals(_walk(root))


def symbols_of_latex(latex: str) -> list[str]:
    return symbols_of(latex_to_mathml(latex))

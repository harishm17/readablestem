"""Unicode mathematical alphanumerics: one place for "bold d" <-> U+1D41D.

PDF text layers, Chromium-printed MathML and latex2mathml all express letter style
(bold vectors, double-struck sets, script letters) as code points in the U+1D400 block
rather than as font attributes. The layout step writes bold letters of an equation's text
layer the same way, so the equation step can compare letter *styles* between the PDF and
the model's transcription, not just the letters (a bold vector read as a plain scalar is
the most common transcription error on the OpenStax gold set).
"""

from __future__ import annotations

import functools
import re
import unicodedata

from latex2mathml.symbols_parser import SYMBOLS_FILE

# MathML mathvariant -> the words Unicode uses after "MATHEMATICAL ".
VARIANT_NAMES = {
    "bold": "BOLD",
    "italic": "ITALIC",
    "bold-italic": "BOLD ITALIC",
    "double-struck": "DOUBLE-STRUCK",
    "script": "SCRIPT",
    "bold-script": "BOLD SCRIPT",
    "fraktur": "FRAKTUR",
    "bold-fraktur": "BOLD FRAKTUR",
    "sans-serif": "SANS-SERIF",
    "bold-sans-serif": "SANS-SERIF BOLD",
    "sans-serif-italic": "SANS-SERIF ITALIC",
    "sans-serif-bold-italic": "SANS-SERIF BOLD ITALIC",
    "monospace": "MONOSPACE",
}
# Longest names first, so "BOLD ITALIC" is not read as "BOLD".
_NAME_TO_VARIANT = sorted(
    ((name, variant) for variant, name in VARIANT_NAMES.items()), key=lambda p: -len(p[0])
)
_DIGITS = ["ZERO", "ONE", "TWO", "THREE", "FOUR", "FIVE", "SIX", "SEVEN", "EIGHT", "NINE"]
_PLAIN_PREFIXES = {
    "LATIN CAPITAL LETTER ": "CAPITAL ",
    "LATIN SMALL LETTER ": "SMALL ",
    "GREEK CAPITAL LETTER ": "CAPITAL ",
    "GREEK SMALL LETTER ": "SMALL ",
}

# Style groups for comparing a text layer with a transcription. Italic is the default
# style of single-letter identifiers, so it counts as plain; every bold flavour is "bold".
STYLE_GROUPS = {
    "bold": "bold",
    "bold-italic": "bold",
    "bold-sans-serif": "bold",
    "sans-serif-bold-italic": "bold",
    "bold-script": "bold",
    "bold-fraktur": "bold",
    "double-struck": "double-struck",
    "script": "script",
    "fraktur": "fraktur",
    "sans-serif": "sans-serif",
    "sans-serif-italic": "sans-serif",
    "monospace": "monospace",
}


# The "holes" in the U+1D400 block: these styled letters were encoded earlier, in
# Letterlike Symbols, and the block leaves their slots empty.
_HOLES: dict[tuple[str, str], str] = {
    ("italic", "h"): "ℎ",  # PLANCK CONSTANT
    **{("script", c): u for c, u in zip("BEFHILMR", "ℬℰℱℋℐℒℳℛ", strict=True)},
    **{("script", c): u for c, u in zip("ego", "ℯℊℴ", strict=True)},
    **{("fraktur", c): u for c, u in zip("CHIRZ", "ℭℌℑℜℨ", strict=True)},
    **{("double-struck", c): u for c, u in zip("CHNPQRZ", "ℂℍℕℙℚℝℤ", strict=True)},
}  # fmt: skip
_HOLE_VARIANT = {u: (variant, c) for (variant, c), u in _HOLES.items()}


def styled_char(ch: str, variant: str) -> str:
    """`ch` in the given mathvariant, or `ch` unchanged when Unicode has no such letter
    (e.g. italic small h is U+210E, outside the block) or `ch` is not a Latin/Greek
    letter or ASCII digit."""
    prefix = VARIANT_NAMES.get(variant)
    if prefix is None:
        return ch
    if ch.isascii() and ch.isdigit():
        name = f"MATHEMATICAL {prefix} DIGIT {_DIGITS[int(ch)]}"
    else:
        base = unicodedata.name(ch, "")
        rest = next(
            (short + base.removeprefix(long) for long, short in _PLAIN_PREFIXES.items()
             if base.startswith(long)),
            None,
        )  # fmt: skip
        if rest is None:
            return ch
        name = f"MATHEMATICAL {prefix} {rest}"
    try:
        return unicodedata.lookup(name)
    except KeyError:
        return _HOLES.get((variant, ch), ch)


def char_variant(ch: str) -> str | None:
    """The mathvariant a styled code point carries (U+1D41D -> "bold"), else None."""
    if ch in _HOLE_VARIANT:
        return _HOLE_VARIANT[ch][0]
    name = unicodedata.name(ch, "")
    if not name.startswith("MATHEMATICAL "):
        return None
    rest = name.removeprefix("MATHEMATICAL ")
    for words, variant in _NAME_TO_VARIANT:
        if rest.startswith(words + " "):
            return variant
    return None


def base_char(ch: str) -> str:
    """U+1D41D -> "d"; anything else unchanged (NFKC of a single character)."""
    if ch in _HOLE_VARIANT:
        return _HOLE_VARIANT[ch][1]
    return unicodedata.normalize("NFKC", ch) if char_variant(ch) else ch


# Accents. The characters a PDF's text layer gives an accent as (the spacing mark, or the
# combining mark after NFD), by the kind of accent.
ACCENT_CHARS: dict[str, str] = {
    **dict.fromkeys("ˆ̂", "hat"),
    **dict.fromkeys("˜̃", "tilde"),
    **dict.fromkeys("¯̄̅‾ˉ", "bar"),
    **dict.fromkeys("⃗⃑", "vector"),
    **dict.fromkeys("˙̇", "dot"),
    **dict.fromkeys("¨̈", "double dot"),
    **dict.fromkeys("˘̆", "breve"),
    **dict.fromkeys("ˇ̌", "check"),
    **dict.fromkeys("´́", "acute"),
    "̀": "grave",
}
# The over-script of a MathML accent (`mover`), by the kind of accent it is.
OVER_ACCENT: dict[str, str] = {
    **dict.fromkeys("^ˆ̂", "hat"),
    **dict.fromkeys("~˜̃", "tilde"),
    **dict.fromkeys("¯‾̄̅", "bar"),
    **dict.fromkeys("→⃗⟶", "vector"),
    **dict.fromkeys("˙̇", "dot"),
    **dict.fromkeys("¨̈", "double dot"),
    "˘": "breve",
    "ˇ": "check",
    "´": "acute",
    "`": "grave",
}


# A name written as an operator token: a run of two or more letters (then letters, digits and
# hyphens) that starts with letters (`Cov`, `det`, `max`, `SHA-256`). `\operatorname` and the
# function commands that take limits (`\det`, `\max`, `\Pr`) are written `<mo>`; the normal form
# writes the name as one `<mi>` (`pipeline/mathml_shape`), and so does the scorers' normaliser
# (`eval/equations`), so a name compares equal whichever the key has. One letter is never a name
# (`<mo>d</mo>`, `<mo>T</mo>`, `<mo>x</mo>` between numbers are operators or symbols and keep
# their token). A word that joins two things stays an operator: what latex2mathml writes as `<mo>`
# for `\bmod` and LaTeXML for `\bmod`, `\pmod`, `\mathbin{\mathrm{and}}` and
# `\mathrel{\mathrm{iff}}` (`mod`, `and`, `iff`), and the connectives a reading may write the same
# way. This is the one list.
_NAME_TEXT = re.compile(r"[A-Za-z]{2}[A-Za-z0-9]*(?:-[A-Za-z0-9]+)*")
WORD_OPERATORS = frozenset(
    {"mod", "and", "or", "xor", "not", "if", "iff", "in", "choose", "otherwise"}
)


# The function application MathML puts after a function name that is applied to an argument
# (`<mi>max</mi><mo>&#x2061;</mo><mo>(</mo>`). The normal form (`pipeline/mathml_shape`) writes
# it after every name the markup made an operator (`\min`, `\max`, `\operatorname{..}`), so a
# reader of the MathML, the speech included, can tell `2\min(a,b)` from `5\,\mathrm{min}`.
FUNCTION_APPLICATION = "⁡"

# Signs a table cell can start with to continue an equation (`& = b`): such a table is the rows
# of one equation, not a matrix.
RELATIONS = frozenset({"=", "<", ">", "≤", "≥", "≠", "≈", "≃", "≅", "≡", "∝", "→", "⇒", "⇔", "∼"})


def is_name_text(text: str) -> bool:
    """Is the text of an `<mo>` a name (see above)?"""
    return text not in WORD_OPERATORS and _NAME_TEXT.fullmatch(text) is not None


_WIDTH = re.compile(r"-?\d*\.?\d+")


def is_positive_width(width: str | None) -> bool:
    """Is the `width` of an `mspace` a positive space (`\\,`, `\\quad`)? A negative one pulls
    two tokens together, and none is no space."""
    value = (width or "").strip()
    match = _WIDTH.match(value)
    return bool(match) and not value.startswith("-") and float(match.group()) > 0


@functools.lru_cache(maxsize=1)
def _relation_chars() -> frozenset[str]:
    """The characters Unicode's math class calls a relation (`R`: `=`, `<`, `∈`, `≤`, `→`,
    `⟹`), read from the table latex2mathml ships (field 5 of each record; the first record of a
    character is its class)."""
    classes: dict[str, str] = {}
    with open(SYMBOLS_FILE, encoding="utf-8") as table:
        for line in table:
            fields = [field.strip() for field in line.split("^")]
            if line.startswith("#") or len(fields) < 5 or len(fields[1]) != 1:
                continue
            classes.setdefault(fields[1], fields[4])
    return frozenset(char for char, kind in classes.items() if kind == "R")


def is_relation(text: str) -> bool:
    """Does the text of an `<mo>` hold a relation sign (`=`, `<`, `≤`, `∈`, `:=`)? Judged by
    the operator's class in Unicode's math table, never from a list of signs written here."""
    return any(char in _relation_chars() for char in text)

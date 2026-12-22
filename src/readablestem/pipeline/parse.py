"""`equation_score`: the cheap, explainable "does this text look like maths" score, and the maths
fonts and character sets it is made of. `pipeline.layout` reads them."""

from __future__ import annotations

import re

# Font families used only for maths: TeX (CM*, AMS MSAM/MSBM, txfonts/pxfonts, rsfs,
# euler), OpenType maths fonts (Cambria Math, Latin Modern Math, STIX Two Math, Noto Sans
# Math: all contain "Math"), Word/MathType (MT Extra, Euclid), MathTime Pro 2 (MT2MIT, MT2SYT,
# MT2EXA, ...: "MT2" and three or four letters) and Symbol.
MATH_FONT = re.compile(
    r"(CMMI|CMSY|CMEX|CMBSY|MSAM|MSBM|Math|Symbol|STIX|MTExtra|MT Extra|Euclid|"
    r"rsfs|eufm|eurm|txmi|pxmi|txsy|pxsy|txex|pxex|MTMI|MTSY|esint|MT2[A-Z]{3,4}\b)",
    re.I,
)
RELATIONS = set("=<>\u2264\u2265\u2260\u2248\u2261\u221d\u2192")  # <= >= != ~= == prop ->
MATH_CHARS = set("+-*/^_()[]{}|=<>") | set(
    # minus, times, divide, plus-minus, minus-plus, sum, prod, integral, sqrt, partial,
    # nabla, infinity
    "\u2212\u00d7\u00f7\u00b1\u2213\u2211\u220f\u222b\u221a\u2202\u2207\u221e"
    "\u2264\u2265\u2260\u2248\u2261\u221d\u2192\u22c5\u00b7"
)
GREEK = re.compile("[\u0391-\u03a9\u03b1-\u03c9]")
EQUATION_THRESHOLD = 0.5


def is_math_alphanumeric(char: str) -> bool:
    """Unicode "Mathematical Alphanumeric Symbols" (U+1D400-U+1D7FF), e.g. italic \U0001d463.

    Browsers printing MathML and Word's equation editor emit these for variables, so a
    character in this block is maths whatever font it is in.
    """
    return len(char) == 1 and 0x1D400 <= ord(char) <= 0x1D7FF


def equation_score(text: str, fonts: list[str], has_superscript: bool) -> tuple[float, list[str]]:
    """Cheap, explainable 'does this line look like maths' score in [0, 1+]."""
    score = 0.0
    reasons: list[str] = []
    chars = [c for c in text if not c.isspace()]
    if not chars:
        return 0.0, reasons
    if any(MATH_FONT.search(f) for f in fonts):
        score += 0.5
        reasons.append("math font")
    if any(c in RELATIONS for c in chars):
        score += 0.4
        reasons.append("relation symbol")
    math_ratio = sum(
        c in MATH_CHARS or bool(GREEK.match(c)) or is_math_alphanumeric(c) for c in chars
    ) / len(chars)
    if math_ratio >= 0.2:
        score += 0.3
        reasons.append(f"math chars {math_ratio:.0%}")
    tokens = text.split()
    if tokens and sum(len(t) <= 2 for t in tokens) / len(tokens) >= 0.6:
        score += 0.2
        reasons.append("short symbol-like tokens")
    if has_superscript:
        score += 0.1
        reasons.append("superscript")
    if sum(len(t) >= 4 and t.isalpha() for t in tokens) >= 6:
        score -= 0.5
        reasons.append("prose penalty")
    return round(score, 3), reasons

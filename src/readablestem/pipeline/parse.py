"""`equation_score`: the cheap, explainable "does this text look like maths" score, and the maths
fonts and character sets it is made of. `pipeline.pdf_pages` reads them."""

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
GREEK = re.compile("[\u0391-\u03a9\u03b1-\u03c9]")


def is_math_alphanumeric(char: str) -> bool:
    """Unicode "Mathematical Alphanumeric Symbols" (U+1D400-U+1D7FF), e.g. italic \U0001d463.

    Browsers printing MathML and Word's equation editor emit these for variables, so a
    character in this block is maths whatever font it is in.
    """
    return len(char) == 1 and 0x1D400 <= ord(char) <= 0x1D7FF

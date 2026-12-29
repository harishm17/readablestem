"""One character of a page (`_Char`: its box, font, size and style), the styles read from font
names, words in Greek letters, and the cleaning of text taken from the document.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field, replace
from functools import lru_cache

from readablestem.pipeline.parse import GREEK, MATH_FONT, is_math_alphanumeric

# Glyphs that start list items. Word draws bullets in the Symbol font (as U+2022; its
# private-use U+F0B7 and the Wingdings bullets are mapped to these by `font_codes`), and Symbol
# is a maths font, so without this every bullet would be an inline equation.
# Beamer draws its triangles with the AMS symbol font (U+25B6), also a maths font.
_BULLET_GLYPHS = frozenset(
    "\u2022\u25e6\u25aa\u25ab\u25a0\u25a1\u25cf\u25cb\u2023\u2043\u27a2\u2713\u2714\u25ba\u25b8"
    "\u25b6\u25b9\u25bb\u27a4\u25c6\u25c7\u2666\u2756"
)


# Applied to every piece of text taken from the document: invisible characters go; the
# inline-marker brackets (core.types.INLINE_MARKER) become look-alike white square
# brackets, so text in the PDF cannot fake a marker (layout is the only producer of
# markers). Private-use codes of symbol fonts are mapped by `font_codes`, by font name.
_TEXT_MAP: dict[int, str | None] = {
    **dict.fromkeys(map(ord, "\u00ad\u200b\u200c\u200d\u2060\ufeff")),
    ord("\u27e6"): "\u301a",
    ord("\u27e7"): "\u301b",
}


# Character classes for maths detection. Symbols that only occur in maths (signs such as
# the minus are in _SIGNS: in a text font they also print dashes and option flags):
_STRONG_MATH = frozenset(
    "\u2211\u220f\u222b\u222e\u221a\u2202\u2207\u221e"  # sum prod int oint sqrt partial nabla inf
    "\u2206"  # increment: TeX's text-font capital Delta (OT1 cmr) extracts as this
    "\u2264\u2265\u2260\u2248\u2261\u221d"  # <= >= != approx equiv proportional
    "\u2192\u2190\u2194\u21d2\u21d4"  # arrows
    "\u22c5\u00d7\u00f7"  # cdot times div
    "\u2208\u2209\u2282\u2286\u2283\u2287\u222a\u2229\u2200\u2203"  # sets and quantifiers
    "\u2032\u2033\u2220\u22a5\u2225\u27e8\u27e9"  # primes angle perp parallel brackets
)


# TeX's bold fonts: CMBX (bold extended), CMB, CMMIB (bold maths italic, \boldsymbol and
# \bm) and CMBSY (bold symbols); EC/cm-super's SFBX.
_BOLD_FONT = re.compile(
    r"bold|black|heavy|semibold|demi|cmbx|cmb\d|cmmib|cmbsy|sfbx|-medi$|\bbd\b|,bd|-bd",
    re.IGNORECASE,
)


_ITALIC_FONT = re.compile(r"italic|oblique|cmti|cmsl|sfti|-it$|,it|ital", re.IGNORECASE)


# "MonotypeCorsiva" and "MonotypeSorts" are named for their foundry: neither is fixed-pitch.
# Names a real document sets code in without "mono" in them: NimbusMonL (the Courier clone of
# the Times-Nimbus LaTeX stack), CMITT (the italic typewriter), t1xtt and txtt (txfonts),
# TeXGyreCursor and Lucida Console.
_MONO_FONT = re.compile(
    r"mono(?!type)|nimbusmon|courier|consolas|menlo|inconsolata|lucidaconsole|texgyrecursor|"
    r"cmi?tt|sftt|t1?xtt",
    re.IGNORECASE,
)


_BOLD_FLAG = 16
_ITALIC_FLAG = 2
_MONO_FLAG = 8


@dataclass(frozen=True, slots=True)
class _Char:
    c: str
    x0: float
    y0: float
    x1: float
    y1: float
    baseline: float
    size: float
    font: str
    flags: int
    # A letter of a Greek word: two or more letters of the Greek script in a text font
    # (`mark_greek_words`). Prose, not the symbols of a formula.
    greek_word: bool = False
    # A small capital: a capital letter set smaller than its line's text but on its baseline
    # (`mark_small_capitals`). Text, not a script; a lower-case letter of the source when a
    # full-size capital leads the word.
    small_cap: bool = False
    # Whitespace. Read about 80 times for each char made (11.6 million reads for 146,000
    # chars on the slowest development file), so it is worked out once, here.
    blank: bool = field(init=False, repr=False, compare=False)

    def __post_init__(self) -> None:
        object.__setattr__(self, "blank", self.c.isspace())

    @property
    def bold(self) -> bool:
        return bool(self.flags & _BOLD_FLAG) or _font_traits(self.font)[0]

    @property
    def italic(self) -> bool:
        return bool(self.flags & _ITALIC_FLAG) or _font_traits(self.font)[1]

    @property
    def math(self) -> bool:
        """Maths whatever the context: maths font, math-italic letter, Greek, symbol.

        A minus or plus-minus sign in a text font is not enough on its own: groff prints
        command-line options as "\u2212d", and dashes come out as minus signs too. List
        bullets are never maths, even in the Symbol font Word draws them in.
        """
        c = self.c
        if self.blank or c in _BULLET_GLYPHS:
            return False
        if _font_traits(self.font)[2]:
            return True
        return (
            is_math_alphanumeric(c)
            or c in _STRONG_MATH
            or (bool(GREEK.match(c)) and not self.greek_word)
        )

    @property
    def mono(self) -> bool:
        return bool(self.flags & _MONO_FLAG) or _font_traits(self.font)[3]


@lru_cache(maxsize=1024)
def face_traits(font: str, flags: int) -> tuple[bool, bool, bool]:
    """(bold, italic, monospaced) of a face for the runs of emphasis (`text_pass.style_runs`),
    by the tests `_Char` makes of a glyph (the font's flags, then its name). A letter set in a
    maths font is a variable or a symbol, not emphasis (the equation path owns it), so such a
    face has none."""
    if _font_traits(font)[2]:
        return False, False, False
    face = _Char(" ", 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, font, flags)
    return face.bold, face.italic, face.mono


def _greek_letter(c: str) -> bool:
    """A letter of the Greek script, accented ones included (U+0370 to U+03FF, U+1F00 to U+1FFF)."""
    return (0x370 <= ord(c[0]) <= 0x3FF or 0x1F00 <= ord(c[0]) <= 0x1FFF) and c.isalpha()


def mark_greek_words(chars: list[_Char]) -> list[_Char]:
    """`chars` with `greek_word` set on every letter of a Greek word: a run of two or more
    letters of the Greek script in a text font is prose. A lone Greek letter, and one in a
    maths font, stay maths (`_Char.math`), except the article "\u03b7" or "\u03bf" (and
    capitals) with one blank between it and a Greek word: it is a word of the sentence,
    not a variable. Two letters are a word only on a line that holds a Greek word of three
    or more: alone in a line of another language they are a product of two symbols (a
    change of angle typed as capital delta and theta). A combining accent belongs to its
    letter."""
    out = list(chars)
    n = len(chars)

    def text_greek(k: int) -> bool:
        return _greek_letter(chars[k].c) and not _font_traits(chars[k].font)[2]

    spans: list[tuple[int, int]] = []  # [start, end) of each run of Greek letters and accents
    i = 0
    while i < n:
        if not text_greek(i):
            i += 1
            continue
        j = i + 1
        while j < n and (text_greek(j) or unicodedata.category(chars[j].c[0]) == "Mn"):
            j += 1
        spans.append((i, j))
        i = j

    def letters(span: tuple[int, int]) -> list[int]:
        return [k for k in range(*span) if _greek_letter(chars[k].c)]

    long_word = any(len(letters(span)) >= 3 for span in spans)
    for at, span in enumerate(spans):
        run = letters(span)
        if len(run) == 1 and chars[run[0]].c in _GREEK_ARTICLES:
            next_word = (
                at + 1 < len(spans)
                and spans[at + 1][0] == span[1] + 1
                and chars[span[1]].blank
                and len(letters(spans[at + 1])) >= 2
            )
            last_word = (
                at > 0
                and spans[at - 1][1] == span[0] - 1
                and chars[span[0] - 1].blank
                and len(letters(spans[at - 1])) >= 2
            )
            if not (next_word or last_word):
                continue
        elif len(run) < 2 or (len(run) == 2 and not long_word):
            continue
        for k in run:
            out[k] = replace(chars[k], greek_word=True)
    return out


_GREEK_ARTICLES = frozenset("\u03b7\u03bf\u0397\u039f")  # eta, omicron: "the"


@lru_cache(maxsize=1024)
def _font_traits(font: str) -> tuple[bool, bool, bool, bool]:
    """(bold, italic, maths, monospaced) from a font name like "ABCDEF+DejaVuSerif-Bold"."""
    name = font.split("+", 1)[-1]
    return (
        bool(_BOLD_FONT.search(name)),
        bool(_ITALIC_FONT.search(name)),
        bool(MATH_FONT.search(name)),
        bool(_MONO_FONT.search(name)),
    )


def clean_text(text: str) -> str:
    """`_clean` for other modules (the image page pass cleans a model's text the same way)."""
    return _clean(text)


def _clean(text: str) -> str:
    """Whitespace collapsed, soft hyphens/zero-width/control characters removed, marker
    brackets neutralised (`_TEXT_MAP`), TeX's negation slash joined to its relation."""
    text = text.translate(_TEXT_MAP)
    text = "".join(c for c in text if c.isspace() or unicodedata.category(c) != "Cc")
    if "\u0338" in text:
        text = _negate_relations(text)
    return " ".join(text.split())


# TeX writes \neq as a zero-width slash (U+0338, CMSY's "negationslash") drawn over "=".
_NEGATED = {
    "=": "\u2260",
    "<": "\u226e",
    ">": "\u226f",
    "\u2264": "\u2270",
    "\u2265": "\u2271",
    "\u2208": "\u2209",
    "\u2261": "\u2262",
    "\u223c": "\u2241",
    "\u2282": "\u2284",
    "\u2286": "\u2288",
}


_NEGATION = re.compile(
    "\\s*\u0338\\s*([" + "".join(_NEGATED) + "])|([" + "".join(_NEGATED) + "])\\s*\u0338"
)


def _negate_relations(text: str) -> str:
    """ "A\u0338 = 0" -> "A \u2260 0"; a slash with no relation next to it is dropped."""
    text = _NEGATION.sub(lambda m: " " + _NEGATED[m.group(1) or m.group(2)], text)
    return text.replace("\u0338", "")

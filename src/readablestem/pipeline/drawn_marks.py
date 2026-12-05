# ruff: noqa: RUF001, RUF002
# (the look-alike characters of the folds below are what is mapped here)
"""The marks a formula draws, against the marks of its reading.

The checks of the equation step leave marks out on purpose: `text_layer_symbols_differ` counts
letters, digits and Greek letters, `signs.compare_signs` signs and relations, and brackets,
products other than the vector product, primes and punctuation are in neither, because a
typed text layer is noisy there (a hyphen that is a word's, a dot that is a layout artefact).
The evidence of a formula whose picture is outlines the decode names completely
(`equation_step.is_decoded`) is exact, character by character, so this compares it exactly:
every character of the evidence that is not a letter, a digit or a Greek letter, a space or an
invisible operator (U+2061 to U+2064), as a multiset, against the same of the reading's MathML.
A bracket dropped, a comma read as a product dot, a prime or a factorial left out is then a
failed check, and so is a `\\sum_{i,j}` read for the `i ⋅ j` the PDF draws.

Each equivalence below is a fact about how MathML or LaTeX writes a printed mark, never a patch
for one formula:

- a square root or an n-th root (`msqrt`, `mroot`) prints a radical sign, `√`: it is a
  character of the evidence and no text of the reading. A fraction written with a slash
  (`mfrac` with `bevelled="true"`) prints `/`; a fraction with a bar prints no mark;
- the minus sign, the hyphen-minus, the hyphens U+2010 and U+2011, the en dash and the small
  and fullwidth hyphen-minus are one dash (the decode names the character a font draws, the
  LaTeX the author wrote); the dot operator, the middle dot and the bullet operator are one
  product dot (`\\cdot` is U+22C5 in one table, U+00B7 in another);
- primes: the double prime is two primes, the triple prime three, the apostrophe one;
- `∣` is `|`, and the parallel and double vertical line signs are two bars;
- the ring operator `∘` and the degree sign `°` are one mark (a raised ring is how a TeX font
  draws `^\\circ`); `…` and `⋯` are one (`\\ldots`, `\\cdots`); ASCII `~` is the tilde operator
  and `*` the asterisk operator; the ordinal indicator `º` and the ring above `˚` are how some
  fonts encode the degree sign; the n-ary sum and product signs (`∑`, `∏`) are the capital
  letters Σ and Π the decode names for the same outline, which the symbol check compares;
- arrows, and the shaft (a minus, a dash, an equals or the drawn bar) that touches one, are left
  out on both sides: the signs check compares arrows, and TeX draws a long arrow as a shaft and a
  head where MathML writes one character; the box-drawing double rule `═` the decode names for a
  drawn double line is the equals sign;
- accents are left out on both sides: the decode has an accent as a mark with a side, and the
  reading as the script of `mover` or `munder` (`\\hat`, `\\vec`, `\\bar`). The characters that
  only an accent is are dropped wherever they stand (the arrows of a vector are the signs
  check's); the ASCII ones the accent of a MathML is written with (`^`, `~`, `_`) only when
  they are such a script.

Pure functions of text and MathML; no model, no network.
"""

from __future__ import annotations

import unicodedata
from collections import Counter
from dataclasses import dataclass
from typing import Any

import defusedxml.ElementTree as DET

from readablestem.core.mathchars import ACCENT_CHARS, OVER_ACCENT

_DASHES = "-‐‑–−﹣－"
_DOTS = "·⋅∙"
_PRIME = "′"
# What a printed mark is read as. Characters not here are themselves.
_FOLD: dict[str, str] = {
    **dict.fromkeys(_DASHES, "-"),
    **dict.fromkeys(_DOTS, "⋅"),
    "'": _PRIME,
    "’": _PRIME,
    "″": _PRIME * 2,
    "‴": _PRIME * 3,
    "⁗": _PRIME * 4,
    "∣": "|",
    "‖": "||",
    "∥": "||",
    "∘": "°",
    "…": "⋯",
    "~": "∼",
    "*": "∗",
    "═": "=",  # the decode's drawn double rule is the equals sign MathML writes
    "º": "°",  # the ordinal indicator some fonts encode the degree sign as
    "˚": "°",  # the ring above, the same
    "∑": "Σ",  # the n-ary sum and product signs are the capital Greek letters their glyphs are
    "∏": "Π",  # (a letter, which the symbol check compares; no mark)
}
# The characters only an accent is (the arrows are the signs check's).
_ACCENTS = frozenset(c for c in (*ACCENT_CHARS, *OVER_ACCENT) if not c.isascii())
_SCRIPTED = ("mover", "munder", "munderover")
# The shafts of a long arrow: a minus, a dash, an equals, the drawn horizontal line extension.
_SHAFT = frozenset("-‐‑–−﹣－=═⎯")
_RADICAL = "√"
_SLASH = "/"


def _arrow(ch: str) -> bool:
    name = unicodedata.name(ch, "")
    return "ARROW" in name or "HARPOON" in name


def _without_arrows(text: str) -> str:
    """`text` without arrows and the shafts that touch them: the signs check compares arrows
    (`signs`), and TeX draws a long arrow as a shaft and a head where MathML writes one
    character, so the shaft is no mark of its own."""
    text = "".join(text.split())  # (the reading's tokens are space-joined; a space is no mark)
    if not any(_arrow(ch) for ch in text):
        return text
    drop = [_arrow(ch) for ch in text]
    for step in (1, -1):  # a shaft next to an arrow, or next to a shaft next to one
        order = range(len(text)) if step == 1 else range(len(text) - 1, -1, -1)
        for i in order:
            if text[i] in _SHAFT and 0 <= i - step < len(text) and drop[i - step]:
                drop[i] = True
    return "".join(ch for ch, gone in zip(text, drop, strict=True) if not gone)


def _printed(text: str) -> Counter[str]:
    """The marks of a text, folded: what is no letter, digit, space, accent or invisible."""
    out: Counter[str] = Counter()
    for raw in _without_arrows(text):
        for ch in _FOLD.get(raw) or unicodedata.normalize("NFKC", raw):
            if ch.isalnum() or ch.isspace() or ch in _ACCENTS:
                continue
            if unicodedata.category(ch) in ("Cc", "Cf", "Mn", "Mc", "Me"):
                continue
            if "⁡" <= ch <= "⁤":
                continue
            out[_FOLD.get(ch, ch)] += 1
    return out


def evidence_marks(text: str) -> Counter[str]:
    """The marks of the characters the PDF draws."""
    return _printed(text)


def reading_marks(mathml: str) -> Counter[str]:
    """The marks of a reading's MathML: its text (as the symbol check reads it), a radical sign
    for each root, a slash for each slash fraction, and without the accents it is written with
    (the script of `mover` or `munder` over a base that is no operator)."""
    root = DET.fromstring(mathml, forbid_dtd=True)
    marks = _printed(" ".join(root.itertext()))
    for node in root.iter():
        tag = node.tag.rsplit("}", 1)[-1]
        if tag in ("msqrt", "mroot"):
            marks[_RADICAL] += 1
        elif tag == "mfrac" and node.get("bevelled") == "true":
            marks[_SLASH] += 1
        elif tag in _SCRIPTED and len(node) >= 2 and single_operator(node[0]) is None:
            script = node[-1]
            if script.tag.rsplit("}", 1)[-1] == "mo" and not len(script):
                text = (script.text or "").strip()
                if text in OVER_ACCENT or text == "_":
                    marks.subtract(_printed(text))
    return +marks


def single_operator(node: Any) -> Any:
    """The `mo` that is all of `node` (inside any `mrow` of one child), else None."""
    while node.tag.rsplit("}", 1)[-1] == "mrow" and len(node) == 1:
        node = node[0]
    return node if node.tag.rsplit("}", 1)[-1] == "mo" else None


@dataclass(frozen=True)
class MarkDiff:
    """The marks one side has and the other does not (sorted, a mark once for each time)."""

    drawn: tuple[str, ...]  # drawn in the PDF, not in the reading
    read: tuple[str, ...]  # in the reading, not drawn

    @property
    def differ(self) -> bool:
        return bool(self.drawn or self.read)


def compare_marks(evidence: str, mathml: str) -> MarkDiff:
    """The marks of `evidence` (a decoded formula's characters) and of the reading `mathml` that
    the other side lacks, as multisets."""
    drawn, read = evidence_marks(evidence), reading_marks(mathml)
    return MarkDiff(
        tuple(sorted((drawn - read).elements())), tuple(sorted((read - drawn).elements()))
    )

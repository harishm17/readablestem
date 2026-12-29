# (look-alike dashes, quotes, slashes and signs are what this module unifies)
r"""Scorer v2: equations compared as a stream of symbols (backlog T2-12).

The primary scorer (`eval.equations`, ADR 0001) compares normalised MathML trees. It cannot
give full credit to a correct transcription when the answer key packs several symbols into
one token: OpenStax writes `<mtext>time =</mtext>` and `<mtext>m/s)(46 s)</mtext>` where
LaTeX gives text plus `<mo>`, writes `-5` as one `<mn>`, and writes the same dash, mu,
prime and degree sign with different code points. On the 30-equation development set 5
known-correct transcriptions fail for this reason alone (tests/fixtures/
sample_latex_predictions.jsonl, `known_gap`), and on the held-out run 230 of
1,217 matched equations could never score exact.

This module is a secondary measure, reported beside the primary one and labelled as such
(`LABEL`); it never replaces it. The primary scorer and its numbers are unchanged. Every
equation the primary lenient scorer calls exact is exact here too: v2 starts from the same
lenient normalisation and only forgives token packing and look-alike characters.

What v2 does, in order:

1. The same lenient normalisation as the primary scorer (`equations.normalize(lenient=True)`:
   namespaces, `semantics`, `mfenced`, `mathvariant` inheritance, `mi`/`mn`/`mtext` as one
   token type, trailing sentence punctuation dropped).
2. Every token leaf is split into atoms: a number (`3.5`, `1,000`), a letter, or one other
   character. So `time =` is `t i m e =`; `-5` is `-`, `5`; `m/s)(46 s)` is
   `m / s ) ( 46 s )`. A word is its letters because the answer key writes `avg` as the
   text "avg" in one place and as the letters a, v, g in another, and the primary lenient
   scorer already treats text and identifiers as one token type.
3. Look-alike characters are one atom: every dash and the minus sign; the micro sign and
   Greek mu; apostrophe, right quote and prime (a double prime is two primes); degree
   sign, ring operator and the ring accent; the middle dot variants; the division slash
   variants; a few relation and Greek-letter glyph variants (the slanted forms of the
   less-or-equal and greater-or-equal signs, epsilon, phi, theta). Bold, double-struck
   and other `mathvariant` styles stay: they change the meaning.
4. A degree sign or primes written as a superscript (`90^\circ`, `f^{\prime}`) are the
   same atoms as the characters written inline (`90°`, `f′`).
5. A decimal point written as its own token between two numbers joins them.
6. Raised and lowered characters of a text token (`x²`, `CO₂`, `10^(-3)`, as a table cell or a
   text layer states them) are scripts, as `<msup>`/`<msub>` of the atom before them: the
   stream of `x²` is the stream of `x^2`, not the character order `x 2` (`read_scripts`,
   `mathml_of_text`).
7. Structure stays: fractions, scripts, roots, tables and any fixed-arity grouping are
   kept as open and close markers in the stream, so `a/b` is not `a b`. A leaf that
   splits into several atoms inside a script or fraction slot is a group there, as the
   same atoms written as an `mrow` are.

The score is exact (the two streams are equal) and a similarity (one minus the edit
distance over the longer stream, in atoms). `credit_split` and `credit_merged` also say
when several predicted pieces together equal one gold equation, or one predicted equation
equals several consecutive gold equations: the document task reports those apart
(`pipeline_eval.document_metrics`), because a split is still a layout error.
"""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from collections.abc import Sequence
from dataclasses import asdict, dataclass
from typing import Literal

from readablestem.pipeline.formula_symbols import (
    _ATOM,
    _DEGREE,
    _PRIMES,
    _join_decimals,
    _leaf,
)
from readablestem.pipeline.formula_tree import MathMLError, latex_to_mathml, normalize

LABEL = "stream v2 (secondary; the primary scorer is exact_lenient)"
SCORER = "stream-v2"

# Elements whose children form an implicit row; any other non-token element is a
# fixed-arity slot structure (mfrac, msub, mroot, mtable, ...).
_ROW_TAGS = {"math", "mrow", "msqrt", "mtd", "menclose"}

# Raised and lowered characters of a text token, and the characters they stand for.
_RAISED = dict(zip("⁰¹²³⁴⁵⁶⁷⁸⁹⁺⁻⁼⁽⁾ⁿⁱ", "0123456789+-=()ni", strict=True))
_LOWERED = dict(zip("₀₁₂₃₄₅₆₇₈₉₊₋₌₍₎ₐₑₒₓₕₖₗₘₙₚₛₜ", "0123456789+-=()aeoxhklmnpst", strict=True))
_CARET_RUN = re.compile(r"\^\(([^()]+)\)")  # a raised run as a table cell writes it
ScriptKind = Literal["sup", "sub"]
ScriptSpan = tuple[int, int, ScriptKind]  # (start, end, kind) in the plain text
# Atoms that separate equations when several are put together (`credit_*`).
SEPARATORS = frozenset({",", ";", ".", "and", "or"})


def read_scripts(text: str) -> tuple[str, list[ScriptSpan]]:
    """`text` with its raised and lowered characters as plain ones, and where they were:
    Unicode superscript and subscript characters, and `^(...)` runs."""
    plain: list[str] = []
    runs: list[ScriptSpan] = []

    def add(chars: str, kind: ScriptKind) -> None:
        start = len(plain)
        plain.extend(chars)
        if runs and runs[-1][1] == start and runs[-1][2] == kind:
            runs[-1] = (runs[-1][0], start + len(chars), kind)
        else:
            runs.append((start, start + len(chars), kind))

    i = 0
    while i < len(text):
        match = _CARET_RUN.match(text, i)
        if match:
            add(match.group(1), "sup")
            i = match.end()
            continue
        char = text[i]
        if char in _RAISED:
            add(_RAISED[char], "sup")
        elif char in _LOWERED:
            add(_LOWERED[char], "sub")
        else:
            plain.append(char)
        i += 1
    return "".join(plain), runs


def _script_nodes(
    text: str, runs: Sequence[ScriptSpan], leaf: str, variant: str | None = None
) -> list[ET.Element]:
    """The nodes of a text with raised and lowered runs: each run is a script of the atom
    before it (`msup`/`msub`), the rest plain tokens (`leaf` is their tag)."""

    def token(value: str) -> ET.Element:
        node = ET.Element(leaf)
        node.text = value
        if variant:
            node.set("mathvariant", variant)
        return node

    nodes: list[ET.Element] = []
    at = 0
    for start, end, kind in runs:
        head = text[at:start]
        found = list(_ATOM.finditer(head))
        base = ""
        if found and found[-1].end() == len(head):
            base, head = found[-1].group(), head[: found[-1].start()]
        if head.strip():
            nodes.append(token(head))
        script = ET.Element("msup" if kind == "sup" else "msub")
        script.append(token(base) if base else ET.Element("mrow"))
        script.append(token(text[start:end]))
        nodes.append(script)
        at = end
    if text[at:].strip():
        nodes.append(token(text[at:]))
    return nodes


def mathml_of_text(text: str, runs: Sequence[ScriptSpan] = ()) -> str | None:
    """The MathML a piece of text states: its raised and lowered runs (`runs` as offsets
    into `text`, or, when none are given, those `read_scripts` finds) as scripts. None for
    text with no such run: it does not state itself as maths."""
    if not runs:
        text, found = read_scripts(text)
        runs = found
    if not runs:
        return None
    root = ET.Element("math")
    root.extend(_script_nodes(text, runs, "mi"))
    return ET.tostring(root, encoding="unicode")


def _linearise(elem: ET.Element, *, slot: bool = False) -> list[str]:
    """The stream of one normalised element. `slot`: the element fills a fixed-arity slot
    (a numerator, a script), where several atoms are a group."""
    if elem.tag in {"tok", "mo"}:
        plain, runs = read_scripts(elem.text or "")
        if runs and runs[0][0] > 0:  # `x²`: the atom before the raised character has a script
            atoms = [
                a
                for node in _script_nodes(plain, runs, "tok", elem.get("mathvariant"))
                for a in _linearise(node)
            ]
            return ["<mrow>", *atoms, "</mrow>"] if slot and len(atoms) > 1 else atoms
        atoms = _leaf(elem)
        return ["<mrow>", *atoms, "</mrow>"] if slot and len(atoms) > 1 else atoms
    children = list(elem)
    if elem.tag in _ROW_TAGS:
        inner: list[str] = []
        for child in children:
            inner += _linearise(child)
        if elem.tag == "math":
            return inner
        marker = elem.tag
        # A row in a fixed-arity slot is a group; the top-level rows are flattened away.
        if elem.tag == "mrow":
            return ["<mrow>", *inner, "</mrow>"] if slot and len(children) != 1 else inner
        return [f"<{marker}>", *inner, f"</{marker}>"]
    # a fixed-arity element: children are slots
    slots = [_linearise(child, slot=True) for child in children]
    if elem.tag == "msup" and len(slots) == 2:
        # degree sign or primes written as a superscript are the same atoms written inline
        bare = [a for a in slots[1] if a not in {"<mrow>", "</mrow>"}]
        if bare and all(a == _DEGREE or a in _PRIMES for a in bare):
            base = slots[0]
            if len(base) > 2 and base[0] == "<mrow>" and base[-1] == "</mrow>":
                base = base[1:-1]
            return [*base, *bare]
    attrs = "".join(f"[{k}={v}]" for k, v in sorted(elem.attrib.items()))
    out = [f"<{elem.tag}{attrs}>"]
    for part in slots:
        out += part
    out.append(f"</{elem.tag}>")
    return out


def stream_of(source: str | ET.Element) -> list[str]:
    """The comparable token stream of a MathML tree (module docstring)."""
    root = normalize(source, lenient=True)
    return _join_decimals(_linearise(root))


def edit_distance(a: Sequence[str], b: Sequence[str]) -> int:
    """Levenshtein distance between two streams, in atoms."""
    if not a:
        return len(b)
    if not b:
        return len(a)
    previous = list(range(len(b) + 1))
    for i, x in enumerate(a, 1):
        current = [i]
        for j, y in enumerate(b, 1):
            current.append(min(previous[j] + 1, current[j - 1] + 1, previous[j - 1] + (x != y)))
        previous = current
    return previous[-1]


@dataclass
class StreamScore:
    exact: bool
    similarity: float
    gold_atoms: int
    pred_atoms: int
    error: str | None = None

    def to_dict(self) -> dict:
        return asdict(self)


def score_stream(pred: str | ET.Element, gold: str | ET.Element) -> StreamScore:
    """Score predicted MathML against gold MathML as streams. An unparseable prediction
    scores zero with the error, like the primary scorer."""
    gold_stream = stream_of(gold)
    try:
        pred_stream = stream_of(pred)
    except MathMLError as exc:
        return StreamScore(False, 0.0, len(gold_stream), 0, str(exc))
    largest = max(len(pred_stream), len(gold_stream))
    distance = edit_distance(pred_stream, gold_stream)
    return StreamScore(
        exact=pred_stream == gold_stream,
        similarity=1.0 if largest == 0 else max(0.0, 1.0 - distance / largest),
        gold_atoms=len(gold_stream),
        pred_atoms=len(pred_stream),
    )


def score_stream_latex(pred_latex: str, gold: str | ET.Element) -> StreamScore:
    try:
        pred = latex_to_mathml(pred_latex)
    except MathMLError as exc:
        return StreamScore(False, 0.0, len(stream_of(gold)), 0, str(exc))
    return score_stream(pred, gold)


def missing_stream(gold: str | ET.Element) -> StreamScore:
    """Score for "no proposal": wrong, like a missing prediction in the primary scorer."""
    return StreamScore(False, 0.0, len(stream_of(gold)), 0, "no proposal")


# ----------------------------------------------------------- split and merged gold


def _without_separators(stream: Sequence[str]) -> list[str]:
    return [a for a in stream if a not in SEPARATORS]


def credit_split(pieces: Sequence[Sequence[str]], gold: Sequence[str]) -> bool:
    """Do two or more predicted pieces, in order, make the gold equation? Separators
    (comma, semicolon, point, "and", "or") between or around the pieces are ignored on
    both sides."""
    if len(pieces) < 2:
        return False
    joined = [a for piece in pieces for a in _without_separators(piece)]
    return bool(joined) and joined == _without_separators(gold)


def credit_merged(pred: Sequence[str], golds: Sequence[Sequence[str]]) -> int:
    """How many consecutive gold equations, from the first, one predicted equation is
    exactly the concatenation of (2 or more), else 0. The caller slides the start, so a
    merge is only credited for gold equations it fully covers."""
    target = _without_separators(pred)
    if not target:
        return 0
    joined: list[str] = []
    for count, gold in enumerate(golds, 1):
        joined += _without_separators(gold)
        if count >= 2 and joined == target:
            return count
        if len(joined) >= len(target):
            break
    return 0


def summarize(scores: Sequence[StreamScore]) -> dict:
    """Aggregate secondary scores; rates are over all items, errors included."""
    n = len(scores)
    if n == 0:
        return {"scorer": SCORER, "label": LABEL, "n": 0}
    return {
        "scorer": SCORER,
        "label": LABEL,
        "n": n,
        "exact": sum(s.exact for s in scores) / n,
        "mean_similarity": sum(s.similarity for s in scores) / n,
        "errors": sum(s.error is not None for s in scores),
    }

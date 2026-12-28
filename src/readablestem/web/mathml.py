"""Re-serialise MathML for display on the review screen.

The proposed MathML came from a model (via LaTeX) and has been validated by the
pipeline, but the review page is our own origin, so it is treated as untrusted anyway:
parse with defusedxml, keep only presentation-MathML elements and harmless attributes,
and write a fresh tree with every text node and attribute escaped. Nothing from the input
is pasted into the page as a string (architecture rule 2).
"""

from __future__ import annotations

import unicodedata
from collections.abc import Collection
from html import escape
from xml.etree.ElementTree import Element

from defusedxml import ElementTree as SafeET
from markupsafe import Markup

from readablestem.core.mathml_intent import intent_allowed
from readablestem.pipeline.mathml_shape import normal_form

MATHML_NS = "http://www.w3.org/1998/Math/MathML"

ALLOWED_ELEMENTS = frozenset(
    {
        "math", "mrow", "mi", "mn", "mo", "ms", "mtext", "mspace", "msub", "msup",
        "msubsup", "mfrac", "msqrt", "mroot", "mstyle", "merror", "mpadded", "mphantom",
        "mfenced", "menclose", "munder", "mover", "munderover", "mtable", "mtr", "mtd",
        "mlabeledtr", "mmultiscripts", "mprescripts", "none", "semantics", "annotation",
    }
)  # fmt: skip

ALLOWED_ATTRIBUTES = frozenset(
    {
        "display", "mathvariant", "mathsize", "stretchy", "fence", "separator", "accent",
        "accentunder", "lspace", "rspace", "form", "columnalign", "rowalign",
        "columnspacing", "rowspacing", "columnlines", "rowlines", "frame", "linethickness",
        "width", "height", "depth", "notation", "scriptlevel", "displaystyle",
        "movablelimits", "largeop", "symmetric", "minsize", "maxsize", "open", "close",
        "separators", "encoding", "columnspan", "rowspan", "align", "voffset", "data-typed-empty",
        "data-aligned-rows", "data-cases", "data-slashed",
    }
)  # fmt: skip

# Dropped silently with their subtree: alternative encodings browsers do not render.
DROPPED_ELEMENTS = frozenset({"annotation-xml"})

MAX_INPUT_CHARS = 200_000
MAX_DEPTH = 64

# Token elements: the review screen can outline the ones that hold a flagged symbol.
TOKENS = frozenset({"mi", "mn", "mo", "mtext", "ms"})
FLAGGED_CLASS = "flagged"


class UnsafeMathML(ValueError):
    """The MathML could not be parsed or holds something we will not render."""


def _local(name: str) -> str:
    return name.rsplit("}", 1)[-1]


def _fold(text: str) -> str:
    return unicodedata.normalize("NFKC", text).casefold()


def _write(node: Element, out: list[str], depth: int, flag: frozenset[str] = frozenset()) -> None:
    if depth > MAX_DEPTH:
        raise UnsafeMathML("too deep")
    tag = _local(node.tag)
    if tag not in ALLOWED_ELEMENTS:
        raise UnsafeMathML("element not allowed")
    attrs = []
    for name, value in sorted(node.attrib.items()):
        local = _local(name)
        if local in ALLOWED_ATTRIBUTES and "{" not in name:
            attrs.append(f' {local}="{escape(value, quote=True)}"')
        elif depth == 0 and tag == "math" and name == "intent" and intent_allowed(value):
            attrs.append(f' intent="{value}"')  # the root only, one of the two chemistry values
    if tag == "math":
        attrs.insert(0, f' xmlns="{MATHML_NS}"')
    if flag and tag in TOKENS and any(ch in flag for ch in _fold(node.text or "")):
        # Our own fixed class, never anything from the input.
        attrs.append(f' class="{FLAGGED_CLASS}"')
    out.append(f"<{tag}{''.join(attrs)}>")
    if node.text:
        out.append(escape(node.text, quote=False))
    if tag != "annotation":  # annotation holds text only (e.g. the LaTeX source)
        for child in node:
            if _local(child.tag) not in DROPPED_ELEMENTS:
                _write(child, out, depth + 1, flag)
            if child.tail:
                out.append(escape(child.tail, quote=False))
    out.append(f"</{tag}>")


def sanitize_mathml(mathml: str, *, flag: Collection[str] = (), normal: bool = False) -> Markup:
    """Allowlisted, re-serialised MathML, safe to place in a page. Raises UnsafeMathML.

    Tokens holding one of the `flag` characters (compared as NFKC, case-folded: a bold
    "𝛚" and a plain "ω" alike) get `class="flagged"`, so the review screen can outline
    the symbol a check is about. `normal` writes the tree in the normal form first
    (`pipeline.mathml_shape`), for MathML that a source brings and that is then stored and
    spoken."""
    if not mathml or len(mathml) > MAX_INPUT_CHARS:
        raise UnsafeMathML("empty or too long")
    try:
        root = SafeET.fromstring(mathml)
    except Exception:  # defusedxml raises ParseError and its own DefusedXmlException types
        raise UnsafeMathML("not well-formed") from None
    if _local(root.tag) != "math":
        raise UnsafeMathML("root is not <math>")
    out: list[str] = []
    if normal:
        normal_form(root)
    _write(root, out, 0, frozenset(_fold(c) for c in flag))
    return Markup("".join(out))  # every piece above was escaped or is a fixed literal


def try_sanitize_mathml(mathml: str | None, *, flag: Collection[str] = ()) -> Markup | None:
    """`sanitize_mathml`, or None when there is nothing safe to show."""
    if not mathml:
        return None
    try:
        return sanitize_mathml(mathml, flag=flag)
    except UnsafeMathML:
        return None

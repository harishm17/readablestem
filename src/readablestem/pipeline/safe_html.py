"""The two safety primitives every HTML writer in the pipeline shares.

- `escape_text`: document and model text as HTML text or attribute values (C0 control
  characters dropped, since they are parse errors in HTML).
- `sanitize_mathml`: MathML is never pasted as a string. It is parsed with defusedxml
  and an allowlisted tree of presentation elements and attributes is written back
  (docs/output.md "MathML is rebuilt, never pasted").

They live here, not in `assemble`, so that `table_html` (tables, and the figures' data
tables) uses exactly the same rules without importing the document assembler.
`assemble` re-exports the names it always had (`assemble.sanitize_mathml` and the
`MATHML_*` constants).
"""

from __future__ import annotations

import contextlib
import hashlib
import html
import re
from collections.abc import Generator, Mapping
from contextvars import ContextVar
from dataclasses import dataclass, field
from typing import Literal
from xml.etree.ElementTree import Element as XmlElement
from xml.etree.ElementTree import ParseError

import defusedxml.ElementTree as SafeET
from defusedxml import DefusedXmlException

from readablestem.core.mathml_intent import CASES, SLASHED, TYPED_EMPTY_CELL, intent_allowed
from readablestem.pipeline.mathml_shape import ALIGNED_ROWS, DEGREE, RING, normal_form
from readablestem.pipeline.speech import spoken_hints

Display = Literal["block", "inline"]

MATHML_NS = "http://www.w3.org/1998/Math/MathML"

# C0 controls other than tab/newline/carriage return are HTML parse errors.
_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")


def escape_text(text: str) -> str:
    """`text` safe as HTML text or as a double- or single-quoted attribute value."""
    return html.escape(_CONTROL.sub("", text), quote=True)


# --------------------------------------------------------------------------- MathML

# Presentation MathML kept in the output: MathML Core plus `menclose` (latex2mathml uses
# it for \boxed and \cancel). Any other element makes the whole equation unusable, so it
# is shown as the original image instead of as maths with a silent hole in it.
MATHML_ELEMENTS = frozenset(
    {
        "math", "mrow", "mi", "mn", "mo", "mtext", "ms", "mspace", "msub", "msup",
        "msubsup", "munder", "mover", "munderover", "mmultiscripts", "mprescripts", "none",
        "mfrac", "msqrt", "mroot", "mstyle", "merror", "mpadded", "mphantom", "mtable",
        "mtr", "mtd", "menclose",
    }
)  # fmt: skip
# Wrappers replaced by their first child, which is what a browser shows anyway:
# `semantics` (the rest are annotations) and `maction` (the rest are alternatives).
MATHML_UNWRAP = frozenset({"semantics", "maction"})
# Layout attributes only. No href, event handlers, style, class, id or colour.
MATHML_ATTRIBUTES = frozenset(
    {
        "mathvariant", "displaystyle", "scriptlevel", "dir", "form", "fence", "separator",
        "lspace", "rspace", "stretchy", "symmetric", "maxsize", "minsize", "largeop",
        "movablelimits", "accent", "accentunder", "linethickness", "width", "height",
        "depth", "voffset", "notation", "columnalign", "rowalign", "columnspan", "rowspan",
        "columnlines", "rowlines", "columnspacing", "rowspacing", "frame", "framespacing",
        "align", "linebreak", "lquote", "rquote", ALIGNED_ROWS, CASES, SLASHED,
        TYPED_EMPTY_CELL,
    }
)  # fmt: skip
_ATTR_VALUE = re.compile(r"[A-Za-z0-9 .%+\-]{0,64}")
MAX_MATHML_DEPTH = 64
MAX_MATHML_NODES = 5000

# An equation that is a certain yes before its rewriting (`_surely_accepted`). `normal_form` makes
# at most 16 elements out of one element or one letter of text, and nests none more than four times
# as deep, so what is within these stays within the two limits above.
SURE_DEPTH = MAX_MATHML_DEPTH // 4 - 1
SURE_SIZE = MAX_MATHML_NODES // 16
_SURE_TAGS = frozenset(
    tag for name in MATHML_ELEMENTS - {"math"} for tag in (name, f"{{{MATHML_NS}}}{name}")
)
_LETTER_OR_DIGIT = re.compile(r"[^\W_]")
_DEGREES = frozenset({DEGREE, RING})


class _Unusable(Exception):
    """MathML that cannot be shown faithfully (unknown element, too deep, too big)."""


def split_tag(tag: str) -> tuple[str, str]:
    """ElementTree tag "{ns}name" -> (ns, name)."""
    if tag.startswith("{"):
        ns, _, name = tag[1:].partition("}")
        return ns, name
    return "", tag


@dataclass
class _MathWriter:
    nodes: int = 0
    has_text: bool = False
    # By the `id` of an element: the attributes that say what the reading takes it for
    hints: dict[int, dict[str, str]] = field(default_factory=dict)

    def text(self, value: str | None) -> str:
        if not value:
            return ""
        if value.strip():
            self.has_text = True
        return escape_text(value)

    def element(self, node: XmlElement, depth: int) -> str:
        self.nodes += 1
        if depth > MAX_MATHML_DEPTH or self.nodes > MAX_MATHML_NODES:
            raise _Unusable("too deep or too large")
        if not isinstance(node.tag, str):  # comment or processing instruction
            return ""
        ns, name = split_tag(node.tag)
        if ns not in ("", MATHML_NS):
            raise _Unusable("foreign namespace")
        if name in MATHML_UNWRAP:
            first = next(iter(node), None)
            return "" if first is None else self.element(first, depth + 1)
        if name not in MATHML_ELEMENTS or name == "math":
            raise _Unusable("element not allowed")
        said = "".join(f' {key}="{value}"' for key, value in self.hints.get(id(node), {}).items())
        return f"<{name}{_attributes(node)}{said}>{self.children(node, depth)}</{name}>"

    def children(self, node: XmlElement, depth: int) -> str:
        parts = [self.text(node.text)]
        for child in node:
            parts.append(self.element(child, depth + 1))
            parts.append(self.text(child.tail))
        return "".join(parts)


def _attributes(node: XmlElement) -> str:
    kept = []
    for key, value in sorted(node.attrib.items()):
        if key in MATHML_ATTRIBUTES and _ATTR_VALUE.fullmatch(value):
            kept.append(f' {key}="{escape_text(value)}"')
    return "".join(kept)


def _parsed(mathml: str) -> XmlElement | None:
    """The `math` element of untrusted MathML as it came, or None if it is not one."""
    try:
        root = SafeET.fromstring(mathml, forbid_dtd=True)
    except (ParseError, DefusedXmlException, ValueError):
        return None
    ns, name = split_tag(root.tag)
    return root if name == "math" and ns in ("", MATHML_NS) else None


def _surely_accepted(root: XmlElement) -> bool:
    """Is `_rebuilt` certain to take this tree, seen before the rewriting, which is most of its
    time? Every element is one of the allowed ones, the tree is small and shallow, and some
    element's text has a letter or a digit. `normal_form` keeps all three: it makes allowed
    elements only, and what it joins or takes away leaves the letters and digits. Two things it
    does not keep are no quick yes: what stands inside a token it takes away, and the depth of a
    row of degree signs, each of which goes around the one before. False says nothing: the
    equation is then rebuilt to find out."""
    size, spoken, level = 0, False, list(root)
    for _ in range(SURE_DEPTH):
        if not level:
            return spoken and size <= SURE_SIZE
        below: list[XmlElement] = []
        for node in level:
            if node.tag not in _SURE_TAGS:
                return False
            text = node.text or ""
            if (said := text.strip()) and (len(node) or said in _DEGREES):
                return False
            size += 1 + len(text)
            spoken = spoken or _LETTER_OR_DIGIT.search(text) is not None
            below.extend(node)
        level = below
    return False


def _rebuilt(root: XmlElement) -> str | None:
    """What is written inside the root of an untrusted `math` tree, rewritten in place, or None
    if it cannot be shown: all that decides whether the page takes it."""
    normal_form(root)
    writer = _MathWriter()
    try:
        inner = writer.children(root, depth=1)
    except (_Unusable, RecursionError):
        return None
    if not writer.has_text:  # nothing a screen reader could speak
        return None
    return inner


Cleaned = dict[str, str | None]  # by `_cleaned_key`: the clean MathML, without an id; None: refused
# What the render before this one cleaned, and what this one has (`cleaned_before`).
_CLEANED: ContextVar[tuple[Mapping[str, str | None], Cleaned] | None] = ContextVar(
    "cleaned_equations", default=None
)


@contextlib.contextmanager
def cleaned_before(before: Mapping[str, str | None]) -> Generator[Cleaned]:
    """The equations of a page rendered inside are taken from `before`, what this gave when the
    document was last rendered, and only the others are cleaned. Gives those of this page and no
    others, so an equation that left the document leaves with the next render.

    What an equation becomes depends on its MathML, where it is placed and this code, on no
    setting, language or course. The caller keeps `before` in memory only (it is the document's
    text) and lets it go with the document."""
    now: Cleaned = {}
    token = _CLEANED.set((before, now))
    try:
        yield now
    finally:
        _CLEANED.reset(token)


def _cleaned_key(display: str, mathml: str) -> str:
    return hashlib.sha256(f"{display}:{mathml}".encode("utf-8", "surrogatepass")).hexdigest()


def accepts_mathml(mathml: str) -> bool:
    """Does `sanitize_mathml` write this MathML? The same rules, without the reading it adds to
    what it writes, for callers that only count."""
    if (cleaned := _CLEANED.get()) is not None:
        for display in ("inline", "block"):  # display does not change what is accepted
            key = _cleaned_key(display, mathml)
            for known in reversed(cleaned):
                if key in known:
                    return known[key] is not None
    root = _parsed(mathml)
    return root is not None and (_surely_accepted(root) or _rebuilt(root) is not None)


def sanitize_mathml(
    mathml: str,
    *,
    display: Display,
    element_id: str | None = None,
) -> str | None:
    """Re-serialise MathML from an allowlisted tree, or None if it cannot be shown.

    The input comes from a converter fed by model output, or from a reviewer's edit, so
    it is untrusted. It is parsed with defusedxml (no DTDs, entities or external
    references), and only allowlisted presentation elements and attributes are written
    back, with all text escaped. Unknown attributes are dropped; an unknown element
    rejects the whole equation (the caller then shows the original image). `display`
    is forced to where the equation is placed; `element_id` becomes the root id.
    """
    if (cleaned := _CLEANED.get()) is None:
        written = _cleaned(mathml, display)
    else:
        before, now = cleaned
        key = _cleaned_key(display, mathml)
        if key not in now:
            now[key] = before[key] if key in before else _cleaned(mathml, display)
        written = now[key]
    if written is None or not element_id:
        return written
    start = f'<math display="{display}"'
    return f'{start} id="{escape_text(element_id)}"{written[len(start) :]}'


def _cleaned(mathml: str, display: Display) -> str | None:
    """`sanitize_mathml` without an id."""
    root = _parsed(mathml)
    inner = None if root is None else _rebuilt(root)
    if root is None or inner is None:
        return None
    hints = spoken_hints(root)  # what Listen reads as a unit, MathCAT is told is one
    if hints:
        writer = _MathWriter(hints=hints)
        inner = writer.children(root, depth=1)
    intent = root.get("intent", "")
    intent_attr = f' intent="{intent}"' if intent_allowed(intent) else ""  # one of the two values
    return f'<math display="{display}"{intent_attr}>{inner}</math>'

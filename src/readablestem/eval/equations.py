r"""Equation scoring: MathML normalisation, exact match and tree-edit-distance similarity.

Ground truth is OpenStax presentation MathML. Predictions are either MathML or LaTeX
(converted by the product's converter, `validate.safe_latex_to_mathml`). Both sides go
through the same `normalize()` so that differences in markup style do not count as errors,
while differences in the maths do.

Normalisation (strict, the default):
1. Drop namespaces, `semantics` wrappers, `annotation`/`annotation-xml`, and
   invisible layout elements (`mspace`, `mphantom`, `maligngroup`, `malignmark`).
2. `mfenced` becomes an `mrow` with explicit `mo` fences and separators.
3. `mathvariant` is inherited: on `mstyle` (or any other non-token element) it is pushed
   down to every token inside (`mi`, `mn`, `mo`, `mtext`, `ms`) that has no
   `mathvariant` of its own, as MathML specifies. OpenStax writes every bold vector as
   `<mstyle mathvariant="bold"><mi>d</mi></mstyle>`; latex2mathml writes `\mathbf{d}`
   as `<mi>U+1D41D</mi>`. Both end up as `<mi mathvariant="bold">d</mi>`.
4. `mstyle`, `mpadded` and `merror` then become plain, attribute-free `mrow` (styling
   only), so rule 8 can flatten or unwrap them.
5. Keep only meaning-bearing attributes (`mathvariant` on tokens, `linethickness`,
   `notation`, `rowspan`, `columnspan`) and serialise them in sorted order.
6. Token text: Unicode NFC, trimmed, whitespace collapsed; ASCII "-" and "'" in `mo`
   become U+2212 and U+2032; math alphanumerics (e.g. U+1D42F bold v) become the base
   letter plus `mathvariant`; invisible operators (U+2061-U+2064) are removed.
7. Redundant `mathvariant` defaults are removed after inheritance (single-letter `mi`
   is italic, other tokens are normal).
8. `mrow` is flattened inside elements that take any number of children (an "inferred
   mrow": math, mrow, msqrt, mtd, menclose). In fixed-arity slots (mfrac, msub, ...),
   a one-child `mrow` is replaced by its child.

Lenient mode additionally treats `mi`, `mn` and `mtext` as the same token type (OpenStax
often writes subscripts as `<mtext>0</mtext>` where LaTeX gives `<mn>0</mn>`) and drops
trailing sentence punctuation (".", ",", ";") at the end of the equation: a final
punctuation-only token of any type (`<mo>.</mo>` or `<mtext>.</mtext>`), or a final
punctuation mark at the end of the last text token (`<mtext>km/h.</mtext>`), including
inside the last cell of a final `mtable`.

It also joins a compound unit written as one text token for each part (`m`, `/`, `s`), which is
how the converter marks units, into the one text OpenStax has (`m/s`).

Known gaps (not normalised; see tests/fixtures/sample_latex_predictions.jsonl):
OpenStax sometimes packs operators into text (`<mtext>time =</mtext>`,
`<mtext>m/s)(46 s)</mtext>`), which LaTeX writes as text plus `<mo>`. Whether lenient
mode should split text on operators is an open scoring decision (ADR 0001, question 3);
this scorer stays as it is, and `eval.equations_v2` (a stream comparison that splits
packed text and unifies look-alike characters) reports the answer beside it as a labelled
secondary.
"""

from __future__ import annotations

import html.entities
import re
import unicodedata
import xml.etree.ElementTree as ET
from dataclasses import asdict, dataclass

from readablestem.core.mathchars import FUNCTION_APPLICATION, is_name_text, is_positive_width
from readablestem.core.mathml_intent import ALIGNED_ROWS, CASES, SLASHED, TYPED_EMPTY_CELL
from readablestem.eval.ted import Node, tree_edit_distance

MATHML_NS = "http://www.w3.org/1998/Math/MathML"

TOKEN_TAGS = {"mi", "mn", "mo", "mtext", "ms"}
# Elements whose children form an implicit row (any number of children).
INFERRED_MROW_TAGS = {"math", "mrow", "msqrt", "mtd", "menclose"}
# Styling-only wrappers: treated as a plain row.
TRANSPARENT_TAGS = {"mstyle", "mpadded", "merror"}
# Removed entirely (with their content).
DROP_TAGS = {"annotation", "annotation-xml", "mspace", "mphantom", "maligngroup", "malignmark"}
KEEP_ATTRS = {"mathvariant", "linethickness", "notation", "rowspan", "columnspan"}
INVISIBLE_OPERATORS = {FUNCTION_APPLICATION, "\u2062", "\u2063", "\u2064"}  # app, times, sep, plus
# Set on the token (or script) a function application followed, when `normalize` is asked to
# keep it (`for_speech`): the speech reads it, so a name applied to an argument is not
# read as a unit.
APPLIED = "applied"
# Set, under `for_speech`, on the token a thin or wider space (`\,`, `\quad`) follows:
# between two units it is a product ("kg m").
SPACED = "spaced"
WIDE = "wide"  # its value after half an em of space or more; "true" after less
WIDE_EM = 0.5  # (more than any one space inside a formula; two typed together are a gap)
_EM_WIDTH = re.compile(r"(\d*\.?\d+)em")
# Set, under `for_speech`, on the token an invisible times (U+2062) follows: the markup says two
# things are multiplied, so two units it parts are a product ("m s", not "ms"). Only units read
# it: a chemical formula keeps its own reading, and a converter writes the times inside one.
TIMES = "times"
INVISIBLE_TIMES = "⁢"
# Kept, under `for_speech`, on a token that has it: where the token stood in the MathML the
# speech was given, so a reading can say which of the page's tokens it took as a unit
# (`pipeline.speech.spoken_hints`). Nothing else writes it.
SOURCE = "data-source-token"
# Kept, under `for_speech`, on a node of a row the shaping found to be chemistry
# (`pipeline.chem_mathml`, the one place that decides it): the speech reads the answer.
CHEMISTRY = "data-chemistry"
# Kept, under `for_speech`, on a text the speech found to be a word (`In ` before `NH_3`): the
# space that says so is not kept, and without it the letters are an element's symbol.
WORD = "data-word"
# Kept, under `for_speech`, on a sign that was alone in braces (`{=}`): a line set close to what
# it stands between, and no relation or sum.
TIGHT = "data-tight"
ZERO_WIDTH = dict.fromkeys(map(ord, "\u200b\u200c\u200d\ufeff"), None)
MO_ASCII_MAP = {"-": "\u2212", "'": "\u2032"}  # minus sign, prime
TRAILING_PUNCT = {".", ",", ";"}

# Unicode name fragment (after "MATHEMATICAL ") -> MathML mathvariant value.
_MATH_ALNUM_VARIANTS = [
    ("SANS-SERIF BOLD ITALIC ", "sans-serif-bold-italic"),
    ("SANS-SERIF BOLD ", "bold-sans-serif"),
    ("SANS-SERIF ITALIC ", "sans-serif-italic"),
    ("SANS-SERIF ", "sans-serif"),
    ("BOLD ITALIC ", "bold-italic"),
    ("BOLD SCRIPT ", "bold-script"),
    ("BOLD FRAKTUR ", "bold-fraktur"),
    ("BOLD ", "bold"),
    ("ITALIC ", "italic"),
    ("SCRIPT ", "script"),
    ("FRAKTUR ", "fraktur"),
    ("DOUBLE-STRUCK ", "double-struck"),
    ("MONOSPACE ", "monospace"),
]

_NAMED_ENTITY = re.compile(r"&([A-Za-z][A-Za-z0-9]*);")
_XML_ENTITIES = {"lt", "gt", "amp", "quot", "apos"}


class MathMLError(ValueError):
    """Raised when input cannot be parsed as MathML or converted from LaTeX."""


# --------------------------------------------------------------------------- parsing


def _replace_html_entities(text: str) -> str:
    """Turn HTML named entities (e.g. &nbsp;) into characters; XML parsers reject them."""

    def repl(match: re.Match[str]) -> str:
        name = match.group(1)
        if name in _XML_ENTITIES:
            return match.group(0)
        char = html.entities.html5.get(name + ";")
        if char is None:
            return match.group(0)
        return {"<": "&lt;", "&": "&amp;", ">": "&gt;"}.get(char, char)

    return _NAMED_ENTITY.sub(repl, text)


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1] if isinstance(tag, str) else ""


def _strip_namespaces(elem: ET.Element) -> None:
    for node in elem.iter():
        node.tag = _local(node.tag)
        for key in list(node.attrib):
            if key.startswith("{") or key.startswith("xmlns"):
                del node.attrib[key]


def parse_mathml(source: str | ET.Element) -> ET.Element:
    """Parse MathML text (or copy an element) into a namespace-free tree rooted at <math>."""
    if isinstance(source, ET.Element):
        root = ET.fromstring(ET.tostring(source, encoding="unicode"))
    else:
        try:
            root = ET.fromstring(_replace_html_entities(source.strip()))
        except ET.ParseError as exc:
            raise MathMLError(f"not well-formed MathML: {exc}") from exc
    _strip_namespaces(root)
    if root.tag != "math":
        wrapper = ET.Element("math")
        wrapper.append(root)
        root = wrapper
    return root


def latex_to_mathml(latex: str, display: str = "inline") -> str:
    """LaTeX -> MathML by the product's converter (`validate.safe_latex_to_mathml`), so a
    prediction in LaTeX is scored as the student receives it. Raises `MathMLError` when the
    product's converter refuses the input. The import is inside the function because
    `pipeline.speech` imports this module."""
    from readablestem.pipeline.validate import safe_latex_to_mathml

    try:
        return safe_latex_to_mathml(latex, display)
    except Exception as exc:  # LatexConversionError, and a bad `display`
        raise MathMLError(f"could not convert {latex!r}: {exc}") from exc


# ------------------------------------------------------------------ normalisation


def _token_text(elem: ET.Element) -> str:
    text = unicodedata.normalize("NFC", "".join(elem.itertext()))
    text = text.translate(ZERO_WIDTH).replace("\u00a0", " ")
    return " ".join(text.split())


def _char_variant(ch: str) -> str | None:
    name = unicodedata.name(ch, "")
    if not name.startswith("MATHEMATICAL "):
        return None
    rest = name[len("MATHEMATICAL ") :]
    for prefix, variant in _MATH_ALNUM_VARIANTS:
        if rest.startswith(prefix):
            return variant
    return None


def _split_math_alphanumeric(text: str) -> tuple[str, str | None]:
    """U+1D42F (bold small v) -> ('v', 'bold'); a run of same-style letters too:
    U+1D41A U+1D42F U+1D420 ('avg' in bold) -> ('avg', 'bold'), as `\\mathbf{avg}` or a
    bold <mtext> gives, and so does a number, whose point and commas have no style.
    (text, None) when any character is unstyled or the styles mix."""
    chars = [ch for ch in text if not (ch.isspace() or ch in ".,")]
    if not chars:
        return text, None
    variants = {_char_variant(ch) for ch in chars}
    if len(variants) != 1 or None in variants:
        return text, None
    return unicodedata.normalize("NFKC", text), variants.pop()


def _normalize_attrs(elem: ET.Element) -> dict[str, str]:
    attrs = {}
    for key, value in elem.attrib.items():
        if key not in KEEP_ATTRS:
            continue
        value = value.strip()
        if key in {"mathvariant", "notation"}:
            value = " ".join(value.lower().split())
        if key == "linethickness" and re.fullmatch(r"0+(\.0+)?([a-z]{2}|%)?", value):
            value = "0"
        attrs[key] = value
    return attrs


def _fenced_to_mrow(elem: ET.Element) -> ET.Element:
    row = ET.Element("mrow")
    open_ = elem.get("open", "(")
    close = elem.get("close", ")")
    separators = "".join(elem.get("separators", ",").split())
    children = list(elem)
    if open_:
        ET.SubElement(row, "mo").text = open_
    for index, child in enumerate(children):
        row.append(child)
        if index < len(children) - 1 and separators:
            sep = separators[min(index, len(separators) - 1)]
            ET.SubElement(row, "mo").text = sep
    if close:
        ET.SubElement(row, "mo").text = close
    return row


def _multiscripts_to_row(elem: ET.Element) -> ET.Element:
    """`mmultiscripts` (the shape `pipeline.chem_mathml` writes a nuclide in, for a screen
    reader's chemistry rules) as the answer keys write it: an empty-based script holding the
    prefix numbers, then the base with its own scripts. Our shape only, so no recorded gold
    changes."""
    kids = list(elem)
    names = [k.tag for k in kids[1:]]
    split = names.index("mprescripts") if "mprescripts" in names else len(names)
    post, pre = kids[1 : 1 + split], kids[2 + split :]

    row = ET.Element("mrow")
    for sub, sup in zip(pre[0::2], pre[1::2], strict=False):
        has_sub, has_sup = sub.tag != "none", sup.tag != "none"
        if has_sub or has_sup:
            tag = "msubsup" if has_sub and has_sup else "msub" if has_sub else "msup"
            script = ET.SubElement(row, tag)
            script.append(ET.Element("mrow"))
            script.extend(c for c, keep in ((sub, has_sub), (sup, has_sup)) if keep)
    base = kids[0]
    for sub, sup in zip(post[0::2], post[1::2], strict=False):
        has_sub, has_sup = sub.tag != "none", sup.tag != "none"
        if has_sub or has_sup:
            tag = "msubsup" if has_sub and has_sup else "msub" if has_sub else "msup"
            wrapped = ET.Element(tag)
            wrapped.append(base)
            wrapped.extend(c for c, keep in ((sub, has_sub), (sup, has_sup)) if keep)
            base = wrapped
    row.append(base)
    return row


def _is_empty_token(elem: ET.Element) -> bool:
    return elem.tag in TOKEN_TAGS and not elem.text


def _is_application(elem: ET.Element) -> bool:
    return elem.tag == "mo" and (elem.text or "").strip() == FUNCTION_APPLICATION


def _mark_applied(node: ET.Element) -> None:
    """Set `APPLIED` on the token a function application follows (inside a plain `mrow`)."""
    while node.tag == "mrow" and len(node) and not node.attrib:
        node = node[-1]
    node.set(APPLIED, "true")
    if node.tag in {"msub", "msup", "msubsup", "munder", "mover", "munderover"} and len(node):
        _mark_applied(node[0])  # `\Pr_x f`: the name under the script is the applied one


def _is_space(elem: ET.Element) -> bool:
    """An `mspace` with a positive width (a negative one pulls two tokens together), or a
    token of nothing but a space (`<mtext> </mtext>`, how a book writes `300 K`)."""
    if elem.tag == "mspace":
        return is_positive_width(elem.get("width"))
    return elem.tag in TOKEN_TAGS and not _token_text(elem) and bool("".join(elem.itertext()))


def _leads_with_space(elem: ET.Element) -> bool:
    """A token whose text starts with a space the writer typed (`\\text{ K}`, `<mtext> K</mtext>`,
    a no-break space): the space is before it, as a token of a space alone is."""
    if elem.tag not in TOKEN_TAGS:
        return False
    text = "".join(elem.itertext()).translate(ZERO_WIDTH)
    return text[:1].isspace() and bool(text.strip())


def _mark_spaced(node: ET.Element, mark: str = SPACED, value: str = "true") -> None:
    while node.tag == "mrow" and len(node) and not node.attrib:
        node = node[-1]
    node.set(mark, value)


def _space_width(elem: ET.Element) -> float:
    """How many em a space takes (one typed as text: a quarter)."""
    if elem.tag != "mspace":
        return 0.25
    em = _EM_WIDTH.fullmatch((elem.get("width") or "").strip())
    return float(em[1]) if em else 0.0


def _normalize_node(
    elem: ET.Element, inherited_variant: str | None = None, for_speech: bool = False
) -> ET.Element | None:
    """Return a normalised copy of `elem`, or None when it should be dropped.

    `inherited_variant` is the nearest ancestor's `mathvariant` (e.g. from `mstyle`).
    `for_speech`: a function application is dropped like every invisible operator, but
    the sibling before it is marked `APPLIED`.
    """
    tag = elem.tag
    if tag in DROP_TAGS:
        return None
    if tag == "semantics":
        for child in elem:
            if child.tag not in {"annotation", "annotation-xml"}:
                return _normalize_node(child, inherited_variant, for_speech)
        return None
    if tag == "mfenced":
        return _normalize_node(_fenced_to_mrow(elem), inherited_variant, for_speech)
    if tag == "mmultiscripts" and len(elem):
        return _normalize_node(_multiscripts_to_row(elem), inherited_variant, for_speech)

    attrs = _normalize_attrs(elem)
    if for_speech and elem.get(SOURCE):
        attrs[SOURCE] = elem.get(SOURCE, "")  # where the token stood (`SOURCE`)
    if for_speech and elem.get(CHEMISTRY):
        attrs[CHEMISTRY] = "true"
    if for_speech:
        attrs |= {mark: "true" for mark in (WORD, TIGHT) if elem.get(mark)}
    if for_speech and tag == "mtd" and elem.get(TYPED_EMPTY_CELL):
        attrs[TYPED_EMPTY_CELL] = "true"  # an entry the writer left empty, not spacing
    if for_speech and tag == "mtable" and elem.get(ALIGNED_ROWS):
        attrs[ALIGNED_ROWS] = elem.get(ALIGNED_ROWS, "")  # the converter's record, or the guess
    if for_speech and tag == "mtable" and elem.get(CASES):
        attrs[CASES] = elem.get(CASES, "")  # the converter's record of a `cases` environment
    if for_speech and tag == "menclose" and elem.get(SLASHED):
        attrs[SLASHED] = "true"  # a slash that is notation, not work struck out
    for lines in ("columnlines", "rowlines"):  # an augmented bar, the rules between blocks
        if for_speech and tag == "mtable" and elem.get(lines):
            attrs[lines] = " ".join(elem.get(lines, "").split())

    if tag in TOKEN_TAGS:
        out = ET.Element(tag, attrs)
        text = _token_text(elem)
        text, variant = _split_math_alphanumeric(text)
        # Precedence: the token's own attribute, then a styled character, then inherited.
        if "mathvariant" not in out.attrib:
            if variant:
                out.set("mathvariant", variant)
            elif inherited_variant:
                out.set("mathvariant", inherited_variant)
        if tag == "mo":
            if text and all(ch in INVISIBLE_OPERATORS for ch in text):
                return None
            text = MO_ASCII_MAP.get(text, text)
        out.text = text
        if tag == "mo" and "mathvariant" not in out.attrib and is_name_text(text):
            out.tag = "mi"  # one name, whichever token the key writes it in
        # Drop default mathvariant values.
        mv = out.get("mathvariant")
        if (tag == "mi" and len(text) == 1 and mv == "italic") or (
            mv == "normal" and not (tag == "mi" and len(text) == 1)
        ):
            del out.attrib["mathvariant"]
        return out

    # mathvariant only means something on tokens; elsewhere it is inherited downwards.
    own_variant = attrs.pop("mathvariant", None)
    if own_variant is not None:
        inherited_variant = own_variant
    if tag in TRANSPARENT_TAGS:
        tag, attrs = "mrow", {}
    out = ET.Element(tag, attrs)

    children: list[ET.Element] = []
    gap = 0.0  # em of space since the last child kept
    for child in elem:
        kept = _normalize_node(child, inherited_variant, for_speech)
        gap = gap + _space_width(child) if _is_space(child) else 0.0
        if (
            for_speech
            and children
            and kept is not None
            and (_is_space(child) or _leads_with_space(child))
        ):
            _mark_spaced(children[-1])
        if kept is not None:
            children.append(kept)
        elif for_speech and children and _is_application(child):
            _mark_applied(children[-1])
        elif (
            for_speech and children and child.tag == "mo" and _token_text(child) == INVISIBLE_TIMES
        ):
            _mark_spaced(children[-1], TIMES)
        elif for_speech and children and _is_space(child):
            _mark_spaced(children[-1], value=WIDE if gap >= WIDE_EM else "true")

    if tag in INFERRED_MROW_TAGS:
        flat: list[ET.Element] = []
        for child in children:
            if child.tag == "mrow" and not child.attrib:
                flat.extend(child)
            elif not _is_empty_token(child):
                flat.append(child)
        children = flat
    else:
        # Fixed-arity element (mfrac, msub, munderover, mtable, mtr, ...).
        children = [
            child[0] if child.tag == "mrow" and not child.attrib and len(child) == 1 else child
            for child in children
        ]
    out.extend(children)
    return out


# Containers whose last child is the visual end of the equation.
_UNIT_SIGNS = {"/", "\u00b7", "\u22c5"}
_TRAILING_CONTAINERS = {"math", "mrow", "mtable", "mtr", "mtd"}


def _strip_trailing_punctuation(node: ET.Element) -> None:
    """Drop sentence punctuation at the very end of the equation (lenient mode only)."""
    while len(node):
        last = node[-1]
        if last.tag in _TRAILING_CONTAINERS:
            _strip_trailing_punctuation(last)
            return
        if last.tag not in TOKEN_TAGS | {"tok"}:
            return
        text = last.text or ""
        if text and all(ch in TRAILING_PUNCT or ch.isspace() for ch in text):
            node.remove(last)
            continue
        if last.tag in {"mtext", "tok"} and text[-1:] in TRAILING_PUNCT:
            last.text = text.rstrip("".join(TRAILING_PUNCT)).rstrip()
        return


def _join_units(row: ET.Element) -> None:
    """A compound unit the converter wrote as one token a part (`m`, `/`, `s`) is one text again,
    as OpenStax writes it (`m/s`, `m/s north`)."""
    kept: list[ET.Element] = []
    for node in list(row):
        text = node.tag == "mtext"
        if text and len(kept) > 1 and kept[-1].text in _UNIT_SIGNS and kept[-2].tag == "mtext":
            sign = kept.pop()
            kept[-1].text = f"{kept[-1].text}{sign.text}{node.text}"
        elif text and kept and kept[-1].tag == "mtext":
            kept[-1].text = f"{kept[-1].text} {node.text}"
        else:
            kept.append(node)
    row[:] = kept


def _apply_lenient(root: ET.Element) -> None:
    for node in root.iter():
        if node.tag in {"math", "mrow", "mtd"}:  # a script's base and script are not one text
            _join_units(node)
    for node in root.iter():
        if node.tag in {"mi", "mn", "mtext"}:
            node.tag = "tok"
    _strip_trailing_punctuation(root)


def normalize(
    source: str | ET.Element, *, lenient: bool = False, for_speech: bool = False
) -> ET.Element:
    """Return a normalised MathML tree rooted at <math> (see module docstring).
    `for_speech` marks the token a function application follows (`APPLIED`); the scores
    never set it, so the application changes no comparison."""
    root = _normalize_node(parse_mathml(source), None, for_speech)
    if root is None:  # pragma: no cover - parse_mathml always returns <math>
        root = ET.Element("math")
    if lenient:
        _apply_lenient(root)
    return root


def canonical(source: str | ET.Element, *, lenient: bool = False) -> str:
    """Canonical string: normalised tree, sorted attributes, no whitespace between tags."""
    return _serialize(normalize(source, lenient=lenient))


def _escape(text: str) -> str:
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def _serialize(elem: ET.Element) -> str:
    attrs = "".join(
        f' {key}="{_escape(value).replace(chr(34), "&quot;")}"'
        for key, value in sorted(elem.attrib.items())
    )
    inner = _escape(elem.text or "") if len(elem) == 0 else "".join(_serialize(c) for c in elem)
    return f"<{elem.tag}{attrs}>{inner}</{elem.tag}>"


def to_tree(elem: ET.Element) -> Node:
    """Convert a normalised element into a TED tree. Labels include attributes and text."""
    label = elem.tag
    if elem.attrib:
        label += "[" + ",".join(f"{k}={v}" for k, v in sorted(elem.attrib.items())) + "]"
    if len(elem) == 0 and elem.text:
        label += ":" + elem.text
    return Node(label, [to_tree(child) for child in elem])


# ------------------------------------------------------------------------ scoring


@dataclass
class EquationScore:
    exact_strict: bool
    exact_lenient: bool
    ted: int
    teds: float
    gold_nodes: int
    pred_nodes: int
    error: str | None = None

    def to_dict(self) -> dict:
        return asdict(self)


def score_mathml(pred: str | ET.Element, gold: str | ET.Element) -> EquationScore:
    """Score predicted MathML against gold MathML."""
    gold_strict = normalize(gold)
    gold_tree = to_tree(gold_strict)
    try:
        pred_strict = normalize(pred)
    except MathMLError as exc:
        return EquationScore(False, False, gold_tree.size(), 0.0, gold_tree.size(), 0, str(exc))
    pred_tree = to_tree(pred_strict)
    distance = tree_edit_distance(pred_tree, gold_tree)
    largest = max(pred_tree.size(), gold_tree.size())
    return EquationScore(
        exact_strict=_serialize(pred_strict) == _serialize(gold_strict),
        exact_lenient=canonical(pred, lenient=True) == canonical(gold, lenient=True),
        ted=distance,
        teds=max(0.0, 1.0 - distance / largest),
        gold_nodes=gold_tree.size(),
        pred_nodes=pred_tree.size(),
    )


def score_latex(pred_latex: str, gold: str | ET.Element) -> EquationScore:
    """Convert predicted LaTeX to MathML, then score. Conversion failure scores zero."""
    try:
        pred = latex_to_mathml(pred_latex)
    except MathMLError as exc:
        gold_size = to_tree(normalize(gold)).size()
        return EquationScore(False, False, gold_size, 0.0, gold_size, 0, str(exc))
    return score_mathml(pred, gold)


def summarize(scores: list[EquationScore]) -> dict:
    """Aggregate scores. Rates are over all items, errors included."""
    n = len(scores)
    if n == 0:
        return {"n": 0}
    return {
        "n": n,
        "exact_strict": sum(s.exact_strict for s in scores) / n,
        "exact_lenient": sum(s.exact_lenient for s in scores) / n,
        "mean_teds": sum(s.teds for s in scores) / n,
        "errors": sum(s.error is not None for s in scores),
    }

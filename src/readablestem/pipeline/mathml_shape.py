"""Small shape fixes for all maths, so a screen reader that follows the markup says the right
thing (docs/output.md, "Shape for screen readers"). Chemistry has its own module
(`chem_mathml`). Both run at the one place MathML is made from LaTeX
(`validate.safe_latex_to_mathml`).

- **The degree sign.** `^\\circ` is converted to the ring operator (U+2218), which Speech Rule
  Engine (MathJax, ChromeVox) says "composed with" or "ring". A ring raised on a symbol is the
  degree sign (U+00B0), which both MathCAT and Speech Rule Engine say as "degrees". The ring
  stays where it is an operator between two things (`f \\circ g`).
- **Overline and underline.** `\\overline` and `\\underline` use the horizontal bar (U+2015),
  which Speech Rule Engine says as "quotation dash". The macron (U+00AF, over) and the low line
  (U+005F, under) are the accents MathML names for them and are read as "bar".
- **Labelled arrows.** `\\xrightarrow{label}` is converted to an arrow in an `mstyle` with the
  label in an `mpadded` and an `mspace`. MathCAT's chemistry rules fail on that wrapper
  ("Pattern match/replacement failure") and the reader says nothing for the whole equation. The
  arrow and the label are put directly in the `mover` or `munder`, which a browser draws the same
  (the arrow stretches to the label).
- **A struck relation.** `\\not=` and `\\not\\perp` are converted to a slash in a zero-width
  `mpadded` and then the relation, two things that read as "solidus" and "equals". They are
  joined into one operator: the relation with the combining long solidus overlay (U+0338), as the
  single negated character where Unicode has one (`\\not=` is U+2260, `\\not\\in` U+2209) and the
  pair where it does not (`\\not\\perp`). `\\nleq` and the like are already one character.
- **Operators left as identifiers.** `\\pm`, `:`, `\\ldots`, `\\langle` and `\\rangle` come out as
  `<mi>`, which a browser sets without the spacing of an operator (about 0.44 em narrower for
  `a \\pm b`, 0.17 em for `f : A`, 0.55 em for `a \\ldots b`), so they are `<mo>`. Neither the
  speech here nor either engine reads them differently; the percent sign is `<mi>` too and
  is drawn and read the same as `<mo>`, so it stays as it is. The prime is an operator
  (`normal_form`, rule 4).
- **A sized null delimiter.** `\\left.` and `\\right.` are converted to an empty fence, which
  draws and says nothing. `\\Big.`, `\\bigl.`, `\\Bigr.` and `\\middle.` are converted to an `mo`
  that holds a period, drawn and read as one ("period"). It is the same empty fence.

**The normal form** (`normal_form`) is the one list of rules every `<math>` of a student page
follows, whoever wrote it (the LaTeX converter, LaTeXML, the Word reader). It runs where MathML
is made (`validate.safe_latex_to_mathml`, `web.mathml.sanitize_mathml` for a source's own
MathML), so the speech is made from it, and again where it is written into a page
(`safe_html.sanitize_mathml`), so MathML stored before a rule existed is written the same
way. It is idempotent and changes no stored record.

1. A function name is one identifier. A run of single letters in a row (never a script's base
   and subscript, which are two places) that spells a name of TeX's list
   (`core.tex_functions`, the one list every module reads: `sin`, `log`, `lim`, `max`) is the
   same token `\\sin` or `\\max` writes, always an
   `<mi>`; a name of two letters or more written as an `<mo>` (`\\operatorname`, `\\det`)
   becomes `<mi>` too (one letter, and the words that join two things, `mod`, `and`, `iff`,
   stay operators: `core.mathchars.WORD_OPERATORS`). An upright run (`\\mathrm{sin}`) always;
   an italic run (`sin x` typed in maths) only for a lower-case name of three letters or
   more, since `Pr` may be the Prandtl number and an italic `ln` a length times a count.
   `Pr` is a name like the others: `\\Pr`, `\\operatorname{Pr}` and `\\mathrm{Pr}` are one
   `<mi>Pr</mi>`; the speech reads it as the function when it is applied or written as an
   operator, and spells it ("P r") when nothing says function or element. A name applied to
   an argument gets the function application U+2061 after it (`mark_function_names`, decided by
   `applies_to_argument`, which the speech asks again of the MathML it is given): one the
   markup made an operator (`\\min`) before any argument, one written as letters
   (`\\mathrm{min}`, `\\mathit{min}`) only when a group opens after it (a bracket, a `\\left(`
   group, a bar: `2\\mathrm{min}(a,b)`), so `5\\,\\mathrm{min}` stays minutes. A chemical formula
   (`intent`) has none.
2. A bold number is written in bold digits: `\\mathbf{0}` is the zero vector, and the bold
   values of a list may be the answer. A number in a script is an index (`\\mathbf{F_1}` is
   `\\mathbf{F}_1`): plain digits. No `mathvariant` is left on an `mn` but a double-struck
   one's.
3. A `mathvariant` on an operator says nothing and goes.
4. A prime in a superscript is an `<mo>`.
5. Every `mtable` the LaTeX converter makes says what it is, `data-aligned-rows`: "true" for
   the rows of one equation (`aligned`, `align`, `split`, `gathered`, the environments it
   rewrites to an `array`), "false" for an entry table (a matrix, an `array`, `cases`). The
   speech and the typed empty cells read the record, so there is one decision, made where the
   environment is known. MathML with no record (a book's, one stored before the record) gets
   a guess, `_guess_aligned`: columns aligned right and left or centered in a table that is the
   whole equation, or a cell that starts with a relation. A cell the writer typed empty in an
   entry table is `data-typed-empty` (`mark_typed_empty_cells`).
6. A degree sign is on what it measures. `25\\,^\\circ\\mathrm{C}` puts it on an empty base,
   which MathCAT (NVDA, JAWS) reads "25 cap c pre super degrees": a degree sign on an empty
   base before C or F is one upright token with the letter (`<mi>°C</mi>`, "degrees
   celsius"), and one after a number (and a space) is the number's superscript, as
   `30^\\circ` writes it ("30 degrees") (`_fold_degrees`); one typed after a letter (`E°`) is
   raised on it, as `E^\\circ` is. Kelvin takes no degree sign, and a
   nuclide's numbers on an empty base (`{}^{12}\\mathrm{C}`) stay: both engines read them.
7. Nothing in a quantity is a function. A unit or species written upright or as text, with a
   number and a space before it (`4.7\\,\\mathrm{g}\\,\\mathrm{K}`, `28.35 g glycine`), and a
   group right after it, is multiplied by the group: the invisible times U+2062 goes between
   them (`mark_quantity_products`). MathCAT reads a word, or a letter before a one-term
   group, as a function of it ("cap k of", "glycine of"); the speech here reads both the same
   either way. `f(x)`, `N(t)` and `\\mathrm{Var}(X)`, with no quantity before them, are left
   as they are.
8. A unit with a Greek letter is one unit. `\\mu` and `\\Omega` are typed in maths, outside the
   text group that holds the rest (`5\\,\\mu\\text{m}`, `10\\,\\text{k}\\Omega`), and come out as an
   italic variable beside a word. In a measurement (a number, then units and what parts them;
   a fraction of units too) a micro sign and the unit it touches, or a prefix and the ohm it
   touches, are one token (`µm`, `kΩ`), and an ohm alone after a space is upright
   (`_join_greek_units`). The joined prefix is the micro sign U+00B5: MathCAT does not know a
   unit that starts with the Greek letter. `5\\,\\mu m` (a variable and a variable), `\\mu mg` and
   `\\mu\\mathrm{N}` with no number before it are products and stay.
9. A compound unit typed as one text in a measurement (`3\\,\\text{m/s}^2`) is one text for each
   unit and an operator for each sign, with a power on the last unit (`_split_unit_texts`).
   MathCAT names one unit to a token, and spells the whole ("m/ss").
10. A script stands on what it belongs to. TeX hangs `^{18}` on whatever is typed before it: the
   minus of `^{16}\\mathrm{O}-^{18}\\mathrm{O}`, the delta of `\\delta^{18}\\mathrm{O}`, the bracket
   of `(\\alpha,\\gamma)^{19}\\mathrm{Ne}`. One that belongs to the element after it gets the empty
   base `{}^{18}` writes (`free_scripts`), so both spellings are one formula in the page, the
   exports and the speech. It runs before the chemistry too (`shape_general`), which makes the
   nuclide of it.

What was checked and needs no change: `mtable` rows and columns (pmatrix, bmatrix, vmatrix,
cases, aligned) are spoken as matrices, determinants, cases and lines by both engines, and
`\\lim` and `\\sum` limits are read as limits whether they are scripts or under- and
over-scripts (`tests/test_screenreader_shape.py` pins these readings when the engines are built).
"""

from __future__ import annotations

import copy
import re
import unicodedata
import xml.etree.ElementTree as ET
from collections.abc import Iterable

from readablestem.core.mathchars import (
    FUNCTION_APPLICATION,
    RELATIONS,
    is_name_text,
    is_positive_width,
    styled_char,
)
from readablestem.core.mathml_intent import (
    ALIGNED_ROWS,
    ALIGNMENT_MARK,
    ALLOWED_INTENTS,
    CASES,
    CASES_MARK,
    SLASHED,
    SPAN_MARK,
    TYPED_EMPTY_CELL,
)
from readablestem.core.tex_functions import FUNCTION_NAMES
from readablestem.pipeline.chem_mathml import ARROW_HEADS, has_evidence
from readablestem.pipeline.speech_nuclides import ELEMENTS, element_symbols, nuclide_words
from readablestem.pipeline.speech_units import is_unit_symbol, unit_words

RING = "∘"
DEGREE = "°"
HORIZONTAL_BAR = "―"
MACRON = "¯"
LOW_LINE = "_"
_OVER_UNDER = frozenset({"mover", "munder", "munderover"})
SOLIDUS_OVERLAY = "\u0338"
_BIG_SOLIDUS = "\u29f8"
# The operators the converter leaves as `<mi>` and a browser then sets without operator spacing.
_OPERATORS_AS_IDENTIFIERS = frozenset("±:…⟨⟩")


def _local(node: ET.Element) -> str:
    return node.tag.rsplit("}", 1)[-1]


def _only_child(node: ET.Element) -> ET.Element:
    return node[0] if _local(node) == "mrow" and len(node) == 1 else node


def _unwrap_arrow_base(node: ET.Element) -> None:
    """`mstyle(mo)` as the base of an over- or under-script -> the `mo`."""
    base = node[0]
    if _local(base) == "mstyle" and len(base) == 1 and _local(base[0]) == "mo":
        node[0] = base[0]


def _unwrap_label(node: ET.Element, index: int) -> None:
    """`mpadded(mrow(label), mspace)` -> the label (an `mrow` of one child -> the child)."""
    label = node[index]
    if _local(label) != "mpadded":
        return
    kids = [k for k in label if _local(k) != "mspace"]
    if len(kids) == 1:
        node[index] = _only_child(kids[0])


def _as_operator(node: ET.Element) -> str:
    """The tag of `node` with its local name `mo`, in the same namespace."""
    return node.tag[: len(node.tag) - len(_local(node))] + "mo"


def _is_strike(node: ET.Element) -> bool:
    """`mpadded(mtext "big solidus")`: how the converter writes the slash of `\\not`."""
    return (
        _local(node) == "mpadded"
        and len(node) == 1
        and _local(node[0]) == "mtext"
        and (node[0].text or "").strip() == _BIG_SOLIDUS
    )


def _join_struck_relations(parent: ET.Element) -> None:
    """A strike followed by a one-character relation -> one `mo` with the overlay on it."""
    index = 0
    while index + 1 < len(parent):
        relation = parent[index + 1]
        text = (relation.text or "").strip()
        if _is_strike(parent[index]) and _local(relation) in {"mo", "mi"} and len(text) == 1:
            joined = ET.Element(_as_operator(relation))
            joined.text = unicodedata.normalize("NFC", text + SOLIDUS_OVERLAY)
            parent[index : index + 2] = [joined]
        index += 1


def _record_slash(node: ET.Element) -> None:
    r"""What is struck twice over is how `validate` hands on a slash that is notation."""
    if _local(node) != "menclose" or len(node) != 1:
        return
    inner = _only_child(node[0])
    if _local(inner) == "menclose" and inner.get("notation") == node.get("notation"):
        node[:] = list(inner)
        node.set(SLASHED, "true")


def _is_sized_null_delimiter(node: ET.Element) -> bool:
    """The `mo` the converter writes for `\\Big.`, `\\bigl.`, `\\middle.` and the like: a period
    with a size (`minsize`, `maxsize`) or the fence of a `\\middle`. A period the reader wrote
    (`x.`, `\\ldotp`) carries none of these."""
    return (
        _local(node) == "mo"
        and (node.text or "").strip() == "."
        and (
            "minsize" in node.attrib
            or "maxsize" in node.attrib
            or (node.get("fence") == "true" and node.get("stretchy") == "true")
        )
    )


def shape_general(root: ET.Element) -> None:
    """Apply the fixes above to a converted `math` tree, in place."""
    free_scripts(root)
    for node in list(root.iter()):
        _join_struck_relations(node)
        _record_slash(node)
        if _is_sized_null_delimiter(node):
            node.text = ""
            node.set("stretchy", "true")
            node.set("fence", "true")
        if _local(node) == "mi" and (node.text or "") in _OPERATORS_AS_IDENTIFIERS:
            node.tag = _as_operator(node)
    for node in root.iter():
        tag = _local(node)
        if tag in _OVER_UNDER and len(node) >= 2:
            _unwrap_arrow_base(node)
            for index in range(1, len(node)):
                _unwrap_label(node, index)
        if tag in {"msup", "msubsup"} and len(node) >= 2:
            sup = _only_child(node[-1])
            if _local(sup) == "mo" and (sup.text or "").strip() == RING:
                sup.text = DEGREE
        elif tag in {"mover", "munder"} and len(node) == 2:
            bar = _only_child(node[1])
            if _local(bar) == "mo" and (bar.text or "").strip() == HORIZONTAL_BAR:
                bar.text = MACRON if tag == "mover" else LOW_LINE


# ------------------------------------------------------------------------------ normal form

# Letter styles browsers ignore on a MathML token. MathML Core (Chromium, and so most readers'
# browsers) draws only mathvariant="normal"; Firefox and Safari honour more. A bold
# \boldsymbol{\omega} that stays `<mi mathvariant="bold-italic">` is drawn as a plain
# italic omega there. Written as the Unicode bold code point, every maths font draws it
# bold and every screen reader says "bold omega". Latin letters already come out that way
# (\mathbf{d} is U+1D41D); Greek ones, which \mathbf and \boldsymbol turn into an
# attribute, digits, and what \mathscr and \mathbb{1} leave as one are the gap this closes.
_BOLD_VARIANTS = frozenset({"bold", "bold-italic"})
_DRAWN_VARIANTS = _BOLD_VARIANTS | {
    "script",
    "bold-script",
    "fraktur",
    "bold-fraktur",
    "double-struck",
}
_TOKENS = frozenset({"mi", "mn", "mo"})
INVISIBLE_TIMES = "⁢"
PRIMES = frozenset("′″‴⁗")
_SCRIPTS = frozenset({"msub", "msup", "msubsup"})


def _bake_styles(node: ET.Element, inherited: str | None = None, *, script: bool = False) -> None:
    """Bold, script, fraktur and double-struck tokens as Unicode's letters, the `mathvariant`
    taken off when it has done its job. The attribute is inherited, as MathML says
    (`<mstyle mathvariant="bold">` over `<mi>`s): read from the containers, applied to the
    tokens below, and a container's own attribute is removed. A token with its own
    attribute and no code point to show it (an operator, a letter Unicode has no such
    form of) keeps the attribute until the rules below. Other variants are left alone. Text
    (`mtext`: `\\textbf{Step 1:}`) is never baked: a word keeps its own letters, which every
    reader says and every search finds, and the element keeps the bold as its attribute."""
    own = node.attrib.get("mathvariant")
    variant = own if own in _DRAWN_VARIANTS else inherited
    if own is not None and own not in _DRAWN_VARIANTS and own != inherited:
        variant = None  # another variant overrides what was inherited
    if _local(node) == "mtext":  # text stays text: bold text keeps its letters
        if variant and own is None:
            node.set("mathvariant", variant)
        return
    if _local(node) in _TOKENS:
        if variant and node.text:
            if _local(node) == "mn":  # (rule 2)
                style = "bold" if variant in _BOLD_VARIANTS else variant
                baked = node.text if script else "".join(styled_char(c, style) for c in node.text)
            else:
                baked = "".join(
                    ch if ch.isdigit() else styled_char(ch, variant) for ch in node.text
                )
            if baked != node.text:
                node.text = baked
                node.attrib.pop("mathvariant", None)
        return
    if own in _DRAWN_VARIANTS:
        del node.attrib["mathvariant"]
    for i, child in enumerate(node):
        _bake_styles(child, variant, script=script or (i > 0 and _local(node) in _SCRIPTS))


def _letter(node: ET.Element) -> tuple[str, bool] | None:
    """(the letter, is it upright) of a one-letter identifier, else None."""
    text = node.text or ""
    if _local(node) != "mi" or len(node) or len(text) != 1:
        return None
    if not (text.isascii() and text.isalpha()):
        return None
    variant = node.get("mathvariant")
    if variant == "normal":
        return text, True
    return (text, False) if variant is None else None


def _script_letter(node: ET.Element) -> tuple[str, bool] | None:
    """The letter a script sits on (`n` of `n^2`), else None."""
    if _local(node) in _SCRIPTS and len(node):
        return _letter(node[0])
    return None


def _is_invisible_times(node: ET.Element) -> bool:
    return _local(node) == "mo" and (node.text or "").strip() == INVISIBLE_TIMES and not len(node)


def _function_run(kids: list[ET.Element], start: int) -> tuple[int, str, bool]:
    """The run of single letters from `start` (LaTeXML puts an invisible times between them,
    and the last may carry a script): (end index, the letters, are they all upright). The
    run is empty when `start` is not a letter, and mixed styles are not one name."""
    letters: list[str] = []
    upright: set[bool] = set()
    end = start
    j = start
    while j < len(kids):
        found = _letter(kids[j])
        if found is None and letters and _is_invisible_times(kids[j]) and j + 1 < len(kids):
            after = kids[j + 1]
            if _letter(after) is not None or _script_letter(after) is not None:
                j += 1
                continue
        if found is None:
            found = _script_letter(kids[j])
            if found is not None:
                letters.append(found[0])
                upright.add(found[1])
                end = j + 1
            break
        letters.append(found[0])
        upright.add(found[1])
        j += 1
        end = j
    if len(upright) > 1:
        return end, "", False
    return end, "".join(letters), upright == {True}


def _is_formula(word: str) -> bool:
    """Is `word` two or more element symbols (`CO`, `NaCl`)? Written upright that is a
    chemical formula, which the chemistry shape keeps one `mi` per symbol."""
    return len(element_symbols(word) or []) >= 2


def _join_italic_words(parent: ET.Element) -> None:
    """`\\mathit{diff}` arrives as one italic `mi` per letter, which would be spelled out ("d i f
    f"). Two or more of them in a row are the word, one italic `mi` (a plain `diff` has no style
    on its letters and is still the product d, i, f, f). A name of TeX's list (`\\mathit{min}`)
    is then marked as any other (`mark_function_names`)."""

    def italic(node: ET.Element) -> bool:
        text = node.text or ""
        return (
            _local(node) == "mi"
            and node.get("mathvariant") == "italic"
            and not len(node)
            and len(text) == 1
            and text.isalpha()
        )

    kids = list(parent)
    out: list[ET.Element] = []
    i = 0
    while i < len(kids):
        end = i
        while end < len(kids) and italic(kids[end]):
            end += 1
        if end - i >= 2:
            word = ET.Element(kids[i].tag, {"mathvariant": "italic"})
            word.text = "".join(k.text or "" for k in kids[i:end])
            out.append(word)
            i = end
        else:
            out.append(kids[i])
            i += 1
    if len(out) != len(kids):
        parent[:] = out


def _join_names(parent: ET.Element, *, words: bool) -> None:
    """Join the runs of single letters in `parent`'s row into one `mi` each: a function name
    (`\\sin`, `\\mathrm{min}`) and, with `words`, any upright word of two letters or more
    (`\\mathrm{mol}`, `\\mathrm{Fe}`) except a chemical formula, or letters an invisible times
    parts (`m⁢s`, a product of units). Upright is how a word is written
    in one `\\mathrm{...}` (the converter's `mrow` per group keeps neighbouring groups apart), and
    MathML's own convention is that a multi-letter `mi` is upright, so the token needs no style."""
    kids = list(parent)
    out: list[ET.Element] = []
    i = 0
    changed = False
    while i < len(kids):
        end, word, upright = _function_run(kids, i)
        if end == i:
            out.append(kids[i])
            i += 1
            continue
        joined = word in FUNCTION_NAMES and (upright or (word.islower() and len(word) >= 3))
        # an invisible times says the letters are multiplied (`m⁢s` is metres times seconds):
        # only a function name is joined across it, as LaTeXML writes `\sin` typed in letters
        multiplied = any(_is_invisible_times(kid) for kid in kids[i:end])
        word_like = upright and len(word) >= 2 and not _is_formula(word) and not multiplied
        if joined or (words and word_like):
            first = kids[i]
            name = ET.Element(first.tag[: len(first.tag) - len(_local(first))] + "mi")
            name.text = word
            last = kids[end - 1]
            if _local(last) in _SCRIPTS:  # `sin^2`: the name takes the script's base place
                last[0] = name
                out.append(last)
            else:
                out.append(name)
            changed = True
        else:
            out.extend(kids[i:end])
        i = end
    if changed:
        parent[:] = out


def _is_name(node: ET.Element) -> bool:
    """An `mo` that holds a name (`core.mathchars.is_name_text`)."""
    return not len(node) and is_name_text(node.text or "")


# What opens a group an argument stands in: a bracket, or a bar (an absolute value, a norm). Any
# other `mo` after a name (a relation, a comma, a closing fence, a sign) does not.
_GROUP_OPENERS = frozenset("([{⟨⌊⌈")
_GROUP_BARS = frozenset("|\u2016\u2223\u2225")  # the bar, the double bar, divides, parallel to
_NAME_SCRIPTS = _SCRIPTS | _OVER_UNDER
# The elements whose children are a row (`eval.equations.INFERRED_MROW_TAGS` and the wrappers it
# folds into one): a function application can stand between two of their children.
_ROW_PARENTS = frozenset({"math", "mrow", "msqrt", "mtd", "menclose", "mstyle", "mpadded"})
_WRAPPERS = frozenset({"mrow", "mstyle", "mpadded"})


def _name_base(node: ET.Element) -> ET.Element:
    """The token a name sits on: `node`, or the base of a script or limit on it (`\\max_x`)."""
    if _local(node) in _NAME_SCRIPTS and len(node):
        node = node[0]
    while _local(node) == "mrow" and len(node) == 1:
        node = node[0]
    return node


def _written_as_operator(node: ET.Element) -> bool:
    """Is `node` a name written as an operator (`\\min`, `\\operatorname{rank}`, a source's
    `<mo>min</mo>`), or a script or limit on one? The markup says it is a function name."""
    base = _name_base(node)
    return _local(base) == "mo" and _is_name(base)


def _spelled_name(node: ET.Element) -> ET.Element | None:
    """The token of a function name written as letters (`\\mathrm{min}`, joined to one `mi` by
    `_join_names`), alone or with scripts (`\\mathrm{max}_x`). Only the names of
    `core.tex_functions` are: any other upright word may be a unit."""
    base = _name_base(node)
    spelled = _local(base) == "mi" and not len(base) and (base.text or "") in FUNCTION_NAMES
    return base if spelled else None


def _opens_group(node: ET.Element) -> bool:
    """Does `node` open a group, whichever way the markup writes it: a bracket or a bar as an
    operator (`(`, `\\{`, `|`), a row that starts with one (what `\\left(`, `\\left\\{` and
    `\\left|` write), a fenced element, or a script on such a group (`\\left(a\\right)^2`)?"""
    tag = _local(node)
    if tag in {"mo", "mi"} and not len(node):
        text = (node.text or "").strip()
        return text in _GROUP_BARS or (tag == "mo" and text in _GROUP_OPENERS)
    if tag == "mfenced":
        return True
    if tag in _WRAPPERS:
        first = next((kid for kid in node if _local(kid) != "mspace"), None)
        return first is not None and _opens_group(first)
    if tag in _SCRIPTS | _OVER_UNDER and len(node):
        return _opens_group(node[0])
    return False


def _is_space(node: ET.Element) -> bool:
    """An `mspace` of positive width: a space the writer typed (`\\,`, `\\quad`)."""
    return _local(node) == "mspace" and is_positive_width(node.get("width"))


def _is_number(node: ET.Element) -> bool:
    """A number, or a script on one (the `10^8` of `3\\times 10^8`)."""
    while _local(node) in _SCRIPTS and len(node):
        node = node[0]
    return _local(node) == "mn"


def _in_measurement(before: list[ET.Element]) -> bool:
    """Does a number and a space stand right before (`5\\,\\mathrm{min}`)? A token written
    so is the unit."""
    return len(before) >= 2 and _is_space(before[-1]) and _is_number(before[-2])


def _is_element_name(node: ET.Element) -> bool:
    """Is `node` a name that is also an element symbol (`Re`, `Pr`, `Si`), alone or as the base
    of a script or limit (`\\Pr_x`)?"""
    return (_name_base(node).text or "") in ELEMENTS


def _reads_as_element(name: ET.Element, row: list[ET.Element], known: dict[str, bool]) -> bool:
    """Is `name`, a name that is also an element symbol (`Re`, `Pr`), an element in `row`?
    The one rule: it is only where the row is chemistry on evidence other than element names
    (`chem_mathml.has_evidence`): a second species, a charge, a formula with a count
    (`\\mathrm{Pr}(\\mathrm{NO}_3)_3`). The name is not evidence for itself, and neither is
    another occurrence of it (`\\Pr(A)+\\Pr(B)`) or any other name the markup writes as an
    operator (`\\operatorname{Re}(s)+\\operatorname{Si}(z)`): such a name is a function and says
    so, and a state symbol after it (`(s)`) is the argument of one.

    Speech reads the answer from the page's marker (`mark_function_names`), so there is no
    second decision to keep in step with this one. The answer is one for every place the name
    has in the row: `known` holds those already given for it."""
    if not _is_element_name(name):
        return False
    text = _name_base(name).text or ""
    if text not in known:
        known[text] = _is_chemistry_without(text, row)
    return known[text]


def _is_chemistry_without(text: str, row: list[ET.Element]) -> bool:
    """Does `row` read as chemistry on evidence other than the name `text` and the element names
    the markup writes as operators?"""
    math = ET.Element("math")
    for node in row:
        node = copy.deepcopy(node)
        base = _name_base(node)
        if (base.text or "") == text or (_local(base) == "mo" and _is_element_name(base)):
            node = ET.Element(_as_identifier(node))  # no symbol: it is not evidence
            node.text = "\u2205"
        math.append(node)
    return has_evidence(list(math))


def applies_to_argument(row: list[ET.Element], index: int, known: dict[str, bool]) -> bool:
    """The one decision of function, unit or element: is `row[index]` (a token, or a script on
    one) a function name applied to what follows it, given what stands before it in its row?
    `known`: the answers of `_reads_as_element` for this row.

    - A name the markup writes as an operator (`\\min`, `\\operatorname{rank}`) is a function when
      anything it can be applied to follows, a group or an operand (`2\\min x`). Spacing is
      skipped.
    - A name written as letters (`\\mathrm{min}`, an upright `<mi>`) is a function when a group
      follows it closely (`2\\mathrm{min}(a,b)`, `2\\mathrm{min}|x|`). A space before the group
      (`5\\,\\mathrm{min}\\,(\\text{approx})`), or a number and a space before the name
      (`5\\,\\mathrm{min}(x)`), says it is what its letters say: the unit.
    - A name that is also an element (`Pr`, `Re`) is the element only where the chemistry
      reader reads its row as chemistry on evidence other than the name and its own brackets
      (`\\mathrm{Pr}(\\mathrm{NO}_3)_3`), and the function elsewhere (`\\mathrm{Pr}(s)`,
      `\\Pr(A)+\\Pr(B)`). The same rule for a name written as an operator or as letters.

    The normal form writes the answer into the MathML (the function application, in
    `mark_function_names`), and the speech runs the normal form on the MathML it is given
    (`speech._parse`), so a reading made from stored MathML, a table's, Listen's or a book's
    says what the page says."""
    name = row[index]
    operator = _written_as_operator(name)
    if not operator and _spelled_name(name) is None:  # (before a look along the row)
        return False
    at = next((i for i in range(index + 1, len(row)) if _local(row[i]) != "mspace"), None)
    if at is None or _is_application(row[at]):
        return False
    first = row[at]
    if operator:
        applied = _opens_group(first) if _local(first) == "mo" else _local(first) != "mtext"
    else:
        applied = (
            _opens_group(first)
            and not any(_is_space(node) for node in row[index + 1 : at])
            and not _in_measurement(row[max(0, index - 2) : index])
        )
    return applied and not _reads_as_element(name, row, known)


def _mark_function_names(parent: ET.Element) -> None:
    """A function name applied to an argument (`applies_to_argument`) gets the function
    application MathML puts after it (`<mo>&#x2061;</mo>`), unless the markup has one already.
    A name that is an element in a row of chemistry loses one the markup had."""
    if _local(parent) not in _ROW_PARENTS:  # a slot of a fixed number of children has no row
        return
    kids = list(parent)
    out: list[ET.Element] = []
    known: dict[str, bool] = {}
    for index, kid in enumerate(kids):
        if _is_application(kid) and index and _reads_as_element(kids[index - 1], kids, known):
            continue
        out.append(kid)
        if applies_to_argument(kids, index, known):
            out.append(_application_like(kid))
    if len(out) != len(kids):
        parent[:] = out


def _drop_applications(root: ET.Element) -> None:
    """A chemical formula or equation has no function names: its names are element symbols."""
    for node in root.iter():
        if any(_is_application(kid) for kid in node):
            node[:] = [kid for kid in node if not _is_application(kid)]


def mark_function_names(root: ET.Element) -> None:
    """Write the function application after every name applied to an argument, in place. A
    chemical formula or equation (`intent`) has none."""
    if root.get("intent") in ALLOWED_INTENTS:
        _drop_applications(root)
        return
    for node in list(root.iter()):
        _mark_function_names(node)


def _is_gap(node: ET.Element) -> bool:
    """A space the writer typed: a positive `mspace`, or a token of nothing but spaces (the
    `<mtext> </mtext>` the converter writes for `\\ ` and a book writes in `4.7 g`)."""
    if _is_space(node):
        return True
    text = node.text or ""
    return _local(node) in {"mtext", "mi"} and not len(node) and bool(text) and not text.strip()


def _quantity_word(node: ET.Element) -> bool:
    """Is `node` a unit or species as a quantity writes it: an upright letter, a word, or text
    (`g`, `K`, `mol`, `Cu`, `glycine`), alone, wrapped, struck out (`\\cancel`) or with a power
    (`\\mathrm{cm}^3`)? A function name is not: it is applied (rule 1)."""
    while len(node) and (
        (_local(node) in _SCRIPTS) or (_local(node) in _WRAPPERS | {"menclose"} and len(node) == 1)
    ):
        node = node[0]
    text = (node.text or "").strip()
    if len(node) or not text or text in FUNCTION_NAMES:
        return False
    tag = _local(node)
    return tag == "mtext" or (
        tag == "mi" and (node.get("mathvariant") == "normal" or len(text) > 1)
    )


def _first_text(node: ET.Element) -> str:
    return next((text for part in node.iter() if (text := (part.text or "").strip())), "")


def _ends_quantity(row: list[ET.Element]) -> bool:
    """Does `row` end in a quantity: a number, a space, then only spaces, units and species, one
    of them a unit (`4.7\\,\\mathrm{g}\\,\\mathrm{Cu}`)? `9\\ \\mathrm{Var}` ends in a name."""
    index = len(row) - 1
    while index >= 0 and (_is_gap(row[index]) or _quantity_word(row[index])):
        index -= 1
    return (
        0 <= index < len(row) - 1
        and _is_number(row[index])
        and _is_gap(row[index + 1])
        and any(is_unit_symbol(_first_text(node), after_number=True) for node in row[index + 1 :])
    )


def _mark_quantity_products(parent: ET.Element) -> None:
    if _local(parent) not in _ROW_PARENTS:
        return
    kids = list(parent)
    out: list[ET.Element] = []
    for index, kid in enumerate(kids):
        out.append(kid)
        if (
            index + 1 < len(kids)
            and _opens_group(kids[index + 1])
            and _quantity_word(kid)
            and _ends_quantity(kids[: index + 1])
        ):
            times = ET.Element(_as_operator(kid))
            times.text = INVISIBLE_TIMES
            out.append(times)
    if len(out) != len(kids):
        parent[:] = out


def mark_quantity_products(root: ET.Element) -> None:
    """Write the invisible times between a unit or species of a quantity and a group right
    after it (normal form rule 7), in place. A chemical formula or equation (`intent`) is read
    by its own rules."""
    if root.get("intent") in ALLOWED_INTENTS:
        return
    for node in list(root.iter()):
        _mark_quantity_products(node)


_MICRO_SIGN = "\u00b5"
_MICRO = frozenset({_MICRO_SIGN, "\u03bc"})  # the micro sign, the Greek letter
_OHM = frozenset({"\u03a9", "\u2126"})  # the Greek letter, the ohm sign
_UNIT_LETTERS = re.compile(r"[^\W\d_]+")
_UNIT_SIGNS = frozenset("/·⋅()")


def _leading_token(node: ET.Element) -> ET.Element:
    """The token a unit starts with: `node`, the base of a power, the first of a group."""
    while _local(node) in _SCRIPTS | _WRAPPERS and len(node):
        node = node[0]
    return node


def _is_upright(token: ET.Element) -> bool:
    return _local(token) == "mtext" or (
        _local(token) == "mi"
        and (token.get("mathvariant") == "normal" or len((token.text or "").strip()) > 1)
    )


def _is_unit_text(token: ET.Element) -> bool:
    """Do the letters `token` starts with name a unit (`µg` in `µg/mL`)?"""
    letters = _UNIT_LETTERS.match((token.text or "").strip())
    return letters is not None and is_unit_symbol(letters[0], after_number=True)


class _Quantity:
    """A row as it is written, read for one question (`goes_on`): does it leave off where a unit
    goes on: a number, then only units and what parts them? A row inside a unit (`measured`: the
    parts of a fraction of units) needs no number."""

    def __init__(self, measured: bool, row: Iterable[ET.Element] = ()) -> None:
        self._measured = measured
        self._base: ET.Element | None = None  # the last that is no unit and parts none
        self._after: ET.Element | None = None  # the first after it that is no space
        for node in row:
            self.add(node)

    def add(self, node: ET.Element) -> None:
        if _is_gap(node):
            return
        if (node.text or "").strip() in _UNIT_SIGNS or (
            _quantity_word(node) and _is_unit_text(_leading_token(node))
        ):
            self._after = node if self._after is None else self._after
        else:
            self._base, self._after = node, None

    def goes_on(self) -> bool:
        if self._base is None:
            return self._measured
        after = self._after
        return _is_number(self._base) and (
            after is None or (after.text or "").strip() not in _UNIT_SIGNS
        )


def _joined_unit(prefix: ET.Element, rest: ET.Element, *, spaced: bool) -> str | None:
    """The text of the token `rest` starts with, when `prefix` and it are one unit with a Greek
    letter (`\\mu\\text{m}`, `\\text{k}\\Omega`); else None. Two Greek letters are a unit only
    after a space (`5\\,\\mu\\Omega`): tight, they are as likely a product."""
    prefix, first = _only_child(prefix), _leading_token(rest)
    sign, text = (prefix.text or "").strip(), first.text or ""
    names = {"mi", "mtext"}
    if not sign or len(prefix) or _local(prefix) not in names or _local(first) not in names:
        return None
    micro, ohm = sign in _MICRO, text[:1] in _OHM
    if not (micro or (ohm and _is_upright(prefix))) or not (ohm or _is_upright(first)):
        return None
    letters = _UNIT_LETTERS.match(text)
    if (micro and ohm and not spaced) or letters is None:
        return None
    sign = _MICRO_SIGN if micro else sign
    return sign + text if is_unit_symbol(sign + letters[0], after_number=True) else None


def _is_lone_ohm(node: ET.Element, following: ET.Element | None) -> bool:
    """An ohm written as the letter (`5\\,\\Omega`), not a variable that others multiply
    (`2\\,\\Omega t`) or that is applied (`2\\,\\Omega(t)`)."""
    if _local(node) not in {"mi", "msup"} or (_leading_token(node).text or "") not in _OHM:
        return False
    if following is None or _is_gap(following):
        return True
    return not _opens_group(following) and (
        _local(following) == "mo" or _is_upright(_leading_token(following))
    )


_UNIT_PIECES = re.compile(r"[^\W\d_]+|[/·⋅()]|\s+")
_UNIT_OF_ELEMENT = re.compile(r"([^\W\d_]+)\s+([A-Z][a-z]?)")  # `mol K`, `g Cu`


def _unit_pieces(node: ET.Element) -> list[ET.Element]:
    """A text that is a compound unit, or a unit and the element it is of, or a power of one, as
    one token for each part (normal form rule 9). Anything else is itself."""
    power = node if _local(node) == "msup" and len(node) == 2 else None
    token = node if power is None else node[0]
    raw = token.text or ""
    text = raw.strip()
    pieces = _UNIT_PIECES.findall(text)
    if _local(token) != "mtext" or len(pieces) < 2 or "".join(pieces) != text:
        return [node]
    of = _UNIT_OF_ELEMENT.fullmatch(text)
    known = of is not None and is_unit_symbol(of[1], after_number=True) and of[2] in ELEMENTS
    if (not known and unit_words(text, "2") is None) or (power is not None and text[-1] == ")"):
        return [node]
    if raw[:1].isspace():  # the space typed before the unit, and after it
        pieces.insert(0, " ")
    if power is None and raw[-1:].isspace():
        pieces.append(" ")
    out: list[ET.Element] = []
    for piece in pieces:
        part = ET.Element(_as_operator(token) if piece in _UNIT_SIGNS else token.tag)
        part.text = piece if piece.strip() else "\u00a0"
        out.append(part)
    if power is not None:
        power[0] = out[-1]
        out[-1] = power
    return out


def _split_unit_texts(parent: ET.Element, measured: bool = False) -> None:
    """Normal form rule 9 in one row, and in the fractions and groups of units inside it."""
    out: list[ET.Element] = []
    quantity = _Quantity(measured)
    for kid in list(parent):
        if not quantity.goes_on():
            out.append(kid)
            quantity.add(kid)
            continue
        rows = [kid]
        if _local(kid) == "mfrac":
            for index, part in enumerate(list(kid)):
                if len(pieces := _unit_pieces(part)) > 1:
                    kid[index] = ET.Element(kid.tag[: -len("mfrac")] + "mrow")
                    kid[index].extend(pieces)
            rows = list(kid)
        for row in rows:
            if _local(row) in _WRAPPERS:
                _split_unit_texts(row, measured=True)
        for piece in _unit_pieces(kid):
            out.append(piece)
            quantity.add(piece)
    if len(out) != len(parent):
        parent[:] = out


def _join_greek_units(parent: ET.Element, measured: bool = False) -> None:
    """Normal form rule 8 in one row, and in the fractions and groups of units inside it."""
    kids = list(parent)
    out: list[ET.Element] = []
    quantity = _Quantity(measured)
    for index, kid in enumerate(kids):
        following = kids[index + 1] if index + 1 < len(kids) else None
        if not quantity.goes_on():
            if _local(kid) == "mfrac" and len(kid) == 2 and _Quantity(False, kid[0]).goes_on():
                _join_greek_units(kid[1], measured=True)  # `\\frac{5\\,\\text{g}}{\\mu\\text{L}}`
            out.append(kid)
            quantity.add(kid)
            continue
        spaced = not out or not _is_number(out[-1])
        joined = _joined_unit(kid, following, spaced=spaced) if following is not None else None
        if joined is not None and following is not None:
            token = _leading_token(following)
            token.text = joined
            token.attrib.pop("mathvariant", None)
            if joined.isalpha():
                token.tag = token.tag[: len(token.tag) - len(_local(token))] + "mi"
            continue  # the prefix is in the token after it
        token = _leading_token(kid)
        if spaced and _is_lone_ohm(kid, following):
            token.set("mathvariant", "normal")
        elif _quantity_word(kid) and (token.text or "")[:1] in _MICRO and _is_unit_text(token):
            token.text = _MICRO_SIGN + (token.text or "")[1:]  # `\\text{μm}`, typed as one
        for row in kid if _local(kid) == "mfrac" else [kid] if _local(kid) in _WRAPPERS else []:
            _join_greek_units(row, measured=True)
        out.append(kid)
        quantity.add(kid)
    if len(out) != len(kids):
        parent[:] = out


def _degree_base(node: ET.Element) -> ET.Element | None:
    """The base of a degree sign (or of the ring the converter writes for `^\\circ`) as a
    superscript: a number (`30^\\circ`), nothing, or the space typed before it (`25\\,^\\circ`)."""
    if _local(node) != "msup" or len(node) != 2:
        return None
    base, sign = node[0], _only_child(node[1])
    if _local(sign) not in {"mo", "mi"} or (sign.text or "").strip() not in {DEGREE, RING}:
        return None
    empty = not len(base) and not (base.text or "").strip()
    return base if empty or _is_number(base) else None


def _scale_letter(node: ET.Element | None) -> str | None:
    """The C or F of a temperature scale, as a letter or as text (`C`, `\\text{C}`)."""
    if node is None:
        return None
    node = _only_child(node)
    letter = (node.text or "").strip()
    known = _local(node) in {"mi", "mtext"} and not len(node) and letter in {"C", "F"}
    return letter if known else None


# The quantities chemistry writes with the raised circle of the standard state (`E°`, `ΔG°`). The
# degree sign after any other letter, and in a row with an angle, is a number of degrees
# (`A° + B° = 90°`, `G° = 45°`).
_STATE_LETTERS = frozenset("EGHKSU")


def _typed_degree(
    node: ET.Element, before: list[ET.Element], following: ET.Element | None
) -> ET.Element | None:
    """The degree sign typed after a letter (`E°`, `E°_{cell}`) raised on it, as `E^\\circ` writes
    it, and the letter taken off `before`; None when it is not that (`_STATE_LETTERS`)."""
    sign = node[0] if _local(node) == "msub" and len(node) == 2 else node
    letter = before[-1] if before else None
    if (
        letter is None
        or _local(sign) not in {"mi", "mo"}
        or (sign.text or "").strip() != DEGREE
        or _local(letter) not in {"mi", "mtext"}
        or (letter.text or "").strip() not in _STATE_LETTERS
        or _scale_letter(following)
        or _measures_an_angle(before[:-1])
    ):
        return None
    raised = ET.Element(_like_tag(node, "msup" if sign is node else "msubsup"))
    mark = ET.Element(_as_operator(sign))
    mark.text = DEGREE
    raised.extend([before.pop(), *([] if sign is node else [node[1]]), mark])
    return raised


def _measures_an_angle(before: list[ET.Element]) -> bool:
    """Is a number of degrees after `before` an angle: a function's argument (`\\cos 30^\\circ F`)
    or one an angle sign names (`\\angle A = 90^\\circ C`)? The letter after it is a variable."""
    named = [_first_text(n) for n in before if not _is_gap(n) and not _is_application(n)]
    return bool(named) and (named[-1] in FUNCTION_NAMES or "\u2220" in named)


def _holds_an_angle(kids: list[ET.Element]) -> bool:
    """Does the row hold a number of degrees on no temperature scale?"""
    last: ET.Element | None = None  # the last that is no space
    for at, kid in enumerate(kids):
        before, last = last, last if _is_gap(kid) else kid
        base = _degree_base(kid)
        typed = _local(kid) in {"mi", "mo"} and (kid.text or "").strip() == DEGREE
        if _scale_letter(kids[at + 1] if at + 1 < len(kids) else None):
            continue
        after_number = before is not None and _is_number(before)
        if (base is not None and _is_number(base)) or (
            (typed or base is not None) and after_number
        ):
            return True
    return False


def _fold_degrees(parent: ET.Element) -> None:
    """Normal form rule 6, in one row."""
    if _local(parent) not in _ROW_PARENTS:
        return
    kids = list(parent)
    out: list[ET.Element] = []
    index = 0
    angles = _holds_an_angle(kids)
    while index < len(kids):
        kid = kids[index]
        base = _degree_base(kid)
        if base is None:
            after = kids[index + 1] if index + 1 < len(kids) else None
            typed = None if angles else _typed_degree(kid, out, after)
            out.append(kid if typed is None else typed)
            index += 1
            continue
        letter = _scale_letter(kids[index + 1] if index + 1 < len(kids) else None)
        if letter and not _measures_an_angle(out):
            if _is_number(base) or _is_space(base):
                out.append(base)
            unit = ET.Element(_as_identifier(kid), {"mathvariant": "normal"})
            unit.text = DEGREE + letter
            out.append(unit)
            index += 2
            continue
        if not _is_number(base):
            if len(out) >= 2 and _is_gap(out[-1]) and _is_number(out[-2]):
                out.pop()
            if out and _is_number(out[-1]):
                kid[0] = out.pop()
        out.append(kid)
        index += 1
    if len(out) != len(kids) or any(a is not b for a, b in zip(out, kids, strict=True)):
        parent[:] = out


_JOINING_SIGNS = frozenset("+−-\u2013=≡·⋅•") | ARROW_HEADS
_CHARGE = re.compile(r"\d*[+−-]")
_DELTAS = frozenset("δΔεϵ")  # of an isotope ratio
_LEAST_BY_LOOKS = 10  # a smaller number on a delta or a count is as well a power or a label


def _sign(node: ET.Element) -> str:
    """The operator `node` is, in braces or under a label too, else ""."""
    while (_local(node) == "mrow" and len(node) == 1) or (
        _local(node) in _OVER_UNDER and len(node)
    ):
        node = node[0]
    return (node.text or "").strip() if _local(node) == "mo" else ""


def _is_empty(node: ET.Element) -> bool:
    return not len(node) and not (node.text or "").strip()


def _symbols_after(row: list[ET.Element], index: int) -> list[str]:
    """What the letters after `row[index]` may start with: `He` typed as two letters, `H`."""
    rest = row[index + 1 :]
    while rest and len(rest[0]) and _local(rest[0]) in _WRAPPERS | _SCRIPTS | {"mmultiscripts"}:
        rest = [*list(rest[0])[: 1 if _local(rest[0]) not in _WRAPPERS else None], *rest[1:]]
    if not rest or _local(rest[0]) not in {"mi", "mtext"}:
        return []
    text = (rest[0].text or "").strip()
    after = _first_text(rest[1]).strip() if len(text) == 1 and len(rest) > 1 else ""
    pair = [text + after] if len(after) == 1 and after.islower() else []
    return [*pair, *(element_symbols(text) or [text])[:1]]


def _follows_nuclide(row: list[ET.Element]) -> bool:
    """Does `row` end with an element that has its mass number (`{}^{15}\\mathrm{O}`)?"""
    while row and _local(row[-1]) in _WRAPPERS and len(row[-1]):
        row = [*row[:-1], *row[-1]]
    if row and _local(row[-1]) == "mmultiscripts":
        return any(_local(kid) == "mprescripts" for kid in row[-1])
    letters = 0
    while letters < min(len(row), 2) and _local(row[-1 - letters]) in {"mi", "mtext"}:
        letters += 1
    before = row[-1 - letters] if 0 < letters < len(row) else None
    return before is not None and _local(before) in _SCRIPTS and _is_empty(before[0])


def _is_reaction(row: list[ET.Element], base: ET.Element) -> bool:
    """Is `base`, or the bracket it closes, what went in and what came out of a nuclear reaction:
    two things and a comma after a nuclide (`{}^{15}\\mathrm{O}(\\alpha,\\gamma)`)?"""
    group = [*row, *base] if _local(base) == "mrow" else [*row, base]
    depth = 0
    for start in range(len(group) - 1, -1, -1):
        sign = _sign(group[start])
        depth += (sign == ")") - (sign == "(")
        if depth <= 0:
            break
    else:
        return False
    signs = [_sign(kid) for kid in group[start:]]
    if signs[0] != "(" or signs[-1] != ")" or signs.count(",") != 1:
        return False
    return _follows_nuclide(group[:start])


def _is_count(node: ET.Element) -> bool:
    """Is the lower script of `node` the count of an element (`\\mathrm{H_2^{18}O}`)?"""
    if _local(node) not in {"msub", "msubsup"} or not "".join(node[1].itertext()).strip().isdigit():
        return False
    symbol = _only_child(node[0])
    return _is_upright(symbol) and element_symbols((symbol.text or "").strip()) is not None


def _belongs_after(row: list[ET.Element], index: int) -> bool:
    """Do the scripts of `row[index]` belong to what follows it?"""
    node = row[index]
    base, sign = node[0], _sign(node[0])
    if sign in _GROUP_OPENERS | {"/", ","}:
        return True  # nothing is ever raised on these
    if _local(node) == "msub" or index + 1 == len(row):
        return False
    mass = "".join(node[-1].itertext()).strip()
    if _local(base) == "mspace" and _CHARGE.fullmatch(mass):  # `\\mathrm{Na^+\\,^-NH_2}`
        return any(name in ELEMENTS for name in _symbols_after(row, index))
    number = "".join(node[1].itertext()).strip() if _local(node) == "msubsup" else None
    names = [
        name
        for name in _symbols_after(row, index)
        if (name in ELEMENTS or number is not None or (name in {"n", "p"} and mass == "1"))
        and mass.removesuffix("m").isdigit()
        and nuclide_words(name, mass, number)
    ]
    if not names:
        return False
    if sign in _JOINING_SIGNS or _local(base) == "mspace":
        return True
    if sign == ")" or (_local(base) == "mrow" and len(base) and _sign(base[-1]) == ")"):
        return _is_reaction(row[:index], base)
    if number is None and _follows_nuclide([*row[:index], base]):
        return True  # `{}^{12}\\mathrm{C}^{16}\\mathrm{O}`: the first has its own
    if names[0] not in ELEMENTS or int(mass.removesuffix("m")) < _LEAST_BY_LOOKS:
        return False
    if number is None:
        while _local(base) == "mrow" and len(base):
            base = base[-1]
        return (base.text or "").strip() in _DELTAS or _is_count(base)
    return _is_count(node)  # `\\mathrm{H_2^{18}O}`: a charge has a sign


def _like_tag(node: ET.Element, name: str) -> str:
    return node.tag[: len(node.tag) - len(_local(node))] + name


def free_scripts(root: ET.Element) -> None:
    """Normal form rule 10, in place: the scripts that belong to what follows them, on an empty
    base of their own."""
    for parent in list(root.iter()):
        if _local(parent) not in _ROW_PARENTS:
            continue
        index = 0
        while index < len(parent):
            node = parent[index]
            if (
                _local(node) in _SCRIPTS
                and len(node) == (3 if _local(node) == "msubsup" else 2)
                and (_local(node[0]) == "mspace" or not _is_empty(node[0]))
                and _belongs_after(list(parent), index)
            ):
                base = node[0]
                counted = _is_count(node)
                node[0] = ET.Element(_like_tag(node, "mrow"))
                if counted:
                    below, count = ET.Element(_like_tag(node, "msub")), node[1]
                    below.extend([base, count])
                    node.remove(count)
                    node.tag, base = _like_tag(node, "msup"), below
                parent.insert(index, base)
                index += 1
            index += 1


def _is_application(node: ET.Element) -> bool:
    return _local(node) == "mo" and (node.text or "").strip() == FUNCTION_APPLICATION


def _application_like(node: ET.Element) -> ET.Element:
    mark = ET.Element(_as_operator(node))
    mark.text = FUNCTION_APPLICATION
    return mark


def _as_identifier(node: ET.Element) -> str:
    return node.tag[: len(node.tag) - len(_local(node))] + "mi"


def _whole_equation_table(root: ET.Element) -> ET.Element | None:
    """The `mtable` that is the whole equation (an `mrow` or a `semantics` around it, which
    the page does not keep), or None."""
    body = root
    while True:
        shown = [c for c in body if _local(c) not in {"annotation", "annotation-xml"}]
        if len(shown) == 1 and _local(shown[0]) in {"mrow", "semantics"}:
            body = shown[0]
        else:
            break
    if len(shown) != 1 or _local(shown[0]) != "mtable":
        return None
    return shown[0]


def _columns_aligned(table: ET.Element) -> bool:
    """Cells set right, left, right, left (`aligned`, `align`, `split`) or all centered."""
    rows = [[c.get("columnalign") for c in row] for row in table if _local(row) == "mtr"]
    cells = [a for row in rows for a in row]
    if not rows or len(rows) != len(table) or not cells or None in cells:
        return False
    if all(a == "center" for a in cells):
        return True
    return all(a == ("right" if j % 2 == 0 else "left") for row in rows for j, a in enumerate(row))


def _starts_with_relation(table: ET.Element) -> bool:
    for row in table:
        for cell in row:
            first = cell
            while _local(first) in {"mtd", "mrow"} and len(first):
                first = first[0]  # book MathML wraps every cell in a row
            if _local(first) in {"mo", "mtext"} and (first.text or "").strip() in RELATIONS:
                return True
    return False


def _guess_aligned(table: ET.Element, whole: ET.Element | None) -> bool:
    """For a table with no record (book MathML, MathML stored before the record): is it the rows
    of one equation? It is when it is the whole equation with its columns aligned, or a cell
    starts with a relation. The converter never asks: it knows the environment."""
    return (table is whole and _columns_aligned(table)) or _starts_with_relation(table)


_SPAN_CELL = re.compile(re.escape(SPAN_MARK) + r"(\d+)([clr])")
_ALIGNS = {"c": "center", "l": "left", "r": "right"}


def _first_token(cell: ET.Element) -> ET.Element | None:
    """The first `mtext` of a cell, looking into the rows around it."""
    node = cell
    while len(node):
        node = node[0]
        if _local(node) == "mtext":
            return node
        if _local(node) != "mrow":
            return None
    return None


def _drop_child(root: ET.Element, child: ET.Element) -> None:
    for parent in root.iter():
        if child in list(parent):
            parent.remove(child)
            return


def record_tables(root: ET.Element) -> None:
    """Read what the LaTeX converter put in the MathML and take it out, in place: the mark in the
    first cell of an environment it rewrote to an `array` (`ALIGNMENT_MARK`: the rows of one
    equation), the first cell of a `cases` environment (`CASES_MARK`: `data-cases`) and the width
    of a `\\multicolumn` cell (`SPAN_MARK`: its `columnspan`). Every `mtable` gets
    `data-aligned-rows`, "true" or "false"."""
    for table in root.iter():
        if _local(table) != "mtable":
            continue
        aligned = False
        for row in table:
            for cell in row:
                while (token := _first_token(cell)) is not None:
                    text = token.text or ""
                    if text == ALIGNMENT_MARK:
                        aligned = True
                    elif text == CASES_MARK:
                        table.set(CASES, "true")
                    elif found := _SPAN_CELL.fullmatch(text):
                        cell.set("columnspan", found.group(1))
                        cell.set("columnalign", _ALIGNS[found.group(2)])
                    else:
                        break
                    _drop_child(cell, token)
        # An `array` the writer set up to align an equation (`a & = & b`) is its rows too: the
        # one place the converter reads the content, once, for the one environment that has
        # no name for it. A matrix (no `columnalign` on its cells) is never one.
        if not aligned and _starts_with_relation(table):
            aligned = any(cell.get("columnalign") for row in table for cell in row)
        table.set(ALIGNED_ROWS, "true" if aligned else "false")
    for parent in list(root.iter()):  # a `\\multicolumn` outside a table is just its content
        for kid in list(parent):
            if _local(kid) == "mtext" and _SPAN_CELL.fullmatch(kid.text or ""):
                parent.remove(kid)


def _has_nothing(cell: ET.Element) -> bool:
    return all(
        _local(node) in {"mrow", "mspace"} and not (node.text or "").strip()
        for node in cell.iter()
        if node is not cell
    )


_OPENERS = frozenset("([{|\u2016\u2223\u27e8")


def _is_entry_table(table: ET.Element, before: ET.Element | None) -> bool:
    """A table whose cells are entries, one by one: a matrix, an `array` of two columns or more,
    a one-column `array` inside fences (a vector) and `cases`. An empty line in `gathered`, an
    unfenced one-column `array` or an aligned environment is spacing."""
    if table.get(ALIGNED_ROWS) == "true":
        return False
    if max((len(row) for row in table), default=0) >= 2:
        return True
    fenced = (
        before is not None and _local(before) == "mo" and (before.text or "").strip() in _OPENERS
    )
    return fenced or not any(cell.get("columnalign") for row in table for cell in row)


def mark_typed_empty_cells(root: ET.Element) -> None:
    """Mark every empty cell the writer typed in an entry table (`1&&3`, a row `x&`) as an entry
    (`TYPED_EMPTY_CELL`), in place. Only the LaTeX converter calls this: it knows the cell was
    in the source and what environment it is in (`record_tables`). MathML from elsewhere has
    the marker only if it was written there, so a book's spacing cells stay spacing."""
    for parent in root.iter():
        kids = list(parent)
        for index, table in enumerate(kids):
            if _local(table) != "mtable" or not _is_entry_table(
                table, kids[index - 1] if index else None
            ):
                continue
            for row in table:
                for cell in row:
                    if (
                        _local(cell) == "mtd"
                        and not (cell.text or "").strip()
                        and _has_nothing(cell)
                    ):
                        cell.set(TYPED_EMPTY_CELL, "true")


def normal_form(root: ET.Element) -> None:
    """Write a `math` tree in the normal form (module docstring), in place."""
    free_scripts(root)
    _bake_styles(root)
    words = root.get("intent") not in ALLOWED_INTENTS  # a formula keeps one `mi` per symbol
    for node in list(root.iter()):
        if _local(node) in _ROW_PARENTS:  # a script's or a fraction's children are places
            _join_italic_words(node)
            _join_names(node, words=words)
        _fold_degrees(node)
    if words:
        for node in list(root.iter()):
            if _local(node) in _ROW_PARENTS:
                _join_greek_units(node)
                _split_unit_texts(node)
    mark_function_names(root)
    mark_quantity_products(root)
    for node in root.iter():
        tag = _local(node)
        if tag == "mn":
            if node.get("mathvariant") not in (None, "double-struck"):
                del node.attrib["mathvariant"]
        elif tag == "mo":
            node.attrib.pop("mathvariant", None)
            if _is_name(node):
                node.tag = _as_identifier(node)
                node.attrib.clear()
        elif tag in {"msup", "msubsup"} and len(node):
            for token in node[-1].iter():
                if _local(token) == "mi" and token.text and set(token.text) <= PRIMES:
                    token.tag = _as_operator(token)
    whole = _whole_equation_table(root)
    for table in root.iter():
        if (
            _local(table) == "mtable"
            and ALIGNED_ROWS not in table.attrib
            and _guess_aligned(table, whole)
        ):
            table.set(ALIGNED_ROWS, "true")

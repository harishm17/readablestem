"""Chemistry in the speech reading (docs/chemistry.md): formulas, ions, state symbols,
reaction arrows and concentrations, read the way a chemistry teacher says them.

`pipeline.speech` hands a row of MathML siblings to `read_at` before it reads one sibling
at a time. There is one test of chemistry evidence, `is_species`: is this token, by itself, a
species nothing but chemistry writes? Yes for a formula with a count of two or more (`H_2O`,
`SO_4`, `(NO_3)_3`, `Cl_2`: a two-letter symbol with a count, unless it names a dimensionless
group; `PCl_5`, `CaCl_2`), a run that spells elements with a lowercase letter in it (`NaCl`), any
species with a charge (`H^+`, `SO_4^{2-}`) and anything before `(aq)`. A run of single capitals
(`NO`, `HI`, `NP`, `CPU`) is one only with a count, a coefficient or a state of its own, or
beside such a species in the row (`CO + NO_2`): it is an acronym or a product of letters as
often. No for one upright capital or letter, one element symbol (`Na`, `Fr`), a letter with a
plain script or a subscript of 1 (`\\mathrm{C}_1`, `\\mathrm{Fr}_1`, `\\mathrm{x}^-`), a letter
below a run of capitals (`\\mathrm{SS}_{\\mathrm{B}}`) and a run of capitals the expression
indexes (`mark_indices`: `\\mathrm{CF}_0`, `\\mathrm{CF}_1`, `\\mathrm{CF}_2`), however
often it repeats and whatever follows it: a state symbol, an arrow, a bracket round it, a
number before it (`\\mathrm{V}(s)`, `\\mathrm{V}\\rightarrow\\mathrm{W}`, `[\\mathrm{F}]`,
`2\\mathrm{C}`). A row is chemistry (`is_chem_row`) when it holds one such species, and
nothing else makes it one: the state symbols, the arrow and "the concentration of" read only
in a row that is. An arrow reads as a reaction only when a side holds a species (`_reacts`),
and only a reaction arrow: `\\implies` is logic. "The concentration of" is decided once per
expression (`mark_concentrations`): a bracket whose content is a species by itself, any
bracket when another one holds a species, and every bracket of an expression that has two or
more brackets of an upright formula (`k[\\mathrm{NO}]^2[\\mathrm{O}_2]`) read as a concentration.
Both shapes of MathML are read: the converter's (`\\mathrm{H_2O}`: one `mi` per element) and
OpenStax's (one `mtext` for "HSO" or "2e", `mn` for a count or a charge).

| MathML | spoken |
|---|---|
| `H`, subscript 2, `O` | "H 2 O" (counts are numbers, no "sub") |
| `Na`, superscript `+` | "N a plus" |
| `SO`, subscript 4, superscript `2-` | "S O 4 2 minus" |
| `(aq)` `(s)` `(l)` `(g)` after a species | "aqueous" "solid" "liquid" "gas" |
| `->` between species | "reacts to form" |
| `<=>` between species | "is in equilibrium with" |
| an arrow with `\\Delta` or `heat` over it | "reacts, with heat, to form" |
| `(aq, 0.10 M)`, `(g, 1 atm)` (a state with conditions) | "aqueous, 0.10 molar" |
| `Cu`, 2+, `/`, `Cu` (a redox couple) | "C u 2 plus slash C u", never "divided by" |
| an arrow in a table cell of its own | read with the cells around it (`row_parts`) |
| `[`, a species, `]` | "the concentration of H 3 O plus" |
| the electron `e` (with a raised minus) | "e minus" |
| a coefficient (`2` before `H`, `2e`, an `mtext` "2H") | "2," then the formula: "2, H 2 O" |
| a charge before a `+` or the next species | a comma after it: "C u 2 plus, plus 2, e minus" |

A coefficient and a charge are numbers, never words, and a comma (a short pause in a voice)
separates a coefficient from its formula and one species from the next, so "2, H 2 O" is not
heard as "2 H 2 O" (twenty-two H, O). An element symbol is never said as a capital letter
("cap"): the symbols of a formula add no word.

Element symbols are spelled letter by letter ("N a", "C l"): a screen reader says "Na" as a
word. Names are not substituted ("sulfate"): a reading must not say more than the page.
"""

# ruff: noqa: RUF001

from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from collections.abc import Callable
from typing import NamedTuple

from readablestem.eval.equations import APPLIED, SPACED
from readablestem.pipeline.speech_nuclides import ELEMENTS, element_symbols
from readablestem.pipeline.speech_units import unit_words

STATE_WORDS = {"aq": "aqueous", "s": "solid", "l": "liquid", "g": "gas"}
EQUILIBRIUM = {"⇌", "⇋", "⇄"}
FORWARD = {"→", "⟶"}  # `⟹` (`\\implies`) is logic, never a reaction
BACKWARD = {"←", "⟵"}
_HEAT = {"Δ", "∆", "heat"}
_CHARGE = re.compile(r"^(\d*)([+−–-])$")
_MTEXT_FORMULA = re.compile(r"^(\d*)((?:[A-Z][a-z]?\d*)+)$")
_ELECTRON = re.compile(r"^(\d*)e$")
_SIGNS = {"+": "plus", "−": "minus", "–": "minus", "-": "minus"}
_SCRIPTS = {"msub", "msup", "msubsup"}
CONCENTRATION = "data-concentration"
FORMULA = "data-formula"  # on every node of a root the converter marked a chemical formula
INDEXED = "data-indexed"  # on a run of capitals the expression indexes (`CF_0`, `CF_1`, `CF_2`)

# Two-letter element symbols that name a dimensionless group as often as an element (Reynolds,
# Froude, Prandtl, capillary, Schmidt, Biot, Rayleigh, Archimedes, Euler, Galileo): with a count
# they stay a letter pair with an index (Re_2). The other group names (`Nu`, `Ma`, `Gr`, `St`,
# `Pe`, `We`, `Le`, `Kn`, `Da`, `Bo`) are no element symbol, so no list is needed for them.
_GROUP_NAMES = frozenset({"Re", "Fr", "Pr", "Ca", "Sc", "Bi", "Ra", "Ar", "Eu", "Ga"})

Speak = Callable[[ET.Element], list[str]]
_DELTA = {"Δ", "∆"}


def _text(node: ET.Element) -> str:
    return "".join(node.itertext()).strip()


def _upright_letter(node: ET.Element) -> bool:
    return node.tag == "mi" and len(_text(node)) == 1 and node.get("mathvariant") == "normal"


def _flat_pair(kids: list[ET.Element], i: int) -> bool:
    """An element symbol of two letters written as two upright `mi` in a row ("N", "a")."""
    return (
        i + 1 < len(kids)
        and _upright_letter(kids[i])
        and _upright_letter(kids[i + 1])
        and _text(kids[i]).isupper()
        and _text(kids[i + 1]).islower()
        and _text(kids[i]) + _text(kids[i + 1]) in ELEMENTS
    )


def _split_pair(kids: list[ET.Element], i: int) -> ET.Element | None:
    """The older shape of an ion with a two-letter symbol: `N` then `msup(a, +)`, the charge on
    the lowercase letter. A scripted species made of the pair and the script, or None."""
    if i + 1 >= len(kids) or not _upright_letter(kids[i]) or not _text(kids[i]).isupper():
        return None
    script = kids[i + 1]
    if script.tag not in _SCRIPTS or not len(script) or not _upright_letter(script[0]):
        return None
    if not _text(script[0]).islower() or _text(kids[i]) + _text(script[0]) not in ELEMENTS:
        return None
    symbol = ET.Element("mrow")
    symbol.extend([kids[i], script[0]])
    synthetic = ET.Element(script.tag)
    synthetic.append(symbol)
    synthetic.extend(list(script)[1:])
    return synthetic


def is_element(node: ET.Element) -> bool:
    """An upright element symbol: an `mi` that is upright (`mathvariant="normal"`, or
    longer than one letter) and names an element, an `mrow` of the two letters of one (what
    carries a charge or a count, `group_element_symbols`), or an `mtext` that does. Italic
    letters are variables. A name the markup applied to an argument is a function, not a symbol
    (`2\\Pr_x f`: `Pr` is also praseodymium); the mark is on the name under a script too."""
    if node.get(APPLIED):
        return False
    if node.get(CONCENTRATION):
        return True
    text = _text(node)
    if node.tag == "mrow":
        return _formula_run(node) or (len(node) == 2 and _flat_pair(list(node), 0))
    if node.tag == "mi":
        upright = node.get("mathvariant") == "normal" or len(text) > 1
        return upright and text in ELEMENTS
    if node.tag == "mtext":
        return text in ELEMENTS
    return False


def _formula_text(node: ET.Element) -> list[str] | None:
    """The element symbols of an `mtext` that holds a formula the way OpenStax writes one
    ("2H", "NaCl", "HSO"), or None."""
    if node.tag != "mtext":
        return None
    match = _MTEXT_FORMULA.match(_text(node))
    if not match:
        return None
    return element_symbols(re.sub(r"\d", "", match.group(2)))


def _is_electron(node: ET.Element) -> bool:
    """The electron: an upright `e` (an `mtext`, or an `mi` set upright), with a coefficient
    in front when OpenStax puts it in the same token ("2e"). An italic e is Euler's number."""
    text = _text(node)
    if node.tag == "mtext":
        return bool(_ELECTRON.match(text))
    return node.tag == "mi" and node.get("mathvariant") == "normal" and text == "e"


def _is_species_token(node: ET.Element) -> bool:
    return is_element(node) or _formula_text(node) is not None or _is_electron(node)


def _is_closing(node: ET.Element) -> bool:
    return node.tag == "mo" and _text(node) in {")", "]"}


def _group_of_species(node: ET.Element) -> bool:
    """An `mrow` of a bracket pair around species: "(SO4)", "[Cu(NH3)4]"."""
    kids = list(node)
    if len(kids) < 3 or not (
        kids[0].tag == "mo"
        and _text(kids[0]) in {"(", "["}
        and kids[-1].tag == "mo"
        and _text(kids[-1]) in {")", "]"}
    ):
        return False
    return any(_species_like(k) or _scripted_species(k) for k in kids[1:-1])


def _formula_run(node: ET.Element) -> bool:
    """An `mrow` of upright single letters and element symbols that spell two or more element
    symbols ("N", "O"; "P", "Cl"): a formula a count can hang on (`(NO)_3`, `\\mathrm{PCl}_5`)."""
    kids = list(node)
    if len(kids) < 2 or not all(
        _upright_letter(k) or (k.tag == "mi" and is_element(k)) for k in kids
    ):
        return False
    symbols = element_symbols("".join(_text(k) for k in kids))
    return symbols is not None and len(symbols) >= 2


def _species_base(node: ET.Element) -> bool:
    """Something a charge or a count can hang on: an element symbol, a species that already
    has a count ("SO" with 4, then its charge), or a bracket group around species."""
    if _is_species_token(node):
        return True
    if node.tag in _SCRIPTS and len(node):
        return _species_base(node[0])
    return node.tag == "mrow" and (
        _group_of_species(node) or (len(node) == 1 and _species_base(node[0]))
    )


def _scripted_species(node: ET.Element) -> bool:
    """A subscript or superscript on a species (not on a function name applied to an argument,
    and not on a run of capitals the expression indexes, `mark_indices`)."""
    return (
        node.tag in _SCRIPTS
        and len(node) > 0
        and not node.get(APPLIED)
        and not node.get(INDEXED)
        and _species_base(node[0])
    )


def _count_of(node: ET.Element) -> int | None:
    return int(_text(node)) if _is_count(node) else None


def _script_is_charge(node: ET.Element) -> bool:
    raised = {"msup": 1, "msubsup": 2}.get(node.tag)
    return raised is not None and len(node) > raised and _charge_words(node[raised]) is not None


def _is_weak_scripted(node: ET.Element) -> bool:
    """One element symbol with a script that is not a charge (`\\mathrm{C}_1`, `\\mathrm{O}_2`,
    `\\mathrm{Fr}_1`, `\\mathrm{Re}_2`, `\\mathrm{e}^{i\\pi}`): by itself it is a constant, a
    dimensionless number or Euler's number, not a formula. Not a symbol of two letters with a count
    of two or more that names no dimensionless group (`\\mathrm{Cl}_2`, `\\mathrm{Br}_2`): that is a
    formula."""
    if not _scripted_species(node) or _script_is_charge(node):
        return False
    base = node[0]
    while base.tag == "mrow" and len(base) == 1:
        base = base[0]
    text = _text(base)
    if not (_is_species_token(base) and (len(text) == 1 or text in ELEMENTS)):
        return False
    counted = node.tag in {"msub", "msubsup"} and _is_script_count(node[1])
    return len(text) == 1 or text in _GROUP_NAMES or not counted


def _is_chem_script(node: ET.Element) -> bool:
    """Is the script of a scripted species one a species has: a count below, a charge above
    (`SO_4`, `Na^+`)? A letter or an expression is not (`\\Pr_x`, `\\mathrm{SS}_{\\mathrm{B}}`)."""
    sub = node[1] if node.tag in {"msub", "msubsup"} else None
    sup = {
        "msup": node[1] if len(node) > 1 else None,
        "msubsup": node[2] if len(node) > 2 else None,
    }.get(node.tag)
    return (sub is None or _is_script_count(sub)) and (
        sup is None or _charge_words(sup) is not None
    )


def _is_strong_scripted(node: ET.Element) -> bool:
    """A scripted species that is evidence of chemistry on its own: a charge, a formula or a
    group with a count (`SO_4`, `(NO_3)_3`, `Na^+`), not one letter with a plain script."""
    return _scripted_species(node) and not _is_weak_scripted(node) and _is_chem_script(node)


def _species_like(node: ET.Element) -> bool:
    """Something a neighbouring species can join into a formula: a symbol, a strong scripted
    species, or one letter with a count of two or more (the `H_2` of `H_2O`)."""
    return _is_species_token(node) or _is_strong_scripted(node) or _counted(node)


def _starts_nuclide(node: ET.Element) -> bool:
    """The scripts of a nuclide, `{}^{4}_{2}`, in front of its symbol: a species starts here."""
    return node.tag == "mmultiscripts" or (
        node.tag in _SCRIPTS and len(node) > 0 and not _text(node[0]) and len(node[0]) == 0
    )


def _counted(node: ET.Element) -> bool:
    """One element letter with a count of two or more (`\\mathrm{H}_2`): the `H_2` of `H_2O`. It is
    a species only beside another (`is_species`), since `\\mathrm{C}_2` is a constant as often."""
    if node.tag != "msub" or not _is_weak_scripted(node):
        return False
    count = _count_of(node[1])
    return count is not None and count >= 2


class _Bracket(NamedTuple):
    """A bracket `mark_concentrations` found: the node to mark, whether what it holds is a species
    by itself (`is_species`, or a formula of counted letters), and whether it holds only an
    upright formula (a species, a run of capitals, an element letter with a count)."""

    node: ET.Element
    evidence: bool
    formula: bool


def _bracket_species(inner: ET.Element) -> _Bracket | None:
    """What a bracket round `inner` holds when it is an upright thing a concentration can be
    taken of: the token or row of upright letters to mark, whether `inner` is a species by itself
    (`is_species`: `[\\mathrm{H}^+]`, `[\\mathrm{NH}_3]`) and whether it is a formula. A lone
    capital, a run of capitals (`[\\mathrm{NO}]`), a letter with a plain script (`[\\mathrm{T}_1]`)
    and a charge on a letter that is no element (`[\\mathrm{A}^+]`, `[\\mathrm{x}^-]`) are not
    evidence, though each reads as a concentration once another bracket holds a species; a run of
    capitals or a letter with a count (`[\\mathrm{O}_2]`) is a formula, and two formulas are
    evidence (`k[\\mathrm{NO}]^2[\\mathrm{O}_2]`), a lone capital is not."""
    while inner.tag == "mrow" and len(inner) == 1:
        inner = inner[0]
    base = inner
    if inner.tag in _SCRIPTS and len(inner):
        base = inner[0]
        while base.tag == "mrow" and len(base) == 1:
            base = base[0]
    upright = (base.tag == "mtext" and _text(base).isalpha()) or (
        base.tag == "mi" and (base.get("mathvariant") == "normal" or len(_text(base)) > 1)
    )
    if upright or (base.tag == "mrow" and len(base) and all(_upright_letter(k) for k in base)):
        evidence = is_species([inner], 0)
        formula = evidence or _counted(inner) or capital_symbols(_text(base))
        return _Bracket(base, evidence, formula)
    return None


def _closing_power(node: ET.Element) -> bool:
    """`]` with a power on it alone, as OpenStax writes `[A]^m`: `msup(mo ], m)`."""
    if node.tag != "msup" or len(node) != 2:
        return False
    base = node[0]
    while base.tag == "mrow" and len(base) == 1:
        base = base[0]
    return base.tag == "mo" and _text(base) == "]"


def _nest_bracket_powers(root: ET.Element) -> None:
    """`[ NO_2 ]^m` with the power on the `]` alone (`mo [`, tokens, `msup(mo ], m)`) is the bracket
    with its power: `msup(mrow([, tokens, ]), m)`, the shape every other bracket has, so one
    reading and one test serve both. Only a bracket of upright species tokens is regrouped."""
    for parent in list(root.iter()):
        i = 0
        while i < len(parent) - 2:
            if not (parent[i].tag == "mo" and _text(parent[i]) == "["):
                i += 1
                continue
            end = next(
                (
                    j
                    for j in range(i + 2, min(len(parent), i + 9))
                    if _closing_power(parent[j]) or _is_closing(parent[j])
                ),
                None,
            )
            inner = list(parent[i + 1 : end]) if end is not None else []
            if (
                end is not None
                and _closing_power(parent[end])
                and not any("(" in _text(k) or "[" in _text(k) for k in inner)
                and all(_is_species_token(k) or _scripted_species(k) for k in inner)
            ):
                closing = parent[end][0]
                while closing.tag == "mrow":
                    closing = closing[0]
                grouped = ET.Element("msup")
                row = ET.SubElement(grouped, "mrow")
                row.extend([parent[i], *inner, closing])
                grouped.append(parent[end][1])
                parent[i : end + 1] = [grouped]
            i += 1


def _capitals_of(base: ET.Element) -> str:
    """The letters of a run of two or more upright ASCII capitals (`\\mathrm{CF}`: two `mi`, or
    one), else ""."""
    while base.tag == "mrow" and len(base) == 1:
        base = base[0]
    if base.tag == "mrow":
        if not all(_upright_letter(k) for k in base):
            return ""
    elif base.tag not in {"mi", "mtext"} or base.get(APPLIED):
        return ""
    text = _text(base)
    return text if len(text) >= 2 and text.isascii() and _is_capitals(text) else ""


def mark_indices(root: ET.Element) -> None:
    """Decide once for the expression whether a run of capitals is indexed: when it has a
    subscript no formula writes (0, 1, a letter, an expression: `\\mathrm{CF}_0`,
    `\\mathrm{SS}_{\\mathrm{B}}`), every subscript on that run in the expression is an index too
    (`\\mathrm{CF}_2` beside `\\mathrm{CF}_1`). A lone `\\mathrm{CF}_2` stays a formula. Marked with
    `INDEXED`, which `_scripted_species` honours."""
    scripted: list[tuple[ET.Element, str]] = []
    indexed: set[str] = set()
    for node in root.iter():
        if node.tag in {"msub", "msubsup"} and len(node) >= 2 and not _script_is_charge(node):
            letters = _capitals_of(node[0])
            if letters:
                scripted.append((node, letters))
                if not _is_script_count(node[1]):
                    indexed.add(letters)
    for node, letters in scripted:
        if letters in indexed:
            node.set(INDEXED, "true")


def mark_concentrations(root: ET.Element) -> None:
    """Decide "the concentration of" once for the expression: when any `[ x ]` holds a species
    (`is_species`: `[\\mathrm{H}^+]`, `[\\mathrm{NH}_3]`) every bracketed upright letter, formula
    or charged species in it is a concentration (`[\\mathrm{A}^-]`, `[\\mathrm{HA}]`), otherwise
    none is. Marked with `CONCENTRATION`, which `is_element` honours."""
    _nest_bracket_powers(root)
    held: list[_Bracket] = []
    for parent in root.iter():
        kids = list(parent)
        for i in range(len(kids) - 2):
            change = i > 0 and _text(kids[i - 1]) in _DELTA  # a change of it: Δ[NO]
            if (
                kids[i].tag == "mo"
                and _text(kids[i]) == "["
                and _is_closing(kids[i + 2])
                and _text(kids[i + 2]) == "]"
            ):
                found = _bracket_species(kids[i + 1])
                if found is not None:
                    held.append(
                        found._replace(evidence=found.evidence or (change and found.formula))
                    )
            elif _bracket_end(kids, i) is not None:
                held.append(_Bracket(kids[i], True, True))  # `[H_3O^+]`: a species of tokens
            elif _bracket_end(kids, i, shape_only=True) is not None:
                # `[N_2O_4]` beside a species, or `\Delta[\mathrm{NO}]`: a change of a formula
                held.append(_Bracket(kids[i], change, True))
    formulas = sum(1 for bracket in held if bracket.formula)
    if formulas >= 2 or any(bracket.evidence for bracket in held):
        for bracket in held:
            bracket.node.set(CONCENTRATION, "true")


_CONDITION = re.compile(r"^(\d+(?:\.\d+)?)\s*([A-Za-zΩ°/]+)$")
_STATE_WITH = re.compile(r"^\(\s*(aq|s|l|g)\s*,(.+)\)$")
_MAX_STATE_SIBLINGS = 10


def _condition_words(text: str) -> str | None:
    """One condition of a state, a number and its unit: "0.10 M" -> "0.10 molar",
    "1 atm" -> "1 atmosphere". None when it is anything else."""
    match = _CONDITION.match(text.strip())
    if not match:
        return None
    count, unit = match.groups()
    name = "molar" if unit == "M" else unit_words(unit, count)
    return f"{count} {name}" if name else None


def _conditions_words(conditions: list[str]) -> str | None:
    """The conditions after a state, comma-separated; None when any one is not read."""
    spoken = [_condition_words(c) for c in conditions]
    if not spoken or any(w is None for w in spoken):
        return None
    return ", ".join(w for w in spoken if w)


def _state_at(kids: list[ET.Element], i: int) -> tuple[str, int] | None:
    """`( aq )` at kids[i], or one `mtext` "(aq)", with conditions after a comma
    (`(aq, 0.10 M)`): the state words ("aqueous, 0.10 molar") and the siblings used."""
    if kids[i].tag in {"mtext", "mi"}:
        text = _text(kids[i])
        if text.startswith("(") and text.endswith(")") and text[1:-1] in STATE_WORDS:
            return STATE_WORDS[text[1:-1]], 1
        with_conditions = _STATE_WITH.match(text) if kids[i].tag == "mtext" else None
        if with_conditions:
            state, rest = with_conditions.groups()
            spoken = _conditions_words(rest.split(","))
            return (f"{STATE_WORDS[state]}, {spoken}", 1) if spoken else None
    if i + 2 >= len(kids) or not (kids[i].tag == "mo" and _text(kids[i]) == "("):
        return None
    for used in (1, 2):
        inner = kids[i + 1 : i + 1 + used]
        closer = kids[i + 1 + used] if i + 1 + used < len(kids) else None
        if closer is None or not (closer.tag == "mo" and _text(closer) == ")"):
            continue
        word = "".join(_text(k) for k in inner)
        if word in STATE_WORDS and all(k.tag in {"mi", "mtext"} for k in inner):
            return STATE_WORDS[word], used + 2
    return _flat_state_with_conditions(kids, i)


def _flat_state_with_conditions(kids: list[ET.Element], i: int) -> tuple[str, int] | None:
    """`( a q , 0.10 M )` as flat siblings: the state, then comma-separated conditions."""
    end = next(
        (
            j
            for j in range(i + 2, min(len(kids), i + _MAX_STATE_SIBLINGS))
            if kids[j].tag == "mo" and _text(kids[j]) == ")"
        ),
        None,
    )
    if end is None:
        return None
    inner = kids[i + 1 : end]
    is_comma = [node.tag == "mo" and _text(node) == "," for node in inner]
    if not any(is_comma):
        return None
    first = is_comma.index(True)
    word = "".join(_text(k) for k in inner[:first])
    if word not in STATE_WORDS or not all(k.tag in {"mi", "mtext"} for k in inner[:first]):
        return None
    groups: list[list[ET.Element]] = [[]]
    for node, comma in zip(inner[first + 1 :], is_comma[first + 1 :], strict=True):
        if comma:
            groups.append([])
        else:
            groups[-1].append(node)
    if any(node.tag not in {"mn", "mi", "mtext"} for group in groups for node in group):
        return None
    texts = [" ".join(t for t in (_text(n) for n in group) if t) for group in groups]
    spoken = _conditions_words(texts)
    return (f"{STATE_WORDS[word]}, {spoken}", end - i + 1) if spoken else None


def _bracketed(kids: list[ET.Element], i: int) -> int | None:
    """`[ species ]` at kids[i] with one token inside that is a species (`is_species`, which a
    bracket marked by `mark_concentrations` is): the number of siblings, else None."""
    if (
        i + 2 < len(kids)
        and kids[i].tag == "mo"
        and _text(kids[i]) == "["
        and _species_base(kids[i + 1])
        and is_species(kids, i + 1)
        and _is_closing(kids[i + 2])
        and _text(kids[i + 2]) == "]"
    ):
        return 3
    return None


def _split_bracket(kids: list[ET.Element], i: int) -> ET.Element | None:
    """OpenStax puts the charge of a bracketed species on a row that holds the opening
    bracket: `msup(mrow([, Co), 2+)` then `]`. A scripted species made of what is inside, or
    None."""
    node = kids[i]
    if not (
        node.tag in _SCRIPTS
        and len(node)
        and i + 1 < len(kids)
        and _is_closing(kids[i + 1])
        and _text(kids[i + 1]) == "]"
    ):
        return None
    base = node[0]
    if not (
        base.tag == "mrow" and len(base) == 2 and _text(base[0]) == "[" and base[0].tag == "mo"
    ):
        return None
    if not _species_base(base[1]):
        return None
    synthetic = ET.Element(node.tag)
    synthetic.append(base[1])
    synthetic.extend(list(node)[1:])
    return synthetic


def is_chem_row(kids: list[ET.Element]) -> bool:
    """Does this row of siblings read as chemistry? Only when it holds a species that is
    unambiguous by itself (`is_species`), and for nothing else: a lone capital, however often
    it repeats, and the state symbols, arrows, brackets and numbers beside it are not evidence
    (`\\mathrm{V}(s)=\\mathrm{I}(s)`, `\\mathrm{V}\\rightarrow\\mathrm{W}`, `[\\mathrm{F}]`,
    `\\mathrm{Re}(s)` and `\\mathrm{G}(s)` are functions of s as often as a solid). A species must
    be unambiguous to be said as one (docs/output.md, "The principle")."""
    return any(is_species(kids, i) for i in range(len(kids)))


def _marked(node: ET.Element) -> bool:
    """Is `node`, or the letter a script hangs on, a bracket `mark_concentrations` marked?"""
    while node.tag == "mrow" and len(node) == 1:
        node = node[0]
    if node.get(CONCENTRATION):
        return True
    return node.tag in _SCRIPTS and len(node) > 0 and _marked(node[0])


def is_species(kids: list[ET.Element], i: int) -> bool:
    """The one test of chemistry evidence: is `kids[i]` a species? Yes for a species with a
    charge (`H^+`, `SO_4^{2-}`) or a formula or group with a count (`SO_4`, `(NO_3)_3`); two
    or more element symbols of which one has a lowercase letter (`NaCl`, `HCl`); a nuclide,
    whose mass number and atomic number stand before the symbol; a letter with a count of two
    or more beside a symbol, no space between (the `H_2` and the `O` of `H_2O`); an electron
    with its charge; a bracket the expression marked as a concentration; anything after `(aq)`.
    A run of single capitals (`NO`, `HI`, `NP`, `CPU`) is a species only with a count of its own
    (`2NO`, `NO_2`) or beside a species that needs nothing beside it (`CO` in `CO + NO_2`): it
    is an acronym, a grammar rule or a product of letters as often. No for one upright capital
    or letter on its own, one element symbol (`Na`, `Re`), a letter with a plain script (`C_1`,
    `Fr_1`, `x^-`), a subscript of 1, two counted letters side by side (`V_2 I_2`) and an
    upright `e` with a power, whatever stands beside them (a state symbol other than `(aq)`,
    an arrow, a bracket, a number): that is the same token as a variable, a constant or a name."""
    if _evidence(kids, i):
        return True
    return _capital_run(kids, i) and any(_evidence(kids, j) for j in range(len(kids)) if j != i)


def _evidence(kids: list[ET.Element], i: int) -> bool:
    """Is `kids[i]` a species whatever else the row holds: `is_species` less the run of capitals
    that takes its evidence from a species beside it."""
    return _by_itself(kids, i) or (_capital_run(kids, i) and _has_coefficient(kids, i))


def _is_capitals(text: str) -> bool:
    return text.isalpha() and text.isupper()


def capital_symbols(text: str) -> bool:
    """Is `text` two or more ASCII capitals that spell element symbols (`NO`, `CO`, `HI`)? Said as
    a word it is "no", "co" or "hi": a voice is told the letters."""
    symbols = element_symbols(text) if text.isascii() and _is_capitals(text) else None
    return symbols is not None and len(symbols) >= 2


def _capital_run(kids: list[ET.Element], i: int) -> bool:
    """Is kids[i] part of a run of two or more single-capital element symbols with no count
    of its own (`NO`, `HI`, `NP`): chemistry only with evidence beside it."""
    spelled = _spelled(kids, i)
    return bool(spelled) and _is_capitals(spelled)


def capital_run_words(kids: list[ET.Element], i: int) -> tuple[list[str], int] | None:
    """The reading of a run of upright single capitals that starts at kids[i] in a row that is no
    chemistry (`\\mathrm{BC}`: boron and carbon as often as two letters of a name). The letters
    are said as the letters of one word, with no "cap", so it reads as `\\mathrm{AB}` does and
    `AB = BC` reads alike on both sides. None when kids[i] does not start such a run."""
    start, end = run_bounds(kids, i)
    if start != i or end - start < 2:
        return None
    if not all(
        _upright_letter(k) and _text(k).isascii() and _text(k).isupper() for k in kids[start:end]
    ):  # a Greek capital (`\Delta`) keeps its name ("cap delta")
        return None
    return [" ".join(_text(k) for k in kids[start:end])], end - start


def _has_coefficient(kids: list[ET.Element], i: int) -> bool:
    """A number in front of the run kids[i] is part of (`2NO`): its own count."""
    start, _ = run_bounds(kids, i)
    return start > 0 and _is_coefficient(kids, start - 1)


def _fluid_state_after(kids: list[ET.Element], i: int) -> bool:
    """Do two counted letters carry a formula's own evidence: typed in one `\\mathrm{}` group (the
    converter's `:chemical-formula`, `FORMULA`), or followed, no space between, by the state
    `(g)` or `(l)` (`C_2H_4(g)`)? `(s)` is not evidence (the `s` of a transfer function) and
    `(aq)` is evidence on its own."""
    if kids[i].get(FORMULA):
        return True
    if i + 1 >= len(kids) or kids[i].get(SPACED):
        return False
    state = _state_at(kids, i + 1)
    return state is not None and state[0].startswith(("gas", "liquid"))


def _joined(kids: list[ET.Element], i: int) -> bool:
    """A letter with a count of two or more and an element symbol side by side, no space between
    (`\\mathrm{H}_2\\mathrm{O}`): a formula. Two counted letters alone
    (`\\mathrm{V}_2\\mathrm{I}_2`) are two indexed letters; three or more in a row are a formula
    (`C_6H_{12}O_6`). An author's
    space ends a formula as it ends a run of letters (`\\mathrm{V}\\,\\mathrm{I}_2`)."""
    if i == 0 or kids[i - 1].get(SPACED):
        return False
    node, before = kids[i], kids[i - 1]

    def bare(token: ET.Element) -> bool:
        return _is_species_token(token) or _is_strong_scripted(token)

    def piece(j: int, spaced_after: int) -> bool:
        return (
            0 <= j < len(kids)
            and not kids[spaced_after].get(SPACED)
            and (bare(kids[j]) or _counted(kids[j]))
        )

    if _counted(node) and _counted(before):
        return piece(i + 1, i) or piece(i - 2, i - 2) or _fluid_state_after(kids, i)
    return (_counted(node) and bare(before)) or (_counted(before) and bare(node))


def _by_itself(kids: list[ET.Element], i: int) -> bool:
    node = kids[i]
    if _marked(node) or _is_strong_scripted(node):
        return True
    if _starts_nuclide(node) and (
        node.tag in {"mmultiscripts", "msubsup"}
        or (i + 1 < len(kids) and _is_species_token(kids[i + 1]))
    ):
        return True  # a mass number alone before a letter with a script (`{}^2 B_2`) is no nuclide
    spelled = _spelled(kids, i)
    if spelled and not _is_capitals(spelled):
        return True  # "NaCl", "HCl": a lowercase letter, so no acronym
    for synthetic in (_split_pair(kids, i), _split_bracket(kids, i)):
        if synthetic is not None and _is_strong_scripted(synthetic):
            return True
    if _joined(kids, i):
        return True  # the `H_2` and the `O` of `H_2O`
    state = _state_at(kids, i)
    return (
        state is not None
        and state[0].startswith("aqueous")
        and i > 0
        and _ends_species(kids[i - 1])
    )


def _symbol(node: ET.Element) -> bool:
    """One element symbol of a run: an upright capital, or a two-letter symbol as one `mi`."""
    if node.tag != "mi" or node.get(APPLIED):
        return False
    return _upright_letter(node) or (len(_text(node)) == 2 and _text(node) in ELEMENTS)


def run_bounds(kids: list[ET.Element], i: int) -> tuple[int, int]:
    """The siblings of the run of upright element symbols around kids[i], as start and end (or
    i and i + 1 when kids[i] is no symbol). One `mi` per element symbol is how the converter
    writes a formula and the speech tree has lost the row round it, so the run is what spells
    the formula (`H`, `I` for `HI`; `Na`, `Cl` for `NaCl`). An author's space ends a formula
    (`\\mathrm{M}\\ \\mathrm{HCl}`)."""
    start, end = i, i + 1
    if not _symbol(kids[i]):
        return start, end
    while start > 0 and _symbol(kids[start - 1]) and not kids[start - 1].get(SPACED):
        start -= 1
    while end < len(kids) and _symbol(kids[end]) and not kids[end - 1].get(SPACED):
        end += 1
    return start, end


def _spelled(kids: list[ET.Element], i: int) -> str:
    """The letters of the formula kids[i] belongs to when it spells two or more element symbols
    (`NaCl`, `HSO`, `NO`): one token, one row of upright letters, a run of `mi`, or an `mtext`
    that holds a formula the way OpenStax writes one (digits in it are a count). "" when it does
    not: not `Na` or `Re`, one symbol that is a word as often."""
    node = kids[i]
    if node.get(APPLIED):
        return ""
    if node.tag == "mrow":
        return _text(node) if _formula_run(node) else ""
    if node.tag in {"mi", "mtext"}:
        symbols = element_symbols(_text(node))
        if symbols is not None and len(symbols) >= 2:
            return _text(node)
    start, end = run_bounds(kids, i)
    run = "".join(_text(k) for k in kids[start:end]) if _symbol(node) else ""
    symbols = element_symbols(run)
    if symbols is not None and len(symbols) >= 2:
        return run
    formula = _formula_text(node)
    return _text(node) if formula is not None and len(formula) >= 2 else ""


def _is_charge_script(node: ET.Element) -> bool:
    """A charge on an empty base, which is how OpenStax writes the charge of a species that
    already has a count: `msub(MnO, 4)` then `msup(<empty>, −)`."""
    return (
        node.tag == "msup"
        and len(node) == 2
        and not _text(node[0])
        and len(node[0]) == 0
        and _charge_words(node[1]) is not None
    )


def _ends_species(node: ET.Element) -> bool:
    return (
        _is_species_token(node)
        or _scripted_species(node)
        or _is_closing(node)
        or _is_charge_script(node)
        or (_upright_letter(node) and _text(node).islower())  # the tail of "Cl" as two letters
        or (
            node.tag in _SCRIPTS
            and len(node) > 0
            and _upright_letter(node[0])
            and _text(node[0]).islower()
        )  # the tail of "Zn" with its charge: msup(n, 2+)
    )


def _takes_state(kids: list[ET.Element], j: int) -> bool:
    """Does a state symbol after kids[j] belong to a species? It follows what is a species, or
    reads as one in a reaction; a lone capital elsewhere in the row (`\\mathrm{Y}(s)` in
    `\\mathrm{NaCl}(s)=\\mathrm{Y}(s)`) is a letter with a bracket after it: the state is the
    species' own."""
    if not _ends_species(kids[j]):
        return False
    node = kids[j]
    while node.tag == "mrow" and len(node) == 1:
        node = node[0]
    lone = (
        node.tag in {"mi", "mtext"}
        and len(_text(node)) == 1
        and _text(node).isupper()
        and (node.tag == "mtext" or node.get("mathvariant") == "normal")
        and sum(_symbol(k) for k in kids[slice(*run_bounds(kids, j))]) < 2
    )
    if not lone or is_species(kids, j):
        return True
    return any(_is_arrow(k) and _reacts(kids, n) for n, k in enumerate(kids))


def _letters(text: str) -> str:
    """ "Na" -> "N a": each letter said on its own, capitals as they are."""
    return " ".join(text)


STARS = {"*", "∗", "⋆"}


def is_star(node: ET.Element) -> bool:
    """The asterisk written after a species or a nuclide (an excited state)."""
    return node.tag in {"mo", "mi", "mtext"} and _text(node) in STARS


def _charge_words(node: ET.Element) -> list[str] | None:
    """A raised charge ("+", "2−", "3+") as words: "plus", "2 minus"."""
    match = _CHARGE.match(_text(node).replace(" ", ""))
    if not match:
        return None
    digits, sign = match.groups()
    return [*([digits] if digits else []), _SIGNS[sign]]


def _species_words(node: ET.Element) -> list[str]:
    text = _text(node)
    if _is_electron(node):
        count = text[:-1]
        return [*([count + ","] if count else []), "e"]
    formula = _MTEXT_FORMULA.match(text) if node.tag == "mtext" else None
    if formula is not None and _formula_text(node) is not None:
        coefficient = formula.group(1)
        pieces = [
            _letters(piece) if piece[0].isalpha() else piece
            for piece in re.findall(r"[A-Z][a-z]?|\d+", text[len(coefficient) :])
        ]
        return [coefficient + ",", *pieces] if coefficient else pieces
    return [_letters(text)]


def _is_count(node: ET.Element) -> bool:
    """A count: digits, as a number or, in a book's `NO_2`, as text."""
    return node.tag in {"mn", "mtext"} and _text(node).isdigit()


def _is_script_count(node: ET.Element) -> bool:
    """A count a subscript can hold: two or more. A subscript of 1 is an index (`\\mathrm{Fr}_1`);
    no formula writes one."""
    return _is_count(node) and int(_text(node)) >= 2


def _base_words(base: ET.Element, speak: Speak) -> list[str]:
    """The words of what a script hangs on: a token, another scripted species, or a group."""
    if _is_species_token(base):
        return _species_words(base)
    if base.tag in _SCRIPTS:
        return scripted_words(base, speak) or speak(base)
    if base.tag == "mrow":
        return _read_row(list(base), speak)
    return speak(base)


def scripted_words(node: ET.Element, speak: Speak, *, in_row: bool = False) -> list[str] | None:
    """A scripted species as a teacher says it: counts and charges are numbers and signs.
    None when it is not one (or its script is not a count or a charge), and for one letter
    with a plain script (`\\mathrm{C}_1`) unless `in_row`: the row it sits in is chemistry."""
    if not _scripted_species(node) or (_is_weak_scripted(node) and not in_row):
        return None
    if node.tag == "msub":
        sub, sup = node[1], None
    elif node.tag == "msup":
        sub, sup = None, node[1]
    else:
        sub, sup = node[1], node[2]
    if sub is not None and not (_is_script_count(sub) or (in_row and _species_base(sub))):
        return None  # a letter below is an index, a formula's only in a row that is chemistry
    charge = None
    if sup is not None:
        charge = _charge_words(sup)
        if charge is None:
            return None
    words = _base_words(node[0], speak)
    if sub is not None:
        words += speak(sub)
    return [*words, *(charge or [])]


def _holds_formula(inner: list[ET.Element]) -> bool:
    """Do the tokens inside a bracket spell a formula: a species (`is_chem_row`) or letters with a
    count of two or more, two or more of them (`N_2 O_5`, `C_4 H_6`)?"""
    return is_chem_row(inner) or sum(_counted(k) for k in inner) >= 2


def _bracket_end(kids: list[ET.Element], i: int, *, shape_only: bool = False) -> int | None:
    """The `]` of `[ a b ]` at kids[i] when what is inside, several tokens, is a species
    (`[H_3O^+]`: `is_chem_row`, and every token a species token or a script on one), or, with
    `shape_only` or once `mark_concentrations` marked the `[`, when it has that shape: the
    expression holds a species elsewhere; else None."""
    if not (kids[i].tag == "mo" and _text(kids[i]) == "["):
        return None
    for j in range(i + 2, min(len(kids), i + 9)):
        if kids[j].tag == "mo" and _text(kids[j]) == "]":
            inner = kids[i + 1 : j]
            if (
                inner
                and not any("(" in _text(k) or "[" in _text(k) for k in inner)
                and (shape_only or kids[i].get(CONCENTRATION) or _holds_formula(inner))
                and all(
                    _is_species_token(k) or _scripted_species(k) or _is_closing(k) for k in inner
                )
            ):
                return j
            return None
    return None


def _concentration(kids: list[ET.Element], i: int, speak: Speak) -> tuple[list[str], int] | None:
    """`[ species ]` as flat siblings: "the concentration of ..." and the siblings used."""
    if not (kids[i].tag == "mo" and _text(kids[i]) == "["):
        return None
    single = _bracketed(kids, i)
    if single is not None:
        return ["the concentration of", *_read_row([kids[i + 1]], speak)], single
    end = _bracket_end(kids, i)
    if end is None:
        return None
    return ["the concentration of", *_read_row(kids[i + 1 : end], speak)], end - i + 1


def _arrow_words(node: ET.Element) -> list[str] | None:
    text = _text(node)
    if node.tag not in {"mo", "mi"}:
        return None
    if text in EQUILIBRIUM:
        return ["is in equilibrium with"]
    if text in FORWARD:
        return ["reacts to form"]
    if text in BACKWARD:
        return ["is formed from"]
    return None


# After a species in a reaction: ↑ is a gas given off, ↓ a precipitate formed.
_PRODUCT_MARKS = {"↑": "gas given off", "↓": "precipitate"}


def _ends_with_state(kids: list[ET.Element], end: int) -> bool:
    """Does a state symbol ("(aq)", or "(", "aq", ")") end at kids[end]?"""
    for start in range(max(end - _MAX_STATE_SIBLINGS, 1), end + 1):
        state = _state_at(kids, start)
        if state and start + state[1] - 1 == end and _takes_state(kids, start - 1):
            return True
    return False


def starts_species(kids: list[ET.Element], i: int) -> bool:
    node = kids[i]
    return (
        _is_species_token(node)
        or _scripted_species(node)
        or _flat_pair(kids, i)
        or _split_pair(kids, i) is not None
        or _group_of_species(node)
    )


def _couple(kids: list[ET.Element], i: int) -> bool:
    """A `/` between two species is a redox couple (`Cu²⁺/Cu`, `Cl₂/Cl⁻`), not a quotient.
    It needs a species (or its state symbol) on both sides; a bracket or a closing
    parenthesis before it is a quotient (`[A]/[B]`) and reads as one."""
    node = kids[i]
    if node.tag != "mo" or _text(node) not in {"/", "∕"} or not 0 < i < len(kids) - 1:
        return False
    before = kids[i - 1]
    ends = (
        _is_species_token(before)
        or _scripted_species(before)
        or _is_charge_script(before)
        or (_upright_letter(before) and _text(before).islower())
        or _ends_with_state(kids, i - 1)
    )
    return ends and starts_species(kids, i + 1)


def _over_arrow(node: ET.Element) -> list[str] | None:
    """An arrow with a label over it: "reacts, with heat, to form"."""
    if node.tag != "mover" or len(node) != 2:
        return None
    arrow = _arrow_words(node[0])
    label = _text(node[1])
    if arrow is None or not label:
        return None
    with_ = "with heat" if label in _HEAT else f"with {label}"
    if arrow == ["reacts to form"]:
        return ["reacts,", with_ + ", to form"]
    if arrow == ["is in equilibrium with"]:
        return ["is in equilibrium with,", with_]
    return None


def _reacts(kids: list[ET.Element], i: int) -> bool:
    """Is the arrow at kids[i] a reaction arrow? Only when a side of it, up to the next arrow,
    holds a species (`is_species`). An arrow between lone capitals or letters with a count
    (`\\mathrm{N}\\rightarrow\\mathrm{N}+1`, `B_2\\to E`) has no species at either end and is an
    arrow; the other side of a species is a product as often as not (`Cu^{2+}+2e^-\\to Cu(s)`)."""
    if not 0 < i < len(kids) - 1:
        return False

    def holds_species(span: range) -> bool:
        for j in span:
            if _is_arrow(kids[j]):
                return False
            if is_species(kids, j):
                return True
        return False

    left = range(i - 1, -1, -1)
    right = range(i + 1, len(kids))
    return holds_species(left) or holds_species(right)


def _read_row(kids: list[ET.Element], speak: Speak) -> list[str]:
    """The words of a row already known to be chemistry."""
    words: list[str] = []
    i = 0
    while i < len(kids):
        found = read_at(kids, i, speak)
        if found is None:
            words += speak(kids[i])
            i += 1
        else:
            words += found[0]
            i += found[1]
    return words


def _pause_after_charge(kids: list[ET.Element], i: int) -> bool:
    """After a charge, a sign between two species ("N a plus, plus C l minus") or the next
    species itself ("N a plus, C l minus") is a new word: a pause keeps the charge from being
    heard as a count of what follows."""
    if i + 1 >= len(kids):
        return False
    following = kids[i + 1]
    sign = following.tag == "mo" and _text(following) == "+"
    return sign or starts_species(kids, i + 1)


def _is_coefficient(kids: list[ET.Element], i: int) -> bool:
    """A whole number in front of a species with nothing between ("2" then H, 2, O) when it
    does not follow a species (then it would be a count): the number of molecules."""
    node = kids[i]
    return (
        _is_count(node)
        and (i == 0 or not _ends_species(kids[i - 1]))
        and i + 1 < len(kids)
        and starts_species(kids, i + 1)
    )


def read_at(kids: list[ET.Element], i: int, speak: Speak) -> tuple[list[str], int] | None:
    """The chemistry reading of what starts at kids[i] (a species, an ion, a state symbol, an
    arrow, a concentration) and the siblings it covers, or None. The caller has decided the
    row is chemistry (`is_chem_row`)."""
    node = kids[i]
    if _is_coefficient(kids, i):
        return [_text(node) + ","], 1  # "2, H 2 O": a pause keeps 2 H from reading as H 2
    state = _state_at(kids, i)
    if state is not None and i > 0 and _takes_state(kids, i - 1):
        # A comma after it when more follows, so a plus after "aqueous" is the sign between
        # two species and not a charge ("A g plus aqueous, plus C l minus aqueous").
        more = i + state[1] < len(kids)
        return [state[0] + ("," if more else "")], state[1]
    concentration = _concentration(kids, i, speak)
    if concentration is not None:
        return concentration
    split = _split_bracket(kids, i)
    if split is not None:
        words = scripted_words(split, speak, in_row=True)
        if words is not None:
            return ["the concentration of", *words], 2
    if i > 0 and _ends_species(kids[i - 1]) and _is_charge_script(node):
        charge = _charge_words(node[1]) or []
        if _pause_after_charge(kids, i):
            charge[-1] += ","
        return charge, 1
    scripted = scripted_words(node, speak, in_row=True)
    if scripted is not None:
        if node.tag in {"msup", "msubsup"} and _pause_after_charge(kids, i):
            scripted[-1] += ","  # "N a plus, plus C l minus": a charge, then the sign
        return scripted, 1
    split = _split_pair(kids, i)
    if split is not None:
        words = scripted_words(split, speak, in_row=True)
        if words is not None:
            return words, 2
    if _flat_pair(kids, i):
        return [_letters(_text(node) + _text(kids[i + 1]))], 2
    if _is_species_token(node):
        return _species_words(node), 1
    arrow = _over_arrow(node) or _arrow_words(node)
    if arrow is not None and _reacts(kids, i):
        return arrow, 1
    if _couple(kids, i):
        return ["slash"], 1
    mark = _PRODUCT_MARKS.get(_text(node)) if node.tag in {"mo", "mi"} else None
    if mark and i > 0 and (_ends_species(kids[i - 1]) or _ends_with_state(kids, i - 1)):
        return [mark], 1
    return None


def _is_arrow(node: ET.Element) -> bool:
    return _arrow_words(node) is not None or _over_arrow(node) is not None


def _cell_parts(cell: ET.Element) -> list[ET.Element]:
    if not len(cell):  # a cell that is one bare token
        return [cell]
    return list(cell[0]) if len(cell) == 1 and cell[0].tag == "mrow" else list(cell)


def _is_arrow_cell(cell: ET.Element) -> bool:
    parts = _cell_parts(cell)
    return len(parts) == 1 and _is_arrow(parts[0])


def row_parts(cells: list[ET.Element], speak: Speak) -> list[str] | None:
    """The readings of the cells of a table row that has an arrow in a cell of its own (a
    half-reaction: species, arrow, species). The arrow cell, the cell before it and the cell
    after it read as one run, so the arrow gets the species around it ("reacts to form") and
    a state symbol knows the species before it; the other cells read alone. None when the row
    has no such arrow or the run is not chemistry; the caller then reads every cell alone."""
    arrows = {k for k, cell in enumerate(cells) if _is_arrow_cell(cell)}
    if not arrows:
        return None
    spoken: list[str] = []
    k = 0
    while k < len(cells):
        if k in arrows or k + 1 in arrows:
            end = min(k + (2 if k in arrows else 3), len(cells))
            flat = [part for cell in cells[k:end] for part in _cell_parts(cell)]
            if not is_chem_row(flat):
                return None
            row = ET.Element("mrow")
            row.extend(flat)
            spoken.append(" ".join(speak(row)))
            k = end
        else:
            spoken.append(" ".join(speak(cells[k])))
            k += 1
    return spoken

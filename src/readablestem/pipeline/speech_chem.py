"""Chemistry in the speech reading (docs/chemistry.md): formulas, ions, state symbols,
reaction arrows and bonds, read the way a chemistry teacher says them.

`pipeline.speech` hands a row of MathML siblings to `read_at` before it reads one sibling
at a time. Whether a row is chemistry is not decided here: `chem_mathml.shape_chemistry` decides it
once, for the page and for the speech alike, and the answer is carried on the nodes of the row
(`CHEMISTRY`, read by `is_chem_row`). The state symbols, the arrow and the bonds read only in a
row that is, and only a reaction arrow does: `\\implies` is logic. Whether a bracket holds a
species is decided once for the expression (`mark_concentrations`), because `[\\mathrm{HA}]` does
only beside `[\\mathrm{H}^+]`; the bracket is said as printed, for it is a concentration in a
rate law and a complex in `[\\mathrm{Co(NH_3)_6}]\\mathrm{Cl_3}`.
Both shapes of MathML are read: the converter's (`\\mathrm{H_2O}`: one `mi` per element) and
OpenStax's (one `mtext` for "HSO" or "2e", `mn` for a count or a charge).

| MathML | spoken |
|---|---|
| `H`, subscript 2, `O` | "H 2 O" (counts are numbers, no "sub") |
| `Na`, superscript `+` | "N a plus" |
| `SO`, subscript 4, superscript `2-` | "S O 4 charge 2 minus" |
| `(aq)` `(s)` `(l)` `(g)` after a species | "aqueous" "solid" "liquid" "gas" |
| `->` between species | "reacts to form" |
| `<=>` between species | "is in equilibrium with" |
| an arrow with `\\Delta` or `heat` over it | "reacts, with heat, to form" |
| `(aq, 0.10 M)`, `(g, 1 atm)` (a state with conditions) | "aqueous, 0.10 molar" |
| `Cu`, 2+, `/`, `Cu` (a redox couple) | "C u charge 2 plus slash C u", never "divided by" |
| an arrow in a table cell of its own | read with the cells around it (`row_parts`) |
| `[`, a species, `]` | "open bracket H 3 O plus close bracket" |
| a line, `=` or `≡` between uncharged species | "single bond", "double bond", "triple bond" |
| a raised dot before a species or its count | "dot" (`\\mathrm{CuSO_4·5H_2O}`) |
| the electron `e` (with a raised minus) | "e minus" |
| a coefficient (`2` before `H`, `2e`, an `mtext` "2H") | "2," then the formula: "2, H 2 O" |
| a charge before a `+` or the next species | a comma after: "C u charge 2 plus, plus 2, e minus" |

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
from functools import cache

from readablestem.pipeline.chem_mathml import has_evidence
from readablestem.pipeline.chem_valence import (
    LONE_PAIR,
    REST_GROUPS,
    Piece,
    dotted_symbol,
    is_nonmetal,
    never_bonds,
    piece,
)
from readablestem.pipeline.formula_tree import APPLIED, CHEMISTRY, SPACED, TIGHT, WIDE, WORD
from readablestem.pipeline.hyphens import words
from readablestem.pipeline.speech_nuclides import ELEMENTS, element_symbols, nuclide_words
from readablestem.pipeline.speech_units import unit_words

STATE_WORDS = {"aq": "aqueous", "s": "solid", "l": "liquid", "g": "gas"}
EQUILIBRIUM = {"⇌", "⇋", "⇄", "⇆"}
FORWARD = {"→", "⟶"}  # `⟹` (`\\implies`) is logic, never a reaction
BACKWARD = {"←", "⟵"}
_DELTA = {"Δ", "∆"}
_HEAT = _DELTA | {"heat"}
_CHARGE = re.compile(r"^(\d*)([+−–-])$")
_MTEXT_FORMULA = re.compile(r"^(\d*)((?:[A-Z][a-z]?\d*)+)$")
_ELECTRON = re.compile(r"^(\d*)e$")
_SIGNS = {"+": "plus", "−": "minus", "–": "minus", "-": "minus"}
_SCRIPTS = {"msub", "msup", "msubsup"}
CONCENTRATION = "data-concentration"
ARROW_LABEL = "data-arrow-label"
Speak = Callable[[ET.Element], list[str]]


def _text(node: ET.Element) -> str:
    return "".join(node.itertext()).strip()


def _upright_letter(node: ET.Element) -> bool:
    return node.tag == "mi" and len(_text(node)) == 1 and node.get("mathvariant") == "normal"


def is_element(node: ET.Element) -> bool:
    """An upright element symbol: an `mi` that is upright (`mathvariant="normal"`, or
    longer than one letter) and names an element, an `mrow` of the two letters of one (what
    carries a charge or a count, `group_element_symbols`), or an `mtext` that does. Italic
    letters are variables. A name the markup applied to an argument is a function, not a symbol
    (`2\\Pr_x f`: `Pr` is also praseodymium); the mark is on the name under a script too."""
    if node.get(APPLIED) or node.get(WORD):
        return False
    if node.get(CONCENTRATION) or dotted_symbol(node) is not None:
        return True
    text = _text(node)
    if node.tag == "mrow":
        return _formula_run(node)
    if node.tag == "mi":
        upright = node.get("mathvariant") == "normal" or len(text) > 1
        return upright and text in ELEMENTS
    if node.tag == "mtext":
        return text in ELEMENTS
    return False


def _formula_text(node: ET.Element) -> list[str] | None:
    """The element symbols of an `mtext` that holds a formula the way OpenStax writes one
    ("2H", "NaCl", "HSO"), or None."""
    if node.tag != "mtext" or node.get(WORD):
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
    return any(_is_species_token(k) or _scripted_species(k) for k in kids[1:-1])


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
    has a count ("SO" with 4, then its charge), a bracket group around species, or a whole
    formula in one group (`\\mathrm{SO_4}^{2-}`, `{\\text{NH}_4}^+`)."""
    if _is_species_token(node):
        return True
    if node.tag in _SCRIPTS and len(node):
        return _species_base(node[0])
    return node.tag == "mrow" and (
        _group_of_species(node) or (len(node) > 0 and all(_species_base(kid) for kid in node))
    )


def _scripted_species(node: ET.Element) -> bool:
    """A subscript or superscript on a species (not on a function name applied to an argument)."""
    return (
        node.tag in _SCRIPTS and len(node) > 0 and not node.get(APPLIED) and _species_base(node[0])
    )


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


def _join_split_brackets(root: ET.Element) -> None:
    """OpenStax puts the charge of a bracketed species on a row that holds the opening bracket:
    `msup(mrow([, Co), 2+)` then `]`. Written as every other bracket: `[`, `msup(Co, 2+)`, `]`."""
    for parent in root.iter():
        for i in range(len(parent) - 2, -1, -1):
            node = parent[i]
            if not (node.tag in _SCRIPTS and node[0].tag == "mrow" and len(node[0]) == 2):
                continue
            opener, base = node[0]
            if _text(opener) == "[" and _text(parent[i + 1]) == "]" and _species_base(base):
                script = ET.Element(node.tag, node.attrib)
                script.extend([base, *list(node)[1:]])
                parent[i : i + 1] = [opener, script]


def _spells(inner: list[ET.Element]) -> bool:
    """Is it a formula by its letters: two or more element symbols (`[\\mathrm{NO}]`), or one
    with a count (`[\\mathrm{O}_2]`)?"""
    symbols = element_symbols("".join(_text(_base(node)) for node in inner)) or []
    counted = any(node.tag == "msub" and _is_script_count(node[1]) for node in inner)
    return len(symbols) + counted >= 2


def _bracket(kids: list[ET.Element], i: int) -> list[ET.Element]:
    """What stands between `[` at kids[i] and its `]` when it is upright letters or a formula,
    with their scripts: something a concentration can be taken of. Else empty."""
    if not (kids[i].tag == "mo" and _text(kids[i]) == "["):
        return []
    inner: list[ET.Element] = []
    for node in kids[i + 1 :]:
        if node.tag == "mo":
            return inner if _text(node) == "]" else []
        base = _base(node)
        upright = (
            base.tag in {"mi", "mtext"}
            and _text(base).isalpha()
            and (base.tag == "mtext" or len(_text(base)) > 1 or base.get("mathvariant") == "normal")
        )
        if not upright:
            return []
        inner.append(node)
    return []


def _base(node: ET.Element) -> ET.Element:
    """The token a script hangs on, or `node`."""
    while len(node) and (node.tag in _SCRIPTS or (node.tag == "mrow" and len(node) == 1)):
        node = node[0]
    return node


def mark_arrow_labels(root: ET.Element) -> None:
    """Mark what is written over and under an arrow: `-H_2O` there is what the reaction loses."""
    for node in root.iter():
        if node.tag in {"mover", "munder", "munderover"} and _arrow_words(_base_under(node)):
            for label in node[1:]:
                for part in label.iter():
                    part.set(ARROW_LABEL, "true")


def _base_under(node: ET.Element) -> ET.Element:
    while node.tag in {"mover", "munder", "munderover"} and len(node):
        node = node[0]
    return node


def mark_concentrations(root: ET.Element) -> None:
    """Decide once for the expression which brackets hold a species: when one `[ x ]` holds a
    formula (`[\\mathrm{H}^+]`, `[\\mathrm{NH}_3]`), every bracket of upright letters in it is a
    concentration (`[\\mathrm{A}^-]`, `[\\mathrm{HA}]`); otherwise none is (`[\\mathrm{M}]x`, a
    matrix). A bracket with a charge of its own (`[\\mathrm{PtCl_6}]^{2-}`) is a complex ion, never
    a concentration, whose power is a plain number. Marked with `CONCENTRATION`, which
    `is_element` honours."""
    _join_split_brackets(root)
    _nest_bracket_powers(root)
    ions = {
        id(node[0])
        for node in root.iter()
        if node.tag in {"msup", "msubsup"} and len(node) > 1 and _charge_words(node[-1])
    }
    rows = [list(row) for row in root.iter() if len(row) > 2 and id(row) not in ions]
    held = [
        (kids[i], i > 0 and _text(kids[i - 1]) in _DELTA, inner)
        for kids in rows
        for i in range(len(kids))
        if (inner := _bracket(kids, i))
    ]
    formulas = sum(_spells(inner) for _, _, inner in held)
    changes = any(change and _spells(inner) for _, change, inner in held)
    if formulas < 2 and not changes and not any(has_evidence(k) for _, _, k in held):
        return
    for bracket, _, inner in held:
        bracket.set(CHEMISTRY, "true")
        bracket.set(CONCENTRATION, "true")
        for node in inner:
            _base(node).set(CONCENTRATION, "true")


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


def is_chem_row(kids: list[ET.Element]) -> bool:
    """Is this row of siblings chemistry? The one decision, made where the MathML gets its shape
    (`chem_mathml.shape_chemistry`) and carried here on the nodes of the row (`CHEMISTRY`)."""
    return any(kid.get(CHEMISTRY) for kid in kids)


def _is_capitals(text: str) -> bool:
    return text.isalpha() and text.isupper()


def capital_symbols(text: str) -> bool:
    """Is `text` two or more ASCII capitals that spell element symbols (`NO`, `CO`, `HI`)? Said as
    a word it is "no", "co" or "hi": a voice is told the letters."""
    symbols = element_symbols(text) if text.isascii() and _is_capitals(text) else None
    return symbols is not None and len(symbols) >= 2 and not is_capital_name(text)


def is_capital_name(text: str, *, called: bool = False) -> bool:
    """Do capitals spell a procedure's name: an English word of four letters or more (`MERGE`,
    `INSERT`), or of three with its argument after it (`POP(S)`)?"""
    return text.isupper() and len(text) > 3 - called and text.lower() in words()


def in_pairs(text: str) -> bool:
    """Every letter twice over, as a genotype is written (`BB`, `Bb`, `TtYY`): the case is then
    all such a word says (two copies of a gene, the capital first), so it is said. (`II` is a
    number, and `mM` a unit.)"""
    pairs = len(text) % 2 == 0 and text[::2].lower() == text[1::2].lower()
    named = set(text) == {"I"} or any(
        a.islower() and b.isupper() for a, b in zip(text[::2], text[1::2], strict=False)
    )
    return pairs and text.isalpha() and not named


def capital_run_words(kids: list[ET.Element], i: int) -> tuple[list[str], int] | None:
    """The reading of a run of upright single capitals that starts at kids[i] in a row that is no
    chemistry (`\\mathrm{BC}`: boron and carbon as often as two letters of a name). The letters
    are said as the letters of one word, with no "cap", so it reads as `\\mathrm{AB}` does and
    `AB = BC` reads alike on both sides (`BB`, beside `Bb`, keeps its capitals: `in_pairs`); a
    procedure's name is said as a word (`UNION(x, y)`: each of its letters is an element too). None
    when kids[i] does not start such a run."""
    if i and _symbol(kids[i]) and _symbol(kids[i - 1]) and not kids[i - 1].get(SPACED):
        return None  # inside a run, whose first symbol has answered for all of it
    start, end = run_bounds(kids, i)
    in_one = kids[i].tag == "mtext" and capital_symbols(_text(kids[i]))
    if end - start < 2 and not in_one:
        return None
    if not in_one and not all(
        _upright_letter(k) and _text(k).isascii() and _text(k).isupper() for k in kids[start:end]
    ):  # a Greek capital (`\Delta`) keeps its name ("cap delta")
        return None
    name = "".join(_text(k) for k in kids[start:end])
    called = end < len(kids) and _text(kids[end]).startswith("(")
    if in_pairs(name):
        return [" ".join(f"cap {letter}" for letter in name)], end - start
    return [name if is_capital_name(name, called=called) else " ".join(name)], end - start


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
    )


def _letters(text: str) -> str:
    """ "Na" -> "N a": each letter said on its own, capitals as they are. A symbol that sounds like
    two nonmetals is said by name: "cobalt", or `Co` and `CO` are one sound."""
    if len(text) == 2 and text in ELEMENTS and set(text.upper()) <= _NONMETALS:
        return ELEMENTS[text]
    return " ".join(text)


_NONMETALS = frozenset("BCFHINOPS")
_NAMED = frozenset(
    name for sign, name in ELEMENTS.items() if len(sign) == 2 and set(sign.upper()) <= _NONMETALS
)
STARS = {"*", "∗", "⋆"}


def is_star(node: ET.Element) -> bool:
    """The asterisk written after a species or a nuclide (an excited state)."""
    return node.tag in {"mo", "mi", "mtext"} and _text(node) in STARS


def _charge_words(node: ET.Element) -> list[str] | None:
    """A raised charge ("+", "2−", "3+") as words: "plus", "charge 2 minus". The number of a
    charge follows a count as often as a letter ("S O 4", then "2 minus"), and no voice tells a
    raised number from a lowered one, so the word goes before it."""
    match = _CHARGE.match(_text(node).replace(" ", ""))
    if not match:
        return None
    digits, sign = match.groups()
    return [*(["charge", digits] if digits else []), _SIGNS[sign]]


def _species_words(node: ET.Element) -> list[str]:
    text = _text(node)
    if dotted := dotted_symbol(node):
        return [_letters(dotted[0]) + ",", *dotted[1][:-1], dotted[1][-1] + ","]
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
    return node.tag in {"mn", "mtext"} and _text(node).isdecimal()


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
    None when it is not one, when its script is not a count or a charge, and when the row it
    sits in is not chemistry (`in_row` says it is, for a node read apart from its row)."""
    if not _scripted_species(node) or not (in_row or node.get(CHEMISTRY)):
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
    if charge and len(charge) == 1 and (words[-1].startswith("close ") or words[-1].isdigit()):
        # After a bracket a sign alone is heard as a sum, after a count with it ("O 2 minus").
        charge = ["charge", *charge]
    return [*words, *(charge or [])]


def _concentration(kids: list[ET.Element], i: int, speak: Speak) -> tuple[list[str], int] | None:
    """`[ species ]` as flat siblings: the bracket as printed and the siblings used."""
    inner = _bracket(kids, i) if kids[i].get(CONCENTRATION) else []
    if not inner:
        return None
    said = ["open bracket", *_read_row(inner, speak), "close bracket"]
    return said, len(inner) + 2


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
        if state and start + state[1] - 1 == end and _ends_species(kids[start - 1]):
            return True
    return False


def starts_species(kids: list[ET.Element], i: int) -> bool:
    node = kids[i]
    return _is_species_token(node) or _scripted_species(node) or _group_of_species(node)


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
        or _ends_with_state(kids, i - 1)
    )
    return ends and starts_species(kids, i + 1)


_BONDS = {"−": "single bond", "–": "single bond", "-": "single bond", "—": "single bond"}
_BONDS |= {"=": "double bond", "≡": "triple bond"}


def _bond(kids: list[ET.Element], i: int, groups: dict[int, int], *, sums: bool) -> str | None:
    """The bond a line in a row of chemistry is, by what touches it: a species or the R that stands
    for the rest of a molecule on both sides, or a species with its mass number after it
    (`R'-{}^{16}O-P`); a group in brackets hangs on the symbol before it (`C(CH_3)=CH_2`). Two
    lines are one beside carbon in a row that is one formula, with no sum or count in it
    (`H_2C=CH_2`, never `NO_2 = N_2O_4`)."""
    if not 0 < i < len(kids) - 1 or kids[i - 1].get(SPACED) == WIDE:
        return None
    before, after = kids[max(groups.get(i - 1, i) - 1, 0)], kids[i + 1]
    if not _bonded(before) or not (_bonded(after) or _mass_number(kids, i + 1)):
        return None
    bond = _BONDS[_text(kids[i])]
    if bond != "double bond":
        return bond
    ends = [piece([kid]) for kid in (before, after)]
    if any(end is not None and not (end.takes(2) or (end.lone and end.most > 1)) for end in ends):
        return None  # (`R = CH_3` says what R is)
    carbon = any("C" in (element_symbols(_letters(_text(kid))) or []) for kid in (before, after))
    return bond if carbon and not sums else None


def _groups(kids: list[ET.Element]) -> dict[int, int]:
    """Where each closing bracket of a row was opened."""
    opened: list[int] = []
    groups: dict[int, int] = {}
    for i, kid in enumerate(kids):
        if kid.tag == "mo" and _text(kid) == "(":
            opened.append(i)
        elif kid.tag == "mo" and _text(kid) == ")" and opened:
            groups[i] = opened.pop()
    return groups


def _chains(kids: list[ET.Element]) -> list[tuple[int, int]]:
    """The runs of a row (first sibling, one past the last) that signs, brackets and wide spaces
    do not part: a formula with the lines in it. What a pair of brackets holds is a run of its
    own too."""
    runs: list[tuple[int, int]] = []
    starts = [0]
    for i, kid in enumerate(kids):
        text = _text(kid) if kid.tag == "mo" else ""
        if text in {"(", "["}:
            starts.append(i + 1)
        elif text in {")", "]"} and len(starts) > 1:
            runs.append((starts.pop(), i))
        elif text and text not in _BONDS:
            runs.append((starts[-1], i))
            starts[-1] = i + 1
        if kid.get(SPACED) == WIDE and starts[-1] <= i:
            runs.append((starts[-1], i + 1))
            starts[-1] = i + 1
    runs += [(start, len(kids)) for start in starts]
    return [(start, end) for start, end in runs if start < end]


def _parted_by_lines(
    kids: list[ET.Element], start: int, end: int
) -> tuple[list[int], list[list[ET.Element]]]:
    """The lines of a run outside its brackets, and what stands before, between and after them."""
    lines: list[int] = []
    pieces: list[list[ET.Element]] = [[]]
    depth = 0
    for i in range(start, end):
        text = _text(kids[i]) if kids[i].tag == "mo" else ""
        depth += (text in {"(", "["}) - (text in {")", "]"})
        if depth == 0 and text in _BONDS:
            lines.append(i)
            pieces.append([])
        else:
            pieces[-1].append(kids[i])
    return lines, pieces


_ORDERS = {"single bond": 1, "double bond": 2, "triple bond": 3}


def _all_take(kids: list[ET.Element], lines: list[int], pieces: list[Piece | None]) -> bool:
    """Has every piece the places free that the lines beside it need? The first and the last are
    None where the run opens or ends with a line. A lone symbol stands for an atom of any
    molecule, as far as it has places, but not where a line opens the run: there every place is
    drawn."""
    orders = [0, *(_ORDERS[_BONDS[_text(kids[i])]] for i in lines), 0]
    return all(
        piece is None
        or (pieces[0] is not None and piece.lone and max(a, b) <= piece.most)
        or piece.takes(a + b)
        for piece, a, b in zip(pieces, orders, orders[1:], strict=False)
    )


def _is_pair(before: list[ET.Element], after: list[ET.Element]) -> bool:
    """Two metals, or two nuclides (`{}^{87}\\mathrm{Rb}-{}^{87}\\mathrm{Sr}`): a line between them
    names a pair at least as often as a bond."""
    if len(before) == len(after) == 1:
        return all(never_bonds(_text(side[0])) for side in (before, after))
    return len(before) > 1 and len(after) > 1 and all(map(_on_nothing, (before[-2], after[0])))


def _in_square_brackets(part: list[ET.Element]) -> bool:
    """Is it one pair of square brackets, with a script or none: a concentration (`[H^+]`,
    `[HA]_0`) or a complex, which has no bond to give outside them?"""
    while len(part) == 1 and part[0].tag in {"mrow", *_SCRIPTS}:
        part = list(part[0]) if part[0].tag == "mrow" else [part[0][0]]
    depth = 0
    for i, kid in enumerate(part):
        text = _text(kid)
        depth += (text == "[") - text.startswith("]")
        if depth == 0:
            return i > 0 and i == len(part) - 1
    return False


def _opens(kids: list[ET.Element], start: int, pieces: list[Piece | None]) -> bool:
    """Is the line a run opens with the free place of a substituent (`-CH_3`, `(=O)`, `-CH_2-`)?
    It opens the row, a bracket or an item of a list, what follows has that place free, and it
    is not what a reaction loses, written over its arrow (`-H`). A `=` at the start of a row
    relates what follows to the words or the column before it, unless it is set as a line
    (`{=}`)."""
    first = pieces[1]
    before = _text(kids[start - 1]) if start else ""
    if _text(kids[start]) == "=" and before not in {"(", "["} and not kids[start].get(TIGHT):
        return False
    return (
        first is not None
        and before in {"", ",", ";", "(", "[", "<", ">"}
        and not kids[start].get(ARROW_LABEL)
        and all(piece is not None for piece in pieces[1:-1])
        and first.atoms != (("H", 1),)
    )


def _closes(line: ET.Element, pieces: list[Piece | None]) -> bool:
    """Is the line a run ends with a bond with nothing at its other end (`H_3C-`, `CH_3CH_2-`)? A
    sign there is a charge as often (`OH-`), so it is one where it is set as a line (`{-}`), and
    after a chain of carbon and hydrogen or a group turned to its bond: the hydrogens of one
    carbon or nitrogen before it (`H_2N-`; `H_2PO_4-` is an acid's ion)."""
    last = pieces[-2]
    if last is None or not all(piece is not None for piece in pieces[1:-1]):
        return False
    chain = {symbol for symbol, _ in last.atoms} == {"C", "H"}
    turned = len(last.atoms) > 1 and last.atoms[0][0] == "H" and last.atoms[0][1] > 1
    turned = turned and last.atoms[1] in {("C", 1), ("N", 1)}
    return bool(line.get(TIGHT)) or (not last.charge and (chain or turned))


def line_words(kids: list[ET.Element], *, chemistry: bool) -> dict[int, str]:
    r"""What each line between symbols is (`-`, `=`, `\equiv`), by its place in the row; asked once
    for a row, never for each of its children. A line is a bond where what stands beside it has a
    bond to give (`chem_valence`): between two parts of a molecule (`CH_3-CH_2-OH`) and at the
    open end of one (`-CH_3`, `H_3C-`). Between two whole molecules (`CO_2-CH_4`), two metals or
    two nuclides it only joins two names, a hyphen. A row that is no chemistry says more, or its
    lines stay signs (`_lone_lines`). A line that is not in the answer is the sign it prints."""
    if not any(kid.tag == "mo" and _text(kid) in _BONDS for kid in kids):
        return {}
    if not chemistry:
        return _lone_lines(kids)
    arrow = any(map(_is_arrow, kids))  # beside it a `=` is no reaction sign
    plus = any(_text(kid) == "+" or _is_count(kid) for kid in kids)
    groups = _groups(kids)
    said: dict[int, str] = {}
    for start, end in _chains(kids):
        lines, parts = _parted_by_lines(kids, start, end)
        if not lines:
            continue
        counted = bool(parts[0]) and _is_count(parts[0][0])
        pieces = [piece(part) for part in (parts[0][counted:], *parts[1:])]
        fits = (arrow or not plus) and not any(map(_in_square_brackets, parts))
        fits = fits and _all_take(kids, lines, pieces)
        first, last = pieces[0], pieces[-1]
        names = first is not None and last is not None and first.whole and last.whole
        opens = fits and lines[0] == start and _opens(kids, start, pieces)
        ends = fits and lines[-1] == end - 1 and _closes(kids[end - 1], pieces)
        found = len(said)
        for i, before, after in zip(lines, parts, parts[1:], strict=False):
            if any(map(_in_square_brackets, (before, after))):
                continue
            bond = _bond(kids, i, groups, sums=plus and not arrow)
            if (
                opens
                or (ends and i == lines[-1])
                or (fits and before and after and all(pieces) and not names)
            ):
                bond = _BONDS[_text(kids[i])]
            if bond == "single bond" and _is_pair(before, after):
                bond = "hyphen"
            elif bond == "single bond" and names:  # (in an equation it subtracts)
                equation = plus or counted or any(_text(kids[k]) == "=" for k in lines)
                bond = None if equation else "hyphen"
            if bond is not None:
                said[i] = bond
        if len(said) == found or plus:
            continue
        for i, before, after in zip(lines, parts, parts[1:], strict=False):
            # one formula, one kind of line: `C{\\equiv}C-C_a-N` has no minus in it
            symbols = bool(before and after) and _is_symbol(before[0]) and _is_symbol(after[0])
            if symbols and _BONDS[_text(kids[i])] == "single bond":
                said.setdefault(i, "single bond")
            if said.get(i, "hyphen") != "hyphen":  # the R of a bond is no "cap R"
                rest = (j for j in (i - 1, i + 1) if 0 <= j < len(kids) and _is_rest(kids[j]))
                said |= dict.fromkeys(rest, "R")
    return said


def _is_symbol(node: ET.Element) -> bool:
    """An upright symbol, of an element or not (`Cb`, a carbon with its label)."""
    token = node[0] if node.tag in _SCRIPTS and len(node) else node
    variant = token.get("mathvariant")
    named = token.tag == "mi" and len(_text(token)) > 1 and variant is None
    return token.tag == "mtext" or variant == "normal" or named


def _is_rest(node: ET.Element) -> bool:
    return _upright_letter(node) and _text(node) == "R"


def _lone_lines(kids: list[ET.Element]) -> dict[int, str]:
    r"""`\text{C}-\text{C}`, `\mathrm{Co-Cl}`, `\mathrm{RC{\equiv}N}`: nothing in the row but
    upright symbols and lines, which is no evidence of chemistry by itself: `\mathrm{B-V}` can be a
    difference and `\mathrm{PC}=\mathrm{PB}` two lengths. The lines are bonds when each symbol
    stands alone and one is carbon or of two letters; when one is a triple line, or a double one
    in braces of its own (`{=}`, a line and no relation), between atoms that can have it; and when
    one opens the row and is in such braces or stands before a halogen. Single lines in braces
    are at least no minus. The symbols are said as in any formula."""
    lines, parts = _parted_by_lines(kids, 0, len(kids))
    pieces = [piece(part) for part in parts]
    if any(p is None for p in pieces[1:-1]) or any(
        k.tag not in {"mi", "mo", "mtext"} and not _lone_pair_words(k) for k in kids
    ):
        return {}
    if any(part and p is None for part, p in zip(parts, pieces, strict=True)) or pieces[-1] is None:
        return {}
    bonds = [_BONDS[_text(kids[i])] for i in lines]
    symbols = [atom for p in pieces if p for atom, _ in p.atoms]
    opened = pieces[0] is None
    # a group with its hydrogen, or CN, on a line that opens the formula (`-OH`, `-CHO`) or on the
    # rest of a molecule (`R-OH`)
    groups = [p for p in pieces if p is not None and len(p.atoms) > 1]
    rests = [p for p in pieces if p is not None and p.lone and p.atoms[0][0] in REST_GROUPS]
    named = all(
        p.takes(1) and ("H" in [a for a, _ in p.atoms[1:]] or p.atoms == (("C", 1), ("N", 1)))
        for p in groups
    )
    ends = len(groups) + len(rests) + opened
    if bonds == ["single bond"] and groups and named and ends == 2:
        letters = {i: _letters(_text(kid)) for i, kid in enumerate(kids)}
        return letters | {lines[0]: "single bond"}
    alone = not opened and all(p is not None and len(p.atoms) == 1 for p in pieces)
    if alone and all(symbol in ELEMENTS for symbol in symbols):
        sure = "C" in symbols or (
            set(bonds) == {"single bond"} and any(len(symbol) == 2 for symbol in symbols)
        )
        sure = sure or bonds == ["triple bond"]  # (N≡N)
    else:
        sure = False
    if not sure and _all_take(kids, lines, pieces):
        sure = any(
            _can_hold(bond, before, after, tight=bool(kids[i].get(TIGHT)))
            for i, bond, before, after in zip(lines, bonds, pieces, pieces[1:], strict=False)
        )
        first = pieces[1] if opened and pieces[1] and _opens(kids, 0, pieces) else None
        halogen = first is not None and first.atoms in {(("Cl", 1),), (("Br", 1),)}
        sure = (
            sure
            or halogen
            or (first is not None and len(first.atoms) > 1 and bool(kids[0].get(TIGHT)))
        )
    if not sure:
        if opened or not all(kids[i].get(TIGHT) for i in lines) or set(bonds) != {"single bond"}:
            return {}
        bonds = ["hyphen"] * len(lines)
    said = {
        i: " ".join(_lone_pair_words(kid) or [_letters(_text(kid))]) for i, kid in enumerate(kids)
    }
    for i, bond, before, after in zip(lines, bonds, parts, parts[1:], strict=False):
        said[i] = "hyphen" if bond == "single bond" and _is_pair(before, after) else bond
    return said


def _can_hold(bond: str, before: Piece | None, after: Piece | None, *, tight: bool) -> bool:
    """Is a line that is more than one bond between two atoms that make it?"""
    if before is None or after is None or bond == "single bond":
        return False
    ends = before.atoms[-1][0], after.atoms[0][0]
    if bond == "triple bond":
        return all(symbol in {"C", "N", "O"} for symbol in ends)
    return tight and all(map(is_nonmetal, ends))


def _joins(kids: list[ET.Element], i: int) -> bool:
    """A raised dot between a species and the next one or its count (`CuSO_4·5H_2O`)."""
    if _text(kids[i]) not in {"·", "⋅", "•", "∙"} or not 0 < i < len(kids) - 1:
        return False
    after = i + 1 + _is_coefficient(kids, i + 1)
    return _ends_species(kids[i - 1]) and starts_species(kids, after)


def _bonded(node: ET.Element) -> bool:
    """Can a bond end here: an uncharged species, or an upright R, primed or not?"""
    if node.tag == "mmultiscripts" and len(node):
        return is_element(node[0]) and not any(_text(script) in _SIGNS for script in node[1:])
    if node.tag == "msub":
        return _scripted_species(node)
    rest = node[0] if node.tag == "msup" and _text(node[-1]) in {"′", "″"} else node
    if rest.tag in {"mi", "mtext"} and _text(rest) in REST_GROUPS:
        return rest.tag == "mtext" or rest.get("mathvariant") == "normal"
    return _is_species_token(node) and not _is_electron(node)


def _mass_number(kids: list[ET.Element], i: int) -> bool:
    """A number raised on nothing, then a species: `{}^{16}OH`."""
    node = kids[i]
    raised = node.tag == "msup" and len(node) == 2 and not _text(node[0])
    return raised and _text(node[1]).isdigit() and i + 1 < len(kids) and _bonded(kids[i + 1])


def _over_arrow(node: ET.Element, speak: Speak) -> list[str] | None:
    """An arrow with a label over it: "reacts, with heat, to form"."""
    if node.tag != "mover" or len(node) != 2:
        return None
    arrow = _arrow_words(node[0])
    label = _text(node[1])
    if arrow not in (["reacts to form"], ["is in equilibrium with"]) or not label:
        return None  # (before the label is said: the caller says it then)
    with_ = "with heat" if label in _HEAT else " ".join(["with", *speak(node[1])])
    if arrow == ["reacts to form"]:
        return ["reacts,", with_ + ", to form"]
    return ["is in equilibrium with,", with_]


def _reacts(kids: list[ET.Element], i: int) -> bool:
    """An arrow with a species (its state, its count, its mass number or its bracket) on both
    sides, in a row that is chemistry, is a reaction; before "products" it is an arrow."""
    if not 0 < i < len(kids) - 1:
        return False
    if any(_term_symbol(kids, k) for k in range(len(kids) - 1)):
        return False
    nuclide = any(map(_on_nothing, kids[max(i - 3, 0) : i]))  # (its symbol may be italic)
    if not (nuclide or _holds_species(kids[i - 1]) or _ends_with_state(kids, i - 1)):
        return False
    after = i + 1
    while after < len(kids) - 1 and (
        _is_count(kids[after]) or kids[after].tag == "mfrac" or _text(kids[after]) in {"(", "["}
    ):
        after += 1
    return _on_nothing(kids[after]) or _holds_species(kids[after])


def _term_symbol(kids: list[ET.Element], i: int) -> bool:
    r"""The state of an atom, `{}^2P_{3/2}` or `{}^3S_1`: fewer nucleons than the element has
    protons."""
    if not _on_nothing(kids[i]) or not _text(kids[i][-1]).isdigit():
        return False
    letter = kids[i + 1][0] if kids[i + 1].tag in _SCRIPTS else kids[i + 1]
    symbol = _text(letter)
    return symbol in ELEMENTS and nuclide_words(symbol, _text(kids[i][-1]), None) is None


def _on_nothing(node: ET.Element) -> bool:
    """Scripts with no base: the mass number and the atomic number in front of a symbol."""
    return node.tag in _SCRIPTS and not _text(node[0])


def _holds_species(node: ET.Element) -> bool:
    return _ends_species(node) or any(map(_is_species_token, node.iter()))


def _read_row(kids: list[ET.Element], speak: Speak) -> list[str]:
    """The words of a row already known to be chemistry."""
    words: list[str] = []
    lines = line_words(kids, chemistry=True)
    dotted = cache(lambda: has_dotted_symbol(kids))
    i = 0
    while i < len(kids):
        found = ([lines[i]], 1) if i in lines else read_at(kids, i, speak, dotted)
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
    sign = sign or _is_charge_script(following)  # of what comes after it
    return sign or following.tag == "mmultiscripts" or starts_species(kids, i + 1)


def _lone_pair_words(node: ET.Element) -> list[str] | None:
    """`C{:}^{\\ominus}`: a colon carries no charge, so these dots are the electrons of the symbol
    before them."""
    if node.tag != "msup" or len(node) != 2 or _text(node[0]) != LONE_PAIR:
        return None
    circled = {"⊖": ["circled minus"], "⊕": ["circled plus"]}.get(_text(node[1]))
    charge = circled or _charge_words(node[1])
    return ["lone pair,", *charge] if charge else None


def _takes_charge(node: ET.Element) -> bool:
    """A species with no charge yet: one printed after an ion belongs to what follows it
    (`\\mathrm{Na^+\\,^-NH_2}`)."""
    charged = node.tag in {"msup", "msubsup"} and _charge_words(node[-1]) is not None
    return _ends_species(node) and not charged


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


def has_dotted_symbol(kids: list[ET.Element]) -> bool:
    """Has the row an atom drawn with its lone pair above it?"""
    return any(dotted_symbol(kid) is not None for kid in kids)


def read_at(
    kids: list[ET.Element], i: int, speak: Speak, dotted: Callable[[], bool]
) -> tuple[list[str], int] | None:
    """The chemistry reading of what starts at kids[i] (a species, an ion, a state symbol, an
    arrow, a concentration) and the siblings it covers, or None. The caller has decided the
    row is chemistry (`is_chem_row`). `dotted`: the row's `has_dotted_symbol`."""
    node = kids[i]
    if _is_coefficient(kids, i):
        return [_text(node) + ","], 1  # "2, H 2 O": a pause keeps 2 H from reading as H 2
    state = _state_at(kids, i)
    if state is not None and i > 0 and _ends_species(kids[i - 1]):
        # A comma after it when more follows, so a plus after "aqueous" is the sign between
        # two species and not a charge ("A g plus aqueous, plus C l minus aqueous").
        more = i + state[1] < len(kids)
        return [state[0] + ("," if more else "")], state[1]
    pair = _lone_pair_words(node) if i > 0 and _is_symbol(kids[i - 1]) else None
    if pair is not None:
        return [*pair, *([","] if _pause_after_charge(kids, i) else [])], 1
    concentration = _concentration(kids, i, speak)
    if concentration is not None:
        return concentration
    if i > 0 and _takes_charge(kids[i - 1]) and _is_charge_script(node):
        charge = _charge_words(node[1]) or []
        if _pause_after_charge(kids, i):
            charge[-1] += ","
        return charge, 1
    scripted = scripted_words(node, speak, in_row=True)
    metal = i > 0 and ELEMENTS.get(_text(kids[i - 1])) in _NAMED  # "cobalt I" is its charge
    if scripted is not None:
        if metal and node.tag == "msub" and _text(node[0]) == "I":
            scripted = [ELEMENTS["I"], *scripted[1:]]
        if node.tag in {"msup", "msubsup"} and _pause_after_charge(kids, i):
            scripted[-1] += ","  # "N a plus, plus C l minus": a charge, then the sign
        return scripted, 1
    if metal and _text(node) == "I":
        return [ELEMENTS["I"]], 1
    if _is_species_token(node):
        said = _species_words(node)
        return [*said[:-1], said[-1].removesuffix(",") if i == len(kids) - 1 else said[-1]], 1
    if _text(node) == LONE_PAIR and dotted():
        return ["lone pair" + "," * (i < len(kids) - 1)], 1  # (`:\ddot{Cl}-`)
    if _is_arrow(node) and _reacts(kids, i):  # (first: to say its label is work)
        arrow = _over_arrow(node, speak) or _arrow_words(node)
        if arrow is not None:
            return arrow, 1
    if _couple(kids, i):
        return ["slash"], 1
    if _joins(kids, i):
        return ["dot"], 1
    if node.tag == "mo":  # the salt bridge of a cell; `AB \\parallel CD` is no chemistry
        bars = 1 if _text(node) in {"∥", "‖"} else 2 * (_text(node) == "|")
        if bars == 1 or (bars and i + 1 < len(kids) and _text(kids[i + 1]) == "|"):
            return ["double vertical bar"], bars
    mark = _PRODUCT_MARKS.get(_text(node)) if node.tag in {"mo", "mi"} else None
    if mark and i > 0 and (_ends_species(kids[i - 1]) or _ends_with_state(kids, i - 1)):
        return [mark], 1
    return None


def _is_arrow(node: ET.Element) -> bool:
    base = node[0] if node.tag == "mover" and len(node) == 2 and _text(node[1]) else node
    return _arrow_words(base) is not None


def _cell_parts(cell: ET.Element) -> list[ET.Element]:
    if not len(cell):  # a cell that is one bare token
        return [cell]
    return list(cell[0]) if len(cell) == 1 and cell[0].tag == "mrow" else list(cell)


def _is_arrow_cell(cell: ET.Element) -> bool:
    parts = _cell_parts(cell)
    return len(parts) == 1 and _is_arrow(parts[0])


def row_parts(
    cells: list[ET.Element], speak: Speak, mark: Callable[[list[ET.Element]], None]
) -> list[str] | None:
    """The readings of the cells of a table row that has an arrow in a cell of its own (a
    half-reaction: species, arrow, species). The arrow cell, the cell before it and the cell
    after it read as one run, so the arrow gets the species around it ("reacts to form") and
    a state symbol knows the species before it; the other cells read alone. None when the row
    has no such arrow or the run is not chemistry; the caller then reads every cell alone, with
    the signs of the runs before that one read as in their run (`mark`)."""
    arrows = {k for k, cell in enumerate(cells) if _is_arrow_cell(cell)}
    if not arrows:
        return None
    parts: list[ET.Element] = []
    k = 0
    while k < len(cells):
        if k in arrows or k + 1 in arrows:
            end = min(k + (2 if k in arrows else 3), len(cells))
            flat = [part for cell in cells[k:end] for part in _cell_parts(cell)]
            if not is_chem_row(flat):  # (found before a cell is said: the caller says them all)
                return None
            mark(flat)
            row = ET.Element("mrow")
            row.extend(flat)
            parts.append(row)
            k = end
        else:
            parts.append(cells[k])
            k += 1
    return [" ".join(speak(part)) for part in parts]

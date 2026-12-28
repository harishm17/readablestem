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

from readablestem.eval.equations import APPLIED, CHEMISTRY, SPACED
from readablestem.pipeline.chem_mathml import has_evidence
from readablestem.pipeline.hyphens import words
from readablestem.pipeline.speech_nuclides import ELEMENTS, element_symbols, nuclide_words
from readablestem.pipeline.speech_units import unit_words

STATE_WORDS = {"aq": "aqueous", "s": "solid", "l": "liquid", "g": "gas"}
EQUILIBRIUM = {"⇌", "⇋", "⇄"}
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
    if node.get(APPLIED):
        return False
    if node.get(CONCENTRATION):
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
    if charge and len(charge) == 1 and words[-1].startswith("close "):
        charge = ["charge", *charge]  # after a bracket a sign alone is heard as a sum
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


def _bond(kids: list[ET.Element], i: int) -> str | None:
    """A line between two uncharged species of a formula (`CH_3-CH_2-OH`) is a bond, not a
    minus sign; so is one beside the R that stands for the rest of a molecule, or before a
    species with its mass number (`R'-{}^{16}O-P`), or the one a group in brackets hangs on
    (`(-OH)`, `(=O)`). Two or three lines are a bond beside carbon in a row that is one formula,
    with no sum, count or arrow in it (`H_2C=CH_2`, never `NO_2 = N_2O_4`)."""
    bond = _BONDS.get(_text(kids[i])) if kids[i].tag == "mo" else None
    if bond is None or not 0 < i < len(kids) - 1:
        return None
    before, after = kids[i - 1], kids[i + 1]
    hangs = _text(before) == "(" and i + 2 < len(kids) and _text(kids[-1]) == ")"
    if not (hangs or _bonded(before)) or not (_bonded(after) or _mass_number(kids, i + 1)):
        return None
    if bond == "single bond" or hangs:
        return bond
    if bond == "triple bond":
        return bond
    arrow = any(map(_is_arrow, kids))  # beside it a `=` is no reaction sign
    sums = not arrow and any(_text(kid) == "+" or _is_count(kid) for kid in kids)
    carbon = any("C" in (element_symbols(_letters(_text(kid))) or []) for kid in (before, after))
    return bond if carbon and not sums else None


def lone_bonds(kids: list[ET.Element]) -> list[str] | None:
    r"""`\text{C}-\text{C}`, `\mathrm{Co-Cl}`: nothing in the formula but upright symbols and the
    lines between them, one of them carbon or of two letters (`\mathrm{B}-\mathrm{V}` can be a
    difference), is a bond; its symbols are said as in any formula. What each of `kids` is said
    as, or None for any other row: asked once for a row, never for each of its children."""
    symbols, lines = kids[::2], kids[1::2]
    if len(kids) < 3 or len(symbols) == len(lines):
        return None
    if len(kids) == 3 and _text(kids[1]) == "≡" and all(map(_is_species_token, symbols)):
        bonds = ["triple bond"]  # (N≡N)
    else:
        if not all(map(is_element, symbols)):
            return None
        carbon = any(_text(kid) == "C" for kid in symbols)
        if not carbon and not any(len(_text(kid)) == 2 for kid in symbols):
            return None
        bonds = [_BONDS.get(_text(kid), "") for kid in lines]
        if "" in bonds or (set(bonds) != {"single bond"} and not carbon):
            return None  # two or three lines are a bond beside carbon; `\text{B} = \text{V}` is not
    return [bonds[i // 2] if i % 2 else _letters(_text(kid)) for i, kid in enumerate(kids)]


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
    if rest.tag in {"mi", "mtext"} and _text(rest) in {"R", "Ph", "Nu", "Me", "Et", "Ar"}:
        return rest.tag == "mtext" or rest.get("mathvariant") == "normal"
    return _is_species_token(node) and not _is_electron(node)


def _mass_number(kids: list[ET.Element], i: int) -> bool:
    """A number raised on nothing, then a species: `{}^{16}OH`."""
    node = kids[i]
    raised = node.tag == "msup" and len(node) == 2 and not _text(node[0])
    return raised and _text(node[1]).isdigit() and i + 1 < len(kids) and _bonded(kids[i + 1])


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
    return sign or following.tag == "mmultiscripts" or starts_species(kids, i + 1)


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
    if state is not None and i > 0 and _ends_species(kids[i - 1]):
        # A comma after it when more follows, so a plus after "aqueous" is the sign between
        # two species and not a charge ("A g plus aqueous, plus C l minus aqueous").
        more = i + state[1] < len(kids)
        return [state[0] + ("," if more else "")], state[1]
    concentration = _concentration(kids, i, speak)
    if concentration is not None:
        return concentration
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
    if _is_species_token(node):
        return _species_words(node), 1
    arrow = _over_arrow(node) or _arrow_words(node)
    if arrow is not None and _reacts(kids, i):
        return arrow, 1
    if _couple(kids, i):
        return ["slash"], 1
    bond = _bond(kids, i)
    if bond is not None:
        return [bond], 1
    if _joins(kids, i):
        return ["dot"], 1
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

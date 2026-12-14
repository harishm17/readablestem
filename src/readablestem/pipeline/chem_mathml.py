"""The MathML shape of chemistry, as a screen reader's chemistry rules expect it.

The converter writes `\\text{H}_2\\text{O}` as `msub(mtext H, 2)` then `mtext O`, an ion as
`msup(mtext Na, +)`, a state as `mtext (aq)`, and a nuclide as an `msubsup` with an empty base
before an `mtext`. A reader that follows the markup (MathCAT in NVDA and JAWS, Speech Rule Engine
in MathJax, VoiceOver) then sees words and loose scripts. MathCAT recognises chemistry from the
structure: one `mi` per element symbol, a charge or count on the symbol it belongs to, a
state as `(` `aq` `)`, a nuclide as `mmultiscripts`, and an arrow as `mo` (docs/chemistry.md,
"MathML shape"). `shape_chemistry` rewrites a converted tree to that shape.

It acts on a row of siblings only when the row holds evidence only chemistry has (`_has_evidence`):
a symbol with a count or a charge, a nuclide prefix, two symbols side by side, a state after a
species, or an arrow with symbols on both sides. A lone upright `H` or `N` (hydrogen, newton) and
`\\text{No}` in a sentence are left as they are. The `math` element then gets `intent`
(`:chemical-formula` or `:chemical-equation`) when everything in it is chemistry; `intent` is the
one MathML 4 speech attribute the allowlists accept, and only with those two values
(`core.mathml_intent`).

Style. A one-letter symbol is written `mathvariant="normal"` (upright) so that our own reading can
tell it from an italic variable, and the attribute is dropped again when `intent` is set: Speech
Rule Engine says it aloud ("normal H"), and `intent` already says the letters are symbols. The
working mark `data-chem-symbol` on the `mi` this module writes lives only until `shape_chemistry`
returns. A neutron, proton, positron, alpha, beta or gamma with prefix numbers is not changed
(MathCAT has no nuclide rule for them; the electron `^0_{-1}e` is the exception).

Pure tree work: no model, no I/O. Applied for every path that makes MathML from LaTeX, at the one
place that does (`validate.safe_latex_to_mathml`).
"""

# ruff: noqa: RUF001

from __future__ import annotations

import re
import xml.etree.ElementTree as ET

from readablestem.core.mathml_intent import EQUATION_INTENT, FORMULA_INTENT
from readablestem.pipeline.chem import ARROW_HEADS, STATE_SYMBOLS
from readablestem.pipeline.speech_nuclides import ELEMENTS

INVISIBLE_SEPARATOR = chr(0x2063)
_ROWS = frozenset({"math", "mrow", "mtd", "mstyle"})
_SCRIPTS = frozenset({"msub", "msup", "msubsup"})
_ARROW_HOLDERS = frozenset({"mover", "munder", "munderover"})
_PARTICLES = frozenset({"e", "n", "p"})
_GREEK_PARTICLES = frozenset({"α", "β", "γ"})
_SIGNS = frozenset({"+", "−", "–", "-"})
_STATE_TEXT = re.compile(r"^\((" + "|".join(sorted(STATE_SYMBOLS)) + r")\)$")
# A state with a condition, `(aq, 0.10 M)`: MathCAT has no rule for it, so it stays one `mtext`
# (our own reading takes it as it is), but it is evidence of chemistry like a plain state.
_CONDITIONED_STATE = re.compile(r"^\((?:" + "|".join(sorted(STATE_SYMBOLS)) + r"),\s[^()]{1,24}\)$")
_CLOSERS = frozenset({")", "]"})
# Temporary marker on the `mi` this module writes, so its later passes know a single capital is a
# symbol and not an italic variable; removed before `shape_chemistry` returns.
_MARK = "data-chem-symbol"
_FORMULA_OPERATORS = frozenset({"+", "(", ")", "[", "]", "·", "↑", "↓", INVISIBLE_SEPARATOR})
_SCRIPT_MARKS = frozenset({"*", "∗", "′", "•", "⋅", "∙"})
_TWO_LETTER_SYMBOLS = frozenset(s for s in ELEMENTS if len(s) == 2)

# Nodes already rewritten as chemistry (by `id`), so a row that holds one counts it as a species.
_Marked = set[int]


def _local(node: ET.Element) -> str:
    return node.tag.rsplit("}", 1)[-1]


def _like(node: ET.Element, name: str, text: str | None = None) -> ET.Element:
    """A new element in the namespace of `node`."""
    prefix = node.tag.rsplit("}", 1)[0] + "}" if "}" in node.tag else ""
    new = ET.Element(prefix + name)
    if text is not None:
        new.text = text
    return new


def _text(node: ET.Element) -> str:
    return "".join(node.itertext()).strip()


def _split_symbols(text: str) -> list[str] | None:
    """`NaCl` -> [Na, Cl]; None when it is not exactly element symbols."""
    out: list[str] = []
    i = 0
    while i < len(text):
        if text[i : i + 2] in _TWO_LETTER_SYMBOLS:
            out.append(text[i : i + 2])
            i += 2
        elif text[i] in ELEMENTS:
            out.append(text[i])
            i += 1
        else:
            return None
    return out or None


def _upright_letter(node: ET.Element) -> bool:
    text = node.text or ""
    return (
        _local(node) == "mi"
        and len(node) == 0
        and len(text) == 1
        and node.get("mathvariant") == "normal"
        and text.isascii()
        and text.isalpha()
    )


def _symbols(node: ET.Element) -> list[str] | None:
    """The element symbols one token spells (an `mtext`, or an upright `mi`)."""
    tag = _local(node)
    if tag not in {"mtext", "mi"} or len(node):
        return None
    text = node.text or ""
    if tag == "mi" and node.get("mathvariant") != "normal" and node.get(_MARK) is None:
        return None  # an italic letter or word (`\operatorname{Co}`, `\mathit{Na}`) is not one
    return _split_symbols(text) if text[:1].isupper() else None


def _is_particle(node: ET.Element) -> bool:
    tag = _local(node)
    text = _text(node)
    if tag == "mtext" and not len(node):
        return text in _PARTICLES
    if tag == "mi" and not len(node):
        marked = node.get("mathvariant") == "normal" or node.get(_MARK) is not None
        return (marked and text in _PARTICLES) or text in _GREEK_PARTICLES
    return False


def _charge(node: ET.Element) -> bool:
    """A raised charge: `+`, `−−`, `2+`, `3−`."""
    tag = _local(node)
    text = _text(node)
    if tag == "mo":
        return bool(text) and all(c in _SIGNS for c in text)
    if tag == "mrow" and len(node) == 2:
        return (
            _local(node[0]) == "mn"
            and _text(node[0]).isdigit()
            and _local(node[1]) == "mo"
            and _text(node[1]) in _SIGNS
        )
    return tag == "mrow" and len(node) == 1 and _charge(node[0])


def _count(node: ET.Element) -> bool:
    """A count of atoms: 2 or more. No formula writes 0 or 1, so `\\mathrm{B}_0`, `\\mathrm{H}_0`
    and `\\mathrm{C}_1` are constants, not boron, hydrogen and carbon."""
    text = _text(node)
    return _local(node) == "mn" and text.isdigit() and int(text) >= 2


def _empty(node: ET.Element) -> bool:
    return _local(node) == "mrow" and len(node) == 0 and not (node.text or "").strip()


def _scripts_ok(script: ET.Element) -> bool:
    """Scripts a species carries: a count below, a charge above."""
    tag = _local(script)
    if tag == "msub":
        return _count(script[1])
    if tag == "msup":
        return _charge(script[1])
    return tag == "msubsup" and _count(script[1]) and _charge(script[2])


def _is_script(node: ET.Element) -> bool:
    return _local(node) in _SCRIPTS and len(node) == (3 if _local(node) == "msubsup" else 2)


def _species(node: ET.Element, marked: _Marked) -> tuple[ET.Element, ET.Element | None] | None:
    """`node` as a species: (the symbol token, its script wrapper or None)."""
    if _is_script(node) and _symbols(node[0]) is not None:
        return node[0], node
    if _symbols(node) is not None:
        return node, None
    return None


def _prefix_scripts(node: ET.Element) -> bool:
    """`{}^{14}_{6}`: an empty base with numbers above and below (`{}^{0}_{-1}`; never a degree
    sign, `37\\,{}^\\circ\\mathrm{C}`)."""
    if not _is_script(node) or not _empty(node[0]):
        return False
    return all(
        _local(k) in {"mn", "mrow", "mo"} and _text(k) and _numberish(k) for k in list(node)[1:]
    )


def _nuclide_symbol(node: ET.Element) -> tuple[ET.Element, ET.Element | None] | None:
    """What follows a nuclide prefix: an element or particle token, with its scripts or not."""
    base, wrapper = (node[0], node) if _is_script(node) else (node, None)
    if _symbols(base) is not None and len(_symbols(base) or []) == 1:
        return base, wrapper
    if _is_particle(base):
        return base, wrapper
    return None


def _is_electron_prefix(prefix: ET.Element, token: ET.Element) -> bool:
    """`{}^0_{-1}e`: the one particle MathCAT's rules read as a nuclide."""
    if _text(token) != "e" or _local(prefix) != "msubsup" or len(prefix) != 3:
        return False
    below, above = _text(prefix[1]).replace("\u2212", "-"), _text(prefix[2])
    return below == "-1" and above == "0"


def _is_arrow(node: ET.Element) -> bool:
    tag = _local(node)
    if tag == "mo":
        return _text(node) in ARROW_HEADS
    if tag in {"mstyle", "mrow"} and len(node) == 1:
        return _is_arrow(node[0])
    return tag in _ARROW_HOLDERS and len(node) > 0 and _is_arrow(node[0])


def _is_species_node(node: ET.Element, marked: _Marked) -> bool:
    """Something that reads as one species in a row: a symbol, a scripted symbol, a nuclide,
    or a group already rewritten as chemistry."""
    if id(node) in marked or _local(node) == "mmultiscripts":
        return True
    if _local(node) in _SCRIPTS and len(node) and id(node[0]) in marked:
        return True
    return _species(node, marked) is not None


def _ends_species(node: ET.Element, marked: _Marked) -> bool:
    if _is_species_node(node, marked) or _is_particle(node):
        return True
    if _is_script(node):
        return _is_particle(node[0]) or _empty(node[0])
    return _local(node) == "mo" and _text(node) in _CLOSERS


_NOT_FORMULAS = frozenset({"NaN"})  # words that spell two symbols


def _formula_word(token: ET.Element) -> bool:
    """An `mtext` of two or more symbols that has a lowercase letter (`NaCl`, `HCl`, `NaOH`).
    All capitals (`ON`, `IN`, `SO`, `OK`, `PH`, `CPU`, `HIV`, `NY`) are words and acronyms as
    often as formulas (`CO`, `NO`), so they are no evidence on their own."""
    text = token.text or ""
    return (
        _local(token) == "mtext"
        and len(_symbols(token) or []) >= 2
        and any(c.islower() for c in text)
        and text not in _NOT_FORMULAS
    )


def _cased(node: ET.Element) -> bool:
    """A symbol of two letters (`Ca`, `Cl`), as a token or under a script."""
    base = node[0] if _is_script(node) else node
    return _symbols(base) is not None and any(c.islower() for c in _text(base))


def _strong(kids: list[ET.Element], i: int, marked: _Marked) -> bool:
    """Is kids[i] a species that only chemistry writes that way: a symbol with a count or a
    charge, a formula word, a nuclide or a group already shaped, or a species with a number in
    front of it (a coefficient)?"""
    node = kids[i]
    found = _species(node, marked)
    if found is not None:
        token, wrapper = found
        if wrapper is not None and _scripts_ok(wrapper):
            return True
        if _formula_word(token):
            return True
        return i > 0 and _local(kids[i - 1]) == "mn" and _text(kids[i - 1]).isdigit()
    return id(node) in marked or _local(node) == "mmultiscripts"


def _has_evidence(kids: list[ET.Element], marked: _Marked) -> bool:
    """Does this row hold what only chemistry has (see the module docstring)? A bare word of
    capitals is not enough: `\\text{ON} \\to \\text{OFF}` and `V_{\\text{IN}}` are not chemistry."""
    first_species: int | None = None
    arrow_at: int | None = None
    previous: int | None = None
    strong_seen = False
    crossed = False  # a species before an arrow and one after it
    for i, node in enumerate(kids):
        if _strong(kids, i, marked):
            return True  # a count, a charge, a formula word, a coefficient, a nuclide, a group
        if _prefix_scripts(node) and i + 1 < len(kids) and _nuclide_symbol(kids[i + 1]):
            return True
        species = _is_species_node(node, marked)
        if (
            species
            and previous == i - 1
            and (_cased(node) or _cased(kids[previous]) or _strong(kids, previous, marked))
        ):
            return True  # two symbols side by side, one of them `Ca`, `Na` or with a count
        text = node.text or ""
        if (
            _local(node) == "mtext"
            and (_STATE_TEXT.match(text) or _CONDITIONED_STATE.match(text))
            and i > 0
            and _is_species_node(kids[i - 1], marked)
        ):
            return True
        if _is_arrow(node):
            arrow_at = i
        elif species:
            if first_species is None:
                first_species = i
            elif arrow_at is not None and first_species < arrow_at:
                crossed = True
        if species:
            previous = i
            strong_seen = strong_seen or _strong(kids, i, marked)
    return crossed and strong_seen


def _unwrap(node: ET.Element) -> ET.Element:
    """`mrow(x)` -> `x`: a script of one item needs no row around it."""
    return node[0] if _local(node) == "mrow" and len(node) == 1 else node


def _symbol_nodes(token: ET.Element) -> list[ET.Element]:
    """One `mi` per element symbol of the token, marked as ours until `shape_chemistry` ends."""
    out = []
    for symbol in _symbols(token) or [_text(token)]:
        mi = _like(token, "mi", symbol)
        mi.set(_MARK, "1")
        if len(symbol) == 1:
            mi.set("mathvariant", "normal")  # upright; dropped again when `intent` says why
        out.append(mi)
    return out


def _with_scripts(nodes: list[ET.Element], wrapper: ET.Element | None) -> list[ET.Element]:
    """The symbol nodes with the wrapper's scripts on the last symbol."""
    if wrapper is None:
        return nodes
    *head, last = nodes
    script = _like(wrapper, _local(wrapper))
    script.append(last)
    script.extend(list(wrapper)[1:])
    return [*head, script]


def _prescripted(prefix: ET.Element, base: ET.Element, wrapper: ET.Element | None) -> ET.Element:
    """`{}^{14}_{6}C` (and a script after the symbol) as one `mmultiscripts`."""
    multi = _like(prefix, "mmultiscripts")

    def pair(script: ET.Element | None) -> list[ET.Element]:
        """(below, above) of a script element, `none` for the one it does not have."""
        if script is None:
            return []
        kind = _local(script)
        if kind == "msub":
            return [_unwrap(script[1]), _like(prefix, "none")]
        if kind == "msup":
            return [_like(prefix, "none"), _unwrap(script[1])]
        return [_unwrap(script[1]), _unwrap(script[2])]  # msubsup

    multi.append(base)
    multi.extend(pair(wrapper))
    multi.append(_like(prefix, "mprescripts"))
    multi.extend(pair(prefix))
    return multi


def _whole_words(kids: list[ET.Element]) -> list[ET.Element]:
    """A run of upright letters that does not spell element symbols all the way through
    (`\\mathrm{NFAtoGNFA}`, `\\mathrm{AB}`) is a word, one token as the page keeps it: the
    grouping of symbols never splits it (an `At` out of its `A` and `t`)."""
    out: list[ET.Element] = []
    i = 0
    while i < len(kids):
        end = i
        while end < len(kids) and _upright_letter(kids[end]):
            end += 1
        word = "".join(k.text or "" for k in kids[i:end])
        if end - i >= 2 and _split_symbols(word) is None:
            out.append(_like(kids[i], "mi", word))
            i = end
        else:  # symbols all the way through (or no run here): the pair merge reads them
            out.extend(kids[i : max(end, i + 1)])
            i = max(end, i + 1)
    return out


def _one_token(node: ET.Element) -> ET.Element | None:
    """The token of `mrow(token)`: what a pair of braces makes of one letter or number."""
    if _local(node) == "mrow" and len(node) == 1 and not len(node[0]):
        return node[0] if _local(node[0]) in {"mi", "mtext", "mn", "mo"} else None
    return None


def _capitals(base: ET.Element) -> str:
    """The letters of a run of two or more upright capitals a script hangs on (`\\mathrm{CF}`:
    two `mi`, or one), else "" (`speech_chem._capitals_of`, on the converter's tree)."""
    while _local(base) == "mrow" and len(base) == 1:
        base = base[0]
    if _local(base) == "mrow":
        if not all(_upright_letter(k) for k in base):
            return ""
    elif _local(base) not in {"mi", "mtext"} or len(base):
        return ""
    text = _text(base)
    return text if len(text) >= 2 and text.isascii() and text.isalpha() and text.isupper() else ""


def _indexed(root: ET.Element) -> set[int]:
    """The scripts (by `id`) on a run of capitals that is indexed in this expression: when one
    of its subscripts is no count (`\\mathrm{CF}_0`, `\\mathrm{SS}_{\\mathrm{B}}`), every one is
    an index (`\\mathrm{CF}_2` beside `\\mathrm{CF}_1`), as our reading decides it
    (`speech_chem.mark_indices`). A lone `\\mathrm{CF}_2` stays a formula."""
    scripted: list[tuple[ET.Element, str]] = []
    indexed: set[str] = set()
    for node in root.iter():
        if _local(node) not in {"msub", "msubsup"} or len(node) < 2:
            continue
        if _local(node) == "msubsup" and len(node) == 3 and _charge(node[2]):
            continue  # an ion's count and charge (`\mathrm{NH}_4^+`): the speech skips it too
        letters = _capitals(node[0])
        if letters:
            scripted.append((node, letters))
            if not _count(_one_token(node[1]) or node[1]):
                indexed.add(letters)
    return {id(node) for node, letters in scripted if letters in indexed}


def _ungrouped(node: ET.Element, indexed: set[int]) -> ET.Element:
    """A row member with the groups braces add taken off, so that every spelling of a symbol
    reads the same: `\\mathrm{H}_{2}\\mathrm{O}` (written `{\\mathrm H}_{2}{\\mathrm O}`, an
    `mrow` round each letter and the count) as `\\mathrm{H_2O}` and `\\text{H}_2\\text{O}`. A
    one-token group is its token; a script's base of upright letters that spell symbols all the
    way (`\\mathrm{CO}_2`, `\\mathrm{SO}_4^{2-}`, `\\mathrm{NH}_4^+`) is one token, whose count
    or charge then goes on its last symbol as in `\\mathrm{CO_2}`. A script is copied, never
    changed: the row may not be chemistry. An indexed run of capitals (`_indexed`) is left as it
    is: no formula."""
    token = _one_token(node)
    if token is not None:
        return token
    if not _is_script(node) or id(node) in indexed:
        return node
    base = _one_token(node[0])
    if base is None and _local(node[0]) == "mrow" and len(node[0]) >= 2:
        letters = list(node[0])
        word = "".join(k.text or "" for k in letters)
        if all(_upright_letter(k) for k in letters) and _split_symbols(word) is not None:
            base = _like(node[0], "mi", word)
            base.set(_MARK, "1")
    scripts = [_one_token(k) for k in list(node)[1:]]
    if base is None and not any(s is not None for s in scripts):
        return node
    copy = _like(node, _local(node))
    copy.attrib.update(node.attrib)
    copy.append(node[0] if base is None else base)
    copy.extend(k if s is None else s for k, s in zip(list(node)[1:], scripts, strict=True))
    return copy


def _merge_letter_pairs(kids: list[ET.Element], indexed: set[int]) -> list[ET.Element]:
    """`N` `a` (two upright letters in a row, as `\\mathrm{NaCl}` is written) as one `Na`,
    after the groups of braces are taken off (`_ungrouped`)."""
    kids = _whole_words([_ungrouped(k, indexed) for k in kids])
    out: list[ET.Element] = []
    i = 0
    while i < len(kids):
        node = kids[i]
        nxt = kids[i + 1] if i + 1 < len(kids) else None
        if (
            nxt is not None
            and _upright_letter(node)
            and _upright_letter(nxt)
            and (node.text or "") + (nxt.text or "") in _TWO_LETTER_SYMBOLS
        ):
            merged = _like(node, "mi", (node.text or "") + (nxt.text or ""))
            merged.set(_MARK, "1")
            out.append(merged)
            i += 2
        else:
            out.append(node)
            i += 1
    return out


def _counted_groups(root: ET.Element) -> set[int]:
    """The rows of `(OH)_2`, `[Cu(NH3)4]^{2+}`, `(SO4)_3`: a bracket pair around symbols with a
    count or a charge on the whole group. The group is chemistry whatever is inside it, even a
    bare `OH` that alone would be a word."""
    found: set[int] = set()
    for node in root.iter():
        if _is_script(node) and _scripts_ok(node) and _local(node[0]) == "mrow":
            group = node[0]
            if (
                len(group) >= 3
                and _text(group[0]) in {"(", "["}
                and _text(group[-1]) in _CLOSERS
                and any(_symbols(k) is not None or _is_script(k) for k in list(group)[1:-1])
            ):
                found.add(id(group))
    return found


def _bracketed(row: ET.Element) -> bool:
    """A row that opens or closes with a bracket: a group the page drew, kept a group."""
    return len(row) > 0 and (_text(row[0]) in {"(", "["} or _text(row[-1]) in _CLOSERS)


def _shape_row(
    parent: ET.Element, marked: _Marked, forced: frozenset[int] | set[int], indexed: set[int]
) -> bool:
    """Rewrite one row in place; True when it was chemistry."""
    kids = _merge_letter_pairs(list(parent), indexed)
    if id(parent) not in forced and not _has_evidence(kids, marked):
        return False
    out: list[ET.Element] = []
    i = 0
    while i < len(kids):
        node = kids[i]
        following = kids[i + 1] if i + 1 < len(kids) else None
        nuclide = _nuclide_symbol(following) if following is not None else None
        if _prefix_scripts(node) and nuclide is not None:
            token, wrapper = nuclide
            excited = wrapper is not None and not _scripts_ok(wrapper)
            if excited or (_symbols(token) is None and not _is_electron_prefix(node, token)):
                # MathCAT has no nuclide rule for a neutron, proton, positron, alpha, beta or
                # gamma, nor for an excited nuclide (`Ni^*`): it reads `mmultiscripts` of them no
                # better, so they keep the converter's shape (an empty base with the numbers,
                # then the symbol).
                out.extend(kids[i : i + 2])
            else:
                out.append(_prescripted(node, _symbol_nodes(token)[0], wrapper))
            i += 2
            continue
        state = _STATE_TEXT.match(node.text or "") if _local(node) == "mtext" else None
        if state and out and _is_species_node(out[-1], marked):
            out += [
                _like(node, "mo", "("),
                _like(node, "mi", state.group(1)),
                _like(node, "mo", ")"),
            ]
        elif (found := _species(node, marked)) is not None:
            out.extend(_with_scripts(_symbol_nodes(found[0]), found[1]))
        elif _is_script(node) and _is_particle(node[0]) and _charge(node[-1]):
            out.extend(_with_scripts(_symbol_nodes(node[0]), node))
        elif (
            _local(node) == "mrow"
            and id(node) in marked
            and _local(parent) != "math"  # the expression keeps its one row
            and not _bracketed(node)
        ):
            # chemistry in a group of its own, inside chemistry: the braces of
            # `\mathrm{H_2O}` group nothing, and `\mathrm{H}_2\mathrm{O}` has none
            out.extend(list(node))
        else:
            out.append(node)
        i += 1
    parent[:] = out
    marked.add(id(parent))
    return True


def _numberish(node: ET.Element) -> bool:
    """A script made only of digits, signs and the marks of an excited or radical species."""
    if _local(node) in {"none", "mprescripts"}:
        return True
    leaves = [k for k in node.iter() if len(k) == 0]
    return bool(leaves) and all(
        _local(k) in {"mn", "mo"}
        and all(c.isdigit() or c in _SIGNS | _SCRIPT_MARKS for c in _text(k))
        for k in leaves
    )


def _only_chemistry(node: ET.Element) -> bool:
    """Is everything in `node` something a formula or an equation is made of?"""
    tag = _local(node)
    text = _text(node)
    if tag == "mn":
        return text.replace(".", "", 1).isdigit()
    if tag == "mi":
        return bool(text) and (
            _symbols(node) is not None or text in STATE_SYMBOLS or _is_particle(node)
        )
    if tag == "mtext":
        # kept as the converter wrote it: a particle, an excited nuclide's symbol, a state with a
        # condition
        return (
            _is_particle(node) or _symbols(node) is not None or bool(_CONDITIONED_STATE.match(text))
        )
    if tag == "mo":
        return text in ARROW_HEADS or text in _FORMULA_OPERATORS
    if tag in _ARROW_HOLDERS:
        return _is_arrow(node)
    if tag in {"msub", "msubsup"} and len(node) > 1 and not _numberish(node[1]):
        # Below a symbol is a count: a formula there names what a quantity is of (the partial
        # pressure `\mathrm{P}_{\mathrm{H_2}}`), and the whole is no formula.
        return False
    if tag in _SCRIPTS or tag == "mmultiscripts":
        return (
            len(node) > 0
            and _only_chemistry(node[0])
            and all(_numberish(k) or _only_chemistry(k) for k in list(node)[1:])
        )
    return tag == "mrow" and all(_only_chemistry(k) for k in node)


def _has_species(node: ET.Element) -> bool:
    return any(
        (_local(k) == "mi" and (_symbols(k) is not None or _is_particle(k)))
        or _local(k) == "mmultiscripts"
        for k in node.iter()
    )


def _all_chemistry(top: ET.Element) -> bool:
    """Is the whole row formulas, states, coefficients, plus signs and arrows?"""
    return len(top) > 0 and all(_only_chemistry(k) for k in top) and _has_species(top)


MAX_SHAPED_DEPTH = 64  # the checks' own limit (`validate.MAX_MATHML_DEPTH`); deeper is left alone


def _deeper_than(root: ET.Element, limit: int) -> bool:
    """Is the tree more than `limit` levels deep? Without recursion: the input may be hostile."""
    stack = [(root, 1)]
    while stack:
        node, depth = stack.pop()
        if depth > limit:
            return True
        stack.extend((child, depth + 1) for child in node)
    return False


def shape_chemistry(root: ET.Element) -> bool:
    """Reshape `root` (a converted `math` tree) in place; True when it holds chemistry.

    Chemistry gets the shape above. When everything in the expression is chemistry, the `math`
    element also gets `intent`: `:chemical-equation` with an arrow in it, else
    `:chemical-formula`. MathCAT reads `intent` only on the `math` element (a smaller formula
    like `H2 -> O2` falls under its own likelihood threshold without it), and an `intent` on a
    row beside other maths would make it read that maths as chemistry, so chemistry mixed with
    other maths gets none and relies on the shape. Maths with no chemistry in it is untouched, and
    so is a tree deeper than `MAX_SHAPED_DEPTH` (the MathML check refuses it anyway)."""
    if _deeper_than(root, MAX_SHAPED_DEPTH):
        return False
    marked: _Marked = set()
    forced = _counted_groups(root)
    indexed = _indexed(root)
    chemical = False
    for node in reversed([n for n in root.iter() if _local(n) in _ROWS]):
        chemical = _shape_row(node, marked, forced, indexed) or chemical  # innermost rows first
    if not chemical:
        return False
    top = root[0] if len(root) == 1 and _local(root[0]) == "mrow" else root
    whole = _all_chemistry(top)
    if whole:
        root.set(
            "intent", EQUATION_INTENT if any(_is_arrow(k) for k in top.iter()) else FORMULA_INTENT
        )
    for node in root.iter():
        if node.attrib.pop(_MARK, None) is not None and whole:
            # `intent` already says these are symbols, so the explicit upright style goes:
            # Speech Rule Engine reads `mathvariant="normal"` aloud ("normal H").
            node.attrib.pop("mathvariant", None)
    return True

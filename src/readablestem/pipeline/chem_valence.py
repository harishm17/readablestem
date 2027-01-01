"""Which piece of a formula has a bond to give, counted from the valences of its atoms.

`CH_3` has one place free, `CH_2` two and `CO_2` none: a line beside the first two is a bond, and
one between two whole molecules (`CO_2-CH_4`) or before one (`-H_2O`) is not. The speech asks it
of the pieces a line stands between (`speech_chem.line_words`). It reads a normalized tree
(`pipeline.formula_tree.normalize`)."""

# ruff: noqa: RUF001

from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass

from readablestem.pipeline.speech_nuclides import ELEMENTS, element_symbols

# What stands for the rest of a molecule: one place free, whatever it is.
REST_GROUPS = ("R", "Ph", "Nu", "Me", "Et", "Ar")
_VALENCES = dict.fromkeys((*REST_GROUPS, "H", "F", "Cl", "Br", "I"), 1)
_VALENCES |= {"O": 2, "S": 2, "Se": 2, "N": 3, "P": 3, "B": 3, "C": 4, "Si": 4}
_NOBLE_GASES = frozenset({"He", "Ne", "Ar", "Kr", "Xe", "Rn"})
_CHARGE = re.compile(r"(\d*)([+−–⊕⊖-])")
_PRIMES = frozenset("′″")
LONE_PAIR = ":"
_DOTS = frozenset({"˙", "¨", ".", "..", LONE_PAIR})  # electrons drawn on a symbol
_LINES = frozenset("-−–=≡")
_SCRIPTS = frozenset({"msub", "msup", "msubsup"})


def is_nonmetal(symbol: str) -> bool:
    return symbol in ELEMENTS and symbol in _VALENCES and symbol != "Ar"


def never_bonds(symbol: str) -> bool:
    """A metal or a noble gas: a line between two of them (`Rb-Sr`, `K-Ar`, `Fe-Mg`) names a
    pair."""
    return symbol in ELEMENTS and (symbol in _NOBLE_GASES or symbol not in _VALENCES)


@dataclass(frozen=True)
class Piece:
    """The atoms of what stands between two lines, with their counts, and its charge."""

    atoms: tuple[tuple[str, int], ...]
    charge: int = 0

    @property
    def _free(self) -> int | None:
        """The places free beyond a chain of single bonds; odd when a bond is missing. None when
        an atom's valence is not one number (a metal's)."""
        if any(symbol not in _VALENCES for symbol, _ in self.atoms):
            return None
        return 2 + self.charge + sum(n * (_VALENCES[symbol] - 2) for symbol, n in self.atoms)

    @property
    def whole(self) -> bool:
        """Is it a molecule or a salt on its own? `CH_2` and a lone `O` are not: their free places
        have no second atom to go to."""
        free = self._free
        if free is None:
            symbols = {symbol for symbol, _ in self.atoms}
            return not self.charge and len(symbols) > 1 and any(map(is_nonmetal, symbols))
        heavy = sum(n for symbol, n in self.atoms if _VALENCES[symbol] > 1)
        return free % 2 == 0 and (free <= 0 or heavy > 1)

    def takes(self, bonds: int) -> bool:
        """Can the lines beside it be `bonds` bonds?"""
        free = self._free
        return free is not None and bonds <= free and free % 2 == bonds % 2

    @property
    def lone(self) -> bool:
        """Is it one symbol alone, which stands for an atom of any molecule? An ion with no
        place left (`Na^+`, `Cl^-`) stands for itself."""
        if len(self.atoms) != 1 or self.atoms[0][1] != 1:
            return False
        return not self.charge or _VALENCES.get(self.atoms[0][0], 1) > 1

    @property
    def most(self) -> int:
        """The most bonds the lines beside it can be: one for a hydrogen or a rest group."""
        return max((_VALENCES.get(symbol, 4) for symbol, _ in self.atoms), default=0)


_PAIRED = frozenset("CNOPSF") | {"Cl", "Br", "I"}  # the atoms drawn with their lone pairs
_PAIR = frozenset({"¨", "̈", "..", LONE_PAIR})
_CIRCLED = {"⊖": "circled minus", "⊕": "circled plus"}


def dotted_symbol(node: ET.Element) -> tuple[str, list[str]] | None:
    r"""An atom with its lone pair above it (`\ddot{O}`), with a charge over that or none
    (`\overset{\ominus}{\ddot{C}}`): its symbol and what the marks say. None for anything else;
    an italic letter with two dots is a second derivative."""
    over: list[str] = []
    while len(node):
        if len(node) == 2 and all(kid.get("mathvariant") == "normal" for kid in node):
            break  # (`\ddot{Cl}` in upright letters)
        tag = node.tag.rpartition("}")[2]
        if tag == "mover" and len(node) == 2:
            over.append(_text(node[1]))
        elif tag != "mrow" or len(node) != 1:
            return None
        node = node[0]
    symbol = _text(node)
    upright = node.get("mathvariant") == "normal" or len(symbol) > 1
    upright = upright or node.tag.rpartition("}")[2] == "mtext"
    if not over or over[-1] not in _PAIR or symbol not in _PAIRED or not upright:
        return None
    if any(mark not in _CIRCLED for mark in over[:-1]):
        return None
    return symbol, ["lone pair", *(_CIRCLED[mark] for mark in reversed(over[:-1]))]


def _text(node: ET.Element) -> str:
    return "".join(node.itertext()).strip()


def _spelled(text: str) -> list[str] | None:
    """The symbols of a token: `CH`, `RC`, `CHR`."""
    symbols = element_symbols(text)
    if symbols is not None or text in REST_GROUPS:
        return symbols or [text]
    for group in REST_GROUPS:
        if text.startswith(group) and (after := element_symbols(text[len(group) :])):
            return [group, *after]
        if text.endswith(group) and (before := element_symbols(text[: -len(group)])):
            return [*before, group]
    return None


def piece(nodes: list[ET.Element]) -> Piece | None:
    """What `nodes` are made of, or None when it is not all element symbols, rest groups, counts,
    brackets and charges. A line inside brackets (`C(=O)`) holds the piece together, and what it
    is does not change how many places are free, only whether they are odd."""
    atoms: list[tuple[str, int]] = []
    charge = depth = 0
    for node in nodes:
        sign = _text(node) if node.tag == "mo" else ""
        depth += (sign in {"(", "["}) - (sign in {")", "]"})
        if sign in {"(", ")", "[", "]"} or (depth > 0 and sign in _LINES):
            continue
        found = _part(node)
        if found is None:
            return None
        atoms += found.atoms
        charge += found.charge
    return Piece(tuple(atoms), charge) if atoms or charge else None


def _part(node: ET.Element) -> Piece | None:
    text = _text(node)
    if node.tag == "mrow":
        return piece(list(node))
    if node.tag in {"mi", "mtext"}:
        upright = node.tag == "mtext" or len(text) > 1 or node.get("mathvariant") == "normal"
        symbols = _spelled(text) if upright else None
        return Piece(tuple((symbol, 1) for symbol in symbols)) if symbols else None
    if node.tag == "mover" and len(node) == 2:  # `\\overset{\\ominus}{\\ddot{C}}`
        under, over = _part(node[0]), _CHARGE.fullmatch(_text(node[1]))
        if under is None or (over is None and _text(node[1]) not in _DOTS):
            return None
        return Piece(under.atoms, under.charge + _signed(over))
    if node.tag not in _SCRIPTS or len(node) < 2:
        return None
    held = _part(node[0]) if _text(node[0]) not in {"", LONE_PAIR} else Piece(())
    raised = _text(node[-1]) if node.tag != "msub" else ""
    sign = _CHARGE.fullmatch(raised)
    if held is None or (raised and not sign and raised not in _PRIMES and held.atoms):
        return None
    atoms = held.atoms
    if node.tag != "msup" and atoms:
        count = _text(node[1])
        if not count.isdecimal() or len(count) > 3:
            return None
        group = node[0].tag == "mrow" and _text(node[0]).endswith((")", "]"))
        counted = atoms if group else atoms[-1:]
        kept = () if group else atoms[:-1]
        atoms = (*kept, *((symbol, n * int(count)) for symbol, n in counted))
    return Piece(atoms, held.charge + _signed(sign))


def _signed(charge: re.Match[str] | None) -> int:
    if charge is None or len(charge[1]) > 2:
        return 0
    return int(charge[1] or 1) * (1 if charge[2] in "+⊕" else -1)

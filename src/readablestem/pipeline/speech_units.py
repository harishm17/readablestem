"""Unit names for the speech reading of a measurement ("5 m/s" -> "5 meters per second").

Pure string work, no MathML: `pipeline.speech` flattens the tokens that follow a number
into one string ("kg*m/s^2") and asks `unit_words` to read it. Reading is conservative: a
string is a unit only when every atom is a known unit symbol (optionally with one SI
prefix) and the division is unambiguous; anything else returns None and the caller reads
the tokens letter by letter as before. `pipeline.speech` only offers a string that follows
a number and is upright (`mathvariant="normal"` or text), so an italic variable `m` is
never read as meters.
"""

# ruff: noqa: RUF001

from __future__ import annotations

import re

# Symbol -> singular name. Case matters (N newton, n nano; M mega, m milli).
UNITS = {
    "m": "meter", "s": "second", "g": "gram", "N": "newton", "J": "joule", "W": "watt",
    "Pa": "pascal", "Hz": "hertz", "V": "volt", "A": "ampere", "C": "coulomb",
    "K": "kelvin", "mol": "mole", "L": "liter", "cd": "candela", "h": "hour",
    "min": "minute", "eV": "electron volt", "T": "tesla", "F": "farad", "H": "henry",
    "Wb": "weber", "S": "siemens", "Ω": "ohm", "Bq": "becquerel", "Gy": "gray",
    "Sv": "sievert", "lx": "lux", "rad": "radian", "u": "atomic mass unit",
    "atm": "atmosphere", "cal": "calorie", "dB": "decibel", "lb": "pound", "yr": "year",
    "ft": "foot", "AU": "astronomical unit", "°C": "degree Celsius",
    "°F": "degree Fahrenheit", "Å": "angstrom", "mmHg": "millimeter of mercury",
    "amu": "atomic mass unit", "ml": "milliliter", "µl": "microliter", "μl": "microliter",
    "dL": "deciliter", "mM": "millimolar", "µM": "micromolar", "μM": "micromolar",
    "nM": "nanomolar", "Da": "dalton", "kDa": "kilodalton", "pc": "parsec", "kpc": "kiloparsec",
    "Mpc": "megaparsec", "Gpc": "gigaparsec", "slug": "slug", "M": "molar",
    "kyr": "kiloyear", "Myr": "megayear", "Gyr": "gigayear",
}  # fmt: skip
PLURAL_SAME = {"hertz", "siemens", "lux", "kelvin", "molar"}
PLURAL_OF = {
    "foot": "feet",
    "inch": "inches",
    "millimeter of mercury": "millimeters of mercury",
}
# Units that take an SI prefix (kg, mm, MHz, mA); "min", "h", "cd", "atm" and the like do not.
PREFIXABLE = {
    "m", "s", "g", "N", "J", "W", "Pa", "Hz", "V", "A", "C", "K", "mol", "L", "T", "F",
    "H", "Wb", "S", "Ω", "eV", "Bq", "Gy", "Sv", "lx", "cal", "dB",
}  # fmt: skip
PREFIXES = {
    "k": "kilo", "M": "mega", "G": "giga", "T": "tera", "m": "milli", "μ": "micro",
    "µ": "micro", "n": "nano", "p": "pico", "c": "centi", "f": "femto",
}  # fmt: skip

_TOKEN = re.compile(r"°[CF]|[A-Za-zμµΩÅ]+|\d+|[*/()^-]|\s+")


# Prefix-and-unit spellings that are something else written upright: the acidity, the negative
# log of a constant and pressure times volume (`\\mathrm{pH}`, `\\mathrm{pK}_a`, `\\mathrm{pV}`).
_NOT_UNITS = frozenset({"pH", "pK", "pV"})
# The capital-prefixed units of one letter that courses use after a number (`500 MW`, `1.2 GW`,
# `3 MJ`, `2 MV`, `5 MN`, `10 MΩ`): the one list. The other capital pairs (`MC`, `TC`, `MS`,
# `TA`, `ML`, `MT`, `MH`) are acronyms as often (marginal cost, a score) and stay spelled.
_COURSE_UNITS = frozenset({"MW", "GW", "TW", "MJ", "GJ", "MV", "MN", "MΩ", "GΩ"})


# Concentrations, whose letters are alleles as often (`mM`): units after a number, and in a unit
# with a power below zero.
_MOLARS = frozenset({"M", "mM", "µM", "μM", "nM"})
_TEMPERATURES = frozenset({"kelvin", "degree Celsius"})


def is_unit_symbol(text: str, after_number: bool = False) -> bool:
    """Is `text` a unit symbol standing alone (`mol`, `kg`, `Hz`, `mL`, `MPa`)? The one test:
    the word of an atom (`_atom_name`) is given only to a symbol this accepts. Capitals that
    happen to be a prefix and a one-letter unit (`TC`, `MW`, `GL`) are an acronym as often as a
    unit, so only the ones courses use (`_COURSE_UNITS`) are a unit, and only after a number
    (`500 MW`, `1.2 GW`, `3 MJ`, `10 MΩ`), never on their own or after a variable (`q MW`).
    `pH`, `pK` and `pV` are never units."""
    if text in UNITS:
        return after_number or text not in _MOLARS
    prefix, rest = text[:1], text[1:]
    if text in _NOT_UNITS or prefix not in PREFIXES or rest not in PREFIXABLE:
        return False
    return prefix.islower() or len(rest) >= 2 or (after_number and text in _COURSE_UNITS)


def _atom_name(symbol: str, after_number: bool) -> str | None:
    if not is_unit_symbol(symbol, after_number):
        return None
    if symbol in UNITS:
        return UNITS[symbol]
    prefix, unit = PREFIXES[symbol[:1]], UNITS[symbol[1:]]
    if unit == "ohm" and prefix in {"kilo", "mega"}:
        return prefix[:-1] + unit  # kilohm, megohm
    return prefix + unit


def _tokens(text: str) -> list[str] | None:
    text = text.replace("·", "*").replace("⋅", "*").replace("−", "-").replace("∕", "/")
    tokens: list[str] = []
    pos = 0
    while pos < len(text):
        match = _TOKEN.match(text, pos)
        if match is None:
            return None
        pos = match.end()
        tokens.append("*" if match.group().isspace() else match.group())
    return tokens


class _Parser:
    """term := factor ["^" ["-"] int]; product := term (("*" | "/") term)*. What stands after a
    "/" is said after "per" in its order, so `J/kg K` is "joules per kilogram kelvin", as
    ambiguous to hear as to see. A second "/" and a negative power below the line are no unit.
    Below the line a whole word is one too (`J/photon`, `mg/day`)."""

    def __init__(self, tokens: list[str], after_number: bool) -> None:
        self.tokens = tokens
        self.after_number = after_number or "-" in tokens
        self.pos = 0

    def peek(self) -> str | None:
        return self.tokens[self.pos] if self.pos < len(self.tokens) else None

    def parse(self) -> list[tuple[str, int]] | None:
        parts = self._product()
        return parts if parts is not None and self.pos == len(self.tokens) else None

    def _product(self) -> list[tuple[str, int]] | None:
        term = self._term()
        if term is None:
            return None
        parts = list(term)
        divided = False
        while (tok := self.peek()) not in {None, ")"}:
            if tok not in {"*", "/"} or (divided and tok == "/"):
                return None
            self.pos += 1
            divided = divided or tok == "/"
            term = self._term(below=divided)
            if term is None or (divided and any(exp < 0 for _, exp in term)):
                return None
            parts += [(name, -exp) for name, exp in term] if divided else term
        return parts

    def _term(self, *, below: bool = False) -> list[tuple[str, int]] | None:
        tok = self.peek()
        if tok is None:
            return None
        if tok == "(":
            self.pos += 1
            inner = self._product()
            if inner is None or self.peek() != ")":
                return None
            self.pos += 1
            factor = inner
        else:
            name = _atom_name(tok, self.after_number)
            raised = self.tokens[self.pos + 1 : self.pos + 4]
            if tok == "M" and raised == ["^", "-", "1"]:
                name = "molar"  # `M^-1 s^-1`, a rate constant's
            if tok == "in" and raised[:1] == ["^"]:
                name = "inch"  # (`144 in^2`; without a power it is the word)
            if name is None and below:
                name = {"in": "inch"}.get(tok) or (tok if re.fullmatch("[a-z]{3,}", tok) else None)
            if name is None:
                return None
            self.pos += 1
            factor = [(name, 1)]
        power = 1
        stated = self.peek() == "^"
        if stated:
            self.pos += 1
            negative = self.peek() == "-"
            if negative:
                self.pos += 1
            digits = self.peek()
            if digits is None or not digits.isdigit():
                return None
            self.pos += 1
            power = -int(digits) if negative else int(digits)
        if power == 0 or (stated and power == 1):
            return None  # nobody writes a unit to the power 1 (`4s^1` is an electron shell)
        if power < 0 and tok == "ms":
            return None  # meters per second as often as per millisecond
        return [(name, exp * power) for name, exp in factor]


def _plural(name: str) -> str:
    if name in PLURAL_OF:
        return PLURAL_OF[name]
    head, _, last = name.rpartition(" ")
    if last.endswith(tuple(PLURAL_SAME)):  # siemens, millisiemens, megahertz
        return name
    if last in PLURAL_OF:
        return f"{head} {PLURAL_OF[last]}".strip()
    if name.startswith("degree "):
        return "degrees " + name.removeprefix("degree ")
    return name + "s"


def _power(name: str, exp: int) -> str:
    return {1: name, 2: f"{name} squared", 3: f"{name} cubed"}.get(
        exp, f"{name} to the power {exp}"
    )


# No unit is longer. The parser calls itself for each bracket, and a text can hold thousands.
_LONGEST_UNIT = 100


def unit_words(text: str, count: str | None = None) -> str | None:
    """The reading of a unit string after a number `count` ("1" reads singular; "" is after a
    variable, any amount), or None when `text` is not wholly a unit: "kg*m/s^2" -> "kilogram
    meters per second squared". A capital prefix and a one-letter unit (`MW`, `_COURSE_UNITS`)
    is one only after a number, which is any `count` that is not empty."""
    if len(text) > _LONGEST_UNIT:
        return None
    if re.search(r"\w\s+\(", text):
        return None  # `kN (C)`: the unit, then a remark in brackets
    tokens = _tokens(text.strip())
    if not tokens:
        return None
    parts = _Parser(tokens, after_number=bool((count or "").strip())).parse()
    if not parts:
        return None
    if len(parts) == 2 and parts[1] == ("meter", -1) and parts[0][0] in _TEMPERATURES:
        return None  # `0.512 K/m`: per molal as often as per meter
    # What is above the line and what is below stay two, as printed (`m^3 m^-3`).
    top: dict[str, int] = {}
    bottom: dict[str, int] = {}
    for name, exp in parts:
        side = top if exp > 0 else bottom
        side[name] = side.get(name, 0) + abs(exp)
    plural = (count or "").strip() != "1"
    words: list[str] = []
    for index, (name, exp) in enumerate(top.items()):
        last = index == len(top) - 1
        reading = _plural(name) if plural and last else name
        words.append(_power(reading, exp))
    if bottom:
        words.append("per")
        words += [_power(name, exp) for name, exp in bottom.items()]
    return " ".join(words)

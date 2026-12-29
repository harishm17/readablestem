r"""Chemistry in text: finding formulas, ions and reactions in a PDF's text layer, and the
`\ce{...}` (mhchem) subset the equation step accepts. Pure string work; no PDF, no model.

Two jobs, one module because they share one idea of what a chemical formula is
(docs/chemistry.md):

**Detection** (`label_words`, `formulas`, `reactions`). Layout gives each prose row as words
whose characters carry a script kind ("sub", "sup" or None, as `layout._script_glyphs` found
them). A word is a *formula* when its letters read as element symbols and it carries evidence
only chemistry has: a lowered number on an element or a bracket (`H2O`, `Al2(SO4)3`), a raised
charge (`Na+`, `SO4 2-`, `Fe3+`), or a state symbol (`NaCl(aq)`). A word that reads as elements
but has none of those (`HCl`, `NaOH`) is *bare*: it only counts inside a reaction, an arrow with
formulas on both sides. The scripts are required: plain letters and digits that a PDF flattened
(`H2O` set at one size) cannot be told from a word, so they are left alone. A word that is not
made of element symbols is never a formula (`cm3`, `m2`, `Kw`, `Nature1`), and a raised number
with no sign is an exponent or a footnote, not a charge.

**Conversion** (`ce_to_latex`, `convert_ce_commands`). The equation model may write chemistry as
`\ce{H2O}`, `\ce{SO4^2-}`, `\ce{2 H2 + O2 <=> 2 H2O}`. The strict LaTeX converter cannot read it,
so the subset below is turned into plain LaTeX first. Anything outside the subset raises
`CeError` and the caller leaves the `\ce` alone, which the LaTeX check then refuses: a reading we
cannot convert is never guessed.

Supported: species of element symbols with lowered counts (`H2O`, `C6H12O6`), brackets and
parentheses with counts (`Ca(OH)2`, `[Cu(NH3)4]^2+`), charges (`Na+`, `OH-`, `SO4^2-`,
`Fe^{3+}`), state symbols (`(aq)`, `(s)`, `(l)`, `(g)`), coefficients (`2`, `0.5`, `1/2`), `+`
between species, the electron and particles (`e-`, `n`, `p`), hydrates (`CuSO4.5H2O`), bonds
(`-`, `=`, `#`), nuclide prefixes (`^{14}_{6}C`, `^{0}_{-1}e`), and the arrows `->` `-->` `<-`
`<->` `<=>`, with a label (`->[\Delta]`, `->[heat]`, or two). A state symbol may carry a condition
(`(aq, 0.10 M)`: a number and a unit from `_STATE`'s short list), a nuclide the excited state
(`^{60}_{28}Ni^*`) and a mark for gas or precipitate (`CO2 ^`, `AgCl v`, after a species and a
space, not before a number).
Not supported (`CeError`): `<=>>`, `<<=>`, a mark anywhere else, `$...$`, other conditions,
three-part arrow labels, and any text that is not a species. The module stays an allowlist:
every construct is matched by name, and what is not matched is refused.
"""

# ruff: noqa: RUF001

from __future__ import annotations

import re
import xml.etree.ElementTree as ET

from readablestem.pipeline.speech_nuclides import ELEMENTS

STATE_SYMBOLS = frozenset({"aq", "s", "l", "g"})
# Arrow glyphs a reaction is written with. The shaft of a long arrow ("−→", set as a minus
# glued to the head in some fonts) is a dash in front of the head.
ARROW_HEADS = frozenset("→⟶⇌⇄↔⟷←⟵⇋⇒⟹")


# ============================================================================ detection


# ============================================================================ conversion


class CeError(ValueError):
    """A `\\ce{...}` the converter does not read. The message names the rule, not the text."""


_ARROWS: list[tuple[str, str | None]] = [
    ("<=>>", None),
    ("<<=>", None),
    ("<-->", "\\longleftrightarrow"),
    ("<=>", "\\rightleftharpoons"),
    ("<->", "\\longleftrightarrow"),
    ("-->", "\\longrightarrow"),
    ("<--", "\\longleftarrow"),
    ("->", "\\longrightarrow"),
    ("<-", "\\longleftarrow"),
]
_COEFFICIENT = re.compile(r"(\d+(?:\.\d+)?)(?:/(\d+))?")
_GREEK = re.compile(r"\\(alpha|beta|gamma|nu)(?![A-Za-z])")
# A state symbol, with an optional condition after a comma: `(aq)`, `(aq, 0.10 M)`, `(g, 1 atm)`.
# The condition is a number and a unit from a short list; anything else is outside the subset.
_STATE = re.compile(
    r"\((?:aq|s|l|g)(?:, ?\d+(?:\.\d+)?(?: ?(?:mM|M|m|atm|bar|kPa|Pa|mmHg|torr))?)?\)"
)
# A gas or precipitate mark after a species, set apart by a space: `BaSO4 v`, `CO2 ^`.
_MARK = re.compile(r"([v^])(?=$|[ ,])")
_MARKS = {"v": "\\downarrow", "^": "\\uparrow"}
_LABEL_CHARS = re.compile(r"^[A-Za-z0-9 .,]+$")
_SIGNS = "+−–-"
_CARET_CHARGE = re.compile(r"\^([+−–-]?)(\d*)([+−–-]?)(?![A-Za-z0-9{])")


def _group(text: str) -> str:
    return text if len(text) == 1 else "{" + text + "}"


def _sign(ch: str) -> str:
    return "+" if ch == "+" else "-"


def _read_braced(s: str, i: int) -> tuple[str, int]:
    """The text inside the braces opening at `s[i]` and the index after the closing one."""
    depth = 0
    for j in range(i, len(s)):
        if s[j] == "{":
            depth += 1
        elif s[j] == "}":
            depth -= 1
            if depth == 0:
                return s[i + 1 : j], j + 1
    raise CeError("unbalanced braces")


def _prefix_number(s: str, i: int) -> tuple[str, int] | None:
    """A nuclide prefix number after `^` or `_` at `s[i]`: `{14}`, `{-1}`, `14`."""
    if i < len(s) and s[i] == "{":
        inner, j = _read_braced(s, i)
        inner = inner.replace("−", "-")
        return (inner, j) if re.fullmatch(r"[+-]?\d+|[A-Z]", inner) else None
    match = re.match(r"[+-]?\d+|[A-Z](?![a-z])", s[i:])
    return (match.group(0), i + match.end()) if match else None


def _nuclide_prefix(s: str, i: int) -> tuple[str, int] | None:
    """`^{14}_{6}` or `_{6}^{14}` (either order, either alone) at `s[i]`, in front of a
    letter: the LaTeX with an empty base (`{}^{14}_{6}`) and the index after."""
    sup = sub = None
    j = i
    for _ in range(2):
        if j < len(s) and s[j] in "^_":
            number = _prefix_number(s, j + 1)
            if number is None:
                return None
            if s[j] == "^":
                if sup is not None:
                    return None
                sup = number[0]
            else:
                if sub is not None:
                    return None
                sub = number[0]
            j = number[1]
    if (sup is None and sub is None) or j >= len(s) or not (s[j].isalpha() or s[j] == "\\"):
        return None
    return "{}" + (f"^{_group(sup)}" if sup else "") + (f"_{_group(sub)}" if sub else ""), j


def _caret(s: str, i: int) -> tuple[str, int]:
    """A `^...` after a species at `s[i]`: the LaTeX superscript and the index after."""
    if s.startswith("^*", i):
        return "^*", i + 2  # the excited state: Ni^*
    if i + 1 < len(s) and s[i + 1] == "{":
        inner, j = _read_braced(s, i + 1)
        inner = inner.replace("−", "-").replace("–", "-")
        if not re.fullmatch(r"[0-9A-Za-z+*-]+", inner):
            raise CeError("unreadable superscript")
        return "^" + _group(inner), j
    match = _CARET_CHARGE.match(s, i)
    if not match or not any(match.groups()):
        raise CeError("unreadable superscript")
    lead, digits, tail = match.groups()
    sign = _sign(lead or tail) if (lead or tail) else ""
    return "^" + _group(digits + sign), match.end()


def _bond_next(s: str, i: int) -> bool:
    """Is what follows a `-` (ending at `i`) a bond's other end, a letter or a bracket, and
    not a state symbol: `C-C` and `C-(CH3)` are bonds, `Cl-(aq)` is a charge?"""
    after = s[i : i + 1]
    return bool(after) and (after.isalpha() or after in "([") and not _STATE.match(s, i)


def _state_text(state: str) -> str:
    """A state symbol as written in `\\text{...}`, with one space after the comma and one
    before the unit: `(aq,0.10M)` is `(aq, 0.10 M)`."""
    head, sep, rest = state[1:-1].partition(",")
    if not sep:
        return state
    found = re.fullmatch(r"\s*(\d+(?:\.\d+)?)\s*(\D*)", rest)
    if found is None:
        raise CeError("unreadable state condition")
    number, unit = found.groups()
    return f"({head}, {number}{' ' + unit if unit else ''})"


def _species_latex(s: str, i: int) -> tuple[str, int]:
    r"""One species starting at `s[i]`: LaTeX and the index after it.

    Element symbols are set as `\text{...}`, a run of them in one group (`\text{NaCl}`), with
    the counts and charges as scripts after it (`\text{H}_2\text{O}`, `\text{SO}_4^{2-}`). That
    is how OpenStax writes them (`mtext`) and how the equation model wrote them before it was
    asked for `\ce`, so the readings are the same shape either way."""
    prefix = ""
    nuclide = _nuclide_prefix(s, i)
    if nuclide is not None:
        prefix, i = nuclide
    body: list[str] = []
    letters: list[str] = []  # element symbols not yet written: one \text group

    def put(piece: str) -> None:
        if letters:
            body.append("\\text{" + "".join(letters) + "}")
            letters.clear()
        body.append(piece)

    n = len(s)
    atoms = 0
    base = False  # the last thing written is something a script can hang on
    while i < n and not s[i].isspace():
        c = s[i]
        if c == "-" and s.startswith(("->", "-->"), i):
            break  # the arrow after the species, not a charge or a bond
        state = _STATE.match(s, i) if c == "(" and base else None
        if state:
            put("\\text{" + _state_text(state.group(0)) + "}")
            i = state.end()
            base = False
        elif c in "([":
            put(c)
            i += 1
            base = False
        elif c in ")]":
            put(c)
            i += 1
            base = True
        elif "A" <= c <= "Z":
            two = s[i : i + 2]
            if len(two) == 2 and "a" <= two[1] <= "z" and two in ELEMENTS:
                letters.append(two)
                i += 2
            elif c in ELEMENTS or (c in "XY" and prefix and not body and not letters):
                letters.append(c)  # X and Y: the generic symbol of a nuclide, ^{A}_{Z}X
                i += 1
            else:
                raise CeError("not an element symbol")
            atoms += 1
            base = True
        elif c == "\\" and (greek := _GREEK.match(s, i)) and not body and not letters:
            put("\\" + greek.group(1) + " ")  # a particle: alpha, beta, gamma, nu
            i = greek.end()
            atoms += 1
            base = True
        elif c in "enp" and not body and not letters:
            # the electron, neutron and proton: a lowercase symbol on its own
            after = s[i + 1 : i + 2]
            if after.isalpha() or (c != "e" and after and after not in " +,"):
                raise CeError("not a species")
            letters.append(c)
            i += 1
            atoms += 1
            base = True
        elif c.isdigit():
            j = i
            while j < n and s[j].isdigit():
                j += 1
            put(("_" + _group(s[i:j])) if base else s[i:j])
            i = j
        elif c == "^":
            if not base:
                raise CeError("superscript with nothing before it")
            latex, i = _caret(s, i)
            if "*" in latex and not prefix:
                # speech reads a star only on a nuclide (`^{60}_{28}Ni^*`, "excited state"); on a
                # bare species it would say "to the power times", so a person decides
                raise CeError("excited-state star outside a nuclide")
            put(latex)
        elif c == "_":
            if not base:
                raise CeError("subscript with nothing before it")
            if i + 1 < n and s[i + 1] == "{":
                inner, j = _read_braced(s, i + 1)
                if not re.fullmatch(r"[0-9A-Za-z]+", inner):
                    raise CeError("unreadable subscript")
            else:
                match = re.match(r"_(\d+)", s[i:])
                if not match:
                    raise CeError("unreadable subscript")
                inner, j = match.group(1), i + match.end()
            put("_" + _group(inner))
            i = j
        elif c in _SIGNS and not (c == "-" and _bond_next(s, i + 1)):
            # a charge: signs right after the species ("Na+", "OH-", "Fe+++", "Cl-(aq)")
            if not base:
                if c == "+" and body:
                    break  # a plus after a state symbol: between two species
                raise CeError("sign with nothing before it")
            count = 1
            while i + count < n and s[i + count] == c:
                count += 1
            nxt = s[i + count : i + count + 1]
            if c == "+" and (nxt.isalnum() or nxt == "[") and nxt:
                break  # "H2+O2": a plus between two species
            if c == "+" and nxt == "(" and not _STATE.match(s, i + count):
                break
            put("^" + _group((str(count) if count > 1 else "") + _sign(c)))
            i += count
        elif c in "-=#":
            # A bond joins two atoms. One that opens the species is a group's free bond
            # (the "-C#N" of a nitrile as the page draws it), and the group's atoms follow it.
            if body and not base:
                raise CeError("a bond after a bond")
            put({"-": "\\text{-}", "=": "=", "#": "\\equiv "}[c])
            i += 1
            base = False
        elif c in "*." and base:
            put("\\cdot ")
            i += 1
            base = False
        else:
            break
    if not atoms:
        raise CeError("not a species")
    put("")
    return prefix + "".join(body).strip(), i


_LABEL_PIECE = re.compile(
    r"\^\\circ(?![A-Za-z])|\^\{\\circ\}|\\text\{[A-Za-z0-9 .,()+-]+\}|[^\\^{}]+"
)
_LABEL_PLAIN = re.compile(r"[A-Za-z0-9 .,()+-]+")


def _label_latex(raw: str) -> str:
    r"""One arrow label as LaTeX: a word or words (`heat`), a lone command (`\Delta`), or a
    mix of text, numbers, `\text{...}` and a degree sign (`600^\circ C`). Anything else is
    outside the subset."""
    raw = raw.strip().strip("$").strip()
    if not raw:
        raise CeError("unreadable arrow label")
    command = re.fullmatch(r"\\([A-Za-z]+)", raw.replace(" ", ""))
    if command:
        return "\\" + command.group(1)
    if not ("\\" in raw or "{" in raw or "^" in raw):
        if not _LABEL_CHARS.match(raw):
            raise CeError("unreadable arrow label")
        return "\\text{" + raw + "}"
    pieces = _LABEL_PIECE.findall(raw)
    if "".join(pieces) != raw:
        raise CeError("unreadable arrow label")
    out: list[str] = []
    for piece in pieces:
        if piece.startswith("^") and out:
            out[-1] += "^\\circ"  # the degree sign sits on what comes before it
        elif piece.startswith(("\\text{", "^")):
            out.append(piece.replace("^{\\circ}", "^\\circ"))
        elif _LABEL_PLAIN.fullmatch(piece):
            word = piece.strip()
            if word:
                out.append(word if re.fullmatch(r"[0-9 .,]+", word) else "\\text{" + word + "}")
        else:
            raise CeError("unreadable arrow label")
    if not out:
        raise CeError("unreadable arrow label")
    return " ".join(out)


def _arrow_label(s: str, i: int) -> tuple[tuple[str, str | None] | None, int]:
    """The `[above]` or `[above][below]` after an arrow at `s[i]`, as LaTeX, and the index
    after it: `((above, below), i)`, below None for one label."""
    if i >= len(s) or s[i] != "[":
        return None, i
    labels: list[str] = []
    while i < len(s) and s[i] == "[":
        close = s.find("]", i)
        if close < 0:
            raise CeError("unbalanced arrow label")
        labels.append(_label_latex(s[i + 1 : close]))
        i = close + 1
    if len(labels) > 2:
        raise CeError("three-part arrow label")
    return (labels[0], labels[1] if len(labels) == 2 else None), i


def _is_species_latex(piece: str) -> bool:
    """Is the last thing written a species (not a plus, an arrow or a coefficient)?"""
    return piece not in {"+", ","} and not piece.startswith(("\\long", "\\xr", "\\xl", "\\over"))


def _ends_species(piece: str) -> bool:
    """Is the last thing written a species with no mark yet (not a coefficient, plus or arrow)?"""
    return (
        _is_species_latex(piece)
        and not re.fullmatch(r"[\d.]+|\\frac\{\d+\}\{\d+\}", piece)
        and not piece.endswith(("\\downarrow", "\\uparrow"))
    )


def ce_to_latex(source: str) -> str:
    r"""Plain LaTeX for the body of one `\ce{...}`. Raises `CeError` for anything outside the
    subset in the module docstring. The result uses only commands the LaTeX check allows."""
    s = source.replace("~", " ").strip()
    if not s:
        raise CeError("empty")
    # `[^[\]]`, not `[^\]]`: a failed match stops at the next "[", so many "[" without a "]"
    # cost linear time, not quadratic (CodeQL py/polynomial-redos).
    if "$" in re.sub(r"\[[^\[\]]*\]", "", s):
        raise CeError("math inside")  # only an arrow's label may hold it: ->[$\Delta$]
    out: list[str] = []
    i, n = 0, len(s)
    while i < n:
        c = s[i]
        if c.isspace():
            i += 1
            continue
        arrow = next((a for a in _ARROWS if s.startswith(a[0], i)), None)
        if arrow is not None:
            if arrow[1] is None:
                raise CeError("unequal equilibrium arrow")
            i += len(arrow[0])
            label, i = _arrow_label(s, i)
            if label is None:
                out.append(arrow[1])
            else:
                above, below = label
                under = "[" + below + "]" if below else ""
                if arrow[1] == "\\longrightarrow":
                    out.append("\\xrightarrow" + under + "{" + above + "}")
                elif arrow[1] == "\\longleftarrow":
                    out.append("\\xleftarrow" + under + "{" + above + "}")
                else:
                    inner = "\\underset{" + below + "}{" + arrow[1] + "}" if below else arrow[1]
                    out.append("\\overset{" + above + "}{" + inner + "}")
            continue
        if c in "+,":
            out.append(c)
            i += 1
            continue
        mark = _MARK.match(s, i)
        if mark and out and s[i - 1].isspace() and _ends_species(out[-1]):
            if s[mark.end() :].lstrip()[:1].isdigit():
                raise CeError("mark followed by a number")  # `H2 ^ 2` is not H2 given off
            out[-1] += _MARKS[mark.group(1)]
            i = mark.end()
            continue
        state = _STATE.match(s, i)
        if state and out and _is_species_latex(out[-1]):
            out[-1] += "\\text{" + _state_text(state.group(0)) + "}"
            i = state.end()
            continue
        match = _COEFFICIENT.match(s, i)
        if match:
            after = s[match.end() : match.end() + 1]
            if after == "" or after.isspace() or after.isalpha() or after in "([^_\\":
                whole, frac = match.group(1), match.group(2)
                out.append(f"\\frac{{{whole}}}{{{frac}}}" if frac else whole)
                i = match.end()
                continue
        latex, i = _species_latex(s, i)
        out.append(latex)
    if not out:
        raise CeError("empty")
    return " ".join(out)


_MIDDLE = re.compile(r"\\middle\s*(\\\||\\Vert(?![A-Za-z])|\\vert(?![A-Za-z])|\|)")
_LEFT_RIGHT = re.compile(r"\\(?:left|right)(?![A-Za-z])")


def tidy_cell_notation(latex: str) -> str:
    r"""The phase boundaries of a cell (`Pt(s) | H2(g) || Cu2+(aq) | Cu(s)`, OpenStax 16.3) as
    the model writes them: `\middle|` is only valid between `\left` and `\right`, and the
    converter refuses the whole equation without them. With no `\left` or `\right` in the
    text a `\middle` bar is a bar; with them it is left alone."""
    if "\\middle" not in latex or _LEFT_RIGHT.search(latex):
        return latex
    return _MIDDLE.sub(lambda m: "\\Vert " if m.group(1) in {"\\|", "\\Vert"} else "| ", latex)


def _find_ce(latex: str, start: int) -> int:
    """Index of the next `\\ce` command at or after `start` that is not part of a longer
    name (`\\cell`), or -1."""
    while True:
        at = latex.find("\\ce", start)
        if at < 0:
            return -1
        end = at + 3
        if end < len(latex) and latex[end].isalpha():
            start = end
            continue
        return at


def convert_ce_commands(latex: str) -> str:
    r"""`latex` with every `\ce{...}` replaced by plain LaTeX (`ce_to_latex`). Text with no
    `\ce` comes back unchanged. Raises `CeError` when one of them is outside the subset."""
    out: list[str] = []
    pos = 0
    while True:
        at = _find_ce(latex, pos)
        if at < 0:
            out.append(latex[pos:])
            return "".join(out)
        out.append(latex[pos:at])
        j = at + 3
        while j < len(latex) and latex[j] == " ":
            j += 1
        if j >= len(latex) or latex[j] != "{":
            raise CeError("\\ce without braces")
        inner, end = _read_braced(latex, j)
        out.append(ce_to_latex(inner))
        pos = end


def expand_ce(latex: str) -> str:
    r"""`latex` with each `\ce{...}` written out as plain LaTeX (`convert_ce_commands`) and the
    bare `\middle|` of a cell's phase boundary made a bar (`tidy_cell_notation`). A `\ce`
    outside the subset is left as it is, so the LaTeX check refuses it (`unsupported_ce`):
    nothing is guessed. The one entry every LaTeX path uses (`equation_step.read_latex`)."""
    latex = tidy_cell_notation(latex)
    if "\\ce" not in latex:
        return latex
    try:
        return convert_ce_commands(latex)
    except CeError:
        return latex


# ================================================================================== MathML


def _local(node: ET.Element) -> str:
    return node.tag.rsplit("}", 1)[-1]


def _upright_letter(node: ET.Element, *, upper: bool) -> bool:
    """An `mi` of one upright capital (or lowercase) letter: what `\\mathrm{Na}` makes of
    each of its letters."""
    text = node.text or ""
    return (
        _local(node) == "mi"
        and len(node) == 0
        and len(text) == 1
        and node.get("mathvariant") == "normal"
        and (text.isupper() if upper else text.islower())
        and text.isascii()
    )


def arrows_as_operators(root: ET.Element) -> None:
    """An arrow the converter wrote as an identifier (`\\longrightarrow` is an `mi`) is an
    operator, as published MathML has it: a reader then says "right arrow", not a letter."""
    for node in root.iter():
        if _local(node) == "mi" and len(node) == 0 and (node.text or "") in ARROW_HEADS:
            node.tag = node.tag.rsplit("}", 1)[0] + "}mo" if "}" in node.tag else "mo"


def group_element_symbols(root: ET.Element) -> None:
    r"""Make a charge or a count belong to its element symbol, in place. `\mathrm{Na^+}` is `N`
    and `msup(a, +)` in the converter's output: the charge hangs on the `a`, and a reader that
    follows the MathML says "N a to the power plus" and cannot tell the ion from two variables.
    An upright capital followed by a script whose base is the upright lowercase letter that
    spells an element with it becomes `msup(mrow(N, a), +)`: the letters stay what they were
    (one `mi` each, as published MathML and the scorers have them), and the script is on the
    symbol. A symbol with no script is left alone, and so are `Hz`, `km` and italic letters."""
    for parent in root.iter():
        kids = list(parent)
        i = 0
        while i + 1 < len(kids):
            first, second = kids[i], kids[i + 1]
            if (
                _upright_letter(first, upper=True)
                and _local(second) in {"msub", "msup", "msubsup"}
                and len(second)
                and _upright_letter(second[0], upper=False)
                and (first.text or "") + (second[0].text or "") in ELEMENTS
            ):
                base = second[0]
                symbol = ET.Element(
                    second.tag.rsplit("}", 1)[0] + "}mrow" if "}" in second.tag else "mrow"
                )
                symbol.extend([first, base])
                second.remove(base)
                second.insert(0, symbol)
                parent.remove(first)
                kids.pop(i)
                continue
            i += 1

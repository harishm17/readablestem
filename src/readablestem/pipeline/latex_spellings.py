r"""LaTeX the converter does not take, written as the LaTeX it does.

A reading or an author's file may hold a command that only changes how a formula looks
(`\textcolor`, `\scriptstyle`, `\phantom`) or another spelling of something the converter sets
right (`\prescript`, `\ket`, `smallmatrix`). The LaTeX check refuses a command it does not know, and
with it the whole formula, so each is written out first (`written_out`, a step of
`equation_step.clean_latex`, which every path goes through). One table says how, each row the
command's arguments and what is written for them. A command outside the table, or one whose
arguments are not the kind its row takes, is left as it is and refused: `\sideset` (its marks have
no right MathML here), a `\SI` with unit macros (`\kilo\gram`), a `\genfrac` that is neither a
fraction nor a binomial.
"""

from __future__ import annotations

import re
from collections.abc import Callable

from readablestem.pipeline.operator_names import braced, text_spans

_SIZES = (
    "displaystyle textstyle scriptstyle scriptscriptstyle"
    " tiny scriptsize footnotesize small normalsize large Large LARGE huge Huge"
)
_QUANTITY = re.compile(r"[-+]?\d[\d.,]*")
_WIDTH = re.compile(r"\s*+(?:\d++(?:\.\d++)?+|\.\d++)\s*+[a-z]{2}\s*+")
_PLAIN_UNIT = re.compile(r"[A-Za-zµμΩ0-9^{}/.~\s-]+")


def _unit(unit: str) -> str | None:
    """A siunitx unit written in letters (`kg.m/s^2`), or None for one in unit macros."""
    if not _PLAIN_UNIT.fullmatch(unit):
        return None
    unit = re.sub(r"\^(-?\d+)", r"^{\1}", unit)
    return rf"\mathrm{{{re.sub(r'\s*[.~]\s*', lambda _: r'\,', unit)}}}"


def _quantity(number: str, unit: str) -> str | None:
    said = _unit(unit)
    return rf"{number}\,{said}" if said and _QUANTITY.fullmatch(number.strip()) else None


def _genfrac(left: str, right: str, rule: str, _style: str, top: str, bottom: str) -> str | None:
    kind = (left.strip(), right.strip(), rule.strip())
    if kind == ("", "", ""):
        return rf"\frac{{{top}}}{{{bottom}}}"
    if kind[:2] == ("(", ")") and re.fullmatch(r"0+(?:\.0+)?\s*[a-z]*", kind[2]):
        return rf"\binom{{{top}}}{{{bottom}}}"
    if left.strip() and right.strip() and re.fullmatch(r"0+(?:\.0+)?\s*[a-z]*", kind[2]):
        return rf"\left{left}{{{{{top}}}\atop{{{bottom}}}}}\right{right}"
    return None


def _space(width: str) -> str | None:
    """A space to fill the line, or a share of its width, is a plain space here, and one that
    pulls two things together is none."""
    if width.strip().startswith("-"):
        return ""
    if re.search(r"\\(?:fill|[a-z]+width)", width):
        return r"\quad "
    return rf"\hspace{{{width}}}" if _WIDTH.fullmatch(width) else None


def _one(template: str) -> tuple[int, Callable[..., str | None]]:
    return 1, lambda body: template.replace("#", body)


# command -> (how many arguments it takes, what is written for them)
_WRITTEN: dict[str, tuple[int, Callable[..., str | None]]] = {
    # Looks only: a size, a style, a color, a box that moves nothing a reader hears. What a
    # phantom holds is not printed: the space it leaves is.
    **dict.fromkeys([*_SIZES.split(), "strut", "mathstrut"], (0, lambda: "")),
    **dict.fromkeys(["phantom", "hphantom"], (1, lambda _: r"\;")),
    **dict.fromkeys(["vphantom", "color", "vspace"], (1, lambda _: "")),
    "hspace": (1, _space),
    **dict.fromkeys(["smash", "mathrlap", "mathllap", "mathclap"], _one("{#}")),
    "textcolor": (2, lambda _, body: f"{{{body}}}"),
    # An equation's number or name, which the prompt forbids: no maths. The number the page
    # prints is kept beside the equation (`Element.equation_label`).
    **dict.fromkeys(["tag", "label"], (1, lambda _: "")),
    **dict.fromkeys(["nonumber", "notag"], (0, lambda: "")),
    # Other spellings.
    **dict.fromkeys(["widebar", "overbar"], (0, lambda: r"\overline")),
    "cancelto": (2, lambda value, body: rf"\overset{{{value}}}{{\cancel{{{body}}}}}"),
    "prescript": (3, lambda up, low, body: f"{{}}^{{{up}}}_{{{low}}}{{{body}}}"),
    "AA": (0, lambda: r"\text{Å}"),
    **dict.fromkeys(["permil", "textperthousand"], (0, lambda: r"\text{‰}")),
    "i": (0, lambda: r"\imath "),
    "centernot": (0, lambda: r"\not"),
    **dict.fromkeys(["mathrel", "mathbin", "mathord"], _one("{#}")),
    "ket": _one(r"\left|#\right\rangle "),
    "bra": _one(r"\left\langle #\right|"),
    "genfrac": (6, _genfrac),
    **dict.fromkeys(["SI", "qty"], (2, _quantity)),
    **dict.fromkeys(["si", "unit"], (1, _unit)),
}
_COMMAND = re.compile(rf"(?<!\\)(?:\\\\)*\\({'|'.join(_WRITTEN)})(?![A-Za-z])\*?")
_OPTION = re.compile(r"\s*\[[^\[\]{}]*\]")
_OPENING = re.compile(r"\s*\{")
_TOKEN = re.compile(r"\s*(\\[A-Za-z]+|\\.|[^\s{}\\])")
_TAKES_OPTION = {"color", "textcolor", "smash", "SI", "qty", "si", "unit"}
_ENVIRONMENT = re.compile(r"\\(begin|end)\s*\{((?:[pbBvV]?small)matrix|dcases|rcases)\}")


def _argument(latex: str, start: int) -> tuple[str, int] | None:
    """The argument at `start` (a braced group's inside, or one token) and where it ends."""
    if (opening := _OPENING.match(latex, start)) is not None:
        end = braced(latex, opening.end())
        return None if end is None else (latex[opening.end() : end], end + 1)
    token = _TOKEN.match(latex, start)
    return (token.group(1), token.end()) if token else None


def _environment(match: re.Match[str]) -> str:
    opens, name = match.group(1) == "begin", match.group(2)
    if name == "rcases":  # the brace on the right of its rows
        return r"\left.\begin{array}{ll}" if opens else r"\end{array}\right\}"
    return f"\\{match.group(1)}{{{name.replace('small', '').replace('dcases', 'cases')}}}"


# A letter that has a command (`\text{\AA}`), in the text argument it stands in, and a slash pulled
# towards the sign it strikes (`\not\!\perp`).
_LETTERS = {
    "AA": "Å",
    "O": "Ø",
    "o": "ø",
    "ae": "æ",
    "AE": "Æ",
    "ss": "ß",
    "i": "\u0131",
    "j": "\u0237",
}
_LETTERS |= {"textperthousand": "‰", "permil": "‰"}
_LETTERS_IN_TEXT = re.compile(
    rf"(\\(?:text|textrm|textbf|textit|mbox)\{{[^{{}}\\]*)\\({'|'.join(_LETTERS)})(?![A-Za-z])\s?"
)
_NOT_CLOSER = re.compile(r"\\(?:center)?not\s*(?:\\!\s*)+(?:(?=([A-Za-z]))|)")


def _letter(match: re.Match[str]) -> str:
    return match[1] + _LETTERS[match[2]]


def written_out(latex: str) -> str:
    r"""`latex` with each command and environment of the table written as the converter takes it.
    A command inside a text argument stays what the writer wrote (`text_spans`)."""
    return _write(latex, {})


def _write(latex: str, done: dict[str, str]) -> str:
    """`written_out`, each argument once: `done` holds the written ones. A command that is left as
    it is has its arguments searched again, which doubled the time with each one inside it."""
    if latex in done:
        return done[latex]
    given = latex
    latex = _LETTERS_IN_TEXT.sub(_letter, latex)
    latex = _NOT_CLOSER.sub(lambda m: r"\not" + (" " if m[1] else ""), latex)
    spans = text_spans(latex)
    out, pos, search = "", 0, 0
    while (match := _COMMAND.search(latex, search)) is not None:
        search = match.end()
        name = match.group(1)
        if any(start <= match.start(1) < end for start, end in spans):
            continue
        end = match.end()
        if name in _TAKES_OPTION and (option := _OPTION.match(latex, end)):
            end = option.end()
        count, write = _WRITTEN[name]
        arguments: list[str] = []
        while len(arguments) < count and (found := _argument(latex, end)) is not None:
            arguments.append(_write(found[0], done))
            end = found[1]
        written = write(*arguments) if len(arguments) == count else None
        if written is None:
            continue
        before = latex[pos : match.start(1) - 1]
        out += before + written
        # (`\alpha\color{red}b`: the command before must not run into the letter after)
        if re.search(r"\\[A-Za-z]+$", out) and latex[end : end + 1].isalpha():
            out += " "
        pos = search = end
    done[given] = _ENVIRONMENT.sub(_environment, out + latex[pos:])
    return done[given]

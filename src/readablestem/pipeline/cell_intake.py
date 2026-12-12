"""The one rule for the cells of every table a model gives (a picture of a table, a chart's
values, a table read out row by row): `intake` turns a cell string into ready content, words
with their maths as formulas that convert, or into None, unreadable. Every path calls it, so
the same cell gets the same answer in a grid, in a values grid and in row text.

The model marks a formula as `\\(...\\)`. What it does not mark is read here, once:
- a `$...$` pair is a formula when its content has a maths signal (a backslash, `^`, `_`, `{` or
  a letter) and does not end in a separator; digits and separators alone are money (`$5-$10`,
  `$3.50/$4.00`) and stay words;
- a token with no space inside is a formula when it is maths-shaped: it holds a `^` after a base
  (`n^2`, `O(n^2)`, `10^3`), a subscript (a digit or a braced subscript after any letters or
  digits: `CO_2`, `Fe_2O_3`, `x_12`, `log_2`, `a_{ij}`; or one letter after one letter: `x_i`),
  or a backslash command (`\\alpha`). One rule for a whole column: `H_2O` and `CO_2` are both
  maths;
- plain words stay plain: an `_` joining words (`max_len`, `v_max`), a `^` with no base (`^C`, a
  control key) or with spaces around it (`a ^ b`, an operator in code), and a path (`C:\\temp`: a
  whole token of a capital drive letter, a colon and backslash-separated names). `\\%` and
  `\\,`, the escaped characters LaTeX gives a text meaning, are read as `%` and a thin space;
- unreadable is whatever is left: a backslash that is not a command name (`A \\ B`, a stray
  `\\(`), a command the converter does not know (`\\n`) or a formula, marked or promoted, that
  does not convert. Nothing is ever written as the model's raw LaTeX.

The conversion is the table step's own cell code (`table_step.cell_from_output`).
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from functools import lru_cache
from typing import Literal

from readablestem.pipeline import table_step

_FORMULA = re.compile(r"\\\((.*?)\\\)", re.DOTALL)
_DELIMITER = re.compile(r"\\[()]")
# `$...$` LaTeX or money: the closing `$` follows a non-space ("$5 to $10" is not a pair).
_DOLLAR = re.compile(r"\$(?=\S)([^$]*\S)\$")
_MATHS_SIGNAL = re.compile(r"[\\^_{]")
_SEPARATOR_END = re.compile("[-/+,.;:" + chr(0x2013) + chr(0x2212) + "]$")  # (en dash, minus)
# a backslash that does not start a command name
_NOT_A_COMMAND = re.compile(r"\\(?![A-Za-z])")
# a subscript: letters or digits, `_`, then a digit or `{...}` (`CO_2`, `Fe_2O_3`, `x_12`,
# `a_{ij}`); or one letter, `_` and one letter (`x_i`). `max_len` and `v_max` are words, and so
# is a number grouped with `_` (`10_000`): a base of more than one character holds a letter.
_SUBSCRIPT = re.compile(
    r"(?<![A-Za-z0-9_])(?:(?:[A-Za-z0-9]|(?=[0-9]*[A-Za-z])[A-Za-z0-9]+)_(?:\{[^{}\s]*\}|[0-9])"
    r"|[A-Za-z0-9]_[A-Za-z](?![A-Za-z]))"
)
# a power: `^` right after a base (`n^2`, `(a+b)^2`); `^C` has none
_POWER = re.compile(r"[A-Za-z0-9)\]}]\^")
# a path, a whole token: a capital drive letter, a colon and a backslash, then names separated by
# single backslashes, with none of LaTeX's signs (`C:\temp\notes.txt`). `f:\mathbb{R}`, `x:\alpha`
# and a bare `\\` are not paths: they are maths or unreadable, never written raw.
_PATH = re.compile(r"[A-Z]:\\(?:[^\s\\{}^$]+\\?)*")
# an unbraced run of digits after `_` or `^`: LaTeX takes only the first digit as the script
_DIGIT_RUN = re.compile(r"([_^])([0-9]{2,})")
# the escaped characters of text: `\%`, and `\,` (a thin space)
_ESCAPED = re.compile(r"\\([%,])")
THIN_SPACE = chr(0x2009)
# The characters of the words around a formula that `\text{}` holds only escaped.
_TEXT_ESCAPES = str.maketrans({c: "\\" + c for c in "%#&_${}"})


@dataclass(frozen=True)
class ReadyCell:
    """A cell that can be written. `marked`: its words with each formula between `\\(` and
    `\\)` (row text). `output`: the table step's cell (a grid), header "none" and spans 1."""

    marked: str
    output: table_step.CellOutput


def _is_formula_dollar(content: str) -> bool:
    return bool(
        (_MATHS_SIGNAL.search(content) or any(ch.isalpha() for ch in content))
        and not _SEPARATOR_END.search(content)
    )


def _mark(token: str) -> str:
    """A token as a formula, the punctuation that ends it ("n^2,") left outside, and a run of
    digits after `_` or `^` braced (`x_12` is x with the subscript 12, as the cell says)."""
    core = token.rstrip(",.;:")
    if not core:
        return token
    return "\\(" + _DIGIT_RUN.sub(r"\1{\2}", core) + "\\)" + token[len(core) :]


def _promote_tokens(words: str) -> str | None:
    r"""`words` with each maths-shaped token between `\(` and `\)`; None for a token with a
    backslash that is not a command."""
    out: list[str] = []
    for part in re.split(r"(\s+)", words):
        if not part or part.isspace() or part == "^":
            out.append(part)
        elif "\\" in part:
            if _PATH.fullmatch(part.rstrip(",.;:")):
                out.append(part)  # a path is words
            elif _NOT_A_COMMAND.search(part):
                return None
            else:
                out.append(_mark(part))
        elif _POWER.search(part) or _SUBSCRIPT.search(part):
            out.append(_mark(part))
        else:
            out.append(part)
    return "".join(out)


def _marked(text: str) -> str | None:
    """The cell with every formula marked, or None when a formula holds a delimiter or a word
    holds a backslash that is no command."""
    out: list[str] = []
    for i, piece in enumerate(_FORMULA.split(text)):
        if i % 2:
            if _DELIMITER.search(piece):
                return None
            out.append(f"\\({piece}\\)")
            continue
        piece = _ESCAPED.sub(lambda found: "%" if found[1] == "%" else THIN_SPACE, piece)
        buffer: list[str] = []
        for j, part in enumerate(_DOLLAR.split(piece)):
            if j % 2 == 0:
                buffer.append(part)
            elif _is_formula_dollar(part):
                words = _promote_tokens("".join(buffer))
                if words is None:
                    return None
                out += [words, f"\\({part}\\)"]
                buffer = []
            else:
                buffer.append(f"${part}$")
        words = _promote_tokens("".join(buffer))
        if words is None:
            return None
        out.append(words)
    return "".join(out)


def _text_part(word: str, between: bool) -> str:
    """The words around a formula, held in `\\text{}` (empty when there are none); a `~`, which
    LaTeX reads as a space, is the maths symbol `\\sim` between the pieces. A space between two
    formulas (`between`) is kept as `\\text{ }`."""
    return "\\sim ".join(
        f"\\text{{{piece.translate(_TEXT_ESCAPES)}}}"
        if piece.strip() or (between and piece)
        else ""
        for piece in word.split("~")
    )


def _output(marked: str) -> table_step.CellOutput:
    pieces = _FORMULA.split(marked)  # words, formula, words, formula, ..., words
    words = pieces[0::2]
    formulas = [" ".join(f.split()) for f in pieces[1::2]]
    plain = " ".join(" ".join(words).split())
    if not formulas:
        return table_step.CellOutput(text=plain, latex="", header="none", row_span=1, col_span=1)
    if len(formulas) == 1 and not plain:
        latex = formulas[0]
    else:
        latex = "".join(
            part
            for i, (word, formula) in enumerate(zip(words, [*formulas, ""], strict=True))
            for part in (_text_part(word, 0 < i < len(formulas)), formula)
        )
    return table_step.CellOutput(
        text=" ".join(" ".join(pieces).split()), latex=latex, header="none", row_span=1, col_span=1
    )


@lru_cache(maxsize=8192)
def intake(text: str) -> ReadyCell | None:
    """The cell as ready content, or None when it is unreadable (see the module's rules)."""
    marked = _marked(text)
    if marked is None:
        return None
    output = _output(marked)
    if output.latex:
        cell = table_step.cell_from_output(output, 0, 0, 1, 1)
        if cell.latex and not cell.mathml:
            return None
    return ReadyCell(" ".join(marked.split()), output)


def cell_output(
    ready: ReadyCell,
    header: Literal["col", "row", "none"],
    row_span: int = 1,
    col_span: int = 1,
) -> table_step.CellOutput:
    """The table step's cell for a ready cell, with its header kind and spans."""
    return ready.output.model_copy(
        update={"header": header, "row_span": row_span, "col_span": col_span}
    )

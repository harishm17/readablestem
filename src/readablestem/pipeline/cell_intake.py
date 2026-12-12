"""The one rule for the cells of every table a model gives (a picture of a table, a chart's
values, a table read out row by row): `intake` turns a cell string into ready content, words
with their maths as formulas that convert, or into None, unreadable. Every path calls it, so
the same cell gets the same answer in a grid, in a values grid and in row text.

A cell is read in three steps, and nothing is ever written as the model's raw LaTeX:
1. A formula the model marked (`\\(...\\)`), or a `$...$` pair with maths in it (a backslash,
   `^`, `_`, `{` or a letter, not ending in a separator: digits and separators alone are money,
   `$5-$10`), goes through the table step's own cell code (`table_step.cell_from_output`). A
   formula that converts is maths. One the converter calls "not maths" (`50\\%`, `\\text{N/A}`,
   `3{,}000`, `1.5\\,\\text{kg}`) is only words, `table_step.plain_text` of it; if a backslash
   or a brace is left in them, or a formula that is maths does not convert, the cell is
   unreadable.
2. In the words, `\\%`, `\\&`, `\\#`, `\\$` and `\\_` are the character, and `\\,` is nothing
   between two digits (`5\\,000` is `5000`, one number) and a space anywhere else.
3. Each token of the words (whitespace apart, a trailing `,.;:` aside) is exactly one shape of
   `_SHAPES`, the first that fits: words, or a path (words unless it also converts as maths, and
   then a person is asked), or words whose `_` runs are all names of code (`max_len`,
   `f(file_1)`, `__init__`, `MAX_LEN`) or grouped numbers (`10_000`), or else maths. A maths
   token has its unbraced scripts braced (`10^-3`, `x^1.5`, `x_12`, `a_ij`) and then converts,
   or the cell is unreadable.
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
# the text escapes of the words: a character, and `\,` (nothing between digits, else a space)
_ESCAPED = re.compile(r"\\([%&#])")
_DIGIT_GROUP = re.compile(r"(?<=[0-9])\\,(?=[0-9])")
# `\$` and `\_` are literal characters: held as placeholders while the `$...$` pairs are found and
# the tokens read (an escaped `_` is not a subscript), then written as the character in words
# and as the escape again in a formula
_LITERALS = {"\\$": "\ue000", "\\_": "\ue001"}
# The shapes of a whitespace token, checked in order; the first that fits the whole token (its
# trailing `,.;:` aside) decides. A token that fits none is maths.
_SHAPES: tuple[tuple[Literal["words", "path"], re.Pattern[str]], ...] = (
    ("words", re.compile(r"[^\\^_]*")),  # no backslash, caret or underscore
    ("words", re.compile(r"\^[A-Z]?")),  # a control key (`^C`), or a lone operator (`a ^ b`)
    ("path", re.compile(r"[A-Z]:\\(?:[^\s\\{}^$]+\\?)*")),  # `C:\temp\notes.txt`
)
# A run of letters, digits and `_` with an `_` in it, inside a token with no backslash or caret: the
# token is words when every such run is a name of code or a grouped number, else maths. A name:
# `_` first (`_private`, `__init__`), or a base of two or more characters joined by `_` to a part,
# the base lowercase or a digit in it (`max_len`, `file_1`, `x86_64`, `test_1_case`) or a part
# that starts with a letter (`MAX_LEN`). `CO_2`, `Fe_2O_3`, `x_i` and `a_ij` are not names.
_UNDERSCORE_RUN = re.compile(r"[A-Za-z0-9_]*_[A-Za-z0-9_]*")
_NAME = re.compile(
    r"_+[A-Za-z0-9][A-Za-z0-9_]*"
    r"|[a-z0-9]*[a-z0-9]{2,}(?:_+[A-Za-z0-9]+)+_*"
    r"|[A-Za-z0-9]{2,}(?:_+[A-Za-z0-9]+)*_+[A-Za-z][A-Za-z0-9]*(?:_+[A-Za-z0-9]+)*_*"
)
_GROUPED_NUMBER = re.compile(r"[0-9]+(?:_[0-9]+)+")
_COMMAND = re.compile(r"\\[A-Za-z]+")
# The names that take a subscript (`log_2`): a name of code is maths for these and a digit.
_FUNCTIONS = frozenset({"log", "ln", "lg", "lim", "max", "min", "sup", "inf", "exp", "det"})
# A script LaTeX would cut short, braced: after `^` or `_` an optional sign and digits with an
# optional decimal part (`10^-3`, `x^1.5`, `x_12`), a sign and a letter (`e^-x`) or, after `^`,
# a letter (`e^x`); and, after a single-letter base, a run of letters (`a_ij`, `v_max`).
_SCRIPT = re.compile(
    r"([_^])([+\u2212-]?[0-9]+(?:\.[0-9]+)?|[+\u2212-][A-Za-z]|(?<=\^)[A-Za-z])"
    r"|(?<![A-Za-z0-9])([A-Za-z])_([A-Za-z]{2,})"
)
# The words around a formula that `\text{}` holds only escaped.
_FROM_PLACEHOLDER = str.maketrans({v: k[1] for k, v in _LITERALS.items()})
_TEXT_ESCAPES = str.maketrans({c: "\\" + c for c in "%#&_${}"})


@dataclass(frozen=True)
class ReadyCell:
    """A cell that can be written. `marked`: its words with each formula between `\\(` and
    `\\)` (row text). `output`: the table step's cell (a grid), header "none" and spans 1."""

    marked: str
    output: table_step.CellOutput


def _held(text: str) -> str:
    for escape, placeholder in _LITERALS.items():
        text = text.replace(escape, placeholder)
    return text


def _released(text: str) -> str:
    for escape, placeholder in _LITERALS.items():
        text = text.replace(placeholder, escape)
    return text


def _is_formula_dollar(content: str) -> bool:
    return bool(
        (_MATHS_SIGNAL.search(content) or any(ch.isalpha() for ch in content))
        and not _SEPARATOR_END.search(content)
    )


@lru_cache(maxsize=8192)
def _formula(latex: str) -> tuple[bool, str] | None:
    r"""One formula as (is maths, its piece of the cell): `\(latex\)` when it converts, its words
    when the table step says it is not maths, and None when it is unreadable: it holds a
    delimiter, it is maths that does not convert, or its words keep a backslash or a brace."""
    if _DELIMITER.search(latex):
        return None
    output = table_step.CellOutput(text="", latex=latex, header="none", row_span=1, col_span=1)
    cell = table_step.cell_from_output(output, 0, 0, 1, 1)
    if cell.latex:
        return (True, f"\\({latex}\\)") if cell.mathml else None
    words = table_step.plain_text(_DIGIT_GROUP.sub("", latex))
    return None if re.search(r"[\\{}]", words) else (False, words)


def _code_name(run: str) -> bool:
    """A run with an `_` that is a name of code or a grouped number (`_NAME`), not a function's
    subscript (`log_2`, `_FUNCTIONS`)."""
    if _GROUPED_NUMBER.fullmatch(run):
        return True
    if not _NAME.fullmatch(run):
        return False
    base, rest = run.split("_", 1)
    return not (base in _FUNCTIONS and rest[:1].isdigit())


def _token(token: str) -> str | None:
    """One whitespace token of the words, as words or as a marked formula; None if unreadable."""
    core = token.rstrip(",.;:")
    if not core:
        return token
    shape = next((name for name, form in _SHAPES if form.fullmatch(core)), "maths")
    if (
        shape == "maths"
        and not re.search(r"[\\^]", core)
        and all(_code_name(run) for run in _UNDERSCORE_RUN.findall(core))
    ):
        shape = "words"
    if shape == "words":
        return token
    if _DELIMITER.search(core):
        return None
    braced = _SCRIPT.sub(lambda m: f"{m[1]}{{{m[2]}}}" if m[1] else f"{m[3]}_{{{m[4]}}}", core)
    read = _formula(braced)
    if shape == "path":  # words, unless it also reads as maths: then a person is asked
        also_maths = (read and read[0]) or any(
            (command := _formula(name)) and command[0] for name in _COMMAND.findall(core)
        )
        return None if also_maths else token
    return read[1] + token[len(core) :] if read else None


def _words(text: str) -> str | None:
    """The words between formulas, their escapes read and each token read by its shape; None
    when a token is unreadable."""
    text = _ESCAPED.sub(r"\1", _DIGIT_GROUP.sub("", text).replace("\\,", " "))
    out = []
    for part in re.split(r"(\s+)", text):
        read = part if not part or part.isspace() else _token(part)
        if read is None:
            return None
        out.append(read)
    return "".join(out).translate(_FROM_PLACEHOLDER)


def _marked(text: str) -> str | None:
    """The cell with every formula marked (or turned into its words), or None when it is
    unreadable."""
    out: list[str] = []
    for i, piece in enumerate(_FORMULA.split(text)):
        if i % 2:
            read = _formula(piece)
            if read is None:
                return None
            out.append(read[1])
            continue
        pending: list[str] = []
        for j, part in enumerate(_DOLLAR.split(_held(piece))):
            if j % 2 == 0:
                pending.append(part)
            elif _is_formula_dollar(part):
                words = _words("".join(pending))
                read = _formula(_released(part))
                if words is None or read is None:
                    return None
                out += [words, read[1]]
                pending = []
            else:
                pending.append(f"${part}$")
        words = _words("".join(pending))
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

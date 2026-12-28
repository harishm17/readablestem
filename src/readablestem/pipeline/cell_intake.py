"""The one rule for the cells of every table a model gives (a picture of a table, a chart's
values, a table read out row by row): `intake` turns a cell string into ready content, words
with their maths as formulas that convert, or into None, unreadable. Every path calls it, so
the same cell gets the same answer in a grid, in a values grid and in row text.

A cell is read in three steps, and no LaTeX command is ever written as text (a backslash only in
a path; the `^`, `_` and braces of unmarked notation only as the model gave them):
1. A formula the model marked (`\\(...\\)`), or a `$...$` pair with maths in it (a backslash,
   `^`, `_`, `{` or a letter, not ending in a separator: digits and separators alone are money,
   `$5-$10`), goes through the table step's own cell code (`table_step.cell_from_output`). A
   formula that converts is maths. One the converter calls "not maths" (`50\\%`, `\\text{N/A}`,
   `3{,}000`, `1.5\\,\\text{kg}`) is only words, `table_step.plain_text` of it; if a backslash
   or a brace is left in them, or a formula that is maths does not convert, the cell is
   unreadable. A cell has no display maths: `\\[...\\]` and `$$...$$` read as `\\(...\\)` and
   `$...$` do.
2. In the words, `\\%`, `\\&`, `\\#`, `\\$` and `\\_` are the character, and `\\,` is nothing
   between two digits (`5\\,000` is `5000`, one number) and a space anywhere else, as
   `\\;`, `\\:` and `\\!` are.
3. A token of the words (whitespace apart, a trailing `,.;:` aside) with no backslash is words,
   exactly as written: `n^2`, `H_2O`, `Ca(OH)_2`, `max_len`, `__init__`, `^C`, `____`,
   `http://a.b/c_d`. Unmarked notation is the model's plain text, read character by character.
   It is never guessed into maths: the characters cannot tell `H_2O` the formula from `max_len`
   the name, and a column reads one way whenever the model marked it one way. A token with a
   backslash is read as a marked formula is: maths when the whole token converts (`\\alpha`,
   `T:\\Omega\\to\\Omega`), its words when it is not maths (`\\text{N/A}`), else words when it
   is a path (`C:\\temp\\notes.txt`), else unreadable (`\\n`). A backslash alone is the
   printed sign (`A \\ B`), one at the end of a word the space after it (`foo\\ bar`).
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from functools import lru_cache
from typing import Literal

from readablestem.pipeline import table_step
from readablestem.pipeline.validate import without_end_space

_FORMULA = re.compile(r"\\\((.*?)\\\)", re.DOTALL)
_DELIMITER = re.compile(r"\\[()]")
# `$...$` LaTeX or money: the closing `$` follows a non-space ("$5 to $10" is not a pair).
_DOLLAR = re.compile(r"\$(?=\S)([^$]*\S)\$")
# The display forms, which a cell reads as the inline ones. `$$` is never money, so spaces may
# stand inside the pair (`$$ x^2 $$`); they are dropped, as the inline pair cannot hold them.
_DISPLAY_DOLLAR = re.compile(r"\$\$\s*([^$]*?\S)\s*\$\$")
_DISPLAY_BRACKET = re.compile(r"\\\[(.*?)\\\]", re.DOTALL)
_MATHS_SIGNAL = re.compile(r"[\\^_{]")
_SEPARATOR_END = re.compile("[-/+,.;:" + chr(0x2013) + chr(0x2212) + "]$")  # (en dash, minus)
# the text escapes of the words: a character, and `\,` (nothing between digits, else a space)
_ESCAPED = re.compile(r"\\([%&#])")
_DIGIT_GROUP = re.compile(r"(?<=[0-9])\\,(?=[0-9])")
# `\$` and `\_` are literal characters: held as placeholders while the `$...$` pairs are found and
# the tokens read (an escaped `_` is not a subscript), then written as the character in words
# and as the escape again in a formula
_LITERALS = {"\\$": "\ue000", "\\_": "\ue001"}
_SPACE = re.compile(r"(?<!\\)\\[,;:!]")
# a path: a capital drive letter, `:\`, names, each taken whole (`C:\temp\notes.txt`)
_DRIVE = re.compile(r"[A-Z]:\\")
_PATH = re.compile(r"[A-Z]:\\(?:[^\s\\{}^$]++\\?)*+")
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
    latex = without_end_space(latex)
    output = table_step.CellOutput(text="", latex=latex, header="none", row_span=1, col_span=1)
    cell = table_step.cell_from_output(output, 0, 0, 1, 1)
    if cell.latex:
        return (True, f"\\({latex}\\)") if cell.mathml else None
    words = table_step.plain_text(_DIGIT_GROUP.sub("", latex))
    return None if re.search(r"[\\{}]", words) else (False, words)


def _token(token: str) -> str | None:
    """One whitespace token of the words, as words or as a marked formula; None if unreadable."""
    core = token.rstrip(",.;:")
    if "\\" not in core or _DRIVE.fullmatch(core):
        return token
    if core == "\\":
        return r"\(\backslash\)" + token[1:]
    if core == token and without_end_space(core) != core and not _PATH.fullmatch(core):
        core = token = without_end_space(core)
    if _DELIMITER.search(core):
        return None
    read = _formula(core)
    if read is not None:  # maths, or words as for a marked formula (`\\text{N/A}`, `50\\%`)
        return read[1] + token[len(core) :]
    return token if _PATH.fullmatch(core) else None


def _words(text: str) -> str | None:
    """The words between formulas, their escapes read and each token read by its shape; None
    when a token is unreadable."""
    text = _ESCAPED.sub(r"\1", _SPACE.sub(" ", _DIGIT_GROUP.sub("", text)))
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
    text = _DISPLAY_BRACKET.sub(lambda m: f"\\({m.group(1)}\\)", text)
    for i, piece in enumerate(_FORMULA.split(text)):
        if i % 2:
            read = _formula(piece)
            if read is None:
                return None
            out.append(read[1])
            continue
        pending: list[str] = []
        held = _DISPLAY_DOLLAR.sub(lambda m: f"${m.group(1)}$", _held(piece))
        for j, part in enumerate(_DOLLAR.split(held)):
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

"""A table cell of words with maths in it, written as words and maths.

The table step's model gives a maths cell as LaTeX for the whole cell, words in `\\text{...}`:
`\\text{Muon (}\\mu\\text{)}`, `\\text{Array of the Transverse Momenta } (p_{T}) \\text{ of the
muons.}`.
Written as one `<math>`, a sentence is read by a screen reader as maths, letter by letter or not at
all, and the maths in it is no element of its own. This cuts the LaTeX of such a cell into its
`\\text{}` runs, which are text, and what stands between them, which is maths: the cell is then
the words with a `<math>` for each formula in them, as a paragraph is. A cell whose LaTeX is only
maths (`1.5 \\times 10^{-3}`), or only words, is not cut: it is written as before.

Rules, all on the LaTeX of the cell (no model, no text layer):

- a `\\text{}` (or `\\textrm`, `\\mbox`) run with nothing in it but plain characters and the
  escapes `\\%`, `\\&`, `\\_`, `\\#`, `\\$`, `\\ ` and `~` is text; anything else in it (a command)
  leaves the cell whole;
- a run inside a group (`K_{\\text{eq}}`), and a word that carries a script (`\\text{C}_{F}`), are
  part of the formula they stand in; so is one word, with no space, that touches a formula
  (`m^3/\\text{kg}`, `\\text{MnO}_3\\text{F}`);
- what lies between two runs is maths when it holds a letter, a symbol or a script; a bare
  number, a sign, a comma or a bracket between words is text again (`2 \\text{ of}` is "2 of");
- the brackets that wrap a whole formula and the sentence punctuation after it belong to the text:
  `\\text{Momenta } (p_{T}) \\text{ of}` is "Momenta (", p_T, ") of";
- a cut that would leave a formula with unbalanced brackets (`g\\ (\\text{m/s}^2)` gives `g\\ (`
  and `^2)`) is not made: the cell is left whole.

`words_latex` is the other way round, for every reader that writes such a line itself: words as
LaTeX, no character of them lost.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Final

# A run of words: the command and its braced argument (no braces inside it but the escapes).
_TEXT_COMMANDS = ("text", "textrm", "mbox", "textnormal")
_ESCAPES = {r"\%": "%", r"\&": "&", r"\_": "_", r"\#": "#", r"\$": "$", r"\ ": " ", "~": " "}
_ESCAPE = re.compile(r"\\[%&_#$ ]|~")
_COMMAND = re.compile(r"\\[A-Za-z]+")
_PLAIN_MATHS = re.compile(r"^[\s\d.,;:+\-−()\[\]/]*$")

# A sign typed in letters inside words, and what it is.
TYPED_SIGNS: Final = {
    "<->": "\\leftrightarrow",
    "->": "\\rightarrow",
    "<-": "\\leftarrow",
    "=>": "\\Rightarrow",
    "<=": "\\le",
    ">=": "\\ge",
}
_SIGN = r"<->|[-=]>|[<>]=|<-(?![\d.])|[<>]"
TYPED_SIGN: Final = re.compile(f"({_SIGN})")
# The characters `\text{}` cannot hold (the converter ends it at the first brace) or takes
# for a space, as the signs they are beside it. `cell_pieces` gives them back as words.
_BESIDE: Final = {"{": "\\{", "}": "\\}", "\\": "\\backslash", "~": "\\sim"}
_BESIDE_WORDS: Final = {latex: sign for sign, latex in _BESIDE.items()}
_RUN_OR_SIGN = re.compile(
    r"\s*(?:\\text\{([^{}]*)\}|(\\[{}]|\\backslash(?![A-Za-z])|\\sim(?![A-Za-z])))\s*"
)
_NOT_IN_TEXT = re.compile(_SIGN.join(("(", r"|[\\{}~])")))


def words_latex(words: str) -> str:
    """Printed words as LaTeX: in `\\text{}`, with the escapes it takes, and the signs it cannot
    hold between two of them."""
    return " ".join(
        TYPED_SIGNS.get(piece) or _BESIDE.get(piece, piece)
        if at % 2
        else "\\text{" + re.sub(r"([%#&_$])", r"\\\1", piece) + "}"
        for at, piece in enumerate(_NOT_IN_TEXT.split(words))
        if piece
    )


def _signs_in_words(latex: str) -> str | None:
    r"""The words of `\{ \text{a} \}`: one or more of the signs `words_latex` writes beside
    `\text{}`, with nothing but words between them; else None."""
    found = _RUN_OR_SIGN.findall(latex)
    if not any(sign for _, sign in found) or _RUN_OR_SIGN.sub("", latex):
        return None
    words = [_BESIDE_WORDS[sign] if sign else _text_of(run) for run, sign in found]
    return None if None in words else "".join(w or "" for w in words)


@dataclass(frozen=True)
class Piece:
    """One run of a cell: `kind` "text" (`value` is the words) or "math" (`value` is LaTeX)."""

    kind: str
    value: str


def _group_end(latex: str, start: int) -> int | None:
    """The index just after the brace that closes the group opened at `start`, or None."""
    depth = 0
    i = start
    while i < len(latex):
        ch = latex[i]
        if ch == "\\":
            i += 2
            continue
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return i + 1
        i += 1
    return None


def _text_of(argument: str) -> str | None:
    """The words in a `\\text{...}` argument, or None when it holds anything but words."""
    if "{" in argument or "}" in argument or _COMMAND.search(argument.replace("\\ ", "")):
        return None
    return _ESCAPE.sub(lambda m: _ESCAPES[m.group(0)], argument)


_WORDS = re.compile(r"\\(?:" + "|".join(_TEXT_COMMANDS) + r")\s*\{")
_SCRIPT = re.compile(r"\s*[_^]")
# One word with no space of its own, and what may follow a word that is not the formula's: the end,
# another run of words, a printed space, or the sentence's punctuation.
_ONE_WORD = re.compile(r"[^\W_]\S*")
_PARTED = re.compile(r"\s*(?:$|\\(?:text|mbox|q?quad)|\\[ ,;:]|[.,;:])")


def _split(latex: str) -> list[Piece] | None:
    pieces: list[Piece] = []
    done = i = 0  # (cut up to here; read up to here)
    kept = ""  # the word of the last run that begins the formula after it

    def cut(to: int) -> None:
        if formula := (kept + latex[done:to]).strip():
            pieces.append(Piece("math", formula))

    def apart(at: int) -> bool:
        """Does nothing stand before this place since the last cut, or a printed space?"""
        while at > done and latex[at - 1].isspace():
            at -= 1
        return latex.endswith(("\\quad", "\\qquad"), done, at) or (at == done and not kept)

    while i < len(latex):
        match = _WORDS.match(latex, i)
        if match is None and latex[i] != "{":
            i += 2 if latex[i] == "\\" else 1
            continue
        end = _group_end(latex, match.end() - 1 if match else i)
        if end is None:
            return None
        if match is not None:
            words = _text_of(latex[match.end() : end - 1])
            if words is None:
                return None
            before, space, base = words.rpartition(" ")
            scripted = _SCRIPT.match(latex, end) is not None and bool(base)
            touches = not (apart(i) and _PARTED.match(latex, end))
            if touches and not scripted and _ONE_WORD.fullmatch(words):
                i = end  # (`m^3/\text{kg}`, `\text{Cl}(g)`: it prints as one formula)
                continue
            if not scripted or before:
                cut(i)
                pieces.append(Piece("text", before + space if scripted else words))
                # (its last word is the formula's: `\text{area in cm}^2`)
                done, kept = end, f"\\text{{{base}}}" if scripted else ""
        i = end
    cut(len(latex))
    return pieces


_WRAPPED = re.compile(
    r"^\s*+\((?=.+\)\s*+[.,;:]?\s*+$)\s*(\S(?:.*\S)?|\s)\s*+\)\s*+([.,;:]?)\s*+$", re.S
)


def _balanced(inner: str) -> bool:
    depth = 0
    for ch in inner:
        depth += ch == "("
        depth -= ch == ")"
        if depth < 0:
            return False
    return depth == 0


def _brackets_balanced(value: str) -> bool:
    """Every (, [ and { in the LaTeX closes in it, in order (escaped braces aside)."""
    pairs = {")": "(", "]": "[", "}": "{"}
    stack: list[str] = []
    i = 0
    while i < len(value):
        ch = value[i]
        if ch == "\\":
            i += 2
            continue
        if ch in "([{":
            stack.append(ch)
        elif ch in pairs and (not stack or stack.pop() != pairs[ch]):
            return False
        i += 1
    return not stack


def _unwrap(value: str) -> tuple[str, str, str]:
    """("(", "p_{T}", ")") for "(p_{T})"; ("", value, "") when the brackets are not a pair round
    the whole formula. A closing "." or "," after it is the sentence's: (before, maths, after)."""
    match = _WRAPPED.match(value)
    if match and _balanced(match.group(1)):
        return "(", match.group(1), ")" + match.group(2)
    stripped = value.strip()
    tail = ""
    while stripped and stripped[-1] in ".,;:" and len(stripped) > 1:
        tail = stripped[-1] + tail
        stripped = stripped[:-1].rstrip()
    return "", stripped, tail


def _is_maths(value: str) -> bool:
    """Real maths between words: a letter, a symbol command or a script, not a bare number."""
    return bool(value.strip()) and not _PLAIN_MATHS.match(value)


# The start of a spacing command at the end of a formula: the words after it are its own, a unit
# (`20\\,\\text{A}`, `851\\ \\text{cm}^{-1}`).
_ENDS_IN_SPACE = re.compile(r"(?<!\\)(?:\\\\)*\\$")


_SPACES = re.compile(r"\\(?:q?quad(?![A-Za-z])|[ ,;:])|\s")


def cell_pieces(latex: str | None) -> list[Piece] | None:
    """The cell's words and formulas in order, or None when the cell is not words with maths in
    them (no `\\text{}` run, only words, or a run the cell cannot be cut at)."""
    if not latex or ("\\text" not in latex and "\\mbox" not in latex and "\\textrm" not in latex):
        return None
    pieces = _split(latex)
    # (the end of a printed line between two formulas stands between them as a word does)
    if pieces is None or not any(
        p.kind == "text" and (p.value.strip() or "\n" in p.value) for p in pieces
    ):
        return None
    if any(p.kind == "math" and not _brackets_balanced(p.value) for p in pieces):
        return None
    out: list[Piece] = []

    def add(kind: str, value: str) -> None:
        if not value:
            return
        if out and out[-1].kind == "text" and kind == "text":
            out[-1] = Piece("text", out[-1].value + value)
        else:
            out.append(Piece(kind, value))

    for piece in pieces:
        if piece.kind == "text":
            add("text", piece.value)
        elif (words := _signs_in_words(piece.value)) is not None:
            add("text", words)
        elif not _is_maths(piece.value):
            words = " ".join(piece.value.split())
            lead = " " if piece.value[:1].isspace() else ""
            trail = " " if piece.value[-1:].isspace() else ""
            add("text", f"{lead}{words}{trail}" if words else " ")
        else:
            before, inner, after = _unwrap(piece.value)
            if _ENDS_IN_SPACE.search(inner):
                return None
            add("text", before)
            if _is_maths(inner):
                add("math", inner)
            else:
                add("text", inner)
            add("text", after)
    if not any(p.kind == "math" for p in out):
        return None
    return out


def part_pieces(latex: str) -> list[Piece]:
    """The words and formulas of a part of a cell (`TableCell.parts`): cut as a cell is, or all
    words, or one formula."""
    if (pieces := cell_pieces(latex)) is not None:
        return pieces
    split = _split(latex)
    if split is not None and all(p.kind == "text" for p in split):
        return [Piece("text", "".join(p.value for p in split))]
    spaces = not _SPACES.sub("", latex)
    return [Piece("text", " ") if spaces else Piece("math", latex)]


def words_only(latex: str | None) -> str | None:
    """The words of a line of LaTeX that `cell_pieces` cuts, without its formulas; None when it
    is not cut (what a table's caption says in words, `TableGrid.caption_latex`, when its
    formulas are written as MathML and so carry no words of their own on the page)."""
    pieces = cell_pieces(latex)
    if pieces is None:
        return None
    return " ".join(p.value for p in pieces if p.kind == "text")

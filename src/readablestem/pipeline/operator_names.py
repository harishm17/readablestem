r"""Names the reading marks with `\operatorname{...}`, written as one MathML token.

latex2mathml's tokenizer takes `\operatorname` only when its argument is letters, spaces and
stars (`[a-zA-Z\s*]+`). Anything else (`arg\,max`, `SHA-256`, `\mathbf{rref}`) is not matched, so
the command is dropped with an empty `<mo>` and the argument is converted as ordinary maths:
`\operatorname*{arg\,max}` was spoken "times a r g maximum". The reading prompts ask for
`\operatorname{...}` on every name of several letters, so the forms the prompts invite must work.

This runs round the library, never inside it. Before the conversion each marked name is cut out
and replaced by letters the tokenizer accepts (`mark_names`); after it the placeholder token gets
the name back (`restore_names`). A name is the argument with its spacing commands (`\,`, `\;`,
`\ `, `\!`, `~`) and its font commands (`\mathbf`, `\mathrm`, `\boldsymbol`, `\text`, ...) dropped:
letters, digits and hyphens stay (`SHA-256`, `NFA-to-GNFA`). An argument that is not a name
(`\operatorname{log_2}`, with a script in it) is set as upright maths, so no empty token is ever
written. The weight is dropped, as it is for a name the reading marks (`docs/mathml-alttext.md`).

What the pass reads as a command is what the library reads as one:

- `\operatorname` after an even run of backslashes only (`\\operatorname` is a line break and the
  letters that follow, as TeX reads it);
- nothing inside the arguments the library takes as text (`\text`, `\textrm`, `\mbox`, `\hbox`,
  `\fbox`, `\emph`, `\tag`, `\href`, `\class`, `\style`, `\color` ...), inside `\verb` or in a
  comment: a word there stays what the reader wrote;
- a placeholder is put back only into the `mo` the library writes for `\operatorname`.

The placeholder is `qzxjkvwq` and the number of the name in letters. It is a run of consonants no
English word, notation or abbreviation holds, so a reading does not write it by chance; and a
collision cannot pass unseen: the pass raises `NamesLostError` (`LatexConversionError` in the
writer) unless every name marked came back exactly once and no placeholder is left anywhere in the
output, so a placeholder never reaches a reader.
"""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from collections.abc import Callable

_SCAN = re.compile(
    r"""
    (?P<comment>%[^\n]*)
  | (?P<verb>\\verb(?P<delim>[^A-Za-z\s*]).*?(?P=delim))
  | (?P<escaped>\\[^A-Za-z])
  | (?P<text>\\(?:class|clap|color|emph|fbox|hbox|href|llap|mbox|rlap|style|tag\*?
        |text(?:bf|color|it|md|normal|rm|sf|tt|up)?|underbar)(?![A-Za-z])\s*\{)
  | (?P<name>\\operatorname(?:withlimits|\*)?(?![A-Za-z])\s*\{)
  | (?P<word>\\[A-Za-z]+)
    """,
    re.VERBOSE | re.DOTALL,
)
_SPACING = re.compile(
    r"\\[,;:!> ]|\\(?:quad|qquad|thinspace|medspace|thickspace|enspace)(?![A-Za-z])|~"
)
_FONTS = re.compile(
    r"\\(?:mathbf|mathrm|mathsf|mathtt|mathit|mathnormal|boldsymbol|bm|text|textrm|textbf|textit"
    r"|textsf|texttt|textnormal|textup|mbox)(?![A-Za-z])"
)
_NAME = re.compile(r"(?=[A-Za-z0-9-]*[A-Za-z])[A-Za-z0-9]+(?:-[A-Za-z0-9]+)*")

# Letters the tokenizer accepts and nothing else writes: the prefix, then the index in letters.
_PREFIX = "qzxjkvwq"
_PLACEHOLDER = re.compile(f"{_PREFIX}([a-z]+)")
_MARKED = re.compile(r"\\operatorname\*?\{" + _PREFIX + r"([a-z]+)\}")


class NamesLostError(ValueError):
    """A name marked before the conversion did not come back exactly once, or a placeholder is
    left in the output. The message never contains the input."""


def _braced(latex: str, start: int) -> int | None:
    """Index of the `}` closing the group whose `{` is at `start - 1`, or None."""
    depth = 1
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
                return i
        i += 1
    return None


def name_of(argument: str) -> str | None:
    """The name an argument spells, or None when it is more than a name."""
    name = re.sub(r"[{}\s]", "", _FONTS.sub("", _SPACING.sub("", argument)))
    return name if _NAME.fullmatch(name) else None


def _letters(index: int) -> str:
    out = ""
    index += 1
    while index:
        index, rest = divmod(index - 1, 26)
        out = chr(ord("a") + rest) + out
    return out


def _index(letters: str) -> int:
    value = 0
    for ch in letters:
        value = value * 26 + (ord(ch) - ord("a") + 1)
    return value - 1


def text_spans(latex: str) -> list[tuple[int, int]]:
    r"""The spans of `latex` the converter reads as text and not as maths, in order: a comment, a
    `\verb`, and the argument of a text command (`\text`, `\mbox`, `\tag`, `\href` ...: the
    braces' inside; the command itself is not in it). The one rule for every rewrite of LaTeX
    commands before the conversion: a word in text stays what the reader wrote."""
    spans: list[tuple[int, int]] = []
    cursor = 0
    while (match := _SCAN.search(latex, cursor)) is not None:
        if match.group("comment") is not None or match.group("verb") is not None:
            spans.append((match.start(), match.end()))
            cursor = match.end()
        elif match.group("text") is not None:
            end = _braced(latex, match.end())
            if end is None:
                break
            spans.append((match.end(), end))
            cursor = end + 1
        else:
            cursor = match.end()
    return spans


_MATH_FONT = re.compile(r"\\(?:math(?:bf|bb|cal|frak|it|normal|rm|sf|scr|tt)|boldsymbol|bm)$")


def font_group_spans(latex: str) -> list[tuple[int, int]]:
    r"""The spans of `latex` that are the argument of a font of maths (`\mathrm{...}`,
    `\mathtt{...}`, `\boldsymbol{...}`) or of `\operatorname{...}`: the braces' inside. What is
    written there is set in that font and printed as written (`\mathrm{max\_iter}`)."""
    spans: list[tuple[int, int]] = []
    cursor = 0
    while (match := _SCAN.search(latex, cursor)) is not None:
        cursor = match.end()
        start = None
        if match.group("name") is not None:
            start = match.end()
        elif match.group("word") is not None and _MATH_FONT.fullmatch(match.group("word")):
            rest = latex[match.end() :]
            gap = len(rest) - len(rest.lstrip())
            if rest[gap : gap + 1] == "{":
                start = match.end() + gap + 1
        if start is not None and (end := _braced(latex, start)) is not None:
            spans.append((start, end))
    return spans


_NESTED_TEXT = re.compile(
    r"\\(?:emph|mbox|text(?:bf|it|md|normal|rm|sf|tt|up)?)(?![A-Za-z])\s*\{"
    r"(?:\s*\\(?:bf|it|rm|sf|tt)(?![A-Za-z])\s*)?"
)


def flatten_nested_text(latex: str) -> str:
    r"""A text command inside the text of another written as plain text: `\text{see \mbox{\bf x}
    here}` -> `\text{see x here}`. The library ends a text at the first `}`, so the rest came
    out as maths ("see \mbox{x" and the letters `h e r e`); the inner font is lost, the words
    stay."""
    out: list[str] = []
    pos = 0
    for start, end in text_spans(latex):
        if start < pos or start == 0 or latex[start - 1] != "{":
            continue  # a comment or a `\verb`, or inside what is flattened already
        inner = latex[start:end]
        while (nested := _NESTED_TEXT.search(inner)) is not None:
            close = _braced(inner, nested.end())
            if close is None:
                break
            inner = inner[: nested.start()] + inner[nested.end() : close] + inner[close + 1 :]
        out.append(latex[pos:start])
        out.append(inner)
        pos = end
    out.append(latex[pos:])
    return "".join(out)


def _span_end(spans: list[tuple[int, int]], position: int) -> int | None:
    """Where the span that holds `position` ends, or None."""
    return next((end for start, end in spans if start <= position < end), None)


def sub_outside_text(
    pattern: re.Pattern[str], repl: str | Callable[[re.Match[str]], str], latex: str
) -> str:
    r"""`pattern.sub(repl, latex)` for the matches that start outside the spans of
    `text_spans`: `\arg` is rewritten, `\text{\arg}` is not. `repl` is a template or a function
    of the match."""
    spans = text_spans(latex)

    def one(match: re.Match[str]) -> str:
        if _span_end(spans, match.start()) is not None:
            return match.group(0)
        return match.expand(repl) if isinstance(repl, str) else repl(match)

    return pattern.sub(one, latex)


def mark_names(latex: str) -> tuple[str, list[str]]:
    r"""`latex` with each `\operatorname` argument that spells a name replaced by a placeholder
    the tokenizer takes, and the names in order. Other arguments become `\mathrm{...}`; an
    empty one is left as written, so the converter leaves an empty token and the check says so
    (`\operatorname*{}_x f` is not a script on nothing). Text arguments, `\verb` and comments
    are left as they are."""
    names: list[str] = []

    def walk(text: str) -> str:
        parts: list[str] = []
        spans = text_spans(text)
        pos = cursor = 0
        while (match := _SCAN.search(text, cursor)) is not None:
            inside = _span_end(spans, match.start())
            if inside is not None:
                cursor = inside  # the library reads this as text: not read here
                continue
            if match.group("name") is None:
                cursor = match.end()  # an escape, a text command's `{` or another command
                continue
            end = _braced(text, match.end())
            if end is None:
                break
            cursor = end + 1
            argument = text[match.end() : end]
            parts.append(text[pos : match.start()])
            pos = cursor
            name = name_of(argument)
            if name is not None:
                command = match.group("name")
                star = "*" if "*" in command or "withlimits" in command else ""
                parts.append(f"\\operatorname{star}{{{_PREFIX}{_letters(len(names))}}}")
                names.append(name)
            elif argument.strip():
                parts.append(f"{{\\mathrm{{{walk(argument)}}}}}")
            else:
                parts.append(text[match.start() : cursor])
        parts.append(text[pos:])
        return "".join(parts)

    return walk(latex), names


def plain_names(latex: str) -> tuple[str, list[str]]:
    r"""`latex` with each `\operatorname` argument that spells a name written `\operatorname{name}`
    (no star, no spacing commands, no fonts), and the names in order: the reading's own idea of
    a name, for a scorer that compares two LaTeX sources. Other arguments are written as
    `mark_names` writes them. A source that holds the placeholder prefix is one the product
    refuses (`NamesLostError`): no name is read in it and it is returned as it is, so nothing
    that looks like a placeholder is ever rewritten, and nothing raises."""
    if _PREFIX in latex:
        return latex, []
    marked, names = mark_names(latex)
    plain = _MARKED.sub(lambda m: "\\operatorname{" + names[_index(m.group(1))] + "}", marked)
    return plain, names


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def restore_names(root: ET.Element, names: list[str]) -> None:
    """Put the names back into the placeholder tokens of a converted tree, in place. Raises
    `NamesLostError` unless each name came back once into an `mo` and no placeholder is left."""
    if not names:
        _no_placeholder_left(root)
        return
    seen: list[int] = []
    for elem in root.iter():
        match = _PLACEHOLDER.fullmatch(elem.text or "")
        if match is None or _local(str(elem.tag)) != "mo" or len(elem):
            continue
        index = _index(match.group(1))
        if index < len(names):
            seen.append(index)
            elem.text = names[index]
    if sorted(seen) != list(range(len(names))):
        raise NamesLostError("a marked name was not written back")
    _no_placeholder_left(root)


def _no_placeholder_left(root: ET.Element) -> None:
    for elem in root.iter():
        if _PREFIX in (elem.text or "") + (elem.tail or "") + "".join(elem.attrib.values()):
            raise NamesLostError("a placeholder is left in the output")

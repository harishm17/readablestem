r"""A cheap look at TeX source for what it should not contain.

This is **defence in depth and a kindness, not the guarantee**. TeX can rebuild any command
from characters (`\catcode`, `\csname`, `\expandafter`), so no scan of the text can prove a
file harmless; what stops a document from reading a file, running a program or reaching the
network is the sandbox (`core/sandbox.py`) it runs in, and the tests in
`tests/test_source_escapes.py` run hostile files through the sandbox with this scan switched
off. What the scan does is refuse the plain forms early, with a plain answer, before a job is
queued: a shell escape (`\write18` and its spellings), `\openout`, a pipe in `\input`, Lua
(`\directlua`), and a file argument that is absolute, goes up (`..`), names a home folder or is
a URL.

It reads the text with comments removed (a `%` that is not escaped, to the end of the line) and
returns a content-free code: the caller never shows or logs the matching text.
"""

from __future__ import annotations

import re
from array import array
from bisect import bisect_left
from collections.abc import Callable, Iterator
from pathlib import PurePosixPath

# Commands whose argument is a file name. `\input file` and `\input{file}` are both read.
_FILE_COMMANDS = (
    "input", "include", "includegraphics", "includepdf", "InputIfFileExists", "usepackage",
    "RequirePackage", "documentclass", "LoadClass", "bibliography", "addbibresource",
    "lstinputlisting", "verbatiminput", "import", "subimport", "includeonly", "openin",
    "read", "csvreader", "pgfplotstableread", "pgfplotsinvokeforeach",
)  # fmt: skip
_COMMAND = "|".join(_FILE_COMMANDS)
_FILE_COMMAND = re.compile(rf"\\(?P<cmd>{_COMMAND})(?![A-Za-z])\s*+")
_ARGUMENT = re.compile(r"\{(?P<braced>[^{}]*)\}|(?P<bare>[^\s{}\\]+)")
_INK = re.compile(r"\S")
# Commands that name a bibliography database. An absolute path there is a path on the author's
# machine (the usual case) and is no reason to refuse the upload: inside the sandbox it names
# nothing. It is not true that LaTeXML never opens the database: when the upload has no
# compiled `.bbl`, `latexmlpost` looks the name up, and an absolute path that exists in the
# sandbox (a `.bib` of the TeX system tree, the only files there besides the upload) is read
# into the page. The sandbox bounds that, not this scan; bibunits' `\putbib[...]` was never
# scanned and reaches the same files. `..`, `~`, `|` and URLs are still refused.
_BIBLIOGRAPHY = frozenset({"bibliography", "addbibresource"})
# A class or package file of the upload. A journal's own `.cls` that came with the paper holds
# `\immediate\openout` and `\input{\csname...}` as TeX Live's copy does, and the document is
# read with LaTeXML's binding of that class, not with the file. One that fails the scan is
# therefore left out of the project (`left_out`) instead of refusing the upload, unless a file
# names it with its suffix in an input command. It cannot stay in the project unscanned:
# LaTeXML does read such a file when a binding loads the raw file of its own name (88 of the
# bindings of 0.8.8 do, `algorithm` and `revtex4-1` among them: with the TeX tree hidden they
# find nothing, with a file of that name in the project they find it), when the document needs a
# file LaTeXML has no binding for (`bindings/rstem-own-files.sty.ltxml`), and when it loads the
# `latexml` package with `rawstyles` or `rawclasses`.
_STYLE_FILES = (".cls", ".clo", ".sty", ".bst")
_INPUT = re.compile(r"\\(?:input|include|InputIfFileExists)(?![A-Za-z])\s*+\{?+\s*+([^\s{}]+)")
_FORBIDDEN = re.compile(
    r"\\write\s*+\{?+\s*+-?18(?![A-Za-z])"  # \write18, \write 18, \write{18}
    r"|\\immediate\s*\\write\s*+\{?+\s*+-?18(?![A-Za-z])"
    r"|\\openout(?![A-Za-z])"
    r"|\\input\s*+\{?+\s*+\|"  # \input{|cmd}
    r"|\\directlua(?![A-Za-z])|\\luaexec(?![A-Za-z])|\\luadirect(?![A-Za-z])"
    r"|\\ShellEscape(?![A-Za-z])|\\pdfshellescape(?![A-Za-z])|\\shellescape(?![A-Za-z])"
)
_USEPACKAGE = re.compile(r"\\usepackage(?=[\[{])")
_SHELL_PACKAGE = re.compile(
    r"(?<![A-Za-z])(?:shellesc|minted|pythontex|sagetex|gnuplottex)(?![A-Za-z])"
)
_COMMENT = re.compile(r"(?<!\\)%.*")
_URL = re.compile(r"^[A-Za-z][A-Za-z0-9+.-]*:")


class Marks:
    """The places of one character in a text, to say from anywhere where the next one stands."""

    def __init__(self, text: str, mark: str) -> None:
        self._places = array("q", (m.start() for m in re.finditer(re.escape(mark), text)))

    def after(self, at: int) -> int:
        """The first place from `at` on, or -1."""
        i = bisect_left(self._places, at)
        return self._places[i] if i < len(self._places) else -1


def once[T](read: Callable[[str, int], T], text: str) -> Callable[[int], T]:
    """`read` of `text` at a place, kept for as long as the same place is asked for."""
    kept: list[tuple[int, T]] = []

    def at_place(at: int) -> T:
        if not kept or kept[0][0] != at:
            kept[:] = [(at, read(text, at))]
        return kept[0][1]

    return at_place


def after_spaces(text: str, at: int) -> int:
    """The first place from `at` on that is no space (the end of the text when all are)."""
    found = _INK.search(text, at)
    return found.start() if found else len(text)


def braced(command: re.Pattern[str], text: str) -> Iterator[str]:
    """What stands in braces after each `command` (which takes the blanks after it), with one
    `[option]` before the braces or none."""
    brackets, braces = Marks(text, "]"), Marks(text, "}")
    ink = once(after_spaces, text)
    at = 0
    while found := command.search(text, at):
        at = place = found.end()
        if text.startswith("[", place) and (end := brackets.after(place)) >= 0:
            place = ink(end + 1)
        if text.startswith("{", place) and (end := braces.after(place)) >= 0:
            yield text[place + 1 : end]
            at = end + 1


def _file_arguments(text: str) -> Iterator[tuple[str, str]]:
    """Each command that names a file, with its argument (in braces, or the word after it)
    behind any number of `[options]`."""
    brackets = Marks(text, "]")
    ink, argument_at = once(after_spaces, text), once(_ARGUMENT.match, text)
    at = 0
    while found := _FILE_COMMAND.search(text, at):
        at = place = option = found.end()
        while text.startswith("[", place) and (end := brackets.after(place)) >= 0:
            option, place = place, ink(end + 1)
        # With nothing after the options, the last one is read as the word.
        argument = argument_at(place) or _ARGUMENT.match(text, option)
        if argument is not None:
            yield found["cmd"], argument["braced"] or argument["bare"] or ""
            at = argument.end()


def _loads_shell_package(text: str) -> bool:
    """Does a `\\usepackage` load a package that runs programs?"""
    brackets, braces = Marks(text, "]"), Marks(text, "}")
    read: dict[int, int] = {}  # the end of a list of packages -> where reading it began
    for found in _USEPACKAGE.finditer(text):
        place = found.end()
        if text[place] == "[":
            place = brackets.after(place) + 1
        if not place or not text.startswith("{", place):
            continue
        end = braces.after(place)
        if end >= 0 and place < read.get(end, end):
            read[end] = place
            if _SHELL_PACKAGE.search(text, place + 1, end):
                return True
    return False


def strip_comments(text: str) -> str:
    return _COMMENT.sub("", "\n".join(text.splitlines()))


_DRIVE_PATH = re.compile(r"^[A-Za-z]:[\\/]")


def _bad_path(value: str, *, absolute_ok: bool = False) -> bool:
    for name in value.split(","):
        name = name.strip()
        if not name:
            continue
        if ".." in name.replace("\\", "/").split("/") or "\x00" in name:
            return True
        if absolute_ok and (name.startswith(("/", "\\")) or _DRIVE_PATH.match(name)):
            continue
        if name.startswith(("/", "~", "\\", "|")) or _URL.match(name):
            return True
    return False


def problem(text: str) -> str | None:
    """The code of the first thing wrong in `text` ("shell", "path"), or None."""
    clean = strip_comments(text)
    if _FORBIDDEN.search(clean) or _loads_shell_package(clean):
        return "shell"
    for command, value in _file_arguments(clean):
        if _bad_path(value, absolute_ok=command in _BIBLIOGRAPHY):
            return "path"
    return None


def left_out(texts: dict[str, str]) -> set[str]:
    """The paths of the upload's class and package files that fail `problem` and that no file of
    the upload names with its suffix in `\\input`, `\\include` or `\\InputIfFileExists`. The
    conversion does not put them in the project it gives LaTeXML (`convert._project`), so no
    file LaTeXML can read has failed the scan."""
    named = {
        PurePosixPath(match.group(1)).name
        for text in texts.values()
        for match in _INPUT.finditer(strip_comments(text))
    }
    return {
        path
        for path, text in texts.items()
        if path.lower().endswith(_STYLE_FILES)
        and PurePosixPath(path).name not in named
        and problem(text) is not None
    }


def project_problem(texts: dict[str, str]) -> str | None:
    """`problem` for every text file of an upload (by path) that the conversion gives LaTeXML:
    all but the ones `left_out`."""
    skipped = left_out(texts)
    for path, text in texts.items():
        if path not in skipped and (found := problem(text)) is not None:
            return found
    return None

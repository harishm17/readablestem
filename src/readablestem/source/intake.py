"""What an uploaded `.tex` or `.zip` is, before anything runs: its kind, its main file, the
pages it will count as, and whether it may go to the converter at all.

`inspect` reads the files into memory (text files only, capped), applies the zip limits
(`web.archive_intake`) and the lint (`source.lint`), finds the main file and estimates the
pages. It never starts LaTeXML. The conversion child calls it again on the same bytes: the web
process's answer is not trusted there.

Pages: the quota unit for a source is one page per 3,000 characters of TeX (comments removed,
`.tex` files only) or one per figure (`\\includegraphics`, a `tikzpicture`), whichever is larger,
and at least 1 (docs/web.md, "LaTeX source"). It is an estimate made before the job exists, so
the day's quota can be taken at upload as for a PDF.

Refusals are `SourceRefused(code)` with the codes the upload page words (`web.messages`):
`source_bad_zip`, `source_zip_limits`, `source_unsafe_zip`, `source_unsupported_file`,
`source_unsafe`, `source_no_main`, `source_many_mains`, `source_not_utf8`, `source_beamer`,
`source_unsupported_class`, `source_unsupported_package`, `source_too_many_pages`.

Classes and packages (`check_support`): the main file's literal `\\documentclass` and the
literal `\\usepackage` lines of the `.tex` files are looked up in `source.support.SUPPORT`, and
one on its `refused` list is refused here, before anything is queued or counted. A name built
by a macro, or one on no list, goes on to LaTeXML; the report stops the job if errors follow
(`source.report.stop`).
"""

from __future__ import annotations

import math
import re
import zipfile
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import PurePosixPath

from readablestem.source import lint
from readablestem.source.envelope import EnvelopeError, is_envelope, unwrap, wrap
from readablestem.source.support import SUPPORT
from readablestem.web import archive_intake as arc

CHARS_PER_PAGE = 3000
MAX_TEXT_FILE_BYTES = 4 * 1024 * 1024  # a larger .tex is refused: no paper has one
MAX_TEXT_TOTAL_BYTES = 24 * 1024 * 1024

_ZIP_CODES = {
    "not_zip": "source_bad_zip",
    "bad_zip": "source_bad_zip",
    "encrypted": "source_bad_zip",
    "too_large": "source_zip_limits",
    "too_many_entries": "source_zip_limits",
    "unpacked_too_large": "source_zip_limits",
    "bomb": "source_zip_limits",
    "unsafe_path": "source_unsafe_zip",
    "symlink": "source_unsafe_zip",
    "nested_zip": "source_unsupported_file",
}
_TEX_SUFFIXES = frozenset({".tex", ".ltx", ".sty", ".cls", ".clo", ".def", ".cfg"})
# Of the kinds left out, LaTeX finds only a picture by a name without its extension.
_PICTURES = frozenset(
    {".eps", ".epsi", ".epsf", ".ps", ".mps", ".svg", ".svgz", ".tif", ".tiff", ".bmp", ".webp"}
)
_WORD = re.compile(r'[^\s{}\[\],;=/"]+')
_ARGUMENT = re.compile(r"[{,]([^{},]*)(?=[},])")  # each of `{a,b}`
_DOCUMENTCLASS = re.compile(r"\\documentclass\b\s*+")
_BEGIN_DOCUMENT = re.compile(r"\\begin\s*\{document\}")
_INCLUDE = re.compile(r"\\(?:input|include|subfile|subimport)\b\s*+")
_NAME = re.compile(r"\{?+([^\s{}]+)\}?")
_PACKAGES = re.compile(r"\\(?:usepackage|RequirePackage)\s*+")
_FIGURES = re.compile(r"\\includegraphics\b|\\begin\s*\{tikzpicture\}")
_BIB_KEY = re.compile(r"@\w+\s*+[{(]\s*+([^,\s{}()]++)")
_BRACED = re.compile(r"\{([^{}]*)\}")
PREFERRED_MAINS = ("main", "ms", "paper", "article", "document", "slides", "thesis", "report")


class SourceRefused(ValueError):
    """The source is refused before it is queued; `code` is a category, safe to log. `name`:
    the class or package refused by name (always one of `source.support`'s own names, never
    free text from the source)."""

    def __init__(self, code: str, name: str | None = None) -> None:
        super().__init__(code)
        self.code = code
        self.name = name


@dataclass(frozen=True)
class SourceInfo:
    kind: str  # "tex" or "zip"
    main: str  # path of the main file, POSIX, relative to the project
    pages: int
    files: int


def kind_of(filename: str, data: bytes) -> str | None:
    """ "tex" or "zip" when the name and the first bytes say a LaTeX source; else None (a PDF,
    a Word file, anything else goes the old way). A Word or PowerPoint file is a zip too, so the
    name decides: `.zip` and `.tex` only."""
    lower = filename.lower()
    if lower.endswith(".tex") and not data.startswith(b"%PDF-"):
        return "tex"
    if lower.endswith(".zip") and arc.looks_like_zip(data):
        return "zip"
    return None


def _decode(raw: bytes) -> str:
    """TeX source as text: UTF-8, else Latin-1 (older projects)."""
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        return raw.decode("latin-1")


def read_texts(kind: str, data: bytes) -> dict[str, str]:
    """The `.tex` files of the upload by path (a single `.tex` is `main.tex`), plus the other
    text files the lint should see (`.sty`, `.cls`, `.bib`...). Applies the zip limits, and
    refuses a project whose source reads a file of a kind that is not unpacked (`_reads`)."""
    if kind == "tex":
        if len(data) > MAX_TEXT_FILE_BYTES:
            raise SourceRefused("source_zip_limits")
        return {"main.tex": _decode(data)}
    try:
        archive, chosen, unread = arc.plan(data, arc.DEFAULT_LIMITS)
    except arc.ArchiveRefused as exc:
        raise SourceRefused(_ZIP_CODES.get(exc.code, "source_bad_zip")) from None
    texts: dict[str, str] = {}
    total = 0
    try:
        for info, entry in chosen:
            if arc.suffix_of(entry.path) not in arc.TEXT_SUFFIXES:
                continue
            if info.file_size > MAX_TEXT_FILE_BYTES:
                raise SourceRefused("source_zip_limits")
            with archive.open(info) as handle:
                raw = handle.read(MAX_TEXT_FILE_BYTES + 1)
            if len(raw) > MAX_TEXT_FILE_BYTES:
                raise SourceRefused("source_zip_limits")
            total += len(raw)
            if total > MAX_TEXT_TOTAL_BYTES:
                raise SourceRefused("source_zip_limits")
            texts[entry.path] = _decode(raw)
    except (
        OSError,
        EOFError,
        RuntimeError,
        NotImplementedError,
        ValueError,
        zipfile.BadZipFile,
    ) as exc:  # a member that does not read: a bad CRC, a bad stream
        if isinstance(exc, SourceRefused):
            raise
        raise SourceRefused("source_bad_zip") from None
    finally:
        archive.close()
    if unread and _reads(texts, unread, {_stem(entry.path) for _, entry in chosen}):
        raise SourceRefused("source_unsupported_file")
    return texts


def _stem(path: str) -> str:
    return PurePosixPath(path.lower()).stem


def _reads(texts: dict[str, str], unread: list[str], stems: set[str]) -> bool:
    """Whether the TeX files name one of the `unread` files: by its whole name, or a picture in
    braces without its extension when no unpacked file has that name (`stems`). A name built by a
    macro (`{code/#1.py}`) counts for every file of its kind. Without this a listing or a picture
    could be missing from the page with nothing said."""
    names = {PurePosixPath(path.lower()).name for path in unread}
    whole = {name for name in names if arc.suffix_of(name)}  # "license" is a word as well
    pictures = {_stem(path) for path in unread if arc.suffix_of(path) in _PICTURES}
    in_braces = names | (pictures - stems)
    kinds = {arc.suffix_of(name) for name in whole}
    for path, text in texts.items():  # nothing is collected: the text can be long
        if arc.suffix_of(path) not in _TEX_SUFFIXES:
            continue
        clean = lint.strip_comments(text).lower()
        if any(word[0] in whole for word in _WORD.finditer(clean)):
            return True
        for argument in _ARGUMENT.finditer(clean):
            name = argument[1].rsplit("/", 1)[-1].strip()
            built = "\\" in name or "#" in name
            if name in in_braces or (built and name[name.rfind(".") :] in kinds):
                return True
    return False


def _is_candidate(text: str) -> bool:
    clean = lint.strip_comments(text)
    named = next(lint.braced(_DOCUMENTCLASS, clean), None) is not None
    return named and _BEGIN_DOCUMENT.search(clean) is not None


def _included(text: str) -> Iterator[str]:
    """The files a text reads in: the argument of `\\input` and its kind, or the second one where
    the first is a folder (`\\subimport{folder}{file}`)."""
    braces = lint.Marks(text, "}")
    ink = lint.once(lint.after_spaces, text)
    at = 0
    while found := _INCLUDE.search(text, at):
        at = found.end()
        name = None
        if text.startswith("{", at) and (end := braces.after(at)) >= 0:
            name = _NAME.match(text, ink(end + 1))
        name = name or _NAME.match(text, at)
        if name is not None:
            yield name.group(1)
            at = name.end()


def find_main(texts: dict[str, str], hint: str | None = None) -> str:
    """The main file's path. A `hint` (the person's choice) must name a candidate. Otherwise:
    the candidates (a `\\documentclass` and a `\\begin{document}`) that no other file includes;
    one is the answer; several are narrowed by the shallowest folder and a usual name
    (`main`, `paper`, ...); still several is `source_many_mains`."""
    tex = {p: t for p, t in texts.items() if p.lower().endswith((".tex", ".ltx"))}
    candidates = [p for p, t in tex.items() if _is_candidate(t)]
    if hint:
        wanted = hint.strip().replace("\\", "/").lstrip("./")
        if wanted not in candidates:
            raise SourceRefused("source_no_main")
        return wanted
    if not candidates:
        raise SourceRefused("source_no_main")
    included: set[str] = set()
    for text in tex.values():
        for name in _included(lint.strip_comments(text)):
            name = name.replace("\\", "/")
            included.update((name, f"{name}.tex"))
    # A file is included under its whole path or the end of it after any folder.
    roots = [
        p
        for p in candidates
        if included.isdisjoint([p, *(p[i + 1 :] for i, c in enumerate(p) if c == "/")])
    ] or candidates
    if len(roots) == 1:
        return roots[0]
    shallow = min(p.count("/") for p in roots)
    roots = [p for p in roots if p.count("/") == shallow]
    if len(roots) == 1:
        return roots[0]
    named = [p for p in roots if p.rsplit("/", 1)[-1].rsplit(".", 1)[0].lower() in PREFERRED_MAINS]
    if len(named) == 1:
        return named[0]
    raise SourceRefused("source_many_mains")


def estimate_pages(texts: dict[str, str]) -> int:
    """The pages a source counts as (module docstring)."""
    chars = 0
    figures = 0
    for path, text in texts.items():
        if not path.lower().endswith((".tex", ".ltx")):
            continue
        clean = lint.strip_comments(text)
        chars += len(clean)
        figures += len(_FIGURES.findall(clean))
    return max(1, math.ceil(chars / CHARS_PER_PAGE), figures)


def inspect(
    filename: str,
    data: bytes,
    *,
    main: str | None = None,
    max_pages: int | None = None,
) -> SourceInfo:
    """Check an upload that `kind_of` called a source. Raises `SourceRefused`: a Beamer
    deck always is ("upload the PDF")."""
    kind = kind_of(filename, data)
    if kind is None:
        raise SourceRefused("source_bad_zip")
    if kind == "tex" and (not data or b"\x00" in data[:4096]):
        raise SourceRefused("source_no_main")
    texts = read_texts(kind, data)
    if lint.project_problem(texts) is not None:
        raise SourceRefused("source_unsafe")
    chosen = find_main(texts, main)
    check_support(texts, chosen)
    if _is_beamer(texts[chosen]):
        raise SourceRefused("source_beamer")
    pages = estimate_pages(texts)
    if max_pages is not None and pages > max_pages:
        raise SourceRefused("source_too_many_pages")
    return SourceInfo(kind=kind, main=chosen, pages=pages, files=len(texts))


def document_class(text: str) -> str | None:
    """The class a main file names in its first `\\documentclass`, as written (a name built by
    a macro comes back as the macro), or None."""
    name = next(lint.braced(_DOCUMENTCLASS, lint.strip_comments(text)), None)
    return None if name is None else name.strip()


def loaded_packages(texts: dict[str, str]) -> list[str]:
    """The packages the `.tex` files load by a literal `\\usepackage` or `\\RequirePackage`, in
    order, comments removed. LaTeXML reads a `.sty` of the upload only when the document needs
    it (`bindings/rstem-own-files.sty.ltxml`) and names what one loads itself, so it does not
    count."""
    found: dict[str, None] = {}
    for path, text in texts.items():
        if not path.lower().endswith((".tex", ".ltx")):
            continue
        for names in lint.braced(_PACKAGES, lint.strip_comments(text)):
            found.update(dict.fromkeys(p.strip() for p in names.split(",") if p.strip()))
    return list(found)


def replaced_databases(texts: dict[str, str], main: str) -> list[str]:
    """The `.bib` files LaTeXML must not read, because the author's own BibTeX has made the
    reference list from them: `main`'s compiled `.bbl` came with the project and holds every
    entry of the databases that a `.tex` file cites. LaTeXML 0.8.8 reads a `.bbl` only when a
    `.bib` is missing; else it makes a list of its own, in an order and with labels that are
    not the ones the PDF prints, so "[7]" named another work on the page than in class. When
    the `.bbl` is older than the text (a cited entry is not in it), nothing is replaced; nor
    when each part has its own list (chapterbib, bibunits' `\\putbib`), which LaTeXML makes only
    from the `.bib`. Keys are compared in lower case, as BibTeX and LaTeXML do."""
    compiled = lint.strip_comments(texts.get(str(PurePosixPath(main).with_suffix(".bbl")), ""))
    if "\\bibitem" not in compiled or "chapterbib" in loaded_packages(texts):
        return []
    databases = [path for path in texts if path.lower().endswith(".bib")]
    entries = {key.lower() for path in databases for key in _BIB_KEY.findall(texts[path])}
    unlisted = entries - {key.strip().lower() for key in _BRACED.findall(compiled)}
    for path, text in texts.items():
        if path.lower().endswith((".tex", ".ltx")):
            clean = lint.strip_comments(text)
            words = _ARGUMENT.finditer(clean)
            if "\\putbib" in clean or any(w[1].strip().lower() in unlisted for w in words):
                return []
    return databases


def check_support(texts: dict[str, str], main: str) -> None:
    """Refuse a source whose class, or a package it loads, is on `SUPPORT`'s `refused` list
    (`source_unsupported_class`, `source_unsupported_package`). Names are compared in lower
    case: a class written `Exam` falls back to the same guess as `exam`."""
    name = document_class(texts[main])
    if name and name.lower() in SUPPORT.classes.refused:
        raise SourceRefused("source_unsupported_class", name.lower())
    for package in loaded_packages(texts):
        if package.lower() in SUPPORT.packages.refused:
            raise SourceRefused("source_unsupported_package", package.lower())


def _is_beamer(text: str) -> bool:
    name = document_class(text)
    return bool(name and name.lower() == "beamer")


__all__ = [
    "EnvelopeError",
    "SourceInfo",
    "SourceRefused",
    "check_support",
    "document_class",
    "inspect",
    "is_envelope",
    "kind_of",
    "loaded_packages",
    "replaced_databases",
    "unwrap",
    "wrap",
]

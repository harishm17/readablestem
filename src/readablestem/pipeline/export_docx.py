"""The finished document as a Word (.docx) file, with native equations.

Like the Canvas export and the EPUB, this reads the finished HTML (the file the pipeline
wrote, docs/output.md) and nothing from the pipeline's steps. Pandoc does the conversion
(`pandoc -f html -t docx`): it reads MathML and writes Office Math (OMML), so an equation is
an editable Word equation that a screen reader with Word can navigate, not a picture. Pandoc
is an external program (GPL-2.0-or-later; run as a separate process, not linked), installed
in the image from the distribution (Dockerfile, THIRD_PARTY_NOTICES.md). Without it the
export is unavailable (`available()` is false) and the web app does not offer the button.

What this module does around pandoc:

- **Before.** The same sanitiser as the EPUB (`export_epub._sanitise`): scripts, frames,
  forms, remote pictures and `javascript:` links go, so pandoc is only given a document that
  names nothing outside itself and cannot fetch anything (it has no sandbox mode on the
  distribution build, which reads its default styles from disk). A long description
  (`<details>`) becomes its heading line in bold and its paragraphs, in place after the
  figure. `<main>` is unwrapped: when a page has one, pandoc reads only what is inside it,
  which would leave out the Contents and a draft's banner (the student note "About this
  version" is inside `<main>`, so every output made from the page has it). A WebP picture
  becomes a PNG (Word cannot show WebP). A picture is given to pandoc as a file in the child's
  private folder, not as a `data:` address: pandoc holds an address as a list of characters,
  about 200 times its size, so a scanned 100-page document (a picture a page) ran the child out
  of its heap. A PNG or a JPEG is given with its size and nothing drawn (`_stand_in`), and an
  equation as the number of its formula (`_number_formulas`): both take pandoc long. The
  language and the title are set explicitly.
- **In pandoc.** It runs twice at the same time: for the page, and for a file that holds each
  different formula once (`_formulas`). One Lua filter (`data/export_docx.lua`, passed with
  `--lua-filter`) takes out the page-break markers (a Word document has its own pages) and the
  skip link, and writes a figure with no picture as paragraphs.
- **The child.** Each run is a separate process in its own session with a minimal environment
  (`core.childenv`: no keys, no database URL), a private temporary directory, CPU, file-size
  and heap limits, and a time limit (60 s); killed with its group when it overruns. A
  failure raises `DocxExportError` with a category code and nothing from the document.
- **After.** The package is checked and fixed in `word/document.xml`, whatever the pandoc
  version: the formulas and the pictures are put in their places, every picture's alternative
  text is written where Word reads it (pandoc puts the picture's address in the inner `descr`,
  which would be read aloud), a table's header row
  is marked to repeat and to be read as a header (`w:tblHeader`), a list that keeps its
  printed markers ("(A)", "3)") is a Word list that writes no number of its own
  (`_unnumber`, in `word/numbering.xml`), and the title paragraph is dropped when the first
  heading says the same thing. Headings are Word's Heading 1 to 6 styles, lists are Word
  lists, links are hyperlinks, and the document language is set.

Equations are counted: the file must hold as many `m:oMath` as the HTML had `<math>`, less the
ones the file says it could not write. One equation pandoc cannot write as an Office equation
(a MathML shape its TeX step refuses leaves raw TeX in the text, or nothing) does not fail the
file: it is missing from the formulas that come back, and the page is written once more with, in
its place, the equation's reading and the words "This equation could not be written as a Word
equation; it is complete on the web page" in the "Not Converted" style (`DocxExport.not_word`
lists their element ids; the failure is said in the file, never hidden). If the count still does
not add up (an equation lost with nothing said), or such an equation's reading is too long to
write (`_READING_MAX`: the file would hold the sentence and nothing of the equation), the export
fails (`DocxExportError("equations")`) rather than hand over a file that lacks an equation; the
HTML and EPUB stay available.

What is not carried: scripts and styles (the Word styles are pandoc's), inline SVG,
remote pictures, and the colours of the flagged boxes (the words of a flag
and an image's alt text are kept).
"""

from __future__ import annotations

import base64
import contextlib
import copy
import io
import os
import re
import secrets
import shutil
import signal
import subprocess
import tempfile
import zipfile
import zlib
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from html import escape, unescape
from pathlib import Path
from xml.etree import ElementTree as ET  # only serialises what defusedxml parsed

from defusedxml import ElementTree as SafeET

from readablestem.core.childenv import child_env
from readablestem.core.images import open_within_budget
from readablestem.pipeline import assemble, output_chars
from readablestem.pipeline.export_canvas import _DATA_URI, _find, _Node, _parse, _write
from readablestem.pipeline.export_epub import _HEADING, _LANGUAGE, _sanitise, _text

DOCX_MEDIA_TYPE = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
FILTER = Path(__file__).parent / "data" / "export_docx.lua"  # pandoc's text changes (below)
TIMEOUT_S = 60.0
CPU_SECONDS = 90
MAX_DOCX_BYTES = 300 * 1024 * 1024
HEAP_LIMIT = "2g"
OPEN_FILES = 256

W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
M = "http://schemas.openxmlformats.org/officeDocument/2006/math"
WP = "http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing"
PIC = "http://schemas.openxmlformats.org/drawingml/2006/picture"
A = "http://schemas.openxmlformats.org/drawingml/2006/main"
ADEC = "http://schemas.microsoft.com/office/drawing/2017/decorative"
_DECORATIVE_URI = "{C183D7F6-B498-43B3-948B-1728B52AA6E4}"  # Word's own id for the extension
_NAMESPACES = {
    "w": W,
    "m": M,
    "wp": WP,
    "pic": PIC,
    "r": "http://schemas.openxmlformats.org/officeDocument/2006/relationships",
    "a": A,
    "adec": ADEC,
    "o": "urn:schemas-microsoft-com:office:office",
    "v": "urn:schemas-microsoft-com:vml",
    "w10": "urn:schemas-microsoft-com:office:word",
}
for _prefix, _uri in _NAMESPACES.items():
    ET.register_namespace(_prefix, _uri)


# Parts of the Word file that hold no document text, left out of the character rule: the
# list styles draw their bullets with Symbol and Wingdings glyphs at private-use code points
# (U+F0B7, U+F0A7), as Word itself does; Word shows them as list markers, not as text.
_STYLE_PARTS = frozenset({"word/numbering.xml"})
PAGE_STYLE = "Page Marker"  # the Word style of a page's number
# The parts that hold text, and so links.
_LINK_PARTS = ("word/document.xml", "word/footnotes.xml")


class DocxExportError(ValueError):
    """The document cannot be written as a Word file. `code` is a short category (no
    document text): `unavailable`, `failed`, `timeout`, `equations`, `invalid`,
    `unreadable_character` (the built file holds a character that is not text,
    `output_chars`: the page never holds one, so it is the export's own)."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


@dataclass
class DocxExport:
    title: str
    lang: str
    data: bytes
    equations: int  # `<math>` in the HTML, and `m:oMath` in the file
    headings: int
    images: int  # pictures with alt text written
    not_word: list[str]  # element ids of equations written as words, not as a Word equation
    tables: int
    header_rows: int  # tables whose first row is marked as a header
    links_unlinked: int = 0  # in-page links with no target in the file, written as their words


# --------------------------------------------------------------------------- pandoc


def available() -> bool:
    return shutil.which("pandoc") is not None


def _limits() -> None:  # pragma: no cover - runs in the forked child, before exec
    import resource

    # No address-space limit: the Haskell runtime reserves a large range it never touches;
    # the heap is capped with `+RTS -M` instead.
    resource.setrlimit(resource.RLIMIT_CPU, (CPU_SECONDS, CPU_SECONDS))
    resource.setrlimit(resource.RLIMIT_FSIZE, (MAX_DOCX_BYTES, MAX_DOCX_BYTES))
    resource.setrlimit(resource.RLIMIT_NOFILE, (OPEN_FILES, OPEN_FILES))
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    try:  # if the web process dies, so does pandoc (Linux)
        import ctypes

        ctypes.CDLL(None).prctl(1, signal.SIGKILL)  # PR_SET_PDEATHSIG
    except (OSError, AttributeError):
        pass


def _run_pandoc(html: str, lang: str, pandoc: str, pictures: dict[str, bytes]) -> bytes:
    """The Word file pandoc makes (its warnings quote the document, so they are not kept).
    `pictures` are written into the child's private folder under the names the page's `<img>`s
    carry."""
    work = Path(tempfile.mkdtemp(prefix="readablestem-docx-"))
    try:
        work.chmod(0o700)
        for name, raw in pictures.items():
            (work / name).write_bytes(raw)
        out = work / "out.docx"
        command = [
            pandoc,
            "+RTS",
            f"-M{HEAP_LIMIT}",
            "-RTS",
            "-f",
            "html",
            "-t",
            "docx",
            "--lua-filter",
            str(FILTER),
            "-M",
            f"lang={lang}",
            "-o",
            str(out),
        ]
        env = child_env() | {"HOME": str(work), "TMPDIR": str(work)}
        try:
            process = subprocess.Popen(
                command,
                env=env,
                cwd=work,
                stdin=subprocess.PIPE,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
                preexec_fn=_limits,
            )
        except OSError:
            raise DocxExportError("unavailable") from None
        try:
            try:
                process.communicate(html.encode("utf-8"), timeout=TIMEOUT_S)
            except subprocess.TimeoutExpired:
                raise DocxExportError("timeout") from None
        finally:
            with contextlib.suppress(OSError):
                os.killpg(process.pid, signal.SIGKILL)
            with contextlib.suppress(subprocess.TimeoutExpired):
                process.wait(timeout=5)
        if process.returncode != 0 or not out.is_file():
            raise DocxExportError("failed")
        return out.read_bytes()
    except OSError:
        raise DocxExportError("failed") from None
    finally:
        shutil.rmtree(work, ignore_errors=True)


# --------------------------------------------------------------------------- before


def _webp_to_png(root: _Node) -> None:
    """Word cannot show WebP: such a picture is written as a PNG."""
    for img in (n for n in root.walk() if n.tag == "img"):
        match = _DATA_URI.match(img.attrs.get("src", ""))
        if not match or match.group("type").lower() != "image/webp":
            continue
        try:
            raw = base64.b64decode(re.sub(r"\s+", "", match.group("data")), validate=True)
            with open_within_budget(raw) as picture:
                buffer = io.BytesIO()
                picture.convert("RGBA").save(buffer, "PNG")
        except (ValueError, OSError):
            raise DocxExportError("invalid") from None
        img.attrs["src"] = "data:image/png;base64," + base64.b64encode(buffer.getvalue()).decode()


_PICTURE_FILES = {
    "image/jpeg": "jpg",
    "image/png": "png",
    "image/gif": "gif",
    "image/bmp": "bmp",
    "image/tiff": "tif",
}


def _pictures_to_files(root: _Node) -> dict[str, bytes]:
    """The pictures of the page, taken out of their addresses: each `<img>` with a data
    address of a type pandoc reads from a file is given a file name instead, and the bytes
    are returned under it. Pandoc holds a data address as a list of characters, about 200 times
    its size: a scanned 100-page document (one 290 KB picture a page) needed more than the
    child's 2 GB heap and failed after 48 s, and as files it takes 0.1 GB. Pictures that are the
    same are one file."""
    files: dict[str, bytes] = {}
    names: dict[str, str] = {}
    for img in (n for n in root.walk() if n.tag == "img"):
        src = img.attrs.get("src", "")
        match = _DATA_URI.match(src)
        extension = _PICTURE_FILES.get(match.group("type").lower()) if match else None
        if match is None or extension is None:
            continue
        if src not in names:
            try:
                raw = base64.b64decode("".join(match.group("data").split()), validate=True)
            except ValueError:
                continue  # left as it is: pandoc says what it makes of it
            names[src] = f"picture-{len(files) + 1}.{extension}"
            files[names[src]] = raw
        img.attrs["src"] = names[src]
    return files


# The depth and the kind of colour (grey, colour, each with transparency) of the PNGs that pandoc
# reads with nothing drawn. It fails on one with a palette or a smaller depth.
_EMPTY_PNGS = (b"\x08\x00", b"\x08\x02", b"\x08\x04", b"\x08\x06")


def _stand_in(name: str, raw: bytes) -> bytes:
    """What pandoc is given for a PNG or a JPEG: the picture with its size and resolution and
    nothing drawn, and a name of its own in it, by which `_rebuild` puts the picture in its place.
    Pandoc would draw the whole picture to learn its size, and pack it again, slowly."""

    def chunk(kind: bytes, data: bytes) -> bytes:
        check = zlib.crc32(kind + data).to_bytes(4)
        return len(data).to_bytes(4) + kind + data + check

    if raw.startswith(b"\x89PNG\r\n\x1a\n") and raw[24:26] in _EMPTY_PNGS:
        at = 8
        while raw[at + 4 : at + 8] not in (b"IDAT", b""):  # (a chunk: length, kind, data, check)
            at += 12 + int.from_bytes(raw[at : at + 4])
        if raw[at + 4 : at + 8]:
            said = chunk(b"tEXt", b"name\0" + name.encode())
            return raw[:at] + said + chunk(b"IDAT", zlib.compress(b"")) + chunk(b"IEND", b"")
    elif raw.startswith(b"\xff\xd8"):
        at = 2
        while raw[at : at + 1] == b"\xff" and raw[at + 1 : at + 2] not in (b"\xda", b""):
            at += 2 + int.from_bytes(raw[at + 2 : at + 4])  # (a segment: mark, length, data)
        if raw[at : at + 2] == b"\xff\xda":
            return raw[:at] + b"\xff\xd9" + name.encode()
    return raw


def _replace(node: _Node, replacement: list[_Node | str]) -> None:
    assert node.parent is not None
    siblings = node.parent.children
    at = siblings.index(node)
    siblings[at : at + 1] = replacement
    for child in replacement:
        if isinstance(child, _Node):
            child.parent = node.parent
    node.parent = None


def _lines_of(pre: _Node) -> _Node:
    """A code block that holds an equation (an algorithm's step), as a paragraph: pandoc reads
    a code block as plain text and would write the equation as its characters. Its lines are
    separated by line breaks and its indentation is no-break spaces."""
    paragraph = _Node("p", {k: v for k, v in pre.attrs.items() if k == "id"})
    start = True  # nothing but indentation on this line so far

    def add(children: list[_Node | str]) -> None:
        nonlocal start
        for child in children:
            if isinstance(child, _Node) and child.tag == "code":
                add(child.children)
            elif isinstance(child, _Node):
                child.parent = paragraph
                paragraph.children.append(child)
                start = False
            else:
                for number, line in enumerate(child.split("\n")):
                    if number:
                        br = _Node("br", parent=paragraph)
                        paragraph.children.append(br)
                        start = True
                    body = line.lstrip(" ") if start else line
                    if body:
                        start = False
                    if line:
                        # a line number set apart from its step leaves a run of spaces
                        body = re.sub(" {2,}", lambda run: "\u00a0" * len(run.group()), body)
                        paragraph.children.append("\u00a0" * (len(line) - len(body)) + body)

    add(pre.children)
    return paragraph


def _page_marker(node: _Node) -> None:
    """ "Page 137", the number a class cites, as a short paragraph of its own style. In a list item
    or a table cell it is "[Page 137]" before the first words: a paragraph there would take the
    item's number from them."""
    said = next(
        (n.attrs["aria-label"] for n in node.walk() if "aria-label" in n.attrs), _text(node)
    )
    holder = node.parent
    while holder is not None and holder.tag not in ("li", "dt", "dd", "td", "th"):
        holder = holder.parent
    if holder is None:
        node.attrs["custom-style"] = PAGE_STYLE
        paragraph = _Node("p", {}, [said])
        paragraph.parent = node
        node.children = [paragraph]
        return
    _replace(node, [])
    _first_words(holder).children.insert(0, f"[{said}] ")


def _mark_languages(node: _Node, page: str, here: str) -> None:
    """The words in another language than the page's, each in a span that says so. Pandoc keeps a
    language on a span: on a paragraph, an item or a cell it drops it, so the words would be read
    aloud in the page's voice, and a heading's it gives to all that follows."""
    if node.tag in ("math", "pre", "code"):  # (as text: a span inside would not be kept)
        return
    said = node.attrs.pop("lang", "").strip()
    here = said if _LANGUAGE.match(said) else here
    for at, child in enumerate(node.children):
        if isinstance(child, _Node):
            _mark_languages(child, page, here)
        elif here != page and child.strip():
            span = _Node("span", {"lang": here}, [child])
            span.parent, node.children[at] = node, span


def _prepare(root: _Node) -> None:
    """The changes only the page's own markup can carry (pandoc drops the elements): a long
    description's `<details>` as a bold line and paragraphs, a sidebar's `<aside>` as a div in
    Word's "Sidebar" style, `<main>` unwrapped, and a code
    block that holds an equation as lines of a paragraph (`_lines_of`). Pandoc's
    HTML reader reads only what is inside `<main>` when there is one (3.7.0.2); the Contents
    and a draft's banner stand before it and are in the file. (The note "About this version"
    is inside `<main>`.) A page marker is its words (`_page_marker`). The skip link and a figure
    with no picture are changed on pandoc's side, in `data/export_docx.lua`."""
    for node in list(root.walk()):
        if node.parent is None:
            continue
        if node.tag == "a" and "doc-noteref" in node.attrs.get("role", "").split():
            # The reader would make the mark an empty note (the note stands after it): the
            # filter moves the note's words to the mark (`data/export_docx.lua`).
            del node.attrs["role"]
            node.attrs["data-rsnote"] = "1"
        if "pagebreak" in node.attrs.get("class", "").split():
            _page_marker(node)
        elif node.tag == "aside":
            # Pandoc drops `<aside>` and its label: the paragraphs would read as body text.
            # A div with `custom-style` gives them Word's own style, named "Sidebar".
            node.tag = "div"
            node.attrs = {k: v for k, v in node.attrs.items() if k == "id"}
            node.attrs["custom-style"] = assemble.ASIDE_LABEL
        elif node.tag == "main":
            _replace(node, list(node.children))
        elif node.tag == "pre" and any(n.tag == "math" for n in node.walk()):
            _replace(node, [_lines_of(node)])
        elif node.tag == "summary":
            strong = _Node("strong", {}, list(node.children))
            for child in strong.children:
                if isinstance(child, _Node):
                    child.parent = strong
            paragraph = _Node("p", {}, [strong])
            strong.parent = paragraph
            _replace(node, [paragraph])
        elif node.tag == "details":
            inner: list[_Node | str] = list(node.children)
            if node.attrs.get("id"):  # a link to the description still lands at its start
                inner.insert(0, _Node("span", {"id": node.attrs["id"]}))
            _replace(node, inner)


def _normal(text: str) -> str:
    return " ".join(text.split())


# The longest reading written in place of an equation the file could not hold: a long one
# is left out, since a reading cut short would mislead more than the words alone.
_READING_MAX = 400


# ... and the sentence that says so, in a style of its own.
NOT_WORD = "This equation could not be written as a Word equation; it is complete on the web page."


@dataclass
class _Equation:
    node: _Node  # its `<math>` in the page
    id: str  # the nearest id on or above it, "" when none
    reading: str  # its own characters
    number: str = ""  # of its formula (`_number_formulas`)
    placed: bool = False  # the page holds that number in its place


def _equations(root: _Node, token: str) -> list[_Equation]:
    """Every `<math>` of the page, in order."""
    found: list[_Equation] = []
    for node in [n for n in root.walk() if n.tag == "math"]:
        holder: _Node | None = node
        while holder is not None and not holder.attrs.get("id"):
            holder = holder.parent
        ident = holder.attrs["id"] if holder is not None else ""
        found.append(_Equation(node, ident, _normal(_text(node))))
        _mark_shapes(node, token)
    return found


# Where pandoc makes more of a formula than an equation: a heading's words name its bookmark, and
# code is text only. (A table's caption is its name too: `_name_tables`.)
_ALSO_TEXT = frozenset(["code", *(f"h{n}" for n in range(1, 7))])


def _number_formulas(equations: list[_Equation], token: str) -> dict[str, str]:
    """Each formula that is not like an earlier one, by a number; in the page an equation is the
    number of its formula (but see `_ALSO_TEXT`). Pandoc reads and writes a formula slowly, so each
    is written once, in a file of their own (`_formulas`), while the page is written beside it."""
    numbers: dict[str, str] = {}
    for equation in equations:
        node = equation.node
        node.attrs = {k: v for k, v in node.attrs.items() if k == "display"}
        equation.number = numbers.setdefault(_write(node), f"{token}q{len(numbers)}e")
        holder = node.parent
        while holder is not None and holder.tag not in _ALSO_TEXT:
            holder = holder.parent
        if holder is not None:
            continue
        equation.placed = True
        if node.attrs.get("display") == "block":  # (it stands in a paragraph of its own)
            node.children = [_Node("mtext", {}, [equation.number])]
        else:  # as code: a run of its own, and quicker than a formula
            node.tag, node.attrs = "code", {}
            node.children = [equation.number]
    return {number: formula for formula, number in numbers.items()}


def _formulas(data: bytes) -> dict[str, ET.Element]:
    """The Word equation of each formula, by its number (`_number_formulas`), from the file that
    holds them, each after its number. One that is missing is one pandoc could not write: it left
    raw TeX in the text, or nothing."""
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as source:
            root = SafeET.fromstring(source.read("word/document.xml"))
    except (zipfile.BadZipFile, KeyError, ET.ParseError):
        raise DocxExportError("invalid") from None
    found: dict[str, ET.Element] = {}
    number = ""
    for element in root.iter():
        if element.tag == f"{{{M}}}oMath":
            found[number] = element
        elif element.tag == f"{{{W}}}t":
            number = element.text or ""
    return found


def _table_names(body: _Node) -> dict[str, str]:
    """The names the page gives its tables in words (one whose caption holds a formula,
    `table_html`), by what pandoc is given of their captions, without spaces (a blank's printed
    line too, which `_text` leaves out)."""
    names: dict[str, str] = {}
    for table in body.walk():
        name = _normal(table.attrs.get("aria-label", "")) if table.tag == "table" else ""
        for part in table.children if name else ():
            if isinstance(part, _Node) and part.tag == "caption":
                given = unescape(re.sub(r"<[^>]*>", "", _write(part)))
                names["".join(given.split())] = name
    return names


def _name_tables(root: ET.Element, words: dict[str, str], token: str) -> None:
    """Word reads a table's name from its properties, where pandoc writes the caption as text. A
    caption with a formula is there as the page's name for the table, else with the formula's
    characters. `words` has both (`_table_names`, and the characters by the formula's number)."""
    number = re.compile(rf"\\text\{{({token}q\d+e)\}}|({token}q\d+e)")
    for name in root.iter(f"{{{W}}}tblCaption"):
        said = name.get(f"{{{W}}}val", "")
        named = words.get("".join(said.split()))
        said = named or number.sub(lambda n: words.get(n[1] or n[2], n[0]), said)
        name.set(f"{{{W}}}val", said)


def _in_words(root: ET.Element) -> int:
    """How often the file says that an equation is not one of Word's (in its own style: a page may
    quote the sentence)."""
    said = ""
    for run in root.iter(f"{{{W}}}r"):
        style = run.find(f"{{{W}}}rPr/{{{W}}}rStyle")
        if style is not None and style.get(f"{{{W}}}val") == "NotConverted":
            said += "".join(run.itertext())
    return said.count(NOT_WORD)


def _put_formulas(root: ET.Element, formulas: dict[str, ET.Element], put: Counter[str]) -> int:
    """The formulas in the places that hold their numbers (`_number_formulas`): a run of code in a
    line, an equation where one stands alone. Returns how many equations there are; `put` counts
    each number. (Equations that are alike share their elements.)"""
    for run in root.iter(f"{{{W}}}r"):
        said = run.find(f"{{{W}}}t")
        number = (said.text or "") if said is not None else ""
        formula = formulas.get(number)
        if formula is not None:
            put[number] += 1
            run.tag = f"{{{M}}}oMath"
            run[:] = list(formula)
    equations = list(root.iter(f"{{{M}}}oMath"))
    for equation in equations:
        number = "".join(equation.itertext()).strip()
        formula = formulas.get(number)
        if formula is not None:
            put[number] += 1
            equation[:] = list(formula)
    return len(equations)


# A struck-out term, as Word's bordered box says it: no edge drawn, a line across (in the order
# its schema wants them).
_NO_EDGES = ("hideTop", "hideBot", "hideLeft", "hideRight")
_NO_LINE = re.compile(r"\s*0(\.0*)?([a-z]*|%)\s*")  # the thickness of a fraction's line
_STRIKES = {
    "horizontalstrike": "strikeH",
    "updiagonalstrike": "strikeBLTR",
    "downdiagonalstrike": "strikeTLBR",
}


def _mark_shapes(math: _Node, token: str) -> None:
    """What pandoc loses of a formula, told to it another way. It drops the line through a term
    (`\\cancel`) and draws a line in a fraction that has none (`\\binom{5}{2}` would be 5 divided by
    2): the term, or what stands above, starts with a mark, and `_shape` puts that right in the
    Word file. The version the image has writes scripts before a symbol (a nuclide's numbers) and
    the symbol as nothing: they are scripts on an empty base and on the symbol. Word's matrices
    have no lines, so a line between two columns or rows (an augmented
    matrix, a sum over its total) is a column or a row of line characters. A degree sign would be
    a raised ring on an empty base ("30 raised to the composed with power"): as text it stays."""

    def row(tag: str, children: list[_Node | str]) -> _Node:
        made = _Node(tag, {}, children)
        for child in children:
            if isinstance(child, _Node):
                child.parent = made
        return made

    for node in list(math.walk()):
        kids = [n for n in node.children if isinstance(n, _Node)]
        if node.tag in ("mi", "mo") and "\u00b0" in _text(node):
            node.tag = "mtext"
        elif node.tag == "menclose":
            notation = node.attrs.get("notation", "").split()
            lines = "".join(str(i) for i, name in enumerate(_STRIKES) if name in notation)
            if not lines:
                continue
            mark = f"{token}{'b' if 'box' in notation else 'n'}{lines}"
            node.children = [row("mrow", [_Node("mtext", {}, [mark]), *node.children])]
            node.attrs["notation"] = "box"
        elif node.tag == "mfrac" and _NO_LINE.fullmatch(node.attrs.get("linethickness", "")):
            del node.attrs["linethickness"]  # (some values of it make pandoc add brackets)
            above = row("mrow", [_Node("mtext", {}, [f"{token}f"]), *kids[:1]])
            node.children = [above, *kids[1:]]
        elif node.tag == "mmultiscripts" and kids:
            cut = next((i for i, n in enumerate(kids) if n.tag == "mprescripts"), len(kids))
            parts: list[_Node | str] = []
            for base, scripts in ((_Node("mrow"), kids[cut + 1 :]), (kids[0], kids[1:cut])):
                lower, upper = (
                    [n for n in scripts[k::2] if n.tag != "none" and (n.children or n.attrs)]
                    for k in (0, 1)
                )
                tag = "msubsup" if lower and upper else "msub" if lower else "msup"
                held = [row("mrow", list(group)) for group in (lower, upper) if group]
                parts.append(row(tag, [base, *held]) if held else base)
            node.tag, node.children = "mrow", parts
        elif node.tag == "mtable" and not any(
            {"columnspan", "rowspan"} & {*n.attrs} for n in node.walk()
        ):
            across, down = (
                [i for i, line in enumerate(node.attrs.get(name, "").split(), 1) if line != "none"]
                for name in ("rowlines", "columnlines")
            )
            for cells in kids:
                cells.children = [n for n in cells.children if isinstance(n, _Node)]
                for at in reversed([i for i in down if i < len(cells.children)]):
                    cells.children.insert(at, row("mtd", [_Node("mo", {}, ["|"])]))
            for at in reversed([i for i in across if i < len(kids)]):
                line = [row("mtd", [_Node("mo", {}, ["\u2015"])]) for _ in kids[at].children]
                kids.insert(at, row("mtr", list(line)))
            node.children = list(kids)
        else:
            continue
        for child in node.children:
            if isinstance(child, _Node):
                child.parent = node


def _shape(root: ET.Element, token: str) -> None:
    """What `_mark_shapes` marked, as Word's fractions with no line and struck-out terms. A mark
    that is left stands in a formula that is not what the page has: the export fails."""
    for fraction in root.iter(f"{{{M}}}f"):
        above, kind = fraction.find(f"{{{M}}}num"), fraction.find(f"{{{M}}}fPr/{{{M}}}type")
        first = above.find(f"{{{M}}}r") if above is not None else None
        if above is None or first is None or kind is None:
            continue
        if "".join(first.itertext()).strip() == f"{token}f":
            above.remove(first)
            kind.set(f"{{{M}}}val", "noBar")
    for box in root.iter(f"{{{M}}}borderBox"):
        term = box.find(f"{{{M}}}e")
        first = term.find(f"{{{M}}}r") if term is not None else None
        said = "".join(first.itertext()).strip() if first is not None else ""
        if term is None or first is None or not said.startswith(token):
            continue
        edges, lines = said[len(token)], said[len(token) + 1 :]
        term.remove(first)
        for old in box.findall(f"{{{M}}}borderBoxPr"):
            box.remove(old)
        properties = ET.Element(f"{{{M}}}borderBoxPr")
        drawn = [name for i, name in enumerate(_STRIKES.values()) if str(i) in lines]
        for name in [*(_NO_EDGES if edges == "n" else ()), *drawn]:
            ET.SubElement(properties, f"{{{M}}}{name}").set(f"{{{M}}}val", "1")
        box.insert(0, properties)
    if any(token in (text.text or "") for text in root.iter(f"{{{M}}}t")):
        raise DocxExportError("equations")


# Where pandoc writes an element's id as a Word bookmark in every version we run (3.1.3 in CI,
# 3.1.11.1 in production, 3.7 here; checked by running each with each tag): a heading, `div`,
# `span`, `section`, `table`, `pre`, list item and picture. On any other element it drops the
# id, and a link to it leads nowhere. (A figure's id is a bookmark only from 3.2 on: the filter
# puts the figure in a div that has the id.)
_BOOKMARKED = frozenset(["div", "span", "section", "table", "pre", "li", "img"]) | {
    f"h{n}" for n in range(1, 7)
}
# A link target's id goes on an empty span (which pandoc writes as a bookmark) at the start of
# the element; for these it goes before the element, since a span cannot start inside them.
_INLINE = frozenset(
    ["math", "a", "em", "strong", "i", "b", "code", "sup", "sub", "mark", "small", "u", "s"]
)
# ... and for a list, a row or a table's body, at the start of its first item or cell.
_GROUPS = frozenset(["ul", "ol", "dl", "tr", "tbody", "thead", "tfoot"])
# ... and where the element opens with one of these (an item or a cell of paragraphs), at the
# start of that: a span before a block is an empty paragraph of its own, which in a list
# takes the item's number from the item's words.
_OPENERS = frozenset(["p", "div", "blockquote", "dd", "dt"])


def _opening(node: _Node) -> _Node | None:
    """The element `node`'s content starts with, past blank text; None when it starts with text."""
    for child in node.children:
        if isinstance(child, str):
            if child.strip():
                return None
        else:
            return child
    return None


def _first_words(node: _Node) -> _Node:
    """The element that holds the first words of `node`: itself, or an item, a cell or a paragraph
    it opens with."""
    while True:
        if node.tag in _GROUPS:
            first = next((c for c in node.children if isinstance(c, _Node)), None)
        else:
            first = _opening(node)
            first = first if first is not None and first.tag in _OPENERS else None
        if first is None:
            return node
        node = first


def _land_links(root: _Node) -> None:
    """Every id an in-page link names is on something pandoc keeps (F-514): where it is not
    (a paragraph, a figure, a list, a cell, a row), the id moves to an empty span at the start
    of the element's first words (`_GROUPS`, `_OPENERS`). A link whose target is still missing
    after pandoc is plain text (`_unlink`)."""
    targets = {
        n.attrs["href"][1:]
        for n in root.walk()
        if n.tag == "a" and n.attrs.get("href", "").startswith("#") and len(n.attrs["href"]) > 1
    }
    for node in list(root.walk()):
        ident = node.attrs.get("id")
        if not ident or ident not in targets or node.parent is None:
            continue
        if node.tag in _BOOKMARKED:
            continue
        # A figure with a picture keeps its id for the filter, which wraps the figure in a
        # div with it (a span inside the figure makes pandoc write a one-cell layout table);
        # one without is written as paragraphs by the filter.
        if node.tag == "figure" and any(n.tag == "img" for n in node.walk()):
            continue
        if node.tag == "hr":  # nothing can stand in it
            continue
        del node.attrs["id"]
        mark = _Node("span", {"id": ident})
        inside = _first_words(node)
        if inside.tag in _INLINE:
            assert inside.parent is not None
            siblings = inside.parent.children
            siblings.insert(siblings.index(inside), mark)
            mark.parent = inside.parent
        else:
            inside.children.insert(0, mark)
            mark.parent = inside


def _mark_printed_lists(root: _Node, prefix: str) -> None:
    """Pandoc numbers every `<ol>`, so a list that keeps its printed markers as text would be
    read "1. (A) Nucleus". Each such list gets a bookmark (`prefix` and a count) in the
    printed marker of its first item, which tells `_unnumber` the list's numbering in the Word
    file."""
    lists = [
        n
        for n in root.walk()
        if n.tag == "ol" and assemble.PRINTED_MARKERS_CLASS in n.attrs.get("class", "").split()
    ]
    for count, node in enumerate(lists):
        first = next((c for c in node.children if isinstance(c, _Node) and c.tag == "li"), None)
        shown = next(
            (
                c
                for c in (first.children if first is not None else [])
                if isinstance(c, _Node) and "list-marker" in c.attrs.get("class", "").split()
            ),
            None,
        )
        if shown is not None:
            mark = _Node("span", {"id": f"{prefix}{count}"})
            shown.children.insert(0, mark)
            mark.parent = shown


# --------------------------------------------------------------------------- after


def _printed_lists(root: ET.Element, prefix: str) -> set[str]:
    """The numbering ids (`w:numId`) of the lists `_mark_printed_lists` marked; the marks
    themselves are removed."""
    found: set[str] = set()
    for paragraph in root.iter(f"{{{W}}}p"):
        for mark in paragraph.findall(f"{{{W}}}bookmarkStart"):
            if not mark.get(f"{{{W}}}name", "").startswith(prefix):
                continue
            number = paragraph.find(f"{{{W}}}pPr/{{{W}}}numPr/{{{W}}}numId")
            if number is not None:
                found.add(number.get(f"{{{W}}}val", ""))
            paragraph.remove(mark)
            for end in paragraph.findall(f"{{{W}}}bookmarkEnd"):
                if end.get(f"{{{W}}}id") == mark.get(f"{{{W}}}id"):
                    paragraph.remove(end)
    return found


def _unnumber(xml: bytes, printed: set[str]) -> bytes:
    """Each list in `printed` points at a copy of its numbering whose levels write nothing
    (`none`, and no tab after it): it stays a Word list, indented as before, and Word neither
    shows nor reads a number before the marker the item prints."""
    root = SafeET.fromstring(xml)
    abstracts = {a.get(f"{{{W}}}abstractNumId", ""): a for a in root.findall(f"{{{W}}}abstractNum")}
    if not abstracts:
        return xml
    copies: dict[str, str] = {}
    free = max((int(i) for i in abstracts if i.isdigit()), default=0) + 1
    after = list(root).index(list(abstracts.values())[-1]) + 1
    for num in root.findall(f"{{{W}}}num"):
        ref = num.find(f"{{{W}}}abstractNumId")
        if num.get(f"{{{W}}}numId") not in printed or ref is None:
            continue
        source = ref.get(f"{{{W}}}val", "")
        if source not in abstracts:
            continue
        if source not in copies:
            plain = copy.deepcopy(abstracts[source])
            plain.set(f"{{{W}}}abstractNumId", str(free))
            nsid = plain.find(f"{{{W}}}nsid")
            if nsid is not None:  # (each list definition has its own)
                nsid.set(f"{{{W}}}val", f"{free:08X}"[-8:])
            for level in plain.findall(f"{{{W}}}lvl"):
                for tag, value in (("numFmt", "none"), ("lvlText", ""), ("suff", "nothing")):
                    child = level.find(f"{{{W}}}{tag}")
                    if child is None:
                        child = ET.Element(f"{{{W}}}{tag}")
                        text = level.find(
                            f"{{{W}}}lvlText"
                        )  # (the schema's order: suff, then text)
                        level.insert(len(level) if text is None else list(level).index(text), child)
                    child.set(f"{{{W}}}val", value)
            root.insert(after, plain)
            after += 1
            copies[source] = str(free)
            free += 1
        ref.set(f"{{{W}}}val", copies[source])
    return ET.tostring(root, encoding="UTF-8", xml_declaration=True)


def _unlink(root: ET.Element, bookmarks: set[str]) -> int:
    """A link inside the document to a bookmark the file does not have is its words, not a
    link that leads nowhere; returns how many. (A link is dead when the page's id was on
    something pandoc does not write, or nothing at all, `_land_links`.)"""
    parent_of = {child: parent for parent in root.iter() for child in parent}
    count = 0
    for link in list(root.iter(f"{{{W}}}hyperlink")):
        anchor = link.get(f"{{{W}}}anchor")
        if anchor is None or anchor in bookmarks:
            continue
        parent = parent_of[link]
        at = list(parent).index(link)
        parent.remove(link)
        for offset, run in enumerate(list(link)):
            properties = run.find(f"{{{W}}}rPr")
            style = properties.find(f"{{{W}}}rStyle") if properties is not None else None
            if properties is not None and style is not None:
                if style.get(f"{{{W}}}val") == "Hyperlink":
                    properties.remove(style)
                if len(properties) == 0:
                    run.remove(properties)
            parent.insert(at + offset, run)
        count += 1
    return count


def _mark_decorative(doc_pr: ET.Element) -> None:
    """Mark a picture as decorative the way Word does (`adec:decorative` in the extension list
    of its `docPr`), so Word's checker does not ask for alt text and a screen reader leaves
    it out."""
    doc_pr.set("descr", "")
    extensions = doc_pr.find(f"{{{A}}}extLst")
    if extensions is None:
        extensions = ET.SubElement(doc_pr, f"{{{A}}}extLst")
    extension = ET.SubElement(extensions, f"{{{A}}}ext", {"uri": _DECORATIVE_URI})
    ET.SubElement(extension, f"{{{ADEC}}}decorative", {"val": "1"})


# The text width of the page pandoc writes (Letter, 1-inch margins), the width it gives a table and
# a cell's side margins, in twentieths of a point; and the widths of the characters of its 12-point
# body font (Cambria).
_TEXT_WIDTH = 9360
_TABLE_WIDTH = 7920
_CELL_MARGINS = 216
_WIDE_SCRIPT = re.compile("([\u1100-\u11ff\u2e80-\ua4cf\uac00-\ud7a3\uf900-\ufaff\uff00-\uff60])")


_WIDTHS = {c: 75 for c in "fijltI.,:;'|!()[]/- "} | {c: 210 for c in "mwMW%@"}


def _line_width(text: str) -> int:
    """(A number broken in two is another number, so a digit is taken wider than it is.)"""

    def width(c: str) -> int:
        if c.isdigit():
            return 142
        return _WIDTHS.get(c) or (240 if _WIDE_SCRIPT.match(c) else 150 if c.isupper() else 128)

    return sum(map(width, text))


def _fit_columns(table: ET.Element) -> None:
    """Column widths that fit what the columns hold. Pandoc writes equal ones. LibreOffice keeps
    them, and so does Word for a table pandoc writes as fixed (a cell of several blocks): a word
    or a number wider than its column is broken ("10:0" and "0"). Each column gets its longest
    word (a formula counts as one), and the room that is left goes to the columns with the longest
    text; a table that needs less than pandoc's width keeps that width. Where the words alone are
    wider than the page, the widest columns give way first."""
    grid = table.findall(f"{{{W}}}tblGrid/{{{W}}}gridCol")
    if not grid:
        return
    cells: list[tuple[int, int, int, int]] = []  # first column, columns, longest word, line
    for row in table.findall(f"{{{W}}}tr"):
        at = 0
        for cell in row.findall(f"{{{W}}}tc"):
            span = cell.find(f"{{{W}}}tcPr/{{{W}}}gridSpan")
            across = int(span.get(f"{{{W}}}val", "1")) if span is not None else 1
            word = line = 0
            for paragraph in cell.iter(f"{{{W}}}p"):
                text = ""
                for part in paragraph.iter():
                    if part.tag == f"{{{M}}}t":
                        text += re.sub(r"\s", "_", part.text or "")
                    elif part.tag in (f"{{{W}}}t", f"{{{W}}}br"):
                        text += part.text or " "
                pieces = re.split(r"[ \t\n]+", _WIDE_SCRIPT.sub(r" \1 ", text))
                word = max([word, *map(_line_width, pieces)])
                line = max(line, _line_width(text))
            cells.append((at, across, word + _CELL_MARGINS, line + _CELL_MARGINS))
            at += across
    if not cells:
        return
    indent = table.find(f"{{{W}}}tblPr/{{{W}}}tblInd")  # (a table in a list starts further in)
    inset = int(indent.get(f"{{{W}}}w", "0")) if indent is not None else 0
    text_width = max(_TEXT_WIDTH - inset, _TEXT_WIDTH // 4)
    least, whole = [0.0] * len(grid), [0.0] * len(grid)
    for first, across, word, line in sorted(cells, key=lambda c: c[1]):  # single columns first
        held = range(first, min(first + across, len(grid)))
        for widths, needed in ((least, word), (whole, line)):
            short = needed - sum(widths[i] for i in held)
            for i in held if short > 0 else ():
                widths[i] += short / len(held)
    spare = min(1.1, max(1.0, text_width / sum(least)))  # (for a wider font, where it fits)
    least = [narrow * spare for narrow in least]
    room, left = float(text_width), len(grid)
    for narrow in sorted(least):  # the most a column may take, so that all fit the page
        if narrow * left > room:
            break
        room, left = room - narrow, left - 1
    most = room / left if left else float(text_width)
    least = [min(narrow, most) for narrow in least]
    more = [max(0.0, wide - narrow) for wide, narrow in zip(whole, least, strict=True)]
    share = min(1.0, (text_width - sum(least)) / (sum(more) or 1.0))
    widths = [narrow + share * extra for narrow, extra in zip(least, more, strict=True)]
    spread = max(1.0, min(_TABLE_WIDTH, text_width) / sum(widths))
    for column, width in zip(grid, widths, strict=True):
        column.set(f"{{{W}}}w", str(round(width * spread)))


def _fix_document(root: ET.Element, title: str, bookmarks: set[str]) -> tuple[int, int, int, int]:
    """Alt text on the picture itself, header rows, the duplicate title paragraph, links with no
    target. Returns the counts (pictures with alt text, tables, header rows, links turned into
    words)."""
    pictures = 0
    for inline in root.iter(f"{{{WP}}}inline"):
        doc_pr = inline.find(f"{{{WP}}}docPr")
        descr = (doc_pr.get("descr") if doc_pr is not None else "") or ""
        for name in inline.iter(f"{{{PIC}}}cNvPr"):
            if descr:
                name.set("descr", descr)
            else:  # pandoc wrote the address; never leave that to be read aloud
                name.attrib.pop("descr", None)
        pictures += 1 if descr else 0
        if not descr and doc_pr is not None:  # the page wrote it as a decoration (empty alt)
            _mark_decorative(doc_pr)
    tables = headers = 0
    for table in root.iter(f"{{{W}}}tbl"):
        tables += 1
        look = table.find(f"{{{W}}}tblPr/{{{W}}}tblLook")
        row = table.find(f"{{{W}}}tr")
        if row is None:
            continue
        first_row = look is not None and look.get(f"{{{W}}}firstRow") == "1"
        properties = row.find(f"{{{W}}}trPr")
        marked = properties is not None and properties.find(f"{{{W}}}tblHeader") is not None
        if first_row and not marked:
            if properties is None:
                properties = ET.Element(f"{{{W}}}trPr")
                row.insert(0, properties)
            ET.SubElement(properties, f"{{{W}}}tblHeader").set(f"{{{W}}}val", "on")
            marked = True
        headers += 1 if marked else 0
    body = root.find(f"{{{W}}}body")
    if body is not None:
        _drop_title_paragraph(body, title)
    for table in root.iter(f"{{{W}}}tbl"):
        _fit_columns(table)
    return pictures, tables, headers, _unlink(root, bookmarks)


def _all_scripts(root: ET.Element) -> None:
    """A run's language, said for each of Word's three kinds of script: pandoc says it for the first
    only, and Word reads Tamil or Arabic by `bidi` and Chinese by `eastAsia`."""
    for said in root.iter(f"{{{W}}}lang"):
        for kind in ("eastAsia", "bidi"):
            said.set(f"{{{W}}}{kind}", said.get(f"{{{W}}}val", ""))


def _paragraph_text(paragraph: ET.Element) -> str:
    return _normal("".join(t.text or "" for t in paragraph.iter(f"{{{W}}}t")))


def _style(paragraph: ET.Element) -> str:
    style = paragraph.find(f"{{{W}}}pPr/{{{W}}}pStyle")
    return style.get(f"{{{W}}}val", "") if style is not None else ""


def _drop_title_paragraph(body: ET.Element, title: str) -> None:
    """Pandoc writes the page title as a Title paragraph before the content. When the first
    heading is the same title (`assemble.same_title`: case, spacing, punctuation and a
    section number aside, F-568), the line would read twice, so the Title paragraph goes and
    the heading, the page's one H1 (SW6c), stays; the document's title property
    (`docProps/core.xml`) keeps the title either way."""
    paragraphs = [p for p in body if p.tag == f"{{{W}}}p"]
    if not paragraphs or _style(paragraphs[0]) != "Title":
        return
    first = next((p for p in paragraphs[1:] if _style(p).startswith("Heading")), None)
    if first is not None and assemble.same_title(_paragraph_text(first), title):
        body.remove(paragraphs[0])


def _rebuild(
    data: bytes,
    title: str,
    token: str,
    printed_prefix: str,
    formulas: dict[str, ET.Element],
    numbers: Counter[str],
    words: dict[str, str],
    pictures: dict[bytes, bytes],
) -> tuple[bytes, int, tuple[int, int, int, int, int]]:
    """The finished file, how often it says that an equation is not one of Word's, and the counts
    (equations, pictures with alt text, tables, header rows, links turned into words).
    The file must hold the number of each formula as often as the page does (`numbers`).
    `words` name the tables (`_name_tables`).
    `pictures` are the page's own, by what pandoc was given for them (`_stand_in`)."""
    try:
        source = zipfile.ZipFile(io.BytesIO(data))
        names = source.namelist()
        if "word/document.xml" not in names:
            raise DocxExportError("invalid")
        roots = {n: SafeET.fromstring(source.read(n)) for n in _LINK_PARTS if n in names}
        # A link in the body or in the notes may name a bookmark of the other.
        bookmarks = {
            mark.get(f"{{{W}}}name", "")
            for root in roots.values()
            for mark in root.iter(f"{{{W}}}bookmarkStart")
        }
        printed: set[str] = set()  # the lists that print their own markers
        counts = (0, 0, 0, 0)
        equations = in_words = in_notes = 0
        put: Counter[str] = Counter()
        for name, root in roots.items():
            printed |= _printed_lists(root, printed_prefix)
            _all_scripts(root)
            in_words += _in_words(root)
            equations += _put_formulas(root, formulas, put)
            _shape(root, token)
            _name_tables(root, words, token)
            if name == "word/document.xml":
                counts = _fix_document(root, title, bookmarks)
            else:
                in_notes = _unlink(root, bookmarks)
        if put != numbers:
            raise DocxExportError("equations")
        out = io.BytesIO()
        with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as target:
            for info in source.infolist():
                if info.filename in roots:
                    root = roots[info.filename]
                    content = ET.tostring(root, encoding="UTF-8", xml_declaration=True)
                    if f"{token}q".encode() in content:  # a number left, in a description too
                        raise DocxExportError("equations")
                else:
                    content = source.read(info.filename)
                    content = pictures.get(content, content)
                if info.filename == "word/numbering.xml" and printed:
                    content = _unnumber(content, printed)
                packed = info.filename.endswith((".png", ".jpg"))  # (by their own format)
                kind = zipfile.ZIP_STORED if packed else zipfile.ZIP_DEFLATED
                target.writestr(info, content, kind)
    except (zipfile.BadZipFile, ET.ParseError, SafeET.ParseError):
        raise DocxExportError("invalid") from None
    shown, tables, headers, unlinked = counts
    return out.getvalue(), in_words, (equations, shown, tables, headers, unlinked + in_notes)


# --------------------------------------------------------------------------- export


def export_docx(html: str, *, title: str | None = None) -> DocxExport:
    """The Word file of a finished document, made by the `pandoc` on PATH. `title` overrides
    the page's `<title>`."""
    program = shutil.which("pandoc")
    if program is None:
        raise DocxExportError("unavailable")
    root = _parse(assemble.with_medium(html, "Word"))
    html_tag, body = _find(root, "html"), _find(root, "body")
    if html_tag is None or body is None:
        raise DocxExportError("invalid")
    lang = html_tag.attrs.get("lang", "").strip()
    lang = lang if _LANGUAGE.match(lang) else "en"
    page_title = _find(root, "title")
    title = (
        _normal(title or (_text(page_title) if page_title else "") or "") or assemble.DEFAULT_TITLE
    )

    images = {n.attrs["src"] for n in root.walk() if n.tag == "img" and n.attrs.get("src")}
    _sanitise(root, {s for s in images if _DATA_URI.match(s)})
    _mark_languages(body, lang, lang)
    _prepare(root)
    _webp_to_png(root)
    pictures = _pictures_to_files(root)
    token = secrets.token_hex(6)
    equations = _equations(body, token)
    printed_prefix = f"rs{token}-printed-"
    _mark_printed_lists(body, printed_prefix)
    _land_links(body)
    n_headings = sum(1 for n in body.walk() if _HEADING.match(n.tag))

    def run(content: str, files: dict[str, bytes]) -> bytes:
        document = (
            f'<!doctype html><html lang="{escape(lang, quote=True)}"><head><meta charset="utf-8">'
            f"<title>{escape(title, quote=False)}</title></head><body>{content}</body></html>"
        )
        return _run_pandoc(document, lang, program, files)

    def page() -> bytes:
        return run("".join(_write(c) for c in body.children), given)

    given = {name: _stand_in(token + name, raw) for name, raw in pictures.items()}
    numbered = _number_formulas(equations, token)
    formulas: dict[str, ET.Element] = {}
    if numbered:
        each = "".join(f"<p>{number}{formula}</p>" for number, formula in numbered.items())
        with ThreadPoolExecutor(1) as beside:
            written = beside.submit(lambda: _formulas(run(each, {})))
            data = page()
            formulas = written.result()
    else:
        data = page()
    not_word = [e for e in equations if e.number not in formulas]
    if not_word:  # (rare) their words in their places, and the page once more
        if any(len(e.reading) > _READING_MAX for e in not_word):
            raise DocxExportError("equations")
        for equation in not_word:
            words = f"{equation.reading}. {NOT_WORD}" if equation.reading else NOT_WORD
            node, equation.placed = equation.node, False
            node.tag, node.attrs = "span", {"custom-style": "Not Converted"}
            node.children = [words]
        data = page()
    originals = {given[name]: raw for name, raw in pictures.items()}
    numbers = Counter(e.number for e in equations if e.placed)
    words = {e.number: e.reading for e in equations} | _table_names(body)
    data, in_words, counts = _rebuild(
        data, title, token, printed_prefix, formulas, numbers, words, originals
    )
    written_equations, shown, tables, headers, unlinked = counts
    if in_words != len(not_word) or written_equations + in_words != len(equations):
        raise DocxExportError("equations")
    if output_chars.count_in_zip(data, skip=_STYLE_PARTS):
        raise DocxExportError("unreadable_character")
    return DocxExport(
        title,
        lang,
        data,
        written_equations,
        n_headings,
        shown,
        [e.id for e in not_word],
        tables,
        headers,
        unlinked,
    )

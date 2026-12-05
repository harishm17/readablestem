"""The measure of what a PDF states (wave 14, step 7a): which drawn marks the file says make a
formula, whether those groups are the formulas of the web edition, and how the layout rules
group the same marks. Counts only; the full report goes to a path outside the repository.

    uv run python scripts/stated_measure.py layout  --set cut|cut-tree --out DIR [--books B ...]
    uv run python scripts/stated_measure.py measure --set cut|cut-tree --layout DIR --out FILE
    uv run python scripts/stated_measure.py ci K N

`layout` runs the layout rules (production switches, no model, no recorded answers) on each book
of the set and keeps every element, with the outline decode, under DIR. `measure` reads the set's
PDFs and DIR and writes REPORT.json. The sets are the label set's development excerpts under
~/.cache/readablestem/wave14-labels: `cut` (no structure tree; the marked-content tags are in the
page streams) and `cut-tree` (the same pages cut from the full books by `pdf_probe.extract`, which
keeps the tree). The books are CC BY-NC-SA 4.0: this script never writes a character of a book
anywhere but into the report and the layout cache it is told to write.

The statement is read here without `pipeline/layout/stated.py`: a scanner of the content stream
(marked-content sequences tagged `Figure`, the drawings each paints, the typed characters each
shows, decoded through the page's own /ToUnicode maps) and, on the tree fixtures, a walk of the
structure tree through PyMuPDF's xref functions. So the reader and this measure check each other.

Parts of the report: A (the stated groups, per page), B (which groups are formulas), C (are the
groups the web edition's formulas: the label pipeline's aligner, no layout), D (the yardstick
against layout's output), and E (the old "same ink" definition of the step-7 probe, for the
plan's section 2.4)."""

from __future__ import annotations

import argparse
import collections
import dataclasses
import json
import math
import re
import sys
from pathlib import Path
from typing import Any

import pymupdf

sys.path.insert(0, str(Path(__file__).resolve().parent))
import outline_labels as OL

from readablestem.eval import outline_labels as L
from readablestem.pipeline.layout import outline_table, outlines

ROOT = OL.ROOT
BOOKS = [
    "calculus-volume-2",
    "college-physics-2e",
    "introductory-statistics-2e",
    "principles-data-science",
    "university-physics-volume-2",
]
PAINT = frozenset({"f", "f*", "F", "B", "B*", "b", "b*", "S", "s"})
TEXT_OPS = frozenset({"Tj", "TJ", "'", '"'})


# ================================================================================ intervals


def _tail_ge(k: int, n: int, p: float) -> float:
    if p <= 0:
        return 0.0 if k > 0 else 1.0
    if p >= 1:
        return 1.0
    total = 0.0
    for i in range(k, n + 1):
        total += math.exp(
            math.lgamma(n + 1)
            - math.lgamma(i + 1)
            - math.lgamma(n - i + 1)
            + i * math.log(p)
            + (n - i) * math.log1p(-p)
        )
    return total


def _solve(f: Any, target: float) -> float:
    lo, hi = 0.0, 1.0
    for _ in range(50):
        mid = (lo + hi) / 2
        if f(mid) < target:
            lo = mid
        else:
            hi = mid
    return (lo + hi) / 2


def cp95(k: int, n: int) -> tuple[float, float]:
    """Exact Clopper-Pearson 95% interval for k of n, in log space so a large n does not
    overflow."""
    if n == 0:
        return 0.0, 1.0
    lower = 0.0 if k == 0 else _solve(lambda p: _tail_ge(k, n, p), 0.025)
    upper = 1.0 if k == n else _solve(lambda p: _tail_ge(k + 1, n, p), 0.975)
    return lower, upper


def rate(k: int, n: int) -> str:
    if n == 0:
        return f"{k}/0"
    lo, hi = cp95(k, n)
    return f"{k}/{n} = {100 * k / n:.1f}% (CP95 {100 * lo:.1f}-{100 * hi:.1f}%)"


# ======================================================================= content-stream scanner


class Name(str):
    """A PDF name (without its slash)."""


_TOKEN = re.compile(
    rb"[ \t\r\n\x0c\x00]+|%[^\r\n]*|<<|>>|\[|\]|\{|\}|/[^\s/\[\]()<>{}%]*|<[0-9A-Fa-f\s]*>|\("
    rb"|[^\s/\[\]()<>{}%]+"
)
_NUMBER = re.compile(rb"[+-]?(?:\d+\.?\d*|\.\d+)$")
_INLINE_END = re.compile(rb"\sEI(?=[\s]|$)")


def _literal(data: bytes, pos: int) -> tuple[bytes, int]:
    """The literal string whose "(" ends just before `pos`: its bytes, and where it ends."""
    out = bytearray()
    depth = 1
    n = len(data)
    escapes = {ord("n"): 10, ord("r"): 13, ord("t"): 9, ord("b"): 8, ord("f"): 12}
    while pos < n:
        c = data[pos]
        pos += 1
        if c == 0x5C and pos < n:  # backslash
            d = data[pos]
            pos += 1
            if d in escapes:
                out.append(escapes[d])
            elif 0x30 <= d <= 0x37:
                v = d - 0x30
                for _ in range(2):
                    if pos < n and 0x30 <= data[pos] <= 0x37:
                        v = v * 8 + data[pos] - 0x30
                        pos += 1
                out.append(v & 0xFF)
            elif d in (10, 13):
                if d == 13 and pos < n and data[pos] == 10:
                    pos += 1
            else:
                out.append(d)
        elif c == 0x28:
            depth += 1
            out.append(c)
        elif c == 0x29:
            depth -= 1
            if depth == 0:
                break
            out.append(c)
        else:
            out.append(c)
    return bytes(out), pos


def instructions(data: bytes) -> Any:
    """(operator, operands) of a content stream, in order. Numbers are int or float, names `Name`,
    strings bytes, arrays lists and dictionaries dicts."""
    operands: list[Any] = []
    stack: list[tuple[str, list[Any]]] = []
    pos, n = 0, len(data)

    def add(v: Any) -> None:
        (stack[-1][1] if stack else operands).append(v)

    while pos < n:
        m = _TOKEN.match(data, pos)
        if m is None:
            pos += 1
            continue
        pos = m.end()
        t = m.group()
        c = t[:1]
        if c in b" \t\r\n\x0c\x00%":
            continue
        if t == b"<<":
            stack.append(("d", []))
        elif t == b">>":
            if stack and stack[-1][0] == "d":
                items = stack.pop()[1]
                add({str(items[i]): items[i + 1] for i in range(0, len(items) - 1, 2)})
        elif t == b"[":
            stack.append(("a", []))
        elif t == b"]":
            if stack and stack[-1][0] == "a":
                add(stack.pop()[1])
        elif t in (b"{", b"}"):
            continue
        elif t == b"(":
            value, pos = _literal(data, pos)
            add(value)
        elif c == b"/":
            add(Name(t[1:].decode("latin-1")))
        elif c == b"<":
            hexed = re.sub(rb"\s", b"", t[1:-1])
            if len(hexed) % 2:
                hexed += b"0"
            add(bytes.fromhex(hexed.decode("ascii")))
        elif _NUMBER.match(t):
            add(float(t) if b"." in t else int(t))
        elif t in (b"true", b"false", b"null"):
            add({b"true": True, b"false": False, b"null": None}[t])
        else:
            op = t.decode("latin-1")
            if op == "BI":
                end = _INLINE_END.search(data, pos)
                pos = end.end() if end else n
            yield op, operands
            operands = []
            stack.clear()


@dataclasses.dataclass
class Run:
    """One text-showing operator: its characters, its place in the stream (`pos`, the count of
    painted items before it), its origin in page space, and the font's name."""

    chars: str
    pos: int
    x: float
    y: float
    undecoded: bool = False


@dataclasses.dataclass
class Seq:
    """One marked-content sequence of the page: its tag and MCID, the drawings it paints (indexes
    into `page.get_cdrawings()` in order, with their stream positions), the text it shows, how
    many pictures or shadings, and how many Figure sequences enclose it."""

    tag: str
    mcid: int | None
    start: int
    end: int = -1
    paths: list[int] = dataclasses.field(default_factory=list)
    path_pos: list[int] = dataclasses.field(default_factory=list)
    runs: list[Run] = dataclasses.field(default_factory=list)
    other: int = 0
    nested: int = 0
    in_form: bool = False


@dataclasses.dataclass
class PageScan:
    page: int
    drawings: list[dict]
    seqs: list[Seq]
    runs: list[Run]  # every run of the page, in stream order
    mcid_text: dict[int, str]  # per MCID: the text of the innermost sequence that has it
    text_in_forms: int = 0
    height: float = 0.0


def _parse_cmap(stream: bytes) -> tuple[int, dict[int, str]]:
    text = stream.decode("latin-1")
    widths = {
        len(a) // 2
        for block in re.findall(r"begincodespacerange(.*?)endcodespacerange", text, re.S)
        for a, _b in re.findall(r"<([0-9A-Fa-f]+)>\s*<([0-9A-Fa-f]+)>", block)
    }
    width = max(widths) if widths else 1

    def utf16(h: str) -> str:
        try:
            return bytes.fromhex(h).decode("utf-16-be")
        except (ValueError, UnicodeDecodeError):
            return "�"

    table: dict[int, str] = {}
    for block in re.findall(r"beginbfchar(.*?)endbfchar", text, re.S):
        for src, dst in re.findall(r"<([0-9A-Fa-f]+)>\s*<([0-9A-Fa-f]*)>", block):
            table[int(src, 16)] = utf16(dst)
    for block in re.findall(r"beginbfrange(.*?)endbfrange", text, re.S):
        for lo, hi, rest in re.findall(
            r"<([0-9A-Fa-f]+)>\s*<([0-9A-Fa-f]+)>\s*(\[[^\]]*\]|<[0-9A-Fa-f]*>)", block
        ):
            a, b = int(lo, 16), int(hi, 16)
            if rest.startswith("["):
                for k, dst in enumerate(re.findall(r"<([0-9A-Fa-f]*)>", rest)):
                    table[a + k] = utf16(dst)
            else:
                base = utf16(rest[1:-1])
                if not base:
                    continue
                for k in range(min(b - a, 0xFFFF) + 1):
                    table[a + k] = base[:-1] + chr(ord(base[-1]) + k)
    return width, table


class Fonts:
    """The page's fonts by resource name, each with the width of its codes and its map to Unicode
    (/ToUnicode; a simple font without one is read as Windows Latin-1 and marked undecoded)."""

    def __init__(self, doc: pymupdf.Document, page: pymupdf.Page) -> None:
        self.doc = doc
        self.by_name: dict[str, int] = {}
        for item in page.get_fonts(full=True):
            xref, name, referencer = item[0], item[4], item[-1]
            if referencer == 0 or name not in self.by_name:
                self.by_name[name] = xref
        self.cache: dict[int, tuple[int, dict[int, str], bool]] = {}

    def _load(self, xref: int) -> tuple[int, dict[int, str], bool]:
        got = self.cache.get(xref)
        if got is not None:
            return got
        width, table, plain = 1, {}, True
        try:
            kind, value = self.doc.xref_get_key(xref, "ToUnicode")
            if kind == "xref":
                width, table = _parse_cmap(self.doc.xref_stream(int(value.split()[0])) or b"")
                plain = False
            sub = self.doc.xref_get_key(xref, "Subtype")[1]
            if sub == "/Type0" and plain:
                width = 2
        except Exception as exc:  # a font the document cannot give: its text is undecoded
            print(f"font {xref}: {type(exc).__name__}", file=sys.stderr)
        got = (width, table, plain)
        self.cache[xref] = got
        return got

    def decode(self, name: str, data: bytes) -> tuple[str, bool]:
        xref = self.by_name.get(name)
        if xref is None:
            return "�" * len(data), True
        width, table, plain = self._load(xref)
        if plain and width == 1:
            return data.decode("cp1252", errors="replace"), True
        out = []
        undecoded = False
        for i in range(0, len(data) - width + 1, width):
            code = int.from_bytes(data[i : i + width], "big")
            ch = table.get(code)
            if ch is None:
                ch, undecoded = "�", True
            out.append(ch)
        return "".join(out), undecoded or plain


def _mul(a: list[float], b: list[float]) -> list[float]:
    """The matrix product `a` then `b` (PDF order, row vectors)."""
    return [
        a[0] * b[0] + a[1] * b[2],
        a[0] * b[1] + a[1] * b[3],
        a[2] * b[0] + a[3] * b[2],
        a[2] * b[1] + a[3] * b[3],
        a[4] * b[0] + a[5] * b[2] + b[4],
        a[4] * b[1] + a[5] * b[3] + b[5],
    ]


def scan_page(doc: pymupdf.Document, page: pymupdf.Page) -> PageScan | None:
    """The marked-content sequences of the page and what each paints and shows. None when the
    scanner cannot account for the page: the paths it saw painted differ from the page's
    drawings (a stroke after a fill is one drawing, a clipped or hidden path, an unreadable
    form), or the page is rotated."""
    if page.rotation % 360:
        return None
    drawings = page.get_cdrawings()
    fonts = Fonts(doc, page)
    xobjects: dict[tuple[int, str], int] = {}
    for item in page.get_xobjects():
        xobjects[(item[2], item[1])] = item[0]
    to_page = page.transformation_matrix
    mat = [to_page.a, to_page.b, to_page.c, to_page.d, to_page.e, to_page.f]

    seqs: list[Seq] = []
    stack: list[Seq] = []
    runs: list[Run] = []
    mcid_text: dict[int, list[str]] = collections.defaultdict(list)
    state = {"paths": 0, "pos": 0, "text_in_forms": 0}
    seen_forms: set[int] = set()

    def run(data: bytes, owner: int, depth: int) -> bool:
        ctm = [1.0, 0.0, 0.0, 1.0, 0.0, 0.0]
        gs: list[list[float]] = []
        tm = [1.0, 0.0, 0.0, 1.0, 0.0, 0.0]
        tlm = list(tm)
        leading = 0.0
        font = ""
        depth_in = len(stack)
        for op, a in instructions(data):
            if op in PAINT:
                for s in stack:
                    s.paths.append(state["paths"])
                    s.path_pos.append(state["pos"])
                state["paths"] += 1
                state["pos"] += 1
            elif op == "BDC" or op == "BMC":
                tag = str(a[0]) if a and isinstance(a[0], Name) else "?"
                mcid = None
                if op == "BDC" and len(a) > 1 and isinstance(a[1], dict):
                    v = a[1].get("MCID")
                    mcid = v if isinstance(v, int) else None
                nested = sum(1 for s in stack if s.tag == "Figure")
                stack.append(Seq(tag, mcid, state["pos"], nested=nested, in_form=owner != 0))
            elif op == "EMC":
                if stack:
                    s = stack.pop()
                    s.end = state["pos"]
                    seqs.append(s)
            elif op == "q":
                gs.append(list(ctm))
            elif op == "Q":
                if gs:
                    ctm = gs.pop()
            elif op == "cm" and len(a) == 6:
                ctm = _mul([float(v) for v in a], ctm)
            elif op == "BT":
                tm = [1.0, 0.0, 0.0, 1.0, 0.0, 0.0]
                tlm = list(tm)
            elif op == "Tf" and a:
                font = str(a[0])
            elif op == "TL" and a:
                leading = float(a[0])
            elif op in ("Td", "TD") and len(a) == 2:
                if op == "TD":
                    leading = -float(a[1])
                tlm = _mul([1.0, 0.0, 0.0, 1.0, float(a[0]), float(a[1])], tlm)
                tm = list(tlm)
            elif op == "T*":
                tlm = _mul([1.0, 0.0, 0.0, 1.0, 0.0, -leading], tlm)
                tm = list(tlm)
            elif op == "Tm" and len(a) == 6:
                tlm = [float(v) for v in a]
                tm = list(tlm)
            elif op in TEXT_OPS:
                if op in ("'", '"'):
                    tlm = _mul([1.0, 0.0, 0.0, 1.0, 0.0, -leading], tlm)
                    tm = list(tlm)
                if owner != 0:
                    state["text_in_forms"] += 1
                    state["pos"] += 1
                    continue
                parts = [x for x in (a[0] if op == "TJ" and a else a[-1:]) if isinstance(x, bytes)]
                if op == "TJ" and not (a and isinstance(a[0], list)):
                    parts = []
                chars, undecoded = "", False
                for part in parts:
                    text, bad = fonts.decode(font, part)
                    chars += text
                    undecoded = undecoded or bad
                full = _mul(tm, ctm)
                px = full[4] * mat[0] + full[5] * mat[2] + mat[4]
                py = full[4] * mat[1] + full[5] * mat[3] + mat[5]
                r = Run(chars, state["pos"], px, py, undecoded)
                runs.append(r)
                for s in stack:
                    s.runs.append(r)
                inner = next((s for s in reversed(stack) if s.mcid is not None), None)
                if inner is not None and inner.mcid is not None:
                    mcid_text[inner.mcid].append(chars)
                state["pos"] += 1
            elif op == "Do" and a and isinstance(a[0], Name):
                xref = xobjects.get((owner, str(a[0]))) or xobjects.get((0, str(a[0])))
                if xref is not None:  # `get_xobjects` lists forms only; any other name is a picture
                    if xref in seen_forms or depth > 8:
                        return False
                    seen_forms.add(xref)
                    ok = run(doc.xref_stream(xref) or b"", xref, depth + 1)
                    seen_forms.discard(xref)
                    if not ok:
                        return False
                else:
                    for s in stack:
                        s.other += 1
                    state["pos"] += 1
            elif op in ("sh", "BI"):
                for s in stack:
                    s.other += 1
                state["pos"] += 1
        del stack[depth_in:]
        return True

    ok = run(page.read_contents(), 0, 0)
    seqs.extend(stack)
    if not ok or state["paths"] != len(drawings):
        return None
    seqs.sort(key=lambda s: s.start)
    return PageScan(
        page.number,
        drawings,
        seqs,
        runs,
        {k: "".join(v) for k, v in mcid_text.items()},
        state["text_in_forms"],
        page.rect.height,
    )


# ============================================================================== the tree


CONTAINERS = frozenset(
    {"P", "LBody", "TD", "TH", "Caption", "Lbl", "H1", "H2", "H3", "H4", "H5", "H6"}
)
HEADINGS = frozenset({"H1", "H2", "H3", "H4", "H5", "H6"})


@dataclasses.dataclass
class FigureElement:
    xref: int
    alt: bool
    placement: str | None
    heading: bool
    container: int | None
    mcids: list[tuple[int, int]]  # (page index, MCID) its sequences


class Tree:
    """The structure tree of a document, read through PyMuPDF's xref functions as
    `pipeline/tagged.py` reads it, with the parent chain and the marked content of each node."""

    def __init__(self, doc: pymupdf.Document, pages: set[int]) -> None:
        self.doc = doc
        self.page_of = {doc.page_xref(n): n for n in pages if 0 <= n < doc.page_count}
        self.role_map = self._role_map()
        self.nodes: dict[int, tuple[str, int | None, str, int | None]] = {}
        for xref in range(1, doc.xref_length()):
            kind, value = self._get(xref, "S")
            if kind != "name":
                continue
            role = self.role_map.get(value.lstrip("/"), value.lstrip("/"))
            parent = self._ref(xref, "P")
            pg = self._ref(xref, "Pg")
            k = self._key(xref, "K")
            self.nodes[xref] = (role, parent, k, pg)
        self._mc_cache: dict[int, list[tuple[int, int]]] = {}

    def _get(self, xref: int, key: str) -> tuple[str, str]:
        """The key's (kind, value); ("null", "") for a missing key or a broken object."""
        try:
            kind, value = self.doc.xref_get_key(xref, key)
        except Exception:  # a broken object has no such key
            return "null", ""
        return str(kind), str(value)

    def _key(self, xref: int, key: str) -> str:
        kind, value = self._get(xref, key)
        return value if kind != "null" else ""

    def _ref(self, xref: int, key: str) -> int | None:
        kind, value = self._get(xref, key)
        return int(value.split()[0]) if kind == "xref" else None

    def _role_map(self) -> dict[str, str]:
        doc = self.doc
        try:
            kind, value = doc.xref_get_key(doc.pdf_catalog(), "StructTreeRoot/RoleMap")
            if kind == "xref":
                value = doc.xref_object(int(value.split()[0]), compressed=True)
        except Exception:
            return {}
        return dict(re.findall(r"/([A-Za-z0-9_.#-]{1,64})\s*/([A-Za-z0-9_.#-]{1,64})", value))

    def marked_content(self, xref: int, depth: int = 0) -> list[tuple[int, int]]:
        """The (page index, MCID) pairs under node `xref`, in the tree's order."""
        got = self._mc_cache.get(xref)
        if got is not None:
            return got
        node = self.nodes.get(xref)
        out: list[tuple[int, int]] = []
        if node is not None and depth < 60:
            _role, _parent, k, pg = node
            page = self.page_of.get(pg) if pg is not None else None
            pieces: list[tuple[str, Any]] = []
            for m in re.finditer(r"<<[^<>]*>>|(\d+) 0 R|(?<![\w/.])(\d+)(?![\w.])", k):
                if m.group().startswith("<<"):
                    mc = re.search(r"/MCID\s+(\d+)", m.group())
                    mp = re.search(r"/Pg\s+(\d+) 0 R", m.group())
                    if mc:
                        pieces.append(
                            (
                                "mcr",
                                (
                                    self.page_of.get(int(mp.group(1))) if mp else page,
                                    int(mc.group(1)),
                                ),
                            )
                        )
                elif m.group(1):
                    pieces.append(("ref", int(m.group(1))))
                else:
                    pieces.append(("mc", (page, int(m.group(2)))))
            for kind, val in pieces:
                if kind == "ref":
                    if val in self.nodes:
                        out.extend(self.marked_content(val, depth + 1))
                elif val[0] is not None:
                    out.append(val)
        self._mc_cache[xref] = out
        return out

    def figures(self) -> dict[tuple[int, int], FigureElement]:
        found: dict[tuple[int, int], FigureElement] = {}
        wanted = set(self.page_of.values())
        for xref, node in self.nodes.items():
            role, parent = node[0], node[1]
            if role != "Figure":
                continue
            mcids = [m for m in self.marked_content(xref) if m[0] in wanted]
            if not mcids:
                continue
            try:
                text = self.doc.xref_object(xref, compressed=True)
            except Exception:  # a broken object states no alternate text or placement
                text = ""
            place = re.search(r"/Placement\s*/(\w+)", text)
            alt = bool(re.search(r"/Alt\s*[(<]", text))
            heading, container, up, steps = False, None, parent, 0
            while up is not None and steps < 40:
                node = self.nodes.get(up)
                if node is None:
                    break
                if node[0] in HEADINGS:
                    heading = True
                if container is None and node[0] in CONTAINERS:
                    container = up
                up, steps = node[1], steps + 1
            element = FigureElement(
                xref, alt, place.group(1) if place else None, heading, container, mcids
            )
            for m in mcids:
                found[m] = element
        return found


# ========================================================================== stated groups (A, B)


@dataclasses.dataclass
class Group:
    page: int
    index: int  # among the page's stated groups
    seq: Seq
    cls: str  # "A" all named, "B" some unnamed, "C" no distinctive glyph
    names: list[str | None]  # table names of its marks in drawing order (None: generic or unnamed)
    typed: str  # its typed characters, spaces dropped
    rects: list[pymupdf.Rect]
    box: pymupdf.Rect
    figure: FigureElement | None = None

    @property
    def is_formula(self) -> bool:
        return self.cls in ("A", "B")


def _fold(text: str) -> str:
    return "".join(L._key(c) for c in text if not c.isspace())


def classify(table: Any, drawings: list[dict], idx: list[int]) -> tuple[str, list[str | None]]:
    """What the outline table says of the paths: "A" all table glyphs or thin rules with at least
    one distinctive glyph; "B" at least one distinctive glyph and some contour the table does not
    name; "C" no distinctive glyph. And the table names of its marks, in drawing order."""
    distinctive = left = 0
    names: list[str | None] = []
    for i in idx:
        d = drawings[i]
        for mark in outlines._marks_of(table, d.get("items") or [], False, d):
            if isinstance(mark, outlines.Hit):
                if mark.generic:
                    names.append(None)
                else:
                    distinctive += 1
                    names.append(mark.chars[0] if mark.chars else None)
            elif isinstance(mark, outlines.Left):
                left += 1
                names.append(None)
    cls = "C" if not distinctive else ("B" if left else "A")
    return cls, names


def stated_groups(
    scan: PageScan, table: Any, figures: dict[tuple[int, int], FigureElement]
) -> tuple[list[Group], collections.Counter]:
    """The page's stated groups: Figure sequences that paint paths and no picture, not enclosed
    by another Figure. `count`: what was left aside."""
    count: collections.Counter[str] = collections.Counter()
    out: list[Group] = []
    for s in scan.seqs:
        if s.tag != "Figure":
            continue
        if s.nested:
            count["Figure inside a Figure"] += 1
            continue
        if not s.paths:
            count["Figure that paints no path"] += 1
            continue
        if s.other:
            count["Figure that paints a picture too"] += 1
            continue
        cls, names = classify(table, scan.drawings, s.paths)
        rects = [pymupdf.Rect(scan.drawings[i]["rect"]) for i in s.paths]
        box = pymupdf.Rect(rects[0])
        for r in rects[1:]:
            box |= r
        typed = _fold("".join(r.chars for r in s.runs))
        g = Group(scan.page, len(out), s, cls, names, typed, rects, box)
        if s.mcid is not None:
            g.figure = figures.get((scan.page, s.mcid))
        out.append(g)
    return out, count


# ================================================================================ part C


def element_chars(book: str, g: Group, scan: PageScan) -> L.ElementChars:
    """A stated group as the label procedure's aligner takes an element: the table names of its
    marks (None for a generic or unnamed one) and its typed characters, in stream order."""
    items: list[tuple[int, int, str | None, bool]] = []
    # marks in drawing order with the position of their drawing
    k = 0
    table = outline_table.load()
    for i, pos in zip(g.seq.paths, g.seq.path_pos, strict=True):
        d = scan.drawings[i]
        for mark in outlines._marks_of(table, d.get("items") or [], False, d):
            if isinstance(mark, outlines.Rule):
                continue
            name: str | None = None
            if isinstance(mark, outlines.Hit) and not mark.generic and mark.chars:
                name = mark.chars[0]
            items.append((pos, k, name, False))
            k += 1
    for r in g.seq.runs:
        for c in r.chars:
            if not c.isspace():
                items.append((r.pos, k, c, True))
                k += 1
    items.sort(key=lambda t: (t[0], t[1]))
    chars = tuple(L.DecodedChar(c=c, typed=typed) for _p, _k, c, typed in items)
    place = g.box.y0 / scan.height if scan.height else None
    block = g.figure is not None and g.figure.placement == "Block"
    return L.ElementChars(
        document=book,
        page=g.page,
        id=f"g{g.page}-{g.index}",
        order=0,
        display="display" if block else "inline",
        complete=g.cls == "A",
        chars=chars,
        place=place,
    )


def align_book(book: str, groups: list[Group], scans: dict[int, PageScan], pdf: Path) -> dict:
    """Part C for one book: the label procedure's aligner on the formula groups (no layout).
    The groups are in the file's stream order, which is the reading order of these books."""
    elements = [
        dataclasses.replace(element_chars(book, g, scans[g.page]), order=i)
        for i, g in enumerate(g for g in groups if g.is_formula)
    ]
    return OL.run_document(book, elements, pdf, ROOT / "web" / book / "sections.json")


def pair_classes(rep: dict) -> dict[str, Any]:
    one = lump = split = both = 0
    examples: dict[str, list[str]] = {
        "one to one": [],
        "lump": [],
        "split": [],
        "no group": [],
        "no formula": [],
    }
    for p in rep["pairs"]:
        nf, ne = len(p["formulas"]), len(p["elements"])
        label = None
        if nf == 1 and ne == 1:
            one, label = one + 1, "one to one"
        elif nf >= 2 and ne == 1:
            lump, label = lump + 1, "lump"
        elif nf == 1 and ne >= 2:
            split, label = split + 1, "split"
        else:
            both += 1
        if label and len(examples[label]) < 6:
            examples[label].append(
                f"page {p['pages'][0]} group {p['elements'][0]} (formulas {nf}, groups {ne})"
            )
    no_group = len(rep["unaligned_formulas_in_pages"])
    no_formula = len(rep["unaligned_elements"]) + len(
        rep["unaligned_elements_on_pages_not_covered"]
    )
    for i in rep["unaligned_elements"][:6]:
        examples["no formula"].append(i)
    for home in rep["unaligned_formulas_in_pages"][:6]:
        examples["no group"].append(" ".join(str(x) for x in home))
    return dict(
        web_formulas=rep["formulas"],
        groups=rep["elements"],
        one_to_one=one,
        lump_pairs=lump,
        lump_formulas=sum(
            len(p["formulas"])
            for p in rep["pairs"]
            if len(p["formulas"]) >= 2 and len(p["elements"]) == 1
        ),
        split_pairs=split,
        split_groups=sum(
            len(p["elements"])
            for p in rep["pairs"]
            if len(p["elements"]) >= 2 and len(p["formulas"]) == 1
        ),
        other_pairs=both,
        web_formulas_with_no_group=no_group,
        groups_with_no_web_formula=no_formula,
        groups_with_no_web_formula_on_pages_not_covered=len(
            rep["unaligned_elements_on_pages_not_covered"]
        ),
        examples=examples,
    )


# ================================================================================ part D


@dataclasses.dataclass
class Eq:
    """An equation element of layout's output: its place, its text, and the `seqno` of each
    drawing its decode names (`marks`)."""

    id: str
    box: pymupdf.Rect
    display: str | None
    text: str
    parent: str | None
    marks: set[int]
    outlined: bool


def _inside(box: pymupdf.Rect, rect: pymupdf.Rect, slack: float = 1.0) -> bool:
    cx, cy = (rect.x0 + rect.x1) / 2, (rect.y0 + rect.y1) / 2
    return box.x0 - slack <= cx <= box.x1 + slack and box.y0 - slack <= cy <= box.y1 + slack


_MARKER = re.compile("⟦([^\\s⟦⟧]+)⟧")


def output_neighbours(text: str, element_id: str) -> tuple[str | None, str | None] | None:
    """The characters just before and just after the marker of `element_id` in the paragraph
    text, other markers and spaces skipped; None when the text has no such marker."""
    marker = f"⟦{element_id}⟧"
    at = text.find(marker)
    if at < 0:
        return None
    before = _fold(_MARKER.sub("", text[:at]))
    after = _fold(_MARKER.sub("", text[at + len(marker) :]))
    return (before[-1] if before else None, after[0] if after else None)


def file_neighbours_tree(
    g: Group,
    tree: Tree,
    scans: dict[int, PageScan],
    formula_mcids: set[tuple[int, int]],
) -> tuple[str | None, str | None] | None:
    """The prose characters just before and after the group in the file's own order: the marked
    content of its paragraph, list body or table cell (the nearest container above its Figure
    element), the characters of Figure sequences left out. None: no container, or a page the
    scanner did not account for lies in the way."""
    fig = g.figure
    if fig is None or fig.container is None:
        return None
    order = tree.marked_content(fig.container)
    mine_set = set(fig.mcids)
    mine = [i for i, m in enumerate(order) if m in mine_set]
    if not mine:
        return None

    def prose(m: tuple[int, int]) -> str | None:
        scan = scans.get(m[0])
        if scan is None:
            return None
        if m in formula_mcids:
            return ""
        return _fold(scan.mcid_text.get(m[1], ""))

    before: str | None = ""
    for m in reversed(order[: mine[0]]):
        t = prose(m)
        if t is None:
            before = None
            break
        if t:
            before = t[-1]
            break
    after: str | None = ""
    for m in order[mine[-1] + 1 :]:
        t = prose(m)
        if t is None:
            after = None
            break
        if t:
            after = t[0]
            break
    if before is None or after is None:
        return None
    return (before or None, after or None)


def file_neighbours_stream(
    g: Group, scan: PageScan, figure_seqs: list[Seq]
) -> tuple[str | None, str | None] | None:
    """Treeless: the prose characters just before and after the group in stream order, when both
    stand on the group's own text line (baseline within the group's height, half again on each
    side). None when either does not: there is no truth to compare."""
    h = max(g.box.height, 6.0)
    lo, hi = g.box.y0 - 0.5 * h, g.box.y1 + 0.5 * h

    def in_figure(pos: int) -> bool:
        return any(s.start <= pos < s.end for s in figure_seqs)

    prev = nxt = None
    for r in scan.runs:
        if not _fold(r.chars) or in_figure(r.pos):
            continue
        if r.pos < g.seq.start:
            prev = r
        elif r.pos >= g.seq.end:
            nxt = r
            break
    if prev is None or nxt is None or not (lo <= prev.y <= hi and lo <= nxt.y <= hi):
        return None
    return _fold(prev.chars)[-1], _fold(nxt.chars)[0]


def yardstick(
    groups: dict[int, list[Group]],
    scans: dict[int, PageScan],
    elements: list[dict],
    pair_of: dict[str, tuple[str, int]],
    tree: Tree | None,
) -> dict:
    """Part D for one book. `pair_of`: group id -> (kind of its pair in part C, formulas in it).
    Counts per outcome for every stated formula group, and for the groups of one-to-one pairs
    apart, with a few examples (page and group number only)."""
    by_page: dict[int, list[dict]] = collections.defaultdict(list)
    for el in elements:
        by_page[el["page"]].append(el)
    parents = {el["id"]: el for el in elements}
    outcomes: dict[str, collections.Counter[str]] = {
        "all": collections.Counter(),
        "pair": collections.Counter(),
    }
    other: collections.Counter[str] = collections.Counter()
    examples: dict[str, list[str]] = collections.defaultdict(list)
    placement: collections.Counter[str] = collections.Counter()
    display: collections.Counter[str] = collections.Counter()
    headings: collections.Counter[str] = collections.Counter()
    identity: collections.Counter[str] = collections.Counter()

    for page, scan in sorted(scans.items()):
        gs = groups.get(page, [])
        figure_seqs = [s for s in scan.seqs if s.tag == "Figure"]
        formula_mcids = {(page, s.mcid) for s in figure_seqs if s.mcid is not None}
        eqs: list[Eq] = []
        for el in by_page.get(page, []):
            if el["kind"] != "equation":
                continue
            out = el.get("outline")
            eqs.append(
                Eq(
                    el["id"],
                    pymupdf.Rect(el["bbox"]),
                    el.get("display"),
                    el.get("text") or "",
                    el.get("parent_id"),
                    {m["seq"] for m in out["marks"]} if out else set(),
                    out is not None,
                )
            )
        others = [
            (pymupdf.Rect(el["bbox"]), el["kind"])
            for el in by_page.get(page, [])
            if el["kind"] != "equation"
        ]
        seqno = [d.get("seqno", -1) for d in scan.drawings]
        by_mark: dict[int, list[int]] = collections.defaultdict(list)
        for e, eq in enumerate(eqs):
            for i, s in enumerate(seqno):
                if s in eq.marks:
                    by_mark[i].append(e)
        held_by: list[set[int]] = [set() for _ in eqs]
        for i, d in enumerate(scan.drawings):
            if i in by_mark:
                for e in by_mark[i]:
                    held_by[e].add(i)
                    identity["drawing held through a mark the element's decode names"] += 1
                continue
            r = pymupdf.Rect(d["rect"])
            for e, eq in enumerate(eqs):
                if _inside(eq.box, r):
                    held_by[e].add(i)
                    identity["drawing held only through the element's picture box"] += 1
        group_of: dict[int, Group] = {i: g for g in gs for i in g.seq.paths}
        figure_drawings = {i for s in figure_seqs for i in s.paths}

        for g in gs:
            if not g.is_formula:
                continue
            gid = f"g{g.page}-{g.index}"
            paths = set(g.seq.paths)
            hold = [e for e in range(len(eqs)) if held_by[e] & paths]
            typed_g = collections.Counter(g.typed)
            single: Eq | None = None
            if not hold:
                kind = "nothing"
                for box, k in others:
                    if all(_inside(box, r) for r in g.rects):
                        kind = k
                        break
                outcome = (
                    "absent from the output (no element of any kind holds the ink)"
                    if kind == "nothing"
                    else f"no equation element; the ink lies in a {kind}"
                )
            elif len(hold) > 1:
                outcome = "split over several equation elements"
            else:
                single = eqs[hold[0]]
                missing = paths - held_by[hold[0]]
                foreign = held_by[hold[0]] - paths
                merged = [i for i in foreign if i in group_of and group_of[i].is_formula]
                if missing:
                    outcome = "part of the ink left out of the element"
                elif merged:
                    outcome = "merged with another formula"
                elif foreign:
                    outcome = "foreign ink inside (not a stated formula)"
                else:
                    typed_e = collections.Counter(_fold(single.text))
                    lost, extra = typed_g - typed_e, typed_e - typed_g
                    if lost and extra:
                        outcome = "typed characters missing and a foreign one inside"
                    elif lost:
                        outcome = "a typed character of the group missing"
                    elif extra:
                        outcome = "a foreign typed character inside"
                    else:
                        outcome = "right"
            outcomes["all"][outcome] += 1
            pair = pair_of.get(gid)
            if pair and pair[0] == "one to one":
                outcomes["pair"][outcome] += 1
            if outcome != "right" and len(examples[outcome]) < 8:
                examples[outcome].append(f"page {g.page} group {g.index}")

            if g.figure is not None:
                # No /Placement is the PDF default, inline.
                want = "block" if g.figure.placement == "Block" else "inline"
                if single is None:
                    display["no single equation element holds the group"] += 1
                else:
                    display[
                        "match"
                        if single.display == want
                        else f"layout {single.display}, file {want}"
                    ] += 1
            if g.figure is not None:
                headings["inside a heading" if g.figure.heading else "not in a heading"] += 1
                if g.figure.heading:
                    headings["  of those: right"] += outcome == "right"
                    headings["  of those: some equation element holds them"] += bool(hold)

            if tree is not None and g.figure is not None:
                truth = file_neighbours_tree(g, tree, scans, formula_mcids)
                inline = g.figure.placement != "Block" and g.figure.container is not None
            else:
                truth = file_neighbours_stream(g, scan, figure_seqs)
                inline = truth is not None
            if inline:
                if truth is None:
                    placement["inline, no truth (a page the scanner left out is in the way)"] += 1
                else:
                    placement["inline with a defined truth"] += 1
                    got = None
                    if single is not None and single.parent in parents:
                        got = output_neighbours(parents[single.parent].get("text") or "", single.id)
                    if single is None:
                        placement["  no single equation element holds the group"] += 1
                    elif got is None:
                        placement["  the element's marker is not in a paragraph's text"] += 1
                    else:
                        before, after = got[0] == truth[0], got[1] == truth[1]
                        placement["  both neighbours right"] += before and after
                        placement["  neighbour before right"] += before
                        placement["  neighbour after right"] += after
                        edge = [_fold(n or "") for n in (g.names[0], g.names[-1])]
                        peeled = (not before and got[0] == edge[0]) or (
                            not after and got[1] == edge[1]
                        )
                        placement[
                            "  wrong: the output's neighbour is a glyph the file draws in the group"
                        ] += peeled and not (before and after)
                        if not (before and after) and len(examples["placement"]) < 8:
                            examples["placement"].append(
                                f"page {g.page} group {g.index}: file {truth!r}, output {got!r}"
                            )

        for e, eq in enumerate(eqs):
            ink = held_by[e]
            other["equation elements"] += 1
            other["  with a decode (outlined)"] += eq.outlined
            if any(i in group_of and group_of[i].is_formula for i in ink):
                continue
            if any(i in group_of for i in ink):
                other["precision: holds a stated group with no distinctive glyph"] += 1
            elif ink & figure_drawings:
                other["precision: holds part of a Figure that is not a stated group"] += 1
            elif ink:
                other["precision: holds loose marks (drawings of no Figure sequence)"] += 1
            else:
                other["precision: holds no drawing (typed maths, nothing stated)"] += 1
    return dict(
        outcomes={k: dict(v) for k, v in outcomes.items()},
        precision=dict(other),
        placement=dict(placement),
        display=dict(display),
        headings=dict(headings),
        identity=dict(identity),
        examples=dict(examples),
    )


# ============================================================================== part E: old table


PROBE_SHARE = 0.8


def probe_formula(table: Any, drawings: list[dict], idx: list[int]) -> bool:
    """The step-7 probe's test: at least 80% of the marks are table glyphs (generic ones too) or
    thin rules."""
    good = bad = 0
    for i in idx:
        d = drawings[i]
        for mark in outlines._marks_of(table, d.get("items") or [], False, d):
            if isinstance(mark, outlines.Left):
                bad += 1
            else:
                good += 1
    return bool(good) and good >= PROBE_SHARE * (good + bad)


def old_table(
    probe_groups: list[tuple[int, list[pymupdf.Rect]]], elements: list[dict]
) -> collections.Counter[str]:
    """The probe's "same ink" table (`step7-probes/stated_vs_rules.py`): every path centre of the
    group inside one equation element's box, that element holding no other group; typed
    characters are not checked."""
    book: collections.Counter[str] = collections.Counter()
    by_page: dict[int, list[dict]] = collections.defaultdict(list)
    for el in elements:
        by_page[el["page"]].append(el)
    for page in sorted({p for p, _ in probe_groups}):
        gs = [rects for p, rects in probe_groups if p == page]
        boxes = [pymupdf.Rect(el["bbox"]) for el in by_page[page] if el["kind"] == "equation"]
        others = [
            (pymupdf.Rect(el["bbox"]), el["kind"])
            for el in by_page[page]
            if el["kind"] != "equation"
        ]
        takes = []
        for box in boxes:
            c: collections.Counter[int] = collections.Counter()
            for g, rects in enumerate(gs):
                n = sum(_inside(box, r) for r in rects)
                if n:
                    c[g] = n
            takes.append(c)
        for g, rects in enumerate(gs):
            book["stated formulas"] += 1
            holders = [e for e, c in enumerate(takes) if g in c]
            if not holders:
                kind = "nothing"
                for box, k in others:
                    if all(_inside(box, r) for r in rects):
                        kind = k
                        break
                book[f"no equation element holds it (it lies in: {kind})"] += 1
                continue
            whole = [e for e in holders if takes[e][g] == len(rects)]
            if len(holders) > 1 or not whole:
                book["split or cut (ink in two elements, or part left out)"] += 1
            elif len(takes[whole[0]]) > 1:
                book["merged with another stated formula"] += 1
            else:
                book["same ink as the stated formula"] += 1
    return book


# ==================================================================================== commands


def set_dir(name: str) -> Path:
    return ROOT / name


def cmd_layout(args: argparse.Namespace) -> int:
    """Layout, the way production runs it (the shipped profile's switches, no model), on each book
    of the set; every element, with its outline decode, is kept under --out."""
    import tempfile
    import time

    from readablestem.eval import measure
    from readablestem.pipeline import layout
    from readablestem.pipeline.run import _layout_switches

    out = Path(args.out)
    OL.refuse_repo(out)
    out.mkdir(parents=True, exist_ok=True)
    empty = Path(tempfile.mkdtemp(prefix="stated-measure-")) / "answers.jsonl"
    empty.write_text("", encoding="utf-8")
    switches = _layout_switches(measure.replay_settings(empty))
    for book in args.books or BOOKS:
        data = (set_dir(args.set) / f"{book}.pdf").read_bytes()
        t0 = time.time()
        lay = layout.analyze(data, **switches)
        seconds = time.time() - t0
        rows = [json.loads(e.model_dump_json()) for e in lay.elements]
        (out / f"{book}.json").write_text(
            json.dumps(dict(seconds=seconds, elements=rows, switches=switches), ensure_ascii=False),
            encoding="utf-8",
        )
        print(book, len(rows), "elements", f"{seconds:.0f}s", flush=True)
    return 0


def table_rows(title: str, counts: dict[str, int], n: int | None = None) -> list[str]:
    """The counts, largest first; with `n`, each as a rate of it with its interval."""
    rows = [title]
    for key, value in sorted(counts.items(), key=lambda kv: -kv[1]):
        shown = rate(value, n) if n else str(value)
        rows.append(f"  {shown:<66} {key}")
    return rows


def cmd_measure(args: argparse.Namespace) -> int:
    report_path = Path(args.out)
    OL.refuse_repo(report_path)
    table = outline_table.load()
    layout_dir = Path(args.layout) if args.layout else None
    full: dict[str, Any] = {"set": args.set, "books": {}}
    totals: dict[str, collections.Counter[str]] = collections.defaultdict(collections.Counter)

    for book in args.books or BOOKS:
        pdf = set_dir(args.set) / f"{book}.pdf"
        doc = pymupdf.open(pdf)
        tree = Tree(doc, set(range(doc.page_count))) if args.set != "cut" else None
        figures = tree.figures() if tree else {}
        scans: dict[int, PageScan] = {}
        groups: dict[int, list[Group]] = {}
        aside: collections.Counter[str] = collections.Counter()
        probe_groups: list[tuple[int, list[pymupdf.Rect]]] = []
        for page in doc:
            aside["pages"] += 1
            scan = scan_page(doc, page)
            if scan is None:
                aside["pages left out (the scanner cannot account for the page)"] += 1
                continue
            scans[page.number] = scan
            gs, count = stated_groups(scan, table, figures)
            groups[page.number] = gs
            aside.update(count)
            aside["undecoded text runs inside a stated group"] += sum(
                r.undecoded for g in gs for r in g.seq.runs
            )
            for s in scan.seqs:
                if (
                    s.tag == "Figure"
                    and s.paths
                    and not s.other
                    and probe_formula(table, scan.drawings, s.paths)
                ):
                    rects = [pymupdf.Rect(scan.drawings[i]["rect"]) for i in s.paths]
                    probe_groups.append((page.number, rects))
        flat = [g for p in sorted(groups) for g in groups[p]]
        classes = collections.Counter(g.cls for g in flat)
        book_rep: dict[str, Any] = {
            "A_aside": dict(aside),
            "B_classes": dict(classes),
            "B_typed_chars_in_groups": sum(len(g.typed) for g in flat),
        }
        if tree:
            book_rep["A_tree"] = dict(
                figure_elements=len({f.xref for f in figures.values()}),
                groups_with_a_figure_element=sum(g.figure is not None for g in flat),
                groups_with_alt_text=sum(g.figure is not None and g.figure.alt for g in flat),
                groups_whose_element_has_several_sequences=sum(
                    g.figure is not None and len(g.figure.mcids) > 1 for g in flat
                ),
                placement_block=sum(
                    g.figure is not None and g.figure.placement == "Block" for g in flat
                ),
                inside_headings=sum(g.figure is not None and g.figure.heading for g in flat),
            )
        totals["aside"].update(aside)
        totals["classes"].update(classes)

        rep = align_book(book, flat, scans, set_dir("cut") / f"{book}.pdf")
        pairs = pair_classes(rep)
        book_rep["C_alignment"] = pairs
        for k, v in pairs.items():
            if isinstance(v, int):
                totals["alignment"][k] += v
        pair_of: dict[str, tuple[str, int]] = {}
        for p in rep["pairs"]:
            nf, ne = len(p["formulas"]), len(p["elements"])
            kind = (
                "one to one"
                if nf == ne == 1
                else "lump"
                if ne == 1
                else "split"
                if nf == 1
                else "other"
            )
            for eid in p["elements"]:
                pair_of[eid] = (kind, nf)

        print(f"== {book}", flush=True)
        for row in table_rows("A. left aside", dict(aside)) + table_rows(
            "B. classes", dict(classes), sum(classes.values())
        ):
            print(row)
        print("C.", json.dumps({k: v for k, v in pairs.items() if k != "examples"}), flush=True)
        if layout_dir is not None and (layout_dir / f"{book}.json").exists():
            elements = json.loads((layout_dir / f"{book}.json").read_text(encoding="utf-8"))[
                "elements"
            ]
            yard = yardstick(groups, scans, elements, pair_of, tree)
            book_rep["D_yardstick"] = yard
            same = old_table(probe_groups, [e for e in elements if e["page"] in scans])
            book_rep["E_same_ink"] = dict(same)
            for key in ("all", "pair"):
                totals[f"outcome {key}"].update(yard["outcomes"][key])
            for key in ("precision", "placement", "display", "headings", "identity"):
                totals[key].update(yard[key])
            totals["same ink"].update(same)
            for row in table_rows(
                "D. outcome of every stated formula group",
                yard["outcomes"]["all"],
                sum(yard["outcomes"]["all"].values()),
            ):
                print(row)
        full["books"][book] = book_rep

    full["totals"] = {k: dict(v) for k, v in totals.items()}
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(json.dumps(full, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    print("\n== all five books")
    n_groups = sum(totals["classes"].values())
    for row in table_rows("B. classes", dict(totals["classes"]), n_groups):
        print(row)
    for key in ("outcome all", "outcome pair"):
        if totals[key]:
            for row in table_rows(f"D. {key}", dict(totals[key])):
                print(row)
    return 0


def summarize(totals: dict[str, dict[str, int]]) -> list[str]:
    """The totals of a report as tables, every rate with n and its interval."""
    lines: list[str] = []
    classes = totals.get("classes", {})
    n_groups = sum(classes.values())
    lines += table_rows("A. what the scanner left aside", totals.get("aside", {}))
    lines += table_rows(
        "B. stated Figure groups by class (A all named, B some unnamed, C no distinctive glyph)",
        classes,
        n_groups,
    )
    c = totals.get("alignment", {})
    if c:
        web, groups = c["web_formulas"], c["groups"]
        lines.append("C. are the stated groups the web edition's formulas (no layout)")
        lines.append(f"  web formulas {web}, formula groups {groups}")
        for label, k, n in (
            ("web formulas paired with exactly one group", c["one_to_one"], web),
            ("web formulas with no group", c["web_formulas_with_no_group"], web),
            ("groups paired with exactly one web formula", c["one_to_one"], groups),
            ("groups with no web formula", c["groups_with_no_web_formula"], groups),
            ("groups that span 2 or more web formulas (lumping)", c["lump_pairs"], groups),
            ("web formulas inside such a lump", c["lump_formulas"], web),
            ("groups that split one web formula (2 or more groups)", c["split_groups"], groups),
            ("web formulas split over groups", c["split_pairs"], web),
            ("pairs of many groups with many formulas", c["other_pairs"], groups),
        ):
            lines.append(f"  {rate(k, n):<66} {label}")
    for key, title in (
        ("outcome all", "D. the yardstick: every stated formula group"),
        ("outcome pair", "D. the yardstick: groups paired one to one with a web formula"),
    ):
        counts = totals.get(key, {})
        if counts:
            lines += table_rows(title, counts, sum(counts.values()))
    prec = totals.get("precision", {})
    if prec:
        n_eq = prec.get("equation elements", 0)
        lines += table_rows(
            "D. equation elements (precision: those holding no stated formula)",
            {k: v for k, v in prec.items() if k != "equation elements"},
            n_eq,
        )
        lines.append(f"  equation elements in all: {n_eq}")
    place = totals.get("placement", {})
    if place:
        lines += table_rows(
            "D. placement of inline formulas", place, place.get("inline with a defined truth")
        )
    for key, title in (
        ("display", "D. display or inline against the file's Placement"),
        ("headings", "D. stated formulas inside headings (tree fixtures)"),
        ("identity", "D. how a drawing was held by an element (the identity used)"),
    ):
        counts = totals.get(key, {})
        if counts:
            lines += table_rows(title, counts, sum(counts.values()) if key == "display" else None)
    same = totals.get("same ink", {})
    if same:
        lines += table_rows(
            'E. the probe\'s "same ink" definition',
            {k: v for k, v in same.items() if k != "stated formulas"},
            same["stated formulas"],
        )
    return lines


def cmd_summary(args: argparse.Namespace) -> int:
    report = json.loads(Path(args.report).read_text(encoding="utf-8"))
    print(f"set: {report['set']}")
    print("\n".join(summarize(report["totals"])))
    return 0


def cmd_ci(args: argparse.Namespace) -> int:
    print(rate(args.k, args.n))
    return 0


def main() -> int:
    p = argparse.ArgumentParser(description=(__doc__ or "").split("\n")[0])
    sub = p.add_subparsers(dest="cmd", required=True)
    for name, fn in (("layout", cmd_layout), ("measure", cmd_measure)):
        s = sub.add_parser(name)
        s.add_argument("--set", choices=["cut", "cut-tree"], required=True)
        s.add_argument("--out", required=True)
        s.add_argument("--books", nargs="*")
        if name == "measure":
            s.add_argument("--layout", help="the folder `layout` wrote")
        s.set_defaults(fn=fn)
    s = sub.add_parser("summary", help="print the tables of a report `measure` wrote")
    s.add_argument("report")
    s.set_defaults(fn=cmd_summary)
    s = sub.add_parser("ci")
    s.add_argument("k", type=int)
    s.add_argument("n", type=int)
    s.set_defaults(fn=cmd_ci)
    args = p.parse_args()
    return args.fn(args)


if __name__ == "__main__":
    raise SystemExit(main())

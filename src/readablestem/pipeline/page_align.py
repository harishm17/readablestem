"""Report-only check (a)/(b) of the page reader: tie the words of its answer to the words printed
in the page's text layer, and say what does not fit (S1e; plan 2.4 (a), (b)).

One alignment per page. The answer's prose words are matched, in order, to the page's glyphs
(seeded by words and word n-grams that occur once on the page, grown by word and then character
matching in a window around the seeds); the tokens of each maths span are then assigned to the
glyphs of the gap between the words around them, nearest first, and only a token that is the
one candidate (or clearly the nearest) is *firm* (`Tok.firm`). Nothing is matched character by
character in maths: the firm tokens are what `page_check_maths` reads scripts, fractions, letter
style and overlines from.

Flags (`Flag`):

- `omitted`: a layout line no block accounts for (numbered `L0`, `L1`, ... as
  `page_math.PageRow` numbers rows: one per text line, rotated and empty lines not counted). A
  line is accounted for when its named words are aligned and each run of its maths has at least
  one firm token aligned, or when it is exempt: a glyph layout let go of as furniture
  (`PageGlyphs`), a list number or bullet the answer draws as markup, figure text, a declared
  record (`left_out`, `page_label`, a printed label: `data-label` on any element outside a
  transcriber's note, in any part of the answer, also the parts whose words are not the page's
  (handwriting, an image, a figure's description); which labels the build shows is the build's
  to say, so every label is declared but the ones it lost (`Reading.unread`), whose lines are
  left out; a label is aligned where the build reads it: before the element's words, a
  figure's and its data table's at the start of its caption), text nobody sees;
- `unsupported`: an answer word with no glyph in its window (inserted, changed or invented);
- `src-contradicted`: a block cites text layer lines (`data-src="L3-L7"`) and the alignment
  puts its words somewhere else.

The answer is untrusted data and is only read: nothing here changes a decision, an element or
what a student sees. Flags carry words and characters only in `detail`, in memory, for a
measurement script; the record kept on the result (`core.types.PageChecks`) is content-free.
"""

from __future__ import annotations

import bisect
import html
import re
import unicodedata
from collections import Counter, defaultdict
from collections.abc import Collection, Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from difflib import SequenceMatcher
from functools import lru_cache

import defusedxml.ElementTree as DET

from readablestem.core.mathchars import base_char
from readablestem.core.types import BBox, PageCheckKind, PageCheckPart
from readablestem.pipeline import validate
from readablestem.pipeline.drawn_marks import _FOLD
from readablestem.pipeline.equation_step import read_latex
from readablestem.pipeline.layout.furniture import box_zone, is_page_digits
from readablestem.pipeline.layout.rows import CheckPage
from readablestem.pipeline.math_canonical import repair_converter_gaps
from readablestem.pipeline.maths_marks import formulas
from readablestem.pipeline.output_chars import GAP
from readablestem.pipeline.page_reader_answer import Node
from readablestem.pipeline.text_layer_compare import symbol_seq

# ------------------------------------------------------------------------------ characters

_MATH_FONT = re.compile(
    r"^(cmmi|cmsy|cmex|cmbsy|cmmib|msam|msbm|eufm|eusm|rsfs|lasy|stmary|wasy|rtxmi|rtxsy|txsy|"
    r"txex|txmia|pxmi|pxsy|pxex|zxmi|ntxmi|ntxsy|ntxexx|stixmath|stixtwomath|xitsmath|"
    r"cambriamath|latinmodernmath|lmmath|symbol|mtsy|mtmi|mtex|euex|eurm|eurb|bbm|dsrom|esint|"
    r"lucida.*math|asanamath|newcmmath|euler|mathjax)",
    re.IGNORECASE,
)
# Letters a text layer gives under another code than the one the answer writes them with.
_LETTERS = str.maketrans("ϵϕϑϱϖϰıȷ∆ǫɛ◦⋅", "εφθρπκijΔεε°.")
# The pieces of built-up brackets, braces and integrals, as the one sign they build.
_PIECES = {
    **dict.fromkeys("⎛⎜⎝", "("),
    **dict.fromkeys("⎞⎟⎠", ")"),
    **dict.fromkeys("⎡⎢⎣", "["),
    **dict.fromkeys("⎤⎥⎦", "]"),
    **dict.fromkeys("⎧⎨⎩", "{"),
    **dict.fromkeys("⎫⎬⎭", "}"),
    "⎪": "|",
    "⎮": "∫",
    "⌠": "∫",
    "⌡": "∫",
}
BRACKETS = frozenset("()[]{}|⌊⌋⌈⌉〈〉⟨⟩/\\‖")
INVISIBLE = frozenset("⁡⁢⁣⁤​‌‍    \t\n")
BIGOPS = frozenset("ΣΠ∫∮⋃⋂∐⨄⋀⋁⨀⨁⨂⨆")
_DASHES = "-‐‑–−"


def is_math_font(font: str) -> bool:
    base = font.split("+", 1)[-1].replace(" ", "")
    return bool(_MATH_FONT.match(base)) or "math" in base.lower()


def unknown(ch: str) -> bool:
    """A glyph the text layer cannot name (U+FFFD, the gap mark, private use, unassigned)."""
    return ch in ("�", GAP) or unicodedata.category(ch) in ("Co", "Cn", "Cc")


def fold(ch: str) -> str:
    """One character as the page and the answer compare it: ligatures spelled out, a variant
    letter as its plain one, an ellipsis as three points, a built-up piece as its sign."""
    ch = base_char(ch)
    ch = _FOLD.get(ch) or unicodedata.normalize("NFKC", ch)
    if ch in "⋯…":
        ch = "..."
    return "".join(_PIECES.get(x, x) for x in ch.translate(_LETTERS))


# ----------------------------------------------------------------------------------- the page


class Glyph:
    """One character of the text layer, with where and how it is printed."""

    __slots__ = (
        "base",
        "bold",
        "box",
        "ch",
        "font",
        "furn",
        "gid",
        "ital",
        "line",
        "math",
        "mono",
        "size",
    )

    def __init__(
        self,
        ch: str,
        box: BBox,
        base: float,
        size: float,
        font: str,
        flags: int,
        line: int,
        gid: int,
    ) -> None:
        self.ch, self.box, self.base, self.size, self.font = ch, box, base, size, font
        self.math = is_math_font(font)
        self.ital, self.bold, self.mono = bool(flags & 2), bool(flags & 16), bool(flags & 8)
        self.line, self.gid = line, gid
        self.furn = False  # a page number alone on its line in the head or foot band


class Unit:
    """One character of the page's text layer after folding (a ligature is several units that
    share one glyph); `p` is its symbol (a letter or digit, case-folded) or empty; `new` says a
    new word starts here."""

    __slots__ = ("g", "k", "new", "p")

    def __init__(self, k: str, p: str, g: Glyph, new: bool) -> None:
        self.k, self.p, self.g, self.new = k, p, g, new


@dataclass
class PageUnits:
    """The page as a stream of `Unit`s with the words they make and the marks around them."""

    width: float
    height: float
    units: list[Unit]
    words: list[tuple[str, list[int]]]
    lines: list[str]  # "L0", "L1", ...: the layout lines that have text, in order
    rules: list[tuple[float, float, float]]
    image_rules: list[tuple[float, float, float]]
    figures: list[BBox]
    pictured: bool
    rules_known: bool
    turned: bool = False
    claimed: list[str | None] = field(default_factory=list)  # block id that holds each unit
    firm: set[int] = field(default_factory=set)  # units held by a firm maths token

    @classmethod
    def of(cls, page: CheckPage) -> PageUnits:
        units: list[Unit] = []
        lines: list[str] = []
        prev: Glyph | None = None
        space = False
        dash_end = False
        for row in page.rows:
            if row.vertical or row.diagonal:  # rotated stamps and margin notes
                continue
            line = len(lines)
            newline = True
            began = False
            furn = is_page_digits("".join(c.c for c in row.chars).strip()) and bool(
                box_zone(row.bbox, page.height, 0.15)
            )
            for c in row.chars:
                if c.blank or c.size < 1:
                    space = space or c.blank
                    continue
                if not began:
                    lines.append(f"L{line}")
                    began = True
                g = Glyph(
                    c.c, (c.x0, c.y0, c.x1, c.y1), c.baseline, c.size, c.font, c.flags, line, c.gid
                )
                g.furn = furn
                new = space or prev is None
                if prev is not None and not new:
                    if newline:
                        new = not dash_end
                    else:
                        gap = g.box[0] - prev.box[2]
                        new = gap > 0.22 * c.size or gap < -2 * c.size
                for ch in fold(c.c):
                    units.append(Unit(ch, symbol_seq(ch)[:1], g, new))
                    new = False
                prev, space, newline = g, False, False
            dash_end = prev is not None and prev.ch in _DASHES and prev.line == line and began
        out = cls(
            page.width,
            page.height,
            units,
            [],
            lines,
            page.rules,
            page.image_rules,
            page.figures,
            page.pictured,
            page.rules_known,
            page.turned,
        )
        out.claimed = [None] * len(units)
        pend = False
        for i, u in enumerate(units):
            pend = pend or u.new  # a gap before a sign (the "(" of "return (A)") ends the word
            if not u.p:
                continue
            if not out.words or pend:
                out.words.append((u.p, [i]))
            else:
                out.words[-1] = (out.words[-1][0] + u.p, out.words[-1][1])
                out.words[-1][1].append(i)
            pend = False
        return out


# ---------------------------------------------------------------------------------- the answer


class Tok:
    """One character of a maths span, with the roles it plays (a subscript of token n, the
    numerator of fraction n, under or over a big operator, an accent) and, once assigned, the
    unit it is tied to. `firm`: the one candidate, or clearly the nearest."""

    __slots__ = ("ch", "firm", "idx", "k", "mv", "nchars", "plain", "roles", "span", "tag", "u")

    def __init__(
        self,
        k: str,
        roles: tuple,
        tag: str,
        plain: bool,
        idx: int,
        ch: str,
        mv: str | None,
        nchars: int,
    ) -> None:
        self.k, self.roles, self.tag, self.plain, self.idx = k, roles, tag, plain, idx
        self.ch, self.mv, self.nchars = ch, mv, nchars
        self.u: int | None = None
        self.firm = False
        self.span: Span

    @property
    def assigned(self) -> bool:
        return self.u is not None


@lru_cache(maxsize=4096)
def _mathml(tex: str, display: bool) -> str | None:
    try:
        return validate.safe_latex_to_mathml(
            read_latex(repair_converter_gaps(tex)),
            "block" if display else "inline",
            keep_upright=True,
        )
    except Exception:  # the converter raises many kinds; a span it cannot read is not checked
        return None


class Span:
    """A maths span of the answer as the tokens of its MathML (`ok` False: it did not convert).
    `skip` names the structure the structural checks leave alone (an accent, a table, a root);
    `overs` the token ranges under an overline; `roots` those under a radical."""

    def __init__(self, tex: str, display: bool, sid: str) -> None:
        self.tex, self.display, self.id = tex, display, sid
        self.toks: list[Tok] = []
        self.skip: set[str] = set()
        self.ok = True
        self.overs: list[tuple[int, int]] = []
        self.roots: list[tuple[int, int]] = []
        self.chem = False
        self._fractions = 0
        ml = _mathml(tex, display)
        if not ml:
            self.ok = False
            return
        root = DET.fromstring(ml, forbid_dtd=True)
        self.chem = "chemical-formula" in (root.get("intent") or "")
        self._walk(root, ())
        for t in self.toks:
            t.span = self

    def _walk(self, n, roles: tuple) -> None:
        tag = n.tag.rsplit("}", 1)[-1]
        if tag in ("mi", "mn", "mo", "mtext"):
            txt = "".join(n.itertext())
            plain = n.get("mathvariant") == "normal" or tag == "mtext" or len(txt) > 1
            for ch in txt:
                if ch in INVISIBLE or ch.isspace():
                    continue
                for k in fold(ch):
                    self.toks.append(
                        Tok(
                            k, roles, tag, plain, len(self.toks), ch, n.get("mathvariant"), len(txt)
                        )
                    )
            return
        kids = list(n)
        if tag in ("msub", "msup", "msubsup") and len(kids) >= 2:
            self._walk(kids[0], roles)
            base = len(self.toks) - 1
            names = ("sub",) if tag == "msub" else ("sup",) if tag == "msup" else ("sub", "sup")
            for name, kid in zip(names, kids[1:], strict=False):
                self._walk(kid, (*roles, (name, base)))
        elif tag == "mfrac" and len(kids) == 2:
            self._fractions += 1
            fid = self._fractions
            self._walk(kids[0], (*roles, ("num", fid)))
            self._walk(kids[1], (*roles, ("den", fid)))
        elif tag in ("munder", "mover", "munderover"):
            base = "".join(kids[0].itertext()).strip()
            if (len(base) == 1 and fold(base) in BIGOPS) or base in (
                "lim",
                "max",
                "min",
                "sup",
                "inf",
            ):
                names = (
                    ("under",)
                    if tag == "munder"
                    else ("over",)
                    if tag == "mover"
                    else ("under", "over")
                )
                self._walk(kids[0], roles)
                for name, kid in zip(names, kids[1:], strict=False):
                    self._walk(kid, (*roles, (name, 0)))
            else:
                self.skip.add("accent")
                a0 = len(self.toks)
                self._walk(kids[0], roles)
                if (
                    tag == "mover"
                    and len(kids) > 1
                    and "".join(kids[1].itertext()).strip() in MACRON
                ):
                    self.overs.append((a0, len(self.toks)))
                for kid in kids[1:]:
                    self._walk(kid, (*roles, ("accent", 0)))
        else:
            if tag == "mtable":
                self.skip.add("table")
            elif tag in ("msqrt", "mroot"):
                self.skip.add("root")
            elif tag == "mmultiscripts":
                self.skip.add("other")
            a0 = len(self.toks)
            for kid in kids:
                self._walk(kid, roles)
            if tag in ("msqrt", "mroot"):
                self.roots.append((a0, len(self.toks)))


MACRON = frozenset("¯‾ˉ̅̄―")


@dataclass(eq=False)
class Word:
    raw: str
    norm: str
    declared: bool = False  # a printed label: aligned and claimed, never `unsupported`


@dataclass(eq=False)
class Block:
    """A stretch of the answer between two block boundaries: its prose words and maths spans in
    order (`items`), the tag of the element it came from (`host`), what it cites (`src_lines`,
    layout line numbers of the text layer the reader was shown, 1-based; `box` a figure's box
    in page points), and whether it is a list item (its marker is drawn by the list)."""

    id: str
    host: str
    items: list[Word | Span] = field(default_factory=list)
    src_lines: tuple[int, ...] = ()
    in_list: bool = False
    labelled: bool = False
    box: BBox | None = None  # the region a printed figure value is held to
    layer: dict[int, BBox] = field(default_factory=dict)  # the lines of the text layer it was shown
    row: str | None = None  # the table row ("r1", ...) a cell block is in

    @property
    def words(self) -> list[Word]:
        return [it for it in self.items if isinstance(it, Word)]

    @property
    def spans(self) -> list[Span]:
        return [it for it in self.items if isinstance(it, Span)]


_BLOCK_TAGS = frozenset(
    {"p", "h1", "h2", "h3", "h4", "h5", "h6", "li", "td", "th", "tr", "figcaption", "caption"}
    | {"aside", "div", "blockquote", "pre", "table", "ul", "ol", "figure", "section", "thead"}
    | {"tbody", "dd", "dt", "dl", "details", "summary"}
)
_CITED = re.compile(r"L(\d+)(?:\s*-\s*L?(\d+))?")
_BOX = re.compile(r"box:\s*(-?[\d.]+)\s*,\s*(-?[\d.]+)\s*,\s*(-?[\d.]+)\s*,\s*(-?[\d.]+)")
# Parts of a figure that are not the page's printed text: its summary, long description,
# facts and data table (plan 2.4 (b)); a printed fact value is the one exception.
_FIGURE_OWN = frozenset({"summary", "long", "facts", "data"})
_NOT_PRINTED = frozenset({"tn", "blank", "checkbox"})


@dataclass(frozen=True)
class Frame:
    """Where an answer's picture boxes are on the page: the whole page's picture size, and the
    row of it the answer's picture starts at (a half). Boxes are `box:x0,y0,x1,y1` in pixels."""

    whole: tuple[int, int] = (0, 0)
    offset_y: int = 0

    def points(self, box: Sequence[float], page: PageUnits) -> BBox | None:
        if self.whole[0] <= 0 or self.whole[1] <= 0:
            return None
        sx, sy = page.width / self.whole[0], page.height / self.whole[1]
        return (
            box[0] * sx,
            (box[1] + self.offset_y) * sy,
            box[2] * sx,
            (box[3] + self.offset_y) * sy,
        )


@dataclass
class Reading:
    """What the checks take from one read of a page: the answer's nodes and report, the text
    layer lines it was shown (number -> box in points) and the frame of its boxes."""

    nodes: Sequence[Node]
    records: Sequence[dict[str, str]] = ()  # the report's left_out, unreadable and too_dense
    page_label: str | None = None
    layer: dict[int, BBox] = field(default_factory=dict)
    frame: Frame = Frame()
    # The `id` of each node whose printed label (`data-label`) the build lost: it is not
    # declared, so the page's line that prints it is flagged as left out (a page with no text
    # layer has no lines: it gets the page's note, `page_reader_build.add_omitted_words_notes`).
    unread: Collection[int] = frozenset()


class _Reader:
    """The answer's nodes as blocks."""

    def __init__(self, page: PageUnits, reading: Reading, first: int) -> None:
        self.page, self.frame, self.layer = page, reading.frame, reading.layer
        self.unread = reading.unread
        self.blocks: list[Block] = []
        self.items: list[Word | Span] = []
        self.first = first
        self.maths = 0
        self.rows = 0
        self.row: str | None = None
        self.boxes: list[BBox] = []  # figures the answer draws, in page points
        self.seen: set[int] = set()  # (the nodes whose label is declared: once each)

    def flush(self, host: str, node: Node | None = None) -> None:
        if self.items:
            b = Block(
                f"b{self.first + len(self.blocks)}",
                host,
                self.items,
                layer=self.layer,
                row=self.row,
            )
            if node is not None:
                self._cite(b, node)
            self.blocks.append(b)
        self.items = []

    def _cite(self, b: Block, node: Node) -> None:
        src = node.attrs.get("data-src", "")
        if src.startswith("box:"):
            return
        lines: list[int] = []
        for m in _CITED.finditer(src):
            lo = int(m.group(1))
            hi = int(m.group(2) or lo)
            lines.extend(range(lo, min(hi, lo + 200) + 1))
        b.src_lines = tuple(lines)

    def read(self, nodes: Iterable[Node | str]) -> None:
        for node in nodes:
            self.node(node, "p", False)
        self.flush("p")

    def text(self, data: str) -> None:
        for prose, tex, display in _pieces(data):
            for w in prose.split():
                norm = symbol_seq(w)
                if norm:
                    self.items.append(Word(w, norm))
            if tex is not None:
                if display:
                    self.flush("p")
                self.items.append(Span(html.unescape(tex), display, f"m{self.maths}"))
                self.maths += 1
                if display:
                    self.flush("p")

    def node(self, node: Node | str, host: str, in_list: bool) -> None:
        if isinstance(node, str):
            self.text(node)
            return
        tag = node.tag
        classes = set(node.classes)
        if tag == "figure" and "tn" not in classes:
            self.figure(node)
            return
        if "tn" in classes:  # (a note's words and label go with the note)
            return
        if (
            classes & _NOT_PRINTED
            or node.attrs.get("data-medium")
            or ("summary" in classes and tag == "p")
        ):
            # (a blank, a checkbox, a summary; handwriting and an image have no glyphs: only
            # the words they hold are not the page's. Their printed labels are)
            self.labels_only(node, host)
            return
        block = tag in _BLOCK_TAGS
        if block:
            self.flush(host)
        start = len(self.blocks)
        label = bool(node.attrs.get("data-label", "").strip()) and id(node) not in self.unread
        listed = in_list or tag in ("ol", "ul")
        if label:  # (read where it stands: `page_reader_build._Walker._label`)
            self.declared(node)
        outer = self.row
        if tag == "tr":
            self.rows += 1
            self.row = f"r{self.rows}"
        for child in node.children:
            self.node(child, tag if block else host, listed)
        if tag == "tr":
            self.flush("td")
            self.row = outer
        if block:
            was = len(self.blocks)
            self.flush(tag, node)
            if tag == "li" and in_list:  # (the block the item's number stands before, and the
                # one that ends it; not every block between, or a dropped number goes unseen)
                for b in self.blocks[start : start + 1] + self.blocks[was:]:
                    b.in_list = True
            if label:  # (the block its label starts, and the one that ends it)
                for b in self.blocks[start : start + 1] + self.blocks[was:]:
                    b.labelled = True

    def declared(self, node: Node) -> None:
        """`node`'s printed label (`data-label`), as declared words, once: the label the build
        read (`Reading.unread`: one it lost is not declared, so its line is a line left out)."""
        if id(node) in self.unread or id(node) in self.seen:
            return
        self.seen.add(id(node))
        for w in node.attrs.get("data-label", "").split():
            norm = symbol_seq(w)
            if norm:
                self.items.append(Word(w, norm, declared=True))

    def labels_only(self, node: Node, host: str) -> None:
        """The printed labels in a part whose words the checks do not read as the page's (and
        in its parts, a note's excepted), none of its words: the build decides which it shows
        (`Reading.unread`), so the checks do not keep a copy of its rules. A block's label is a
        block of its own; an inline one joins the words around it. A part with no label to
        declare leaves the blocks as they are."""
        if "tn" in node.classes:
            return
        self.label_only(node, host)
        for child in node.children:
            if isinstance(child, Node):
                self.labels_only(child, host)

    def label_only(self, node: Node, host: str) -> None:
        """`node`'s own printed label, if the build read it and it is not declared yet: a
        block's is a block of its own, an inline one joins the words around it."""
        if not node.attrs.get("data-label", "").strip():
            return
        if id(node) in self.unread or id(node) in self.seen:
            return
        if node.tag not in _BLOCK_TAGS:
            self.declared(node)
            return
        self.flush(host)
        self.declared(node)
        was = len(self.blocks)
        self.flush(node.tag, node)
        for b in self.blocks[was:]:
            b.labelled = True  # (all its words are declared labels)

    def figure(self, node: Node) -> None:
        """A figure: its box is figure text for the omission count; its caption is printed
        text; a fact value marked printed is held to the glyphs inside the box (a handwritten or
        image picture, `data-medium`, has none: its facts and tables are not); the rest is the
        reader's own description and is not the page's, but for its printed labels."""
        self.flush("p")
        box = None
        m = _BOX.search(node.attrs.get("data-src", ""))
        if m:
            box = self.frame.points([float(v) for v in m.groups()], self.page)
            if box is not None:
                self.boxes.append(box)
        tables = node.find("table")
        table_image = node.attrs.get("data-role") == "table-image"
        # (a table the page prints is lifted out of any figure, a decoration's too:
        # `page_reader_build._Walker._lift_tables`)
        lifted = table_image or any("data" not in t.classes for t in tables)
        decoration = node.attrs.get("data-role") == "decoration" and not lifted
        # (the figure's printed label and its data table's start its caption, as the build
        # reads them: `page_reader_build._Walker._figure_content`; a lifted table reads its
        # own; a label the build does not show is in `unread`)
        for host in [node, *([] if lifted else [t for t in tables if _has_cells(t)])]:
            self.declared(host)
        for child in node.children:
            if isinstance(child, str):
                continue
            classes = set(child.classes)
            if child.tag in ("figcaption", "caption"):
                self.node(child, "figcaption", False)
            elif decoration:  # (the build keeps a decoration's label and caption)
                self.labels_only(child, "figcaption")
            elif (
                box is not None
                and not node.attrs.get("data-medium")  # (a drawn or pictured one has no glyphs)
                and child.tag == "ul"
                and "facts" in classes
            ):
                for item in child.find("li"):
                    if item.attrs.get("data-basis") == "printed":
                        self.printed(item, box)
                self.labels_only(child, "figcaption")
            elif child.tag == "table" and (table_image or "data" not in classes):
                if node.attrs.get("data-medium"):  # (in a drawn or pictured one: no glyphs)
                    self.labels_only(child, "p")
                else:
                    self.node(child, "p", False)  # a table the page prints, inside its figure
            elif (child.tag in ("div", "ul", "p", "table") and classes & _FIGURE_OWN) or (
                child.tag == "div" and "long" in classes
            ):
                self.labels_only(child, "figcaption")  # (the reader's words; their labels)
            else:
                self.descend(child)
        self.flush("figcaption")  # (a label with no caption to start)

    def descend(self, node: Node) -> None:
        """A nested part of a figure: the caption the reader wrote for it is read; of the rest,
        only the printed labels."""
        if "tn" in node.classes:
            return
        self.label_only(node, "figcaption")
        for child in node.children:
            if isinstance(child, Node) and child.tag in ("figcaption", "caption"):
                self.node(child, "figcaption", False)
            elif isinstance(child, Node):
                self.labels_only(child, "figcaption")

    def printed(self, item: Node, box: BBox) -> None:
        self.flush("p")
        self.node_words(item)
        before = len(self.blocks)
        self.flush("li", item)
        for b in self.blocks[before:]:
            b.box = box

    def node_words(self, item: Node) -> None:
        for child in item.children:
            if isinstance(child, str):
                self.text(child)
            else:
                self.node_words(child)


def _has_cells(table: Node) -> bool:
    """Does the table have a cell (a table with none is dropped, its label with it)?"""
    rows = [g for g in table.children if isinstance(g, Node)]
    rows += [r for g in rows if g.tag in ("thead", "tbody") for r in g.find("tr")]
    return any(r.tag == "tr" and (r.find("td") or r.find("th")) for r in rows)


def _pieces(data: str) -> Iterator[tuple[str, str | None, bool]]:
    """A string as (prose, maths, display) steps: the prose before a span and the span's LaTeX
    (None for the prose after the last one)."""
    pos = 0
    for found in formulas(data):
        yield data[pos : found.start], found.latex, found.display
        pos = found.end
    if pos < len(data):
        yield data[pos:], None, False


# --------------------------------------------------------------------------------- alignment


@dataclass
class Flag:
    """One thing the alignment found. `detail` holds words and characters of the page and of
    the answer: it stays in memory for a measurement script and is never recorded."""

    kind: PageCheckKind
    part: PageCheckPart
    block: Block | None = None
    span: Span | None = None
    units: list[int] = field(default_factory=list)
    detail: str = ""
    line: int | None = None


def lis(pairs: list[tuple[int, int]]) -> list[tuple[int, int]]:
    """The longest chain of (a, b) pairs, sorted by a, with b strictly increasing."""
    tails: list[int] = []
    idx: list[int] = []
    prev: list[int | None] = [None] * len(pairs)
    for i, (_, b) in enumerate(pairs):
        j = bisect.bisect_left(tails, b)
        if j == len(tails):
            tails.append(b)
            idx.append(i)
        else:
            tails[j] = b
            idx[j] = i
        prev[i] = idx[j - 1] if j else None
    out: list[tuple[int, int]] = []
    i = idx[-1] if idx else None
    while i is not None:
        out.append(pairs[i])
        i = prev[i]
    return out[::-1]


_MARKER = re.compile(
    r"^[(\[]?(?:\d{1,3}|[A-Za-z]|[ivxlcdm]{1,6}|[IVXLCDM]{1,6})(?:\.\d{1,3})*[.):\]]?$"
)
_BULLETS = frozenset("•◦▪▫■□●○‣⁃∙·–—*-∗†‡§▶►▸▹▻➢➤◆◇♦❖✓✔")


class Alignment:
    """The alignment of one page's answer with its glyphs."""

    def __init__(
        self,
        page: PageUnits,
        blocks: Sequence[Block],
        *,
        hidden: Collection[int] = (),
        declared: Collection[tuple[BBox, str]] = (),
        page_label: str | None = None,
    ) -> None:
        self.pg = page
        self.blocks = list(blocks)
        self.flags: list[Flag] = []
        self.region: dict[str, tuple[int, int] | None] = {}
        self.how: dict[str, str] = {}
        self.exempt: list[str] = []
        self.word_units: dict[str, list[list[int]]] = {}  # per block: the units of each word
        self.U = page.units
        self.hidden = set(hidden)  # glyph ids layout let go of on purpose
        self.declared = list(declared)  # boxes of the report's `left_out` entries and figures
        self.page_label = re.sub(r"\W", "", (page_label or "").casefold())
        self.blocks_by_id = {b.id: b for b in self.blocks}
        for b in self.blocks:  # an edited copy of the blocks may be aligned again
            for sp in b.spans:
                for t in sp.toks:
                    t.u, t.firm = None, False
        self.bcount: Counter[tuple[str, ...]] = Counter()
        self.bpos: dict[tuple[str, ...], int] = {}
        W = [w[0] for w in page.words]
        for n in (1, 2, 3):
            for i in range(len(W) - n + 1):
                self.bcount[tuple(W[i : i + n])] += 1
        for n in (1, 2, 3):
            for i in range(len(W) - n + 1):
                if self.bcount[tuple(W[i : i + n])] == 1:
                    self.bpos[tuple(W[i : i + n])] = i
        self.acount: Counter[tuple[str, ...]] = Counter()
        for b in self.blocks:
            W2 = [w.norm for w in b.words]
            for n in (1, 2, 3):
                for i in range(len(W2) - n + 1):
                    self.acount[tuple(W2[i : i + n])] += 1
        self.no_text_layer = len(self.U) < 20
        self.accounted = 0
        self.run()

    # ---------------------------------------------------------------- the pieces of the run
    def flag(
        self,
        kind: PageCheckKind,
        part: PageCheckPart,
        b: Block | None,
        span: Span | None = None,
        units: Iterable[int] = (),
        detail: str = "",
    ) -> Flag:
        units = list(units)
        f = Flag(kind, part, b, span, units, detail, self.U[units[0]].g.line if units else None)
        self.flags.append(f)
        return f

    def run(self) -> None:
        if self.no_text_layer:  # no text layer on this page: nothing to align to
            for b in self.blocks:
                self.exempt.append(b.id)
                self.region[b.id] = None
            return
        later: list[Block] = []
        for b in self.blocks:
            if b.box is not None:
                self.region[b.id] = self.inside(b.box)
                self.how[b.id] = "box"
                continue
            seeds = self.seeds(b)
            if seeds:
                chain = lis(sorted({(a, bb) for a, bb, _ in seeds}))
                self.region[b.id] = self.span_of(b, chain)
                self.how[b.id] = "seed"
            else:
                later.append(b)
        for b in self.blocks:
            region = self.region.get(b.id)
            if region is not None:
                self.align(b, *region)
        prev_end = 0
        for b in self.blocks:
            if b.id in self.region:
                ids = [
                    i for i in range(*(self.region[b.id] or (0, 0))) if self.pg.claimed[i] == b.id
                ]
                if ids:
                    prev_end = ids[-1] + 1
                continue
            w = self.repeat_seed(
                b, prev_end
            )  # a repeated word: the occurrence next after the previous block
            how = "repeat"
            if w is None:
                w = self.bag_window(b, prev_end)  # nothing to seed on: a character bag
                how = "bag"
            if w:
                self.region[b.id], self.how[b.id] = w, how
                self.align(b, *w)
                ids = [i for i in range(*w) if self.pg.claimed[i] == b.id]
                prev_end = ids[-1] + 1 if ids else w[1]
            else:
                self.region[b.id] = None
                self.unplaced(b)
        self.cited()
        self.account()

    def inside(self, box: BBox) -> tuple[int, int] | None:
        """The unit range whose glyphs lie inside a figure's box (a printed value's window)."""
        ids = [i for i, u in enumerate(self.U) if _within(u.g.box, box)]
        return (ids[0], ids[-1] + 1) if ids else None

    def seeds(self, b: Block) -> list[tuple[int, int, int]]:
        W = [w.norm for w in b.words]
        out: list[tuple[int, int, int]] = []
        for n in (3, 2, 1):
            for i in range(len(W) - n + 1):
                g = tuple(W[i : i + n])
                if self.acount[g] == 1 and g in self.bpos and (n > 1 or len(g[0]) >= 4):
                    out.append((i, self.bpos[g], n))
        return out

    def span_of(self, b: Block, seeds: list[tuple[int, int]]) -> tuple[int, int]:
        """The unit range around the chain of seeds (word index in the block, in the stream)."""
        a0, b0 = seeds[0]
        a1, b1 = seeds[-1]
        n_words = len(self.pg.words)
        lo = max(0, b0 - int(3 + 1.6 * a0))
        hi = min(n_words - 1, b1 + int(3 + 1.6 * (len(b.words) - a1)))
        return self.pg.words[lo][1][0], self.pg.words[hi][1][-1] + 1

    def repeat_seed(self, b: Block, prev_end: int) -> tuple[int, int] | None:
        W, claimed = self.pg.words, self.pg.claimed
        best: tuple[int, str, list[int]] | None = None
        for i, w in enumerate(b.words):
            if len(w.norm) < 3:
                continue
            occ = [j for j, pw in enumerate(W) if pw[0] == w.norm and claimed[pw[1][0]] is None]
            if occ and (best is None or len(occ) < len(best[2])):
                best = (i, w.norm, occ)
        if best is None:
            return None
        i, _, occ = best
        after = [j for j in occ if W[j][1][0] >= prev_end]
        return self.span_of(b, [(i, (after or occ)[0])])

    def bag_window(self, b: Block, prev_end: int) -> tuple[int, int] | None:
        need: Counter[str] = Counter()
        for w in b.words:
            need.update(w.norm)
        for sp in b.spans:
            need.update(t.k.casefold() for t in sp.toks)
        n = sum(need.values())
        if not n:
            return None
        free = [i for i, c in enumerate(self.pg.claimed) if c is None]
        length = int(1.15 * n) + 2
        win: Counter[str] = Counter()
        ov = 0
        best: tuple[float, tuple[int, int, int] | None] = (-1, None)

        def key(i: int) -> str:
            return self.U[i].p or self.U[i].k.casefold()

        scale = max(1, len(self.U) / 1000)
        for j, i in enumerate(free):
            k = key(i)
            if win[k] < need[k]:
                ov += 1
            win[k] += 1
            if j >= length:
                k0 = key(free[j - length])
                win[k0] -= 1
                if win[k0] < need[k0]:
                    ov -= 1
            if j >= length - 1 or j == len(free) - 1:
                st = free[max(0, j - length + 1)]
                near = 1e-4 * (st - prev_end) if st >= prev_end else 1e-2 + 1e-4 * (prev_end - st)
                sc = ov - near / scale
                if sc > best[0]:
                    best = (sc, (st, free[j] + 1, ov))
        if best[1] is None or best[1][2] < 0.7 * n:
            return None
        return best[1][0], best[1][1]

    def unplaced(self, b: Block) -> None:
        if (
            self.pg.pictured or self.no_text_layer
        ):  # a picture's content has no glyphs to be held to
            self.exempt.append(b.id)
            return
        if [w for w in b.words if not w.declared]:
            self.flag("unsupported", "words", b, detail="block not placed")

    def align(self, b: Block, u0: int, u1: int) -> None:
        U, claimed = self.U, self.pg.claimed
        bw: list[list] = []
        pend = False
        for i in range(u0, u1):
            if claimed[i] is not None:
                pend = True
                continue
            pend = pend or U[i].new
            if not U[i].p:
                continue
            if not bw or pend or i - bw[-1][1][-1] > 3:
                bw.append([U[i].p, [i]])
            else:
                bw[-1][0] += U[i].p
                bw[-1][1].append(i)
            pend = False
        aw = b.words
        got: list[list[int]] = [[] for _ in aw]  # unit indices matched per answer word
        sm = SequenceMatcher(None, [w.norm for w in aw], [w[0] for w in bw], autojunk=False)
        i0 = j0 = 0
        for blk in sm.get_matching_blocks():
            for d in range(blk.size):
                got[blk.a + d] = list(bw[blk.b + d][1])
            ra, rb = list(range(i0, blk.a)), list(range(j0, blk.b))
            if ra and rb:  # characters inside the unmatched stretch
                A = "".join(aw[i].norm for i in ra)
                owner = [i for i in ra for _ in aw[i].norm]
                B = "".join(bw[j][0] for j in rb)
                bu = [u for j in rb for u in bw[j][1]]
                for m in SequenceMatcher(None, A, B, autojunk=False).get_matching_blocks():
                    if m.size >= 2 or (m.size == 1 and len(aw[owner[m.a]].norm) == 1):
                        for d in range(m.size):
                            got[owner[m.a + d]].append(bu[m.b + d])
            i0, j0 = blk.a + blk.size, blk.b + blk.size
        self.word_units[b.id] = got
        for us in got:
            for u in us:
                claimed[u] = b.id
        bad: list[list[int]] = []
        run: list[int] = []
        for k, (w, us) in enumerate(zip(aw, got, strict=True)):
            if len(us) < 0.6 * len(w.norm) and not w.declared:
                run.append(k)
            elif run:
                bad.append(run)
                run = []
        if run:
            bad.append(run)
        for r in bad:
            near = next((got[k][0] for k in range(r[0] - 1, -1, -1) if got[k]), None)
            if near is None:
                near = next((got[k][0] for k in range(r[-1] + 1, len(aw)) if got[k]), None)
            self.flag(
                "unsupported",
                "words",
                b,
                units=[] if near is None else [near],
                detail=f"{len(r)} word(s): " + " ".join(aw[k].raw for k in r)[:80],
            )
        # the maths runs between matched words: a slot is the units of a word or a span
        slots: list[list[int] | Span] = []
        wi = 0
        for it in b.items:
            if isinstance(it, Word):
                slots.append(got[wi])
                wi += 1
            else:
                slots.append(it)
        k = 0
        while k < len(slots):
            if not isinstance(slots[k], Span):
                k += 1
                continue
            e = k
            while e < len(slots) and isinstance(slots[e], Span):
                e += 1
            before = [max(s) for s in slots[:k] if not isinstance(s, Span) and s]
            after = [min(s) for s in slots[e:] if not isinstance(s, Span) and s]
            left = before[-1] if before else None
            right = after[0] if after else None
            toks = [t for s in slots[k:e] if isinstance(s, Span) and s.ok for t in s.toks]
            if toks:
                lo = left + 1 if left is not None else u0
                hi = right if right is not None else u1
                pool = [i for i in range(lo, hi) if claimed[i] is None and U[i].k not in INVISIBLE]
                cap = 4 * len(toks) + 12
                if len(pool) > cap and not (left is not None and right is not None):
                    pool = pool[:cap] if left is not None else pool[-cap:]
                anchor = (
                    "both"
                    if left is not None and right is not None
                    else "left"
                    if left is not None
                    else "right"
                    if right is not None
                    else "none"
                )
                self.assign(b, toks, pool, anchor)
            k = e

    def assign(self, b: Block, toks: list[Tok], pool: list[int], anchor: str) -> None:
        """Tie the tokens of a run of spans to the unclaimed glyphs of the gap, nearest first by
        where each should be; no order inside a span. A token that is the one candidate, or
        clearly the nearest, is firm; any other pairing is made but is not trusted."""
        U, m, n = self.U, len(pool), len(toks)
        # the expected place of each token in the pool: spread over it when both ends are
        # anchored, else packed against the anchor
        if anchor in ("both", "none"):
            exp = [(i + 0.5) / n * m - 0.5 for i in range(n)]
        elif anchor == "left":
            exp = [float(i) for i in range(n)]
        else:
            exp = [float(m - n + i) for i in range(n)]
        by: dict[str, list[int]] = defaultdict(list)
        for r, u in enumerate(pool):
            by[U[u].k].append(r)
        tk = Counter(t.k for t in toks)
        tu: dict[int, int] = {}
        gu: dict[int, int] = {}
        for i, t in enumerate(toks):  # anchors: a character once in the span and once in the pool
            if tk[t.k] == 1 and len(by.get(t.k, [])) == 1:
                tu[i] = by[t.k][0]
                gu[by[t.k][0]] = i
        anch = sorted(tu.items())

        def expect(i: int) -> float:  # between the neighbouring anchors, else packed against one
            a1 = next(((a, r) for a, r in reversed(anch) if a < i), None)
            a2 = next(((a, r) for a, r in anch if a > i), None)
            if a1 and a2:
                return a1[1] + (i - a1[0]) * (a2[1] - a1[1]) / (a2[0] - a1[0])
            if a1:
                return a1[1] + (i - a1[0])
            if a2:
                return a2[1] - (a2[0] - i)
            return exp[i]

        ex = [expect(i) for i in range(n)]
        pairs = sorted(
            (abs(ex[i] - r), i, r)
            for i, t in enumerate(toks)
            if i not in tu
            for r in by.get(t.k, [])
            if r not in gu
        )
        for _, i, r in pairs:
            if i not in tu and r not in gu:
                tu[i] = r
                gu[r] = i
        for i, r in tu.items():
            t = toks[i]
            cand = by[t.k]
            d = abs(ex[i] - r)
            other = min((abs(ex[i] - c) for c in cand if c != r), default=99)
            t.u = pool[r]
            self.pg.claimed[pool[r]] = b.id
            t.firm = len(cand) == 1 or (len(cand) == tk[t.k] and other - d >= 2.0)
            if t.firm:
                self.pg.firm.add(pool[r])

    # --------------------------------------------------------------------- the accounting
    def cited(self) -> None:
        """A block that cites lines of the text layer, whose words the alignment finds
        elsewhere on the page."""
        if self.pg.turned:  # the boxes of a turned page are not where its lines read
            return
        for b in self.blocks:
            boxes = [b.layer[n] for n in b.src_lines if n in b.layer]
            if not boxes:
                continue
            mine = [i for i, c in enumerate(self.pg.claimed) if c == b.id and self.U[i].p]
            if len(mine) < 8:
                continue
            out = [i for i in mine if not any(_within(self.U[i].g.box, box, 3.0) for box in boxes)]
            if len(out) > 0.8 * len(mine):
                self.flag(
                    "src-contradicted",
                    "src",
                    b,
                    units=out[:1],
                    detail=f"{len(out)} of {len(mine)} letters outside the cited lines",
                )

    def account(self) -> None:
        """The omitted lines: every layout line with a word or a run of maths no block holds."""
        U, pg = self.U, self.pg
        lines: dict[int, list[int]] = defaultdict(list)
        for i, u in enumerate(U):
            lines[u.g.line].append(i)
        self.accounted = 0
        marker_ok = self._marker_runs(lines)
        word_of = {i: w for w, (_, ids) in enumerate(pg.words) for i in ids}
        for ln in range(len(pg.lines)):
            ids = lines.get(ln, [])
            words = [i for i in ids if self._named(i)]
            if not words and not any(self._math_unit(i) for i in ids):
                self.accounted += 1
                continue
            # a word is lost when under half of its letters on this line are held (the left-over
            # letter of a word the answer changed is not a line left out)
            mine: dict[int, list[int]] = defaultdict(list)
            for i in words:
                mine[word_of.get(i, -i - 1)].append(i)
            unheld = [
                i
                for ids_ in mine.values()
                if sum(pg.claimed[i] is not None or i in marker_ok for i in ids_) < 0.5 * len(ids_)
                for i in ids_
            ]
            runs = self._math_runs(ids)
            # a run of maths no token holds is left out; one held but with no firm token is
            # not accounted for either, but nothing says it was left out
            lost = [r for r in runs if sum(pg.claimed[i] is not None for i in r) < 0.5 * len(r)]
            unfirm = [r for r in runs if not any(i in pg.firm for i in r)]
            if unheld or lost:
                part = "words" if unheld else "maths"
                self.flags.append(
                    Flag(
                        "omitted",
                        part,
                        None,
                        None,
                        unheld or lost[0],
                        "".join(U[i].k for i in (unheld or lost[0]))[:60],
                        ln,
                    )
                )
            elif not unfirm:
                self.accounted += 1

    def _exempt(self, i: int) -> bool:
        u = self.U[i]
        g = u.g
        if g.gid in self.hidden or g.furn:
            return True
        cx, cy = (g.box[0] + g.box[2]) / 2, (g.box[1] + g.box[3]) / 2
        if any(x0 <= cx <= x1 and y0 <= cy <= y1 for x0, y0, x1, y1 in self.pg.figures):
            return True
        return any(_within(g.box, box, 1.0) for box, _ in self.declared)

    def _named(self, i: int) -> bool:
        """A glyph the line is accounted by its word: a letter or digit in a text font."""
        u = self.U[i]
        return bool(u.p) and not u.g.math and not self._exempt(i)

    def _math_unit(self, i: int) -> bool:
        u = self.U[i]
        return u.g.math and u.p != "" and not self._exempt(i)

    def _math_runs(self, ids: list[int]) -> list[list[int]]:
        """Runs of maths glyphs on a line that hold a named character, split where the gap
        is wide (a run of the line's maths is one span)."""
        runs: list[list[int]] = []
        for i in ids:
            u = self.U[i]
            if (
                not u.g.math
                or u.k in BRACKETS
                or unknown(u.k)
                or u.k in INVISIBLE
                or self._exempt(i)
            ):
                continue
            last = self.U[runs[-1][-1]].g if runs else None
            near = (
                last is not None
                and u.g.line == last.line
                and i - runs[-1][-1] <= 3
                and u.g.box[0] - last.box[2] <= 0.8 * u.g.size
            )
            if near:
                runs[-1].append(i)
            else:
                runs.append([i])
        return [r for r in runs if any(self.U[i].p for i in r)]

    def _marker_runs(self, lines: dict[int, list[int]]) -> set[int]:
        """The list numbers and bullets the answer draws as markup: the first word of a line
        whose next held glyph belongs to a list item (or a labelled block), a number, a letter or
        a bullet. Also the page's own label, where the report names one."""
        out: set[int] = set()
        for ids in lines.values():
            first = [i for i in ids if self.U[i].k not in INVISIBLE]
            if not first:
                continue
            run = [first[0]]
            for i in first[1:]:
                if self.U[i].new:
                    break
                run.append(i)
            text = "".join(self.U[i].k for i in run)
            held = next((self.pg.claimed[i] for i in first[len(run) :] if self.pg.claimed[i]), None)
            owner = self.blocks_by_id.get(held) if held else None
            if (
                owner is not None
                and (owner.in_list or owner.labelled)
                and (text in _BULLETS or _MARKER.match(text))
                and all(self.pg.claimed[i] is None for i in run)
            ):
                out.update(run)
            if self.page_label and re.sub(r"\W", "", text.casefold()) in (
                self.page_label,
                "page" + self.page_label,
            ):
                out.update(run)
        return out


def _within(box: BBox, outer: BBox, slack: float = 0.0) -> bool:
    cx, cy = (box[0] + box[2]) / 2, (box[1] + box[3]) / 2
    return outer[0] - slack <= cx <= outer[2] + slack and outer[1] - slack <= cy <= outer[3] + slack


# Reasons layout let a glyph go for that say the answer need not hold it (the others, "image_page",
# "page_kept", "deck_step" and "page_failed", say the page was not read by layout at all).
_LET_GO = (
    "hidden",
    "covered",
    "contents",
    "teacher_tag",
    "figure_text",
    "deck_furniture",
    "furniture",
    "repeated_header",
)


def _declared(reading: Reading, page: PageUnits) -> list[tuple[BBox, str]]:
    """The boxes the answer's report names as left out, unreadable or too dense: lines it cites
    (`L3`, `L3-L7`, `L12,L14`) through the text layer it was shown, boxes through its frame."""
    out: list[tuple[BBox, str]] = []
    for rec in reading.records:
        where = rec.get("where", "")
        m = _BOX.search(where)
        if m:
            box = reading.frame.points([float(v) for v in m.groups()], page)
            if box is not None:
                out.append((box, "box"))
            continue
        for m2 in _CITED.finditer(where):
            lo = int(m2.group(1))
            hi = int(m2.group(2) or lo)
            out.extend(
                (reading.layer[n], "line")
                for n in range(lo, min(hi, lo + 200) + 1)
                if n in reading.layer
            )
    return out


@dataclass
class Prepared:
    """One page's answer read as blocks, ready to align: `align()` aligns it (a measurement may
    align an edited copy of `blocks` instead)."""

    page: CheckPage
    blocks: list[Block]
    hidden: set[int]
    declared: list[tuple[BBox, str]]
    label: str | None

    def align(self, blocks: Sequence[Block] | None = None) -> Alignment:
        return Alignment(
            PageUnits.of(self.page),
            self.blocks if blocks is None else blocks,
            hidden=self.hidden,
            declared=self.declared,
            page_label=self.label,
        )


def prepare(
    page: CheckPage,
    readings: Sequence[Reading],
    lost: Mapping[str, Collection[int]] | None = None,
) -> Prepared:
    """Read every reading of one page (one for a whole page, two for halves) as blocks.
    `lost`: the page's ledger (`PageLedger.lost`), the glyphs layout let go of."""
    units = PageUnits.of(page)
    blocks: list[Block] = []
    declared: list[tuple[BBox, str]] = []
    label = None
    for reading in readings:
        rd = _Reader(units, reading, len(blocks))
        rd.read(reading.nodes)
        blocks += rd.blocks
        declared += _declared(reading, units) + [(b, "figure") for b in rd.boxes]
        label = label or reading.page_label
    hidden: set[int] = set()
    for reason in _LET_GO:
        hidden |= set((lost or {}).get(reason, ()))
    return Prepared(page, blocks, hidden, declared, label)


def align_page(
    page: CheckPage,
    readings: Sequence[Reading],
    lost: Mapping[str, Collection[int]] | None = None,
) -> Alignment:
    """Align the readings of one page with the page's text layer (`prepare`, then `align`)."""
    return prepare(page, readings, lost).align()

"""The finished page as two lists of lines, for a check that compares it with the picture
(`pipeline.second_look`).

`list_pages` reads the student's HTML and gives, for each page of the PDF, what is shown
(`PageLines.text`: `#` headings, `| a | b |` table rows, maths between `$` signs) and what a
screen reader says (`PageLines.listen`, the Listen transcript with every table row). Each line
keeps the id of the element it was made from, so a finding about a line can be put on its fix.

The product's own words are left out: they are on no page, and a check that compares the page with
its picture would report them. The trial of the check read pages written in this form
(docs/page-reader.md, "The second look"), so a change to it is a change to what was measured.
"""

from __future__ import annotations

import re
from collections.abc import Collection, Iterator, Mapping
from dataclasses import dataclass, field, replace

from readablestem.pipeline import listening
from readablestem.pipeline.inline_text import NOTE_AFTER, NOTE_BEFORE, NOTE_CLASS
from readablestem.pipeline.listening import Node

NOT_TRANSCRIBED = "[region not transcribed]"
# Said at the end of a line whose words are printed on two pages, on both of them.
RUNS_ON = "[this runs over a page break: part of it is printed on the page before or after]"

# The class on every element made of the product's own words (`assemble.AUTHORED_CLASS`).
_AUTHORED = "readablestem"
_OWN_CLASSES = frozenset(
    {
        "notice", "about", "flag-note", "flag-label", "image-page-note", "draft-mark",
        "skip-link", "unread-parts-note", "checked-notice", "toc-details", "toc-title",
    }
)  # fmt: skip
_DROPPED_TAGS = frozenset({"head", "script", "style", "template", "noscript", "nav", "title", "hr"})
_DEFAULT_TITLE = "Converted document"
_BLOCKS = frozenset(
    {
        "p", "div", "section", "article", "aside", "blockquote", "main", "header", "footer",
        "details", "summary", "h1", "h2", "h3", "h4", "h5", "h6", "ul", "ol", "li", "dl", "dt",
        "dd", "table", "figure", "figcaption", "pre", "caption", "address",
    }
)  # fmt: skip
_HOLDS_BLOCKS = frozenset({"ul", "ol", "table", "div", "pre", "figure", "p"})
_HEADINGS = {f"h{n}": n for n in range(1, 7)}
_EMPHASIS = {"strong": "**", "b": "**", "em": "*", "i": "*"}
_SPACE = re.compile(r"[ \t\r\f\v\n]+")
_ELEMENT_ID = re.compile(r"p(\d+)-e\d+")
_MARKER_ID = re.compile(r"pagebreak-(\d+)")


@dataclass(frozen=True)
class Line:
    """One line, and the id of the element it was made from ("" for none)."""

    text: str
    element: str = ""


@dataclass
class PageLines:
    text: list[Line] = field(default_factory=list)
    listen: list[Line] = field(default_factory=list)


def list_pages(
    html: str,
    speeches: Mapping[str, str] | None = None,
    *,
    later: Mapping[str, Collection[int]] | None = None,
) -> dict[int, PageLines]:
    """The lines of every page (0-based) of a converted document. `speeches`: the stored spoken
    readings, by element id. `later`: element id -> the further pages its words run on to; its
    lines stand on those pages too, first, each marked `RUNS_ON`."""
    tree = listening.parse(html)
    main = next((n for n in _nodes(tree.root) if n.tag == "main"), tree.root)
    pages: dict[int, PageLines] = {}
    for marked, part in _parts(main):
        number = marked if marked is not None else _first_page(part)
        if number is None:
            continue
        clean = replace(part, children=_cleaned(part.children))
        written = _Writer()
        written.blocks(clean)
        lines = pages.setdefault(number, PageLines())
        lines.text += written.lines
        lines.listen += [
            Line(item.say.strip(), item.anchor)
            for item in listening.said_of(tree, clean, speeches)
            if item.say.strip()
        ]
    for element, further in (later or {}).items():
        _run_on(pages, element, further)
    return pages


def _run_on(pages: dict[int, PageLines], element: str, further: Collection[int]) -> None:
    for view in ("text", "listen"):
        held: list[Line] = []
        for lines in list(pages.values()):
            own = getattr(lines, view)
            for i, line in enumerate(own):
                if line.element == element and not line.text.endswith(RUNS_ON):
                    own[i] = replace(line, text=f"{line.text} {RUNS_ON}")
                    held.append(own[i])
        for number in further:
            if number in pages:
                getattr(pages[number], view)[:0] = held


# ------------------------------------------------------------------------------ the pages apart


def _nodes(node: Node) -> Iterator[Node]:
    for child in node.children:
        if isinstance(child, Node):
            yield child
            yield from _nodes(child)


def _page_of(element_id: str) -> int | None:
    found = _ELEMENT_ID.fullmatch(element_id)
    return int(found[1]) - 1 if found else None


def _first_page(part: Node) -> int | None:
    return next((p for n in _nodes(part) if (p := _page_of(n.get("id"))) is not None), None)


def _marker(node: Node) -> int | None:
    """The page a page marker starts; None for every other element."""
    if not node.has_class("pagebreak"):
        return None
    ids = (_MARKER_ID.fullmatch(n.get("id")) for n in _nodes(node))
    return next((int(found[1]) - 1 for found in ids if found), None)


def _parts(node: Node) -> list[tuple[int | None, Node]]:
    """The element cut at the page markers inside it, wherever they stand: (the page the marker
    before the part starts, None before the first marker; a copy of the element with the part's
    children). A numbered list goes on counting in its next part."""
    parts: list[tuple[int | None, Node]] = []
    page: int | None = None
    now = replace(node, children=[])
    entries = 0

    def cut(starts: int | None) -> None:
        nonlocal now, page
        parts.append((page, now))
        page = starts
        attrs = dict(node.attrs)
        if node.tag == "ol":
            first = int(node.get("start")) if node.get("start").lstrip("-").isdigit() else 1
            attrs["start"] = str(first + entries)
        now = Node(node.tag, attrs)

    for child in node.children:
        if isinstance(child, str):
            now.children.append(child)
            continue
        starts = _marker(child)
        if starts is not None:
            cut(starts)
            continue
        for i, (at, piece) in enumerate(_parts(child)):
            if i:
                cut(at)
            now.children.append(piece)
        entries += child.tag == "li"
    parts.append((page, now))
    return parts


# ------------------------------------------------------------------------- without our own words


def _cleaned(children: list[Node | str]) -> list[Node | str]:
    """The children with the product's own words taken out or put in the neutral form."""
    out: list[Node | str] = []
    for child in children:
        out += [child] if isinstance(child, str) else _clean(child)
    return out


def _clean(node: Node) -> list[Node | str]:
    classes = set(node.get("class").split())
    if (
        node.tag in _DROPPED_TAGS
        or classes & _OWN_CLASSES
        or node.get("id") in ("checked-notice", "about-conversion")
        or node.get("aria-hidden") == "true"
        or "hidden" in node.attrs
        or (_AUTHORED in classes and ("pagebreak" in classes or node.tag in ("details", "summary")))
        or (node.get("id") == "main-content" and _words(node) == _DEFAULT_TITLE)
    ):
        return []
    if "backlink" in classes:  # (tells Listen that the number before a footnote is its mark)
        return [Node("a", {"role": "doc-backlink", "aria-hidden": "true"})]
    if NOTE_CLASS in classes or "medium-note" in classes:
        said = _words(node).removeprefix(NOTE_BEFORE.strip()).removesuffix(NOTE_AFTER.strip())
        return _in_place(node, f"[note: {said.strip()}]")
    if node.tag == "math":  # (its text is its own: nothing of ours stands in it)
        return [node]
    if "flagged-inline" in classes:
        kept = _cleaned(node.children)
        if len(kept) == len(node.children):  # "[unreadable character]": a gap, kept as text
            return kept
        held = " ".join(_words(n) if isinstance(n, Node) else n for n in kept).strip()
        return [f"[maths not converted: {held}]" if held else "[maths not converted]"]
    if "flagged" in classes:
        return [replace(node, attrs={"id": node.get("id")}, children=_original(node.children))]
    kept = _cleaned(node.children)
    if "figure-description" in classes:
        words = [n for n in kept if not (isinstance(n, Node) and n.tag == "summary")]
        start, end = "[Figure description]", "[End of figure description]"
        return [Node("div", {}, [Node("p", {}, [start]), *words, Node("p", {}, [end])])]
    tag = {"details": "div", "summary": "p"}.get(node.tag, node.tag)
    return [Node(tag, node.attrs, kept)]


def _original(children: list[Node | str]) -> list[Node | str]:
    """What a block kept as its picture holds: the words the file has for it, and a gap where
    the picture stands."""
    out: list[Node | str] = []
    for child in _cleaned(children):
        if isinstance(child, Node) and any(n.tag == "img" for n in (child, *_nodes(child))):
            out.append(Node("p", {}, [NOT_TRANSCRIBED]))
        else:
            out.append(child)
    return out


def _in_place(node: Node, text: str) -> list[Node | str]:
    return [Node("p", {"id": node.get("id")}, [text])] if node.tag in _BLOCKS else [text]


def _words(node: Node) -> str:
    text = "".join(c if isinstance(c, str) else _words(c) for c in node.children)
    return _SPACE.sub(" ", text).strip()


# ------------------------------------------------------------------------------- the text lines


class _Writer:
    """The text lines of one page."""

    def __init__(self) -> None:
        self.lines: list[Line] = []
        self._owners: list[str] = [""]  # the element being written, innermost last

    def _add(self, text: str) -> None:
        if words := " ".join(text.split()):
            self.lines.append(Line(words, self._owners[-1]))

    def blocks(self, node: Node) -> None:
        run: list[str] = []
        for child in node.children:
            if isinstance(child, str):
                run.append(child)
            elif child.tag in _BLOCKS or (child.tag == "math" and child.get("display") == "block"):
                self._flush(run)
                self.block(child)
            else:
                run.append(_inline_node(child))
        self._flush(run)

    def _flush(self, run: list[str]) -> None:
        self._add("".join(run))
        run.clear()

    def block(self, node: Node) -> None:
        own = node.get("id") if _ELEMENT_ID.fullmatch(node.get("id")) else ""
        if not own and node.tag in ("p", "li", "table", "figure", "pre"):
            inside = (n.get("id") for n in _nodes(node))
            own = next((i for i in inside if _ELEMENT_ID.fullmatch(i)), "")
        self._owners.append(own or self._owners[-1])
        try:
            self._block(node)
        finally:
            self._owners.pop()

    def _block(self, node: Node) -> None:
        tag = node.tag
        if tag in _HEADINGS:
            if words := _inline(node).strip():
                self._add("#" * _HEADINGS[tag] + " " + words)
        elif tag == "math":
            self._add(_inline_node(node))
        elif tag == "div" and node.has_class("equation"):
            maths = " ".join(_tex(n) for n in _nodes(node) if n.tag == "math")
            label = next((n for n in _nodes(node) if n.has_class("equation-label")), None)
            number = _label_words(label) if label is not None else ""
            self._add(f"$${maths}$$" + (f" ({number})" if number else ""))
        elif tag in ("ul", "ol"):
            self._list(node)
        elif tag == "figure":
            self._figure(node)
        elif tag == "table":
            self._table(node)
        elif tag == "pre":
            lines = (line.rstrip() for line in _code(node).splitlines())
            self.lines += [Line("    " + line, self._owners[-1]) for line in lines if line]
        elif tag in ("p", "li", "dt", "dd", "figcaption", "caption", "summary", "address"):
            if any(isinstance(c, Node) and c.tag in _HOLDS_BLOCKS for c in node.children):
                self.blocks(node)
            else:
                self._add(_inline(node).strip())
        else:
            self.blocks(node)

    def _list(self, node: Node) -> None:
        """Each item's own lines: the first behind its marker, the rest set in under it."""
        entries = [c for c in node.children if isinstance(c, Node) and c.tag == "li"]
        bullet = "- " if node.tag == "ul" and node.get("role") != "list" else ""
        for entry, marker in zip(entries, listening.ol_markers(node, entries), strict=True):
            own = entry.get("id") if _ELEMENT_ID.fullmatch(entry.get("id")) else ""
            self._owners.append(own or self._owners[-1])
            outer, self.lines = self.lines, []
            self.blocks(entry)
            opens = next((c for c in entry.children if isinstance(c, Node) or c.strip()), None)
            if isinstance(opens, Node) and opens.tag in _BLOCKS and opens.tag != "p":
                self.lines.insert(0, Line("", self._owners[-1]))
            first, *rest = self.lines or [Line("", self._owners[-1])]
            start = f"{marker} " if marker else bullet
            outer.append(replace(first, text=(start + first.text).rstrip()))
            outer += [replace(line, text="  " + line.text) for line in rest]
            self.lines = [line for line in outer if line.text]
            self._owners.pop()

    def _figure(self, node: Node) -> None:
        caption = next(
            (c for c in node.children if isinstance(c, Node) and c.tag == "figcaption"), None
        )
        if not any(n.tag == "img" for n in _nodes(node)):
            self._add("[Figure]")
        rest = [c for c in node.children if c is not caption]
        run: list[str] = []
        for child in rest:
            if isinstance(child, Node) and child.tag == "img":
                self._flush(run)
                self._add(_picture(child))
            elif isinstance(child, Node) and child.tag in _BLOCKS:
                self._flush(run)
                self.block(child)
            else:
                run.append(child if isinstance(child, str) else _inline_node(child))
        self._flush(run)
        if caption is not None and (words := _inline(caption).strip()):
            self._add(f"Caption: {words}")

    def _table(self, node: Node) -> None:
        for part in node.children:
            if isinstance(part, Node) and part.tag == "caption" and _words(part):
                self._add(f"Caption: {_inline(part).strip()}")
        for part in node.children:
            if not isinstance(part, Node):
                continue
            rows = [part] if part.tag == "tr" else part.children
            for row in rows:
                if isinstance(row, Node) and row.tag == "tr":
                    cells = (
                        " ".join(_inline(c).split()) for c in row.children if isinstance(c, Node)
                    )
                    self.lines.append(Line(f"| {' | '.join(cells)} |", self._owners[-1]))


def _code(node: Node) -> str:
    """Program text with its spaces and line ends, its maths and bold written as elsewhere."""
    out = ""
    for child in node.children:
        if isinstance(child, str):
            out += child
        else:
            mark = _EMPHASIS.get(child.tag, "")
            out += mark + (f"${_tex(child)}$" if child.tag == "math" else _code(child)) + mark
    return out


def _label_words(node: Node) -> str:
    """The printed number of an equation, without the words a screen reader adds to it."""
    shown = [c for c in node.children if isinstance(c, str) or not c.has_class("visually-hidden")]
    return _words(Node("span", {}, shown)).strip(" ()")


def _picture(node: Node) -> str:
    alt = " ".join(node.get("alt").split())
    return f"[Figure: {alt}]" if alt else "[Figure]"


def _inline(node: Node) -> str:
    parts = (c if isinstance(c, str) else _inline_node(c) for c in node.children)
    return _SPACE.sub(" ", "".join(parts))


def _inline_node(node: Node) -> str:
    tag = node.tag
    if tag == "math":
        sign = "$$" if node.get("display") == "block" else "$"
        return f"{sign}{_tex(node)}{sign}"
    if tag == "img":
        return _picture(node)
    if node.get("aria-hidden") == "true":
        return ""
    if tag == "br":
        return " ⏎ "
    words = _inline(node)
    if tag in ("sub", "sup"):
        return ("_" if tag == "sub" else "^") + "{" + words + "}"
    if tag in _EMPHASIS and (core := words.strip()):
        mark = _EMPHASIS[tag]
        before = words[: len(words) - len(words.lstrip())]
        return before + mark + core + mark + words[len(words.rstrip()) :]
    return f" {words} " if tag in _BLOCKS else words


# ------------------------------------------------------------------------------------ the maths

_TEX_NAMES = {
    "α": "\\alpha", "β": "\\beta", "γ": "\\gamma", "δ": "\\delta", "ε": "\\epsilon",
    "λ": "\\lambda", "μ": "\\mu", "π": "\\pi", "σ": "\\sigma", "τ": "\\tau", "φ": "\\phi",
    "ω": "\\omega", "Δ": "\\Delta", "Σ": "\\Sigma", "Ω": "\\Omega", "≤": "\\le", "≥": "\\ge",
    "≠": "\\ne", "≈": "\\approx", "→": "\\to", "∞": "\\infty", "∑": "\\sum", "∫": "\\int",
    "×": "\\times", "·": "\\cdot", "∈": "\\in", "⊂": "\\subset", "∂": "\\partial",
    "∇": "\\nabla", "−": "-", "±": "\\pm",
    # A printed brace, told from the ones that group (both false alarms of the trial were braces
    # written bare).
    "{": "\\{", "}": "\\}",
}  # fmt: skip


_ALPHABETS = {"script": "mathcal", "double-struck": "mathbb", "fraktur": "mathfrak"}
_QUAD_EM = 0.9  # a space at least this wide is shown as one


def _tex(node: Node) -> str:
    """A MathML element as the TeX the text lines show."""
    kids = [c for c in node.children if isinstance(c, Node) and c.tag != "annotation"]
    if node.tag == "mspace":
        width = re.fullmatch(r"([\d.]+)em", node.get("width"))
        return "\\quad" if width and float(width[1]) >= _QUAD_EM else " "
    if not kids:
        text = "".join(c for c in node.children if isinstance(c, str)).strip()
        written = "".join(_TEX_NAMES.get(c, c) for c in text)
        if node.tag == "mtext":
            return f"\\text{{{written}}}"
        alphabet = _ALPHABETS.get(node.get("mathvariant"))
        return f"\\{alphabet}{{{written}}}" if alphabet else written
    made = [_tex(k) for k in kids]
    a, b, c = (*made, "", "", "")[:3]
    match node.tag:
        case "mfrac":
            bare = re.fullmatch(r"0(\.0*)?[a-z]*", node.get("linethickness"))
            # (`\\binom` would print brackets of its own beside the ones the formula has)
            return f"{{{a} \\atop {b}}}" if bare else f"\\frac{{{a}}}{{{b}}}"
        case "menclose":
            inner, notation = " ".join(made), node.get("notation")
            if "strike" in notation:
                return f"\\cancel{{{inner}}}"
            return f"\\boxed{{{inner}}}" if "box" in notation else inner
        case "mmultiscripts":
            cut = next((i for i, k in enumerate(kids) if k.tag == "mprescripts"), len(kids))
            before = _scripts(made[cut + 1 :])
            return (f"{{}}{before} " if before else "") + a + _scripts(made[1:cut])
        case "msqrt":
            return f"\\sqrt{{{' '.join(made)}}}"
        case "mroot":
            return f"\\sqrt[{b}]{{{a}}}"
        case "msub":
            return f"{{{a}}}_{{{b}}}"
        case "msup":
            return f"{{{a}}}^{{{b}}}"
        case "msubsup" | "munderover":
            return f"{{{a}}}_{{{b}}}^{{{c}}}"
        case "mover":
            return f"\\overset{{{b}}}{{{a}}}"
        case "munder":
            return f"\\underset{{{b}}}{{{a}}}"
        case "mtable":
            rows = (_matrix_row(row, node.get("columnlines").split()) for row in kids)
            return "\\begin{matrix} " + " \\\\ ".join(rows) + " \\end{matrix}"
        case "mtd":
            return " ".join(made)
        case _:
            return " ".join(m for m in made if m)


def _matrix_row(row: Node, lines: list[str]) -> str:
    """The cells of a row; a line drawn between two columns is written between their cells."""
    cells = [_tex(c) for c in row.children if isinstance(c, Node)]
    text = cells[0] if cells else ""
    for i, cell in enumerate(cells[1:]):
        drawn = bool(lines) and lines[min(i, len(lines) - 1)] != "none"
        text += (" & | & " if drawn else " & ") + cell
    return text


def _scripts(made: list[str]) -> str:
    """The sub- and superscripts of an `mmultiscripts`, given in pairs."""
    return "".join(
        (f"_{{{low}}}" if low else "") + (f"^{{{high}}}" if high else "")
        for low, high in zip(made[::2], made[1::2], strict=False)
    )

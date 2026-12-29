"""The finished page, read back and held to the words the pipeline has.

Every other check stops at the element list or at the markup of the student page. This one
opens the page a student is given and asks whether the text the pipeline holds is at its place
in it, so that text lost after the element list (by the renderer, by a rule on the finished
page) is a decision for a person and not a gap nobody sees.

`read_html` reads the page into an `Inventory`: its runs of words in reading order, each with
the id of the element it stands at, and the ids that carry a mark (a flag, a note).
`held_words` is what each element must show there, and `text_off_page` names the elements that
do not. `run` asks straight after the page is drawn.

An inventory holds the document's words, so it is never stored or logged.
"""

from __future__ import annotations

import re
import unicodedata
from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field

from readablestem.core.types import (
    INLINE_MARKER_RE,
    Element,
    Fix,
    Kind,
    Status,
    TableGrid,
)
from readablestem.pipeline import table_cells
from readablestem.pipeline.export_canvas import _Node, _parse

# Stands for maths or a picture inside a block's text, so that the words on either side of it
# are not read as one.
THING = "\ufffc"


# --------------------------------------------------------------------------- the inventory


@dataclass(frozen=True)
class Block:
    """One run of words a reader meets, in reading order."""

    text: str  # its words, spaces collapsed; maths and pictures inside it are `THING`
    id: str = ""  # the id of the element it stands at
    part: str = ""  # a part of the tool's own, by name (skip_link, toc, page_label, about)


@dataclass
class Inventory:
    """What the page says and where. It holds the document's words: never stored or logged."""

    blocks: list[Block] = field(default_factory=list)
    marked: set[str] = field(default_factory=set)  # ids with a note or flag at their place


_SPACE = re.compile(r"[\s\u00a0\u200b\u2060\ufeff]+")
_ELEMENT_ID = re.compile(r"p\d+-e\d+")


def clean(text: str) -> str:
    """Words as they are compared: soft hyphens out, every run of spaces one space."""
    return _SPACE.sub(" ", text.replace("\u00ad", "")).strip()


# --------------------------------------------------------------------------- HTML

_HEADINGS = frozenset(f"h{n}" for n in range(1, 7))
_UNREAD = frozenset({"style", "script", "template", "head", "noscript"})
# Elements that sit inside a line of text. Everything else starts a block of its own.
_INLINE = frozenset(
    {
        "a", "abbr", "b", "bdi", "bdo", "br", "cite", "code", "data", "del", "dfn", "em", "i",
        "img", "ins", "kbd", "label", "mark", "math", "q", "s", "samp", "small", "span",
        "strong", "sub", "sup", "svg", "time", "u", "var", "wbr",
    }
)  # fmt: skip
# An element is marked where the node that carries its id is one of these. A flag inside
# an element (the mark of one unreadable character) says nothing of the element's decision.
_MARK = frozenset({"flagged", "flagged-inline"})


def _all_text(node: _Node) -> str:
    return clean(
        "".join(c if isinstance(c, str) else " " + _all_text(c) + " " for c in node.children)
    )


def _part(node: _Node, inherited: str) -> str:
    classes = set(node.classes())
    if "skip-link" in classes:
        return "skip_link"
    if "toc-title" in classes:
        return "toc_title"
    if "toc" in classes or node.attrs.get("epub:type") == "toc":
        return "toc"
    if "pagebreak" in classes:
        return "page_label"
    if "about" in classes:
        return "about"
    return inherited


@dataclass(frozen=True)
class _State:
    """What a node inherits from the nodes above it."""

    id: str = ""  # the element id it stands at
    part: str = ""
    hidden: bool = False  # on the screen and not read aloud (`aria-hidden`)
    unseen: bool = False  # read aloud and not on the screen (the page's `visually-hidden`)
    flag: bool = False  # inside an equation kept as its picture or its original text


@dataclass
class _Run:
    """The line of text being gathered: its words, and the words in it that are a notice, for a
    voice only or for the eyes only, which are lines of their own."""

    words: list[str] = field(default_factory=list)
    apart: list[Block] = field(default_factory=list)


class _HtmlReader:
    def __init__(self) -> None:
        self.inventory = Inventory()

    def enter(self, node: _Node, state: _State) -> _State:
        """Note a mark, and return what the node's children inherit."""
        classes = set(node.classes())
        node_id = node.attrs.get("id", "")
        element = _ELEMENT_ID.fullmatch(node_id) is not None
        if element and classes & _MARK:
            self.inventory.marked.add(node_id)
        return _State(
            id=node_id if element else state.id,
            part=_part(node, state.part),
            hidden=state.hidden or node.attrs.get("aria-hidden") == "true",
            unseen=state.unseen or "visually-hidden" in classes,
            flag=state.flag or "flagged-inline" in classes,
        )

    def inline(self, node: _Node, state: _State, run: _Run, line_of: _Node) -> None:
        """One element inside the line of `line_of`: its words go to the line; maths and a
        picture stand in it as `THING`."""
        inner = self.enter(node, state)
        role = node.attrs.get("role")
        if inner.part != state.part:  # a part of the tool's own is a line of its own
            self.close(line_of, state, run)
            own = _Run()
            self.line(node, inner, own)
            self.close(node, inner, own)
        elif node.tag in ("math", "img", "svg") or role == "doc-noteref":
            run.words.append(THING)
        elif node.tag == "br":
            run.words.append(" ")
        elif role == "doc-backlink":
            pass  # the way back from a note is no part of the note
        elif (
            (inner.flag and not state.flag)
            or inner.hidden != state.hidden
            or inner.unseen != state.unseen
        ):
            # What a flag inside a line says (a kept equation, an unreadable character) is the
            # tool's notice, and words for the eyes only or for a voice only are not part of the
            # line either: each is a line of its own.
            own = _Run()
            self.line(node, inner, own)
            words = clean("".join(own.words))
            run.words.append(THING)
            run.apart.extend(own.apart)
            if words.replace(THING, "").strip():
                run.apart.append(Block(words, inner.id, inner.part))
        else:
            self.line(node, inner, run)

    def line(self, node: _Node, state: _State, run: _Run) -> None:
        for child in node.children:
            if isinstance(child, str):
                run.words.append(child)
            elif child.tag in _UNREAD:
                continue
            elif child.tag in _INLINE:
                self.inline(child, state, run, node)
            else:  # a block inside a line: its words are a line of their own
                self.close(node, state, run)
                self.block(child, state)

    def close(self, node: _Node, state: _State, run: _Run, *, last: bool = False) -> None:
        """End the line gathered so far inside `node` and keep it as a block."""
        text = clean("".join(run.words))
        apart, run.words, run.apart = run.apart, [], []
        empty_heading = last and node.tag in _HEADINGS and not _all_text(node)
        if text.replace(THING, "").strip() or empty_heading:
            self.inventory.blocks.append(Block(text, state.id, state.part))
        self.inventory.blocks.extend(apart)

    def block(self, node: _Node, state: _State) -> None:
        inner = self.enter(node, state)
        run = _Run()
        self.line(node, inner, run)
        self.close(node, inner, run, last=True)


def read_html(html: str) -> Inventory:
    """The words of the student page, and what is marked on it."""
    root = _parse(html)
    reader = _HtmlReader()
    run = _Run()
    reader.line(root, _State(), run)
    reader.close(root, _State(), run)
    return reader.inventory


# --------------------------------------------------------------------------- the check


def held_words(elements: Iterable[Element], fixes: Iterable[Fix]) -> dict[str, Counter[str]]:
    """The words (`wanted_words`) each element must show at its place, for the elements
    nothing else accounts for: one with a decision waiting or kept as it was (or as its
    picture) already has its own line. One whose fix was accepted has none, so it is held to
    its words too: if the page lacks them, its fix becomes the decision
    (`notices.not_on_page_decisions`)."""
    kept = (Status.FAILED, Status.ABSTAINED, Status.REJECTED)
    fixes = list(fixes)
    accounted = {f.element_id for f in fixes if f.pending or f.status in kept}
    grids = {f.element_id: f.table.grid for f in fixes if f.table is not None}
    held = {}
    for element in elements:
        if element.id not in accounted:
            words = wanted_words(element, grids.get(element.id))
            if words:
                held[element.id] = words
    return held


# An element's words are lost from its place when at least this many are not there and they
# are at least this share of its words. A single word that is not there is a footnote mark
# or a hyphen join the page writes in its own way (measured on the 60 development documents:
# no alarm over 13,804 elements at this line).
MIN_LOST_WORDS = 3
LOST_SHARE = 0.25


def _fold_char(c: str) -> str:
    folded = unicodedata.normalize("NFKC", c).casefold()
    return "".join(ch for ch in folded if unicodedata.category(ch) not in ("Mn", "Cf"))


def _breaks(run: Sequence[str], ch: str) -> bool:
    """A digit next to a letter starts a new word: a note's mark is raised against the word it
    marks ("1who"), and a text that spaces it says "1 who"."""
    return bool(run) and run[-1].isdigit() != ch.isdigit()


def fold(text: str) -> list[str]:
    """The words of `text`, folded the same way on both sides: Unicode compatibility form (a
    ligature is its letters, a superscript digit is the digit), case folded, combining marks
    dropped, and cut into runs of letters and runs of digits."""
    words: list[str] = []
    run: list[str] = []
    for c in text:
        for ch in _fold_char(c):
            if not ch.isalnum():
                if run:
                    words.append("".join(run))
                    run = []
                continue
            if _breaks(run, ch):
                words.append("".join(run))
                run = []
            run.append(ch)
    if run:
        words.append("".join(run))
    return words


def wanted_words(element: Element, drawn: TableGrid | None = None) -> Counter[str]:
    """The folded words the page must show at `element`'s place: its text (a table's cells
    and caption), its caption. The words of a figure's picture, an equation and the words
    inside an inline math marker are not asked for: another check counts them. A caption with
    formulas is drawn from its marked text (`Element.caption_marked`), so that is what is held.
    `drawn`: the grid of a table's fix, whose caption the page shows."""
    if element.kind == Kind.EQUATION:
        return Counter()
    caption = element.caption_marked or element.caption or ""
    parts = []
    if element.kind == Kind.TABLE:
        if element.table is not None:
            parts += [cell.text for cell in element.table.cells]
        if (grid := element.table or drawn) is not None:
            # The page draws one caption: the grid's own copy, else the element's. One with
            # maths is written with MathML (`TableGrid.caption_latex`): the page shows its
            # words only, so only they are wanted, not the spoken formula.
            said = table_cells.words_only(grid.caption_latex)
            if said is not None:
                caption = said
            elif grid.caption and grid.caption.strip():
                caption = grid.caption
    elif element.kind != Kind.FIGURE:
        parts.append(element.text or "")
    return Counter(fold(INLINE_MARKER_RE.sub(" ", " ".join([caption, *parts]))))


def _shown_words(page: Inventory) -> dict[str, Counter[str]]:
    """The words the page shows at each element's place: the blocks from the one that carries
    the element's id up to the next one that carries an id."""
    shown: dict[str, Counter[str]] = {}
    place = ""
    for block in page.blocks:
        place = block.id or place
        if place and not block.part:
            shown.setdefault(place, Counter()).update(fold(block.text.replace(THING, " ")))
    return shown


def text_off_page(page: Inventory, words: Mapping[str, Counter[str]]) -> list[str]:
    """The ids of the elements whose words (`held_words`) the page does not show at their
    place: the place is not there, or `MIN_LOST_WORDS` or more of the words are missing and
    they are `LOST_SHARE` or more of them. An element with a mark at its place (a flag, a
    note) is a decision of its own and is not asked."""
    shown = _shown_words(page)
    lost = []
    for element_id, want in words.items():
        if element_id in page.marked:
            continue
        if element_id not in shown:
            lost.append(element_id)
            continue
        missing = sum((want - shown[element_id]).values())
        if missing >= MIN_LOST_WORDS and missing >= LOST_SHARE * sum(want.values()):
            lost.append(element_id)
    return lost

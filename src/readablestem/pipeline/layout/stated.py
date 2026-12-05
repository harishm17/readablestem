"""What a PDF states about which of its marks belong together: the page's stated groups.

A stated group is a set of the drawings and characters layout already holds, in the file's
order, with the evidence for it and what the file says about it. It is made at one of two
levels, and the page says which it used (`Statement.level`) and, when the tree failed, why
(`Statement.why`):

- `TREE`: a structure element as MuPDF reports it while it runs the page. A tagged PDF (Word,
  PowerPoint, Prince, InDesign) names each paragraph, heading, list, table cell and picture as an
  element of its structure tree. A group is one element, with its role as the file spells it
  (`role`) and as the standard types name it (`standard`), its depth and parent, its place in the
  tree's reading order and, for a `Figure`, its alternate text, `BBox` and `Placement`
  (`Figure`). A group holds the paths and characters painted directly in its element; those of
  its descendants are in `Statement.subtree`. This module is the only reader of the structure
  tree's figures: `pipeline/tagged.py` takes its figures from `figures`.
- `ORDER`: an unbroken run of glyph paths in MuPDF's drawing sequence, with no text, image or
  other path between (a file without a tree, or a page whose tree failed its check). A glyph path
  is a drawing every contour of which the outline table names, a thin rule included. What a
  single mark is (a bullet, a leader dot, a frame) is for layout to decide. Its groups hold no
  characters.

What the members are. A path is an index into `page.get_cdrawings()`, the list layout's paths
index (`_Path.source`). A character is an ordinal into `Statement.chars`: the characters of
`page.get_text("rawdict", flags=TEXT_FLAGS | actualtext_flag(page))` as that call returns them,
in block, line, span, character order, before layout's own changes (`font_codes`, the glyphs of
drawing fonts taken out, hidden or covered text left out). Each is given with its `origin_key`,
the key layout already matches covered characters by. A character belongs to the element the
call that painted it is in: the call is found by the origin, through the text trace
(`page.get_texttrace()`: its `seqno` is the number layout gives a glyph, and the drawings'
`seqno`).

Conservation, per page, at the tree level. Every drawing is claimed by exactly one path call the
device saw (its `seqno`; a filled and stroked drawing claims the fill and the stroke right after
it); every path call is claimed; every character that is not a space is painted by a call of the
trace (the extractor puts spaces between words that nothing painted); every element the device
reports is an element of the file's tree (the same role name at the same place in its parent's
`/K`) that no other chain also reaches; and the structure calls are balanced. A page that fails
is read at the order level with the cause as `why`. The check is what proves that the device's
calls line up with the drawings and the characters, so it can fail.

What MuPDF reports, and what it does not. It closes an element only when the next begins, so
what is painted after an element's last marked content, outside any element (a running head, a
page number: artifacts), is reported inside it. An element with alternate text brackets its
content in the report, and what follows the bracket is left out of it (`_Device.leak`); an
element without it can hold such trailing marks.

What it does not do. It does not decide which groups are formulas, apply any filter of what a
single mark is, read geometry or clip regions, or change anything layout makes. A page it
cannot read gives the order level and a reason; it never fails a conversion.
"""

from __future__ import annotations

import contextlib
import logging
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any, cast

import pymupdf

from readablestem.core.types import BBox
from readablestem.pipeline import page_type
from readablestem.pipeline.layout import outline_table, outlines

log = logging.getLogger(__name__)
mupdf = pymupdf.mupdf

TREE = "tree"
ORDER = "order"

# Why a page is read at the order level. `NO_TREE` is no failure: the file has no structure tree,
# or this page paints nothing tagged. The others are the conservation's failures.
NO_TREE = "no_tree"
CALLS = "calls"  # a drawing did not land on the path call it names, or two claimed one
UNCLAIMED = "unclaimed"  # a path call the device saw that no drawing holds
STACK = "stack"  # structure calls out of balance
CHARS = "chars"  # a character no call of the text trace painted
TREE_MISMATCH = "tree"  # an element not in the file's tree, or reached by two chains
LIMIT = "limit"  # more elements than a page may have (a hostile file), or too many paths
ERROR = "error"  # MuPDF could not run the page

MAX_ELEMENTS = 250_000  # structure elements walked on one page: a hostile file is not read
MAX_DEPTH = 64

_FILL, _STROKE, _OTHER = 0, 1, 2
_DRAW = (
    "fill_path", "stroke_path", "fill_text", "stroke_text", "clip_text", "clip_stroke_text",
    "ignore_text", "fill_shade", "fill_image", "fill_image_mask",
)  # fmt: skip
_CLIPS = ("clip_path", "clip_stroke_path", "clip_image_mask")  # not in the drawing sequence
_PATH_KINDS = frozenset({"fill-path", "stroke-path"})

Link = tuple[str, int]  # an element's role name and its index in its parent's /K
Chain = tuple[Link, ...]


@dataclass(frozen=True, slots=True)
class Figure:
    """What a `Figure` element says. `alt` is its alternate text ("" when it has none), `bbox`
    its box in the displayed frame (None when the tag has none, or the page is rotated),
    `placement` its `Placement` ("Block", "Inline"...) and `xref` the element's object number."""

    xref: int
    alt: str
    bbox: BBox | None
    placement: str | None


@dataclass(frozen=True, slots=True)
class Group:
    """One stated group. `paths` and `chars` are in the file's order (see the module text). The
    rest is the tree level's: `parent` is the index of the parent element in
    `Statement.groups` (-1 for the root), `reading` the group's rank in the tree's reading order
    (`groups` is sorted by it), `figure` what a `Figure` element states."""

    evidence: str
    paths: tuple[int, ...]
    chars: tuple[int, ...] = ()
    role: str = ""
    standard: str = ""
    depth: int = 0
    parent: int = -1
    reading: int = 0
    figure: Figure | None = None


@dataclass(frozen=True, slots=True)
class Statement:
    """`level` is TREE or ORDER; `why` is "" at the tree level, else NO_TREE or the cause of the
    failure. `chars` holds `(origin_key, text)` per ordinal of the plain reading (tree level);
    `figures` every `Figure` the tree names on the page, whatever the level."""

    level: str
    why: str
    groups: tuple[Group, ...]
    chars: tuple[tuple[tuple[int, int], str], ...] = ()
    figures: tuple[Figure, ...] = ()

    def subtree(self, index: int) -> tuple[tuple[int, ...], tuple[int, ...]]:
        """The paths and the characters of group `index` and everything under it."""
        wanted = {index}
        for i, g in enumerate(self.groups):  # a parent comes before its children
            if g.parent in wanted:
                wanted.add(i)
        paths = sorted(p for i in wanted for p in self.groups[i].paths)
        chars = sorted(c for i in wanted for c in self.groups[i].chars)
        return tuple(paths), tuple(chars)


# --------------------------------------------------------------------------- the tree of a file


class _Tree:
    """The file's structure tree, reached by the chain of `/K` indexes MuPDF reports for an
    element. Made once a document; it keeps what it resolved."""

    def __init__(self, doc: pymupdf.Document) -> None:
        self.root: Any = None
        self.objects: dict[Chain, Any] = {}
        try:
            trailer = mupdf.pdf_trailer(pymupdf._as_pdf_document(doc))
            root = mupdf.pdf_dict_get(
                mupdf.pdf_dict_get(trailer, mupdf.PDF_ENUM_NAME_Root),
                mupdf.PDF_ENUM_NAME_StructTreeRoot,
            )
            if mupdf.pdf_is_dict(root):
                self.root = root
        except Exception as exc:
            log.warning("stated: the structure tree could not be opened: %s", type(exc).__name__)

    def object_of(self, chain: Chain) -> Any:
        """The element `chain` names, or None when the file's tree has none there."""
        if chain in self.objects:
            return self.objects[chain]
        found = None
        try:
            parent = self.root if len(chain) == 1 else self.object_of(chain[:-1])
            if parent is not None:
                kids = mupdf.pdf_dict_get(parent, mupdf.PDF_ENUM_NAME_K)
                index = chain[-1][1]
                child = None
                if mupdf.pdf_is_array(kids):
                    if 0 <= index < mupdf.pdf_array_len(kids):
                        child = mupdf.pdf_array_get(kids, index)
                elif index == 0 and mupdf.pdf_is_dict(kids):
                    child = kids
                if child is not None and mupdf.pdf_is_dict(child):
                    name = mupdf.pdf_to_name(mupdf.pdf_dict_get(child, mupdf.PDF_ENUM_NAME_S))
                    if name == chain[-1][0]:
                        found = child
        except Exception as exc:
            log.warning("stated: a tree element could not be read: %s", type(exc).__name__)
        self.objects[chain] = found
        return found

    def figure_of(self, element: Any, page: pymupdf.Page) -> Figure:
        alt = ""
        box: BBox | None = None
        placement: str | None = None
        with contextlib.suppress(Exception):
            text = mupdf.pdf_dict_get(element, mupdf.PDF_ENUM_NAME_Alt)
            alt = str(mupdf.pdf_to_text_string(text))
        with contextlib.suppress(Exception):
            attrs = mupdf.pdf_dict_get(element, mupdf.PDF_ENUM_NAME_A)
            if mupdf.pdf_is_dict(attrs):
                placement = mupdf.pdf_to_name(mupdf.pdf_dict_gets(attrs, "Placement")) or None
                raw = mupdf.pdf_dict_get(attrs, mupdf.PDF_ENUM_NAME_BBox)
                # The tag's frame is the page's unrotated one; the displayed frame is layout's.
                unrotated = not page.rotation % 360
                if unrotated and mupdf.pdf_is_array(raw) and mupdf.pdf_array_len(raw) == 4:
                    x0, y0, x1, y1 = (mupdf.pdf_array_get_real(raw, i) for i in range(4))
                    rect = pymupdf.Rect(x0, y0, x1, y1) * page.transformation_matrix
                    box = (rect.x0, rect.y0, rect.x1, rect.y1)
        return Figure(int(mupdf.pdf_to_num(element)), alt, box, placement)


def _tree_of(page: pymupdf.Page) -> _Tree:
    doc = cast("pymupdf.Document", page.parent)  # a loaded page always has its document
    tree = vars(doc).get("_stated_tree")
    if tree is None:
        tree = vars(doc)["_stated_tree"] = _Tree(doc)
    return tree


# ------------------------------------------------------------------------ what the device saw


class _Device(mupdf.FzDevice2):  # type: ignore[misc]
    """Runs the page and records, for each call of the drawing sequence, its kind and the
    structure element it is painted in, and the elements themselves."""

    def __init__(self) -> None:
        super().__init__()
        names = (*_DRAW, *_CLIPS, "begin_structure", "end_structure")
        for name in (*names, "begin_metatext", "end_metatext"):
            getattr(self, "use_virtual_" + name)()
        self.kinds: list[int] = []
        self.owners: list[int] = []  # the innermost element of each call, -1 outside any
        self.links: list[Link] = []  # per element: its role name and index
        self.standards: list[int] = []
        self.parents: list[int] = []
        self.by_key: dict[tuple[int, str, int], int] = {}
        self.stack: list[int] = []
        self.balanced = True
        self.over = False
        # What follows an element's alternate-text bracket is not the element's (see the module
        # text): until the next structure call, calls are in no element.
        self.leak = False

    def _call(self, kind: int) -> None:
        self.kinds.append(kind)
        self.owners.append(-1 if self.leak or not self.stack else self.stack[-1])

    def fill_path(self, *_a: Any) -> None:
        self._call(_FILL)

    def stroke_path(self, *_a: Any) -> None:
        self._call(_STROKE)

    def fill_text(self, *_a: Any) -> None:
        self._call(_OTHER)

    stroke_text = clip_text = clip_stroke_text = ignore_text = fill_text
    fill_shade = fill_image = fill_image_mask = fill_text

    def clip_path(self, *_a: Any) -> None:
        pass

    clip_stroke_path = clip_image_mask = clip_path

    def begin_structure(self, _ctx: Any, standard: int, raw: Any, idx: int) -> None:
        parent = self.stack[-1] if self.stack else -1
        link = (str(raw or ""), int(idx))
        node = self.by_key.get((parent, *link))
        if node is None:
            if len(self.links) >= MAX_ELEMENTS:
                self.over = True
                node = -1
            else:
                node = len(self.links)
                self.by_key[(parent, *link)] = node
                self.links.append(link)
                self.standards.append(int(standard))
                self.parents.append(parent)
        self.stack.append(node)
        self.leak = False

    def end_structure(self, *_a: Any) -> None:
        self.leak = False
        if self.stack:
            self.stack.pop()
        else:
            self.balanced = False

    def begin_metatext(self, *_a: Any) -> None:
        self.leak = False

    def end_metatext(self, *_a: Any) -> None:
        self.leak = bool(self.stack)


def _run(page: pymupdf.Page) -> _Device:
    device = _Device()
    mupdf.fz_run_page(page.this, device, mupdf.FzMatrix(), mupdf.FzCookie())
    mupdf.fz_close_device(device)
    if device.stack:
        device.balanced = False
    return device


def _chain(device: _Device, node: int) -> Chain:
    out: list[Link] = []
    while node >= 0 and len(out) <= MAX_DEPTH:
        out.append(device.links[node])
        node = device.parents[node]
    return tuple(reversed(out))


_STANDARD_NAMES: dict[int, str] = {}


def _standard_name(code: int) -> str:
    if code not in _STANDARD_NAMES:
        _STANDARD_NAMES[code] = str(mupdf.fz_structure_to_string(code) or "")
    return _STANDARD_NAMES[code]


def _figures_of(device: _Device, tree: _Tree, page: pymupdf.Page) -> tuple[Figure, ...]:
    found: dict[int, Figure] = {}
    for node, code in enumerate(device.standards):
        if _standard_name(code) == "Figure":
            element = tree.object_of(_chain(device, node))
            if element is not None:
                figure = tree.figure_of(element, page)
                found[figure.xref] = figure
    return tuple(sorted(found.values(), key=lambda f: f.xref))


def figures(page: pymupdf.Page) -> list[Figure]:
    """The `Figure` elements the page's structure tree names, in the object order of the file.
    Never raises; none for a file with no tree."""
    tree = _tree_of(page)
    if tree.root is None:
        return []
    try:
        page_type.turn_page(page)
        return list(_figures_of(_run(page), tree, page))
    except Exception as exc:
        log.warning("stated: a page's figures could not be read: %s", type(exc).__name__)
        return []


# ------------------------------------------------------------------------------ tree level


class _Failed(Exception):
    def __init__(self, why: str) -> None:
        super().__init__(why)
        self.why = why


def _plain_chars(page: pymupdf.Page) -> tuple[list[tuple[tuple[int, int], str]], set[int]]:
    """The characters of the plain reading (origin key and text) and the ordinals that start a
    span."""
    flags = page_type.TEXT_FLAGS | page_type.actualtext_flag(page)
    plain: list[tuple[tuple[int, int], str]] = []
    starts: set[int] = set()
    for block in page.get_text("rawdict", flags=flags)["blocks"]:
        if block.get("type") == 0:
            for line in block["lines"]:
                for span in line["spans"]:
                    starts.add(len(plain))
                    plain.extend((page_type.origin_key(c["origin"]), c["c"]) for c in span["chars"])
    return plain, starts


def _painted_by(page: pymupdf.Page) -> dict[tuple[int, int], int]:
    """The number of the call that painted each glyph, by its origin (`get_texttrace`)."""
    out: dict[tuple[int, int], int] = {}
    for span in page.get_texttrace():
        seq = int(span.get("seqno", -1))
        for ch in span.get("chars", ()):
            out.setdefault(page_type.origin_key(ch[2]), seq)
    return out


def _tree_level(
    page: pymupdf.Page, drawings: Sequence[dict], device: _Device, tree: _Tree
) -> tuple[dict[int, list[int]], dict[int, list[int]], list[tuple[tuple[int, int], str]]]:
    """What each element holds directly: its paths and its characters (by node), and the plain
    reading's characters. Raises `_Failed` where conservation does not hold."""
    if device.over:
        raise _Failed(LIMIT)
    if not device.balanced:
        raise _Failed(STACK)
    claimed = [False] * len(device.kinds)
    paths: dict[int, list[int]] = {}
    for index, d in enumerate(drawings):
        at = int(d.get("seqno", -1))
        kind = d.get("type")
        for step, want in enumerate(
            [_FILL] if kind == "f" else [_STROKE] if kind == "s" else [_FILL, _STROKE]
        ):
            call = at + step
            if not 0 <= call < len(claimed) or claimed[call] or device.kinds[call] != want:
                raise _Failed(CALLS)
            claimed[call] = True
        if device.owners[at] >= 0:
            paths.setdefault(device.owners[at], []).append(index)
    if not all(claimed[i] or device.kinds[i] == _OTHER for i in range(len(claimed))):
        raise _Failed(UNCLAIMED)
    # Every element the device reports is in the file's tree, and no element is reached twice.
    reached: dict[int, Chain] = {}
    for node in range(len(device.links)):
        chain = _chain(device, node)
        element = tree.object_of(chain)
        if element is None or reached.setdefault(int(mupdf.pdf_to_num(element)), chain) != chain:
            raise _Failed(TREE_MISMATCH)
    plain, starts = _plain_chars(page)
    painted = _painted_by(page)
    typed: dict[int, list[int]] = {}
    call: int | None = None
    for ordinal, (key, text) in enumerate(plain):
        # A character no glyph has the origin of is a part of the glyph before it in its span
        # (a ligature's second letter) or a space between two words that nothing painted.
        call = painted.get(key, None if ordinal in starts else call)
        if call is None:
            if text.strip():
                raise _Failed(CHARS)
            continue
        if 0 <= call < len(device.owners) and device.owners[call] >= 0:
            typed.setdefault(device.owners[call], []).append(ordinal)
    return paths, typed, plain


def _read_tree(
    page: pymupdf.Page, drawings: Sequence[dict], device: _Device, tree: _Tree
) -> Statement:
    paths, typed, plain = _tree_level(page, drawings, device, tree)
    chains = [_chain(device, node) for node in range(len(device.links))]
    order = sorted(range(len(chains)), key=lambda n: tuple(i for _, i in chains[n]))
    rank = {node: r for r, node in enumerate(order)}
    groups: list[Group] = []
    for node in order:
        name = _standard_name(device.standards[node])
        element = tree.object_of(chains[node]) if name == "Figure" else None
        groups.append(
            Group(
                TREE,
                tuple(paths.get(node, ())),
                tuple(typed.get(node, ())),
                role=chains[node][-1][0],
                standard=name,
                depth=len(chains[node]) - 1,
                parent=rank.get(device.parents[node], -1),
                reading=rank[node],
                figure=tree.figure_of(element, page) if element is not None else None,
            )
        )
    return Statement(TREE, "", tuple(groups), tuple(plain), _figures_of(device, tree, page))


# ----------------------------------------------------------------------------- order level


def is_glyph(table: outline_table.OutlineTable, drawing: dict) -> bool:
    """Whether every contour of the drawing is one the outline table names (a glyph, or a thin
    rule), and there is at least one."""
    marks = list(outlines._marks_of(table, drawing.get("items") or [], False, drawing))
    return bool(marks) and not any(isinstance(m, outlines.Left) for m in marks)


def _read_order(
    page: pymupdf.Page, drawings: Sequence[dict], why: str, tags: tuple[Figure, ...]
) -> Statement:
    if page_type.too_complex(list(drawings)):
        return Statement(ORDER, LIMIT, (), figures=tags)
    calls = page.get_bboxlog()
    table = outline_table.load()
    at: dict[int, int] = {}
    second: set[int] = set()  # the stroke that follows the fill of a filled-and-stroked path
    for i, d in enumerate(drawings):
        s = int(d.get("seqno", -1))
        if 0 <= s < len(calls) and calls[s][0] in _PATH_KINDS:
            at[s] = i
            if d.get("type") == "fs":
                second.add(s + 1)
    runs: list[list[int]] = []
    run: list[int] = []
    for s, (kind, _box) in enumerate(calls):
        if s in at and is_glyph(table, drawings[at[s]]):
            run.append(at[s])
        elif s in second or kind == "ignore-text" or kind.startswith("clip"):
            continue  # nothing is painted that would end the run
        elif run:
            runs.append(run)
            run = []
    if run:
        runs.append(run)
    return Statement(ORDER, why, tuple(Group(ORDER, tuple(r)) for r in runs), figures=tags)


# ----------------------------------------------------------------------------------- reading


def read_page(page: pymupdf.Page) -> Statement:
    """The page's stated groups. A page it cannot read at the tree level is read at the order
    level, with the cause in `why`. Never raises. Holds layout's PyMuPDF lock where the caller
    does."""
    tree = _tree_of(page)
    page_type.turn_page(page)
    drawings: list[dict] = page.get_cdrawings()
    why = NO_TREE
    tags: tuple[Figure, ...] = ()
    if tree.root is not None:
        try:
            device = _run(page)
            tags = _figures_of(device, tree, page)
            if device.links:
                return _read_tree(page, drawings, device, tree)
        except _Failed as failure:
            why = failure.why
        except Exception as exc:  # a page MuPDF cannot read: its order is read
            log.warning("stated: a page's tree could not be read: %s", type(exc).__name__)
            why = ERROR
    try:
        return _read_order(page, drawings, why, tags)
    except Exception as exc:
        log.warning("stated: a page's order could not be read: %s", type(exc).__name__)
        return Statement(ORDER, ERROR, (), figures=tags)

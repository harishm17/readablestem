"""What a PDF states about which of its marks belong together: the page's stated groups.

A stated group is a set of the drawings and characters layout already holds, in the file's
order, with the evidence for it and what the file says about it. It is made at one of three
levels, and the page says which it used (`Statement.level`) and, when a better level failed, why
(`Statement.why`):

- `TREE`: a structure element of the file's structure tree. A tagged PDF (Word, PowerPoint,
  Prince, InDesign) names each paragraph, heading, list, table cell and picture as an element
  of its tree, and says which marked-content sequences of the page are its content (the
  tree's `ParentTree`). A group is one element, with its role as the file spells it (`role`)
  and as the standard types name it (`standard`), its depth and parent, its place in the
  tree's reading order and, for a `Figure`, its alternate text, `BBox` and `Placement`
  (`Figure`). A group holds the paths and characters painted directly in its element; those of
  its descendants are in `Statement.subtree`.
- `MARKED`: the marked-content sequences themselves (a file split by qpdf or printed through
  Ghostscript keeps them and loses its tree; so does a part cut with no tree left). A group is
  one `BDC`/`BMC` sequence, with its tag as `role` (and as `standard` when the tag is a
  standard structure type), its nesting as depth and parent, and, for a `Figure` sequence, the
  alternate text its property list carries. There is no tree, so no reading order beyond the
  stream's and no `BBox`.
- `ORDER`: an unbroken run of glyph paths in MuPDF's drawing sequence, with no text, image or
  other path between (a file without tags, or a page that failed the check). A glyph path is a
  drawing every contour of which the outline table names, a thin rule included. What a single
  mark is (a bullet, a leader dot, a frame) is for layout to decide. Its groups hold no
  characters.

Where a mark belongs. A painting call belongs to a structure element or sequence only while a
marked-content sequence that names it is open: one whose `MCID` the file's `ParentTree` gives
to that element (tree level), or any sequence (marked level). The reader never searches for an
element: a sequence is the element at its `MCID` in the array the `ParentTree` holds under the
key of its content stream (`_Tree.element_at`), or no one's. A sequence whose `MCID` is not a
non-negative integer, or that has no slot of its own in that array (no entry under the key, an
array too short for the number, a value that is no element), leaves the sequence unowned, and
what it paints is stated as unmarked. Painting inside `/Artifact` (a running head, a page number,
a rule) is stated as artifact; painting outside every sequence, inside one that has no owner, or
by an annotation or widget, as unmarked; and painting made while a soft mask is drawn as masked.
These are `Statement.artifact`, `.unmarked` and `.masked`, groups of their own that no element's
group holds.

Where the tree is. MuPDF never runs a page of a file whose catalog has a `/StructTreeRoot`: the
tree is moved to the private key `RSStructTreeRoot` (`core.structure_move`) before any page is
run, and everything this module knows of the tree it reads from there itself, by object reads
only, each counted (`_Tree`). Which element a sequence belongs to is the `ParentTree`'s, a
sequence's element's chain to the root its own `/P` links and the index each link has in its
parent's `/K` (`_Tree.chain_of`); an element's standard type, its `RoleMap` applied, is the
reader's (`_Tree.standard`), so the figures and headings it states are the tree's own elements.

What the members are. A path is an index into `page.get_cdrawings()`, the list layout's paths
index (`_Path.source`). A character is an ordinal into `Statement.chars`: the characters of
`page.get_text("rawdict", flags=TEXT_FLAGS | actualtext_flag(page))` as that call returns them,
in block, line, span, character order, before layout's own changes (`font_codes`, the glyphs of
drawing fonts taken out, hidden or covered text left out). Each is given with its `origin_key`,
the key layout already matches covered characters by.

How the page is read. MuPDF is run on the page twice, on bytes with no tree. Its content-stream
processor reports the marked-content operators and the painting operators that produced the
calls. Its device reports every call that paints, in the order PyMuPDF numbers them (`seqno` of
a drawing, of a text-trace span). The device runs the page's contents, its annotations and its
widgets one after the other, and the processor only the contents. The painting operators are
turned into the calls MuPDF makes for them (a filled and stroked path is two, text shown between
two operators that flush it is one) and the device's calls for the contents, soft-mask content
left out, must be that list in length and kind. A page where they are not is read at the order
level with `ALIGN` as the cause: the reader never guesses where an element ends.

What a level states, it states for the whole page. The tree and marked levels are stated only
when every character and every painting call of the page is matched to exactly one owner, by
evidence that cannot be satisfied two ways:

- a drawing is matched to the call of its kind that its `seqno` names, and every path call to
  one drawing (PyMuPDF leaves a path with no segment out of its drawings and numbers the rest
  without it; the filled and stroked drawing claims the fill and the stroke right after it);
- a character is matched by its origin (rounded to half a point) and its character code to
  the glyphs the text trace holds there; a character with no glyph at its origin is the
  second letter of a ligature or a space nothing painted (it takes the call of the character
  before it where the page has any), or text a clip only showed (on a page that shows
  text only as a clip, a non-blank one that is not a ligature's second letter has no call,
  wherever it falls in its span);
- a text call that paints ink on the page (not only spaces and zero-width characters, nor glyphs
  wholly off the page, which the text layer drops) must be the call of some character (a call
  with no text-layer character, whatever its glyphs: a glyph the font does not map to text, or
  one the text layer left out, has none: `NO_CHAR`);
- a character whose glyphs, at its origin, are of calls with different owners has one owner,
  and none is left without: where an element is one of the owners and the character is not
  blank, the page cannot give it to an owner (`CHARS`), so two overprinted lines of different
  elements are never one element's; a blank one (a space two elements set at one place) takes
  the owner of the character before it in its span where that one has a single owner, else
  `CHARS`; where no owner is an element (an artifact over unmarked text) it is the unmarked's,
  content wins over an artifact (and either over what a soft mask paints); a character no call
  painted takes the owner of the character before it in its span (a space nothing painted, a
  ligature's second letter, a blank); text that is only a clip takes the owner of the marked
  content it was shown in, the one the processor saw (`shown`), and where it was shown in more
  than one the page cannot say whose it is (`CHARS`), so an artifact's clip text on an element's
  line, in its font, is never the element's;
- at the tree level every sequence that paints and has an owner resolves through the `ParentTree`
  to an element whose `/P` links reach the root and that its parent's `/K` lists (else `MCID`),
  and at least one sequence of the page has an owner (else `NO_MARKS`, `NO_KEY` or `UNRESOLVED`,
  as the page says). There is no second account to compare with: MuPDF is not asked which
  element a call is in.

A page that fails is read at the next level with the cause as `why` (the constants below say
what each cause means).

What it does not do. It does not decide which groups are formulas, apply any filter of what a
single mark is, read geometry or clip regions, or change anything layout makes. A page it cannot
read gives the order level and a reason; it never raises and it never fails a conversion.

Work is bounded. Every loop over what the file controls (the tree and what an element lists,
the `ParentTree`, a page's resources, the processor's operators, MuPDF's calls) counts every
entry it looks at against a budget, in units of about a microsecond (the constants say what each
kind of step costs and what was measured), and charges a listing before it reads it. The
`ParentTree` is indexed once for the document, each node and entry of its number tree charged as
it is read (`structure_move.read_number_tree`, which `web.tagged_cut` shares), so a number tree of
800,000 entries costs 800,000 steps however many keys are asked of it and however many are
missing; what an element lists is indexed once for the document, so an object the file lists in
many places is read once and charged once; a walk up from an element charges every link it
looks at, and one that ends without reaching the root is made once for the document. One
that runs out ends the page in `LIMIT`. The budget of a page is `MAX_TREE_WORK` for the tree and
`MAX_CALLS`, `MAX_OPS`, `MAX_ELEMENTS`, `MAX_DEPTH` for the page's own parts; that of a
document, kept by its tree reader over every page asked for, is `MAX_DOC_WORK`: the pages after it
runs out say `LIMIT` at once. There is no account of MuPDF's own cost: MuPDF runs no page with a
structure tree, so it walks none.

Not counted: the fixed cost of a page (turning it, the text layer, MuPDF running the content,
about 5 to 13 ms for a page of a textbook), the parse of the file's own bytes, `pdf_objcmp` of
two direct elements (as large as the elements, which the file's size bounds), and what the
painting calls and operators of a page cost until the page has finished (they are charged when
it has, and a page may make `MAX_CALLS` and `MAX_OPS` of them).

Not read: a form XObject that is itself the content of a structure element (`/StructParent` on
a form; its painting is stated as unmarked), the content of an annotation's appearance stream
(stated as unmarked), and text drawn by a Type 3 font or a pattern (the page fails the
alignment and is read at the order level).
"""

from __future__ import annotations

import contextlib
import logging
import math
import re
import unicodedata
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any, cast

import pymupdf

from readablestem.core import structure_move
from readablestem.core.types import BBox
from readablestem.pipeline import glyph_boxes, page_type
from readablestem.pipeline.layout import outline_table, outlines

log = logging.getLogger(__name__)
mupdf = pymupdf.mupdf

TREE = "tree"
MARKED = "marked"
ORDER = "order"

# The class of what is painted outside every element (`Statement.artifact`, `.unmarked`,
# `.masked`).
ARTIFACT = "artifact"
UNMARKED = "unmarked"
MASKED = "masked"

# Why a page is not read at a better level. `NO_TREE`, `NO_MARKS` and `NO_KEY` are no failure of
# the reader: the file has no structure tree; it has one and this page paints nothing in a
# sequence that names an element; or it has one and the page's tagged painting sits where no
# `ParentTree` key is stated (a page, or a form, with no `/StructParents`). `UNRESOLVED` is a
# file with a tree and a page that states tagged content under a key where none of it resolves to
# an element (a tree with no `ParentTree`, a `ParentTree` whose values name objects the file
# lacks, a page cut from a book that kept the keys and lost the values). The others are failures.
NO_TREE = "no_tree"
NO_MARKS = "no_marks"
NO_KEY = "no_key"
UNRESOLVED = "unresolved"
CALLS = "calls"  # a drawing did not land on the path call it names, or two claimed one
UNCLAIMED = "unclaimed"  # a path call that no drawing holds
ALIGN = "align"  # the painting operators and MuPDF's calls are not the same list
# A character no text call painted, or one that two calls with different owners, one of them an
# element, both put at its place, so that the page cannot say whose it is (a blank one takes the
# owner of the character before it in its span, and one that only what is outside every element
# claims is the unmarked's: no failure).
CHARS = "chars"
# A text call paints ink and no character of the text layer is one of its glyphs, whatever the
# call's glyphs are (one the font does not map to text reads as U+FFFD; one the text layer left
# out, as a root sign did on a census page, maps well): the call is no character's, so no one's.
NO_CHAR = "no_char"
MCID = "mcid"  # the ParentTree gives a sequence an element whose `/P` chain does not reach the root
LIMIT = "limit"  # more work than a page may take (a hostile file), or too many paths
ERROR = "error"  # MuPDF could not run the page

MAX_ELEMENTS = 250_000  # structure elements walked on one page: a hostile file is not read
MAX_DEPTH = 64  # a chain, or a form inside a form
MAX_CALLS = 1_500_000  # painting calls on one page
MAX_OPS = 6_000_000  # operators the processor looks at on one page
MAX_SEQUENCES = 400_000  # marked-content sequences on one page
MAX_FORMS = 200_000  # form XObjects run on one page
# Work is counted in units of about a microsecond: every step the reader takes is charged what
# it costs, so a budget is a time. Measured on the box (2026-12-05) at the slowest each kind of
# step took, over shapes that make it the whole cost, and rounded up:
STEP_COST = 5  # a step of a walk over the tree (a listing, a link, an index entry): 2.4 to 5.3
ELEMENT_COST = 13  # a node of an element the page names (its links, its tables): 10 to 13
CALL_COST = 5  # a painting call MuPDF makes (and its operator, `OP_COST`): 4.7 to 5.5 in all
OP_COST = 1  # an operator the processor looks at: 1.03
DRAWING_COST = 8  # a drawing the page reports: 3.6 plain, 7.3 inside marked content
# A page is cut off at 3 seconds of this work, a document at 10. A document that spends all of it
# (a 35 MB file of 230,000 figures on 30 pages) took 7.3 s in `figures` and 10.3 s in
# `tagged.read`, with the last seven pages saying `LIMIT`. A unit is a microsecond to within a
# small factor, not exactly: measured on the box (2026-12-05, shared with other work) a unit took
# 0.9 to 1.0 us where one kind of step is all of a page (5,000 and 20,000 figures under one
# element), 1.9 to 2.4 us over 100 to 400 pages of one figure each (the fixed cost of a page, which
# no step counts, is most of what they take; 5.7 on a busier box), and a hostile file that makes
# the charge run ahead of the work (chains 60 deep) 0.15. A real page costs more than it is
# charged, in work that is no tree work (`page_type.turn_page`, the text layer, MuPDF running
# the content): the five textbooks (569 to 1,671 pages) cost 0.55 to 2.7 million units whole,
# 5 to 13 ms a page, at most 11,000 units on their worst page, and 55,000 to 216,000 for 100
# pages (the job's limit).
MAX_ALT_CHARS = 10_000  # characters of an alternate text kept: the rest is cut (`Figure.alt_cut`)
ALT_BYTES_PER_UNIT = 100  # bytes of a string decoded for one unit (6 ns a byte measured)
MAX_TREE_WORK = 3_000_000  # units of looking at the file's tree and what it names, on one page
MAX_DOC_WORK = 10_000_000  # units on a whole document, over every page the reader is asked for
BAD_MCID = -2  # `_Seq.mcid` of a sequence whose `/MCID` is no number an element can be at

# The calls that paint, in the classes the alignment tells apart.
_FILL, _STROKE, _TEXT, _IMAGE, _SHADE = range(5)
_PATHS = (_FILL, _STROKE)
_KIND_OF = {
    "fill_path": _FILL, "stroke_path": _STROKE, "fill_text": _TEXT, "stroke_text": _TEXT,
    "ignore_text": _TEXT, "fill_shade": _SHADE, "fill_image": _IMAGE, "fill_image_mask": _IMAGE,
}  # fmt: skip
# Not registered: clips paint nothing, and text used as a clip is no call PyMuPDF numbers.
_TEXT_MODES = {0: 1, 1: 1, 2: 2, 3: 1, 4: 1, 5: 1, 6: 2, 7: 0}  # calls a text object makes
_PATH_KINDS = frozenset({"fill-path", "stroke-path"})

Link = tuple[str, int]  # an element's role name and its index in its parent's /K
Chain = tuple[Link, ...]


@dataclass(frozen=True, slots=True)
class Figure:
    """What a `Figure` element says. `alt` is its alternate text ("" when it has none), `bbox`
    its box in the displayed frame (None when the tag has none, or the page is rotated; for a
    picture the element holds by reference, where the picture is painted), `placement` its
    `Placement` ("Block", "Inline"...) and `xref` the element's object number (0 for an
    element written directly into its parent). An alternate text of more than `MAX_ALT_CHARS`
    characters is cut there, and `alt_cut` says so: what was read is then not all it says."""

    xref: int
    alt: str
    bbox: BBox | None
    placement: str | None
    alt_cut: bool = False


@dataclass(frozen=True, slots=True)
class Group:
    """One stated group. `paths` and `chars` are in the file's order (see the module text). The
    rest is the tree level's (the marked level fills `role`, `standard`, `depth`, `parent`,
    `reading` and `figure` from the sequences): `parent` is the index of the parent group in
    `Statement.groups` (-1 for the root), `reading` the group's rank in the reading order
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
    """`level` is TREE, MARKED or ORDER; `why` is "" at the tree level, else NO_TREE or the cause
    of the failure of the level above. `chars` holds `(origin_key, text)` per ordinal of the
    plain reading (tree and marked level); `figures` every `Figure` the tree names on the page,
    whatever the level; `artifact`, `unmarked` and `masked` what the page paints outside every
    element (see the module text). At the tree and marked levels every ordinal of `chars` is a
    member of exactly one of `groups`, `artifact`, `unmarked` and `masked`: no character is in
    none, and where two owners claim one the module text says which wins."""

    level: str
    why: str
    groups: tuple[Group, ...]
    chars: tuple[tuple[tuple[int, int], str], ...] = ()
    figures: tuple[Figure, ...] = ()
    artifact: Group = field(default_factory=lambda: Group(ARTIFACT, ()))
    unmarked: Group = field(default_factory=lambda: Group(UNMARKED, ()))
    masked: Group = field(default_factory=lambda: Group(MASKED, ()))

    def subtree(self, index: int) -> tuple[tuple[int, ...], tuple[int, ...]]:
        """The paths and the characters of group `index` and everything under it."""
        wanted = {index}
        for i, g in enumerate(self.groups):  # a parent comes before its children
            if g.parent in wanted:
                wanted.add(i)
        paths = sorted(p for i in wanted for p in self.groups[i].paths)
        chars = sorted(c for i in wanted for c in self.groups[i].chars)
        return tuple(paths), tuple(chars)


class _Failed(Exception):
    def __init__(self, why: str) -> None:
        super().__init__(why)
        self.why = why


# --------------------------------------------------------------------------- the tree of a file


def _same(a: Any, b: Any) -> bool:
    """Whether two PDF objects are the same one (the same number, or equal where direct)."""
    number = int(mupdf.pdf_to_num(a))
    if number or int(mupdf.pdf_to_num(b)):
        return number == int(mupdf.pdf_to_num(b))
    return bool(mupdf.pdf_objcmp(a, b) == 0)


class _Tree:
    """The file's structure tree as the reader reads it: from the private key the file's tree was
    moved to (`structure_move.PRIVATE_KEY`), by object reads only, every walk counted. Made once
    a document; it keeps what it resolved. MuPDF never runs a page of a file that still has its
    tree under `/StructTreeRoot`, so what MuPDF would report of the tree is not what is read."""

    def __init__(self, doc: pymupdf.Document) -> None:
        self.root: Any = None
        self.parents: Any = None
        self.roles: Any = None
        self.slots: dict[int, dict[int, int]] = {}  # parent number -> kid number -> index in /K
        self.chain_of_number: dict[int, tuple[Chain, tuple[Any, ...]]] = {}
        # element number -> the fewest elements a chain through it can have, where a walk up from
        # it ended without a chain (`chain_of`), so that walk is not made again
        self.needs: dict[int, int] = {}
        self.values: dict[int, Any] | None = None  # the `ParentTree`, indexed (`parent_values`)
        self.values_limit = False  # indexing the `ParentTree` took more than a document may
        self.page_work = 0  # units spent on this page, and on the document so far
        self.drawn: tuple[int, Any] | None = None  # the page's `_drawn_resources`, made once
        self.doc_work = 0
        self.unread: set[int] = set()  # pages whose figures were not read: `LIMIT` or an error
        try:
            root = structure_move.private_root(doc)
            if mupdf.pdf_is_dict(root):
                self.root = root
                tree = mupdf.pdf_dict_gets(root, "ParentTree")
                self.parents = tree if mupdf.pdf_is_dict(tree) else None
                roles = mupdf.pdf_dict_gets(root, "RoleMap")
                self.roles = roles if mupdf.pdf_is_dict(roles) else None
        except Exception as exc:
            log.warning("stated: the structure tree could not be opened: %s", type(exc).__name__)
            self.root = None

    # -- work. Every walk over what the file controls (its tree, its number tree, its content, its
    # resources) counts the entries it looks at here, before it reads them: a page is cut off at
    # `MAX_TREE_WORK`, a document at `MAX_DOC_WORK`, both as `LIMIT`.
    def begin_page(self) -> None:
        """Start a page's count. Raises `_Failed(LIMIT)` where the document has spent its work."""
        self.page_work = 0
        self.drawn = None
        if self.doc_work > MAX_DOC_WORK:
            raise _Failed(LIMIT)

    def spend(self, steps: int = 1, cost: int = STEP_COST) -> None:
        """Take `steps` steps of a walk over the tree (`cost` units each) from the page and the
        document. Raises `_Failed(LIMIT)` where either has no more."""
        self.page_work += steps * cost
        self.doc_work += steps * cost
        if self.page_work > MAX_TREE_WORK or self.doc_work > MAX_DOC_WORK:
            raise _Failed(LIMIT)

    def charge(self, units: int) -> None:
        """Count work done outside the tree (operators, painting calls) against the document, in
        the units of the constants above."""
        self.doc_work += units

    # -- the elements
    def _slot(self, parent: Any, node: Any, number: int) -> int:
        """The index of `node` (object number `number`, 0 for a direct one) in `/K` of `parent`,
        -1 where it is not listed there. The array is charged before it is read; an indirect
        parent is indexed once for the document."""
        kids = mupdf.pdf_dict_get(parent, mupdf.PDF_ENUM_NAME_K)
        if not mupdf.pdf_is_array(kids):
            self.spend()
            return 0 if mupdf.pdf_is_dict(kids) and _same(kids, node) else -1
        count = mupdf.pdf_array_len(kids)
        parent_number = int(mupdf.pdf_to_num(parent))
        if number and parent_number:
            table = self.slots.get(parent_number)
            if table is None:
                self.spend(count)
                table = {}
                for i in range(count):
                    kid = int(mupdf.pdf_to_num(mupdf.pdf_array_get(kids, i)))
                    if kid and kid not in table:
                        table[kid] = i
                self.slots[parent_number] = table
            else:
                self.spend()
            return table.get(number, -1)
        self.spend(count)
        for i in range(count):
            if _same(mupdf.pdf_array_get(kids, i), node):
                return i
        return -1

    def chain_of(self, element: Any) -> tuple[Chain, tuple[Any, ...]] | None:
        """The chain of `/K` indexes from the root to `element`, and the element at each link of
        it (the last is `element`), found by the `/P` links and the index each link has in its
        parent's `/K`; None where they do not lead to the root, an element is not listed by its
        parent, or the chain is deeper than `MAX_DEPTH`. What is above an element is found once
        for each object number, and so is what is not: a walk that gives no chain is remembered
        for every element on it (`needs`), so 60,000 sequences that name one failing chain walk it
        once. Every link looked at is charged (`spend`), whether the walk gives a chain or not.
        Raises `_Failed(LIMIT)` where finding it takes more work than a page or a document may."""
        path: list[tuple[Any, int, int]] = []  # the element and each ancestor below the root
        base: tuple[Chain, tuple[Any, ...]] = ((), ())
        node = element
        try:
            for _ in range(MAX_DEPTH + 1):
                self.spend()
                number = int(mupdf.pdf_to_num(node))
                if number and number in self.chain_of_number:
                    base = self.chain_of_number[number]
                    break
                known = self.needs.get(number, 0) if number else 0
                if len(path) + known > MAX_DEPTH:
                    return self._dead(path, known)
                up = mupdf.pdf_dict_get(node, mupdf.PDF_ENUM_NAME_P)
                slot = self._slot(up, node, number) if mupdf.pdf_is_dict(up) else -1
                if slot < 0:  # no parent lists it: no chain through it, however far
                    path.append((node, number, slot))
                    return self._dead(path, MAX_DEPTH)
                path.append((node, number, slot))
                if _same(up, self.root):
                    break
                node = up
            else:  # cut off: the last one's parent is not the root, and is one more element
                return self._dead(path, 1)
            if len(base[0]) + len(path) > MAX_DEPTH:
                return self._dead(path, len(base[0]))
            chain, elements = base
            for held, number, slot in reversed(path):
                name = mupdf.pdf_to_name(mupdf.pdf_dict_get(held, mupdf.PDF_ENUM_NAME_S))
                chain = (*chain, (name, slot))
                elements = (*elements, held)
                if number:
                    self.chain_of_number[number] = (chain, elements)
            return chain, elements
        except _Failed:
            raise
        except Exception:
            return None

    def _dead(self, path: list[tuple[Any, int, int]], above: int) -> None:
        """Remember that `path` (an element and its ancestors, the element first) has no chain
        within `MAX_DEPTH`: a chain through each has at least as many elements as are left of the
        path from it, and `above` more above the last. A later walk that comes to one of them with
        that many links already walked stops there."""
        for index, (_, number, _slot) in enumerate(path):
            if number:
                needs = min(len(path) - index + above, MAX_DEPTH + 1)
                self.needs[number] = max(self.needs.get(number, 0), needs)
        return None

    def standard(self, element: Any) -> str:
        """The standard structure type of `element`'s role, through the RoleMap."""
        name = ""
        with contextlib.suppress(Exception):
            name = mupdf.pdf_to_name(mupdf.pdf_dict_get(element, mupdf.PDF_ENUM_NAME_S))
            for _ in range(8):
                if mupdf.fz_structure_from_string(name) >= 0 or self.roles is None:
                    break
                mapped = mupdf.pdf_to_name(mupdf.pdf_dict_gets(self.roles, name))
                if not mapped or mapped == name:
                    break
                name = mapped
        return name

    def standard_type(self, element: Any) -> str:
        """`standard`, or "" where the role is no standard type."""
        name = self.standard(element)
        return name if mupdf.fz_structure_from_string(name) >= 0 else ""

    # -- the ParentTree
    def parent_values(self) -> dict[int, Any]:
        """The `ParentTree`'s entries by key, read once for the document, every entry of the
        number tree charged (`structure_move.read_number_tree`). Raises `_Failed(LIMIT)` where
        that is more than a page or a document may spend, then and at every later page."""
        if self.values_limit:
            raise _Failed(LIMIT)
        if self.values is None:
            if self.parents is None:
                self.values = {}
            else:
                try:
                    self.values = structure_move.read_number_tree(self.parents, self.spend)
                except _Failed:
                    self.values_limit = True
                    raise
        return self.values

    def element_at(self, key: int, mcid: int) -> Any:
        """The element the `ParentTree` gives marked-content sequence `mcid` of the content stream
        with `key`, or None. The reader never searches: no entry under the key, an array too
        short for the number, or a value that is no element, gives none."""
        value = self.parent_values().get(key)
        with contextlib.suppress(Exception):
            if (
                value is not None
                and mupdf.pdf_is_array(value)
                and 0 <= mcid < mupdf.pdf_array_len(value)
            ):
                element = mupdf.pdf_array_get(value, mcid)
                if mupdf.pdf_is_dict(element):
                    return element
        return None

    def element_of(self, key: int) -> Any:
        """The element the `ParentTree` gives a whole object (a picture) under `key`, or None."""
        value = self.parent_values().get(key)
        with contextlib.suppress(Exception):
            if value is not None and mupdf.pdf_is_dict(value):
                return value
        return None

    def figure_of(self, element: Any, page: pymupdf.Page) -> Figure:
        """What the `Figure` element states. Raises `_Failed(LIMIT)` where decoding its alternate
        text, charged by its length before it is decoded, is more than the page may spend."""
        box: BBox | None = None
        placement: str | None = None
        alt, cut = "", False
        text = None
        with contextlib.suppress(Exception):
            text = mupdf.pdf_dict_get(element, mupdf.PDF_ENUM_NAME_Alt)
            if not mupdf.pdf_is_string(text):
                text = None
        if text is not None:
            self.spend(-(-int(mupdf.pdf_to_str_len(text)) // ALT_BYTES_PER_UNIT), 1)
            with contextlib.suppress(Exception):
                alt, cut = cap_alt(str(mupdf.pdf_to_text_string(text)))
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
        return Figure(int(mupdf.pdf_to_num(element)), alt, box, placement, cut)


def cap_alt(text: str) -> tuple[str, bool]:
    """`text` cut to `MAX_ALT_CHARS` characters, and whether it was cut."""
    return (text[:MAX_ALT_CHARS], True) if len(text) > MAX_ALT_CHARS else (text, False)


def _tree_of(page: pymupdf.Page) -> _Tree:
    doc = cast("pymupdf.Document", page.parent)  # a loaded page always has its document
    tree = vars(doc).get("_stated_tree")
    if tree is None:
        tree = vars(doc)["_stated_tree"] = _Tree(doc)
    return tree


# ------------------------------------------------------------------------ what the device saw


class _Device(mupdf.FzDevice2):  # type: ignore[misc]
    """Runs the page. It records every call PyMuPDF numbers: its class, whether its path has no
    segment, whether it is made inside a mask, and what it is made for (the page's contents, an
    annotation or a widget)."""

    def __init__(self) -> None:
        super().__init__()
        for name in [*_KIND_OF, "begin_mask", "end_mask"]:
            getattr(self, "use_virtual_" + name)()
        self.kinds: list[int] = []
        self.empty: list[bool] = []  # a path call whose path has no segment
        self.nested: list[bool] = []  # made while a soft mask is drawn: no operator names it
        self.phases: list[int] = []  # 0 the page's contents, 1 its annotations, 2 its widgets
        self.phase = 0
        self.over = False
        self.cookie = mupdf.FzCookie()
        self.masks = 0

    def _stop(self) -> None:
        """End the run: a page that takes more than a page may. MuPDF stops at its next operator
        (an exception raised in a callback would be printed by the binding)."""
        self.over = True
        self.cookie.set_abort()

    def _call(self, kind: int, empty: bool = False) -> None:
        if self.over:
            return
        if len(self.kinds) >= MAX_CALLS:
            self._stop()
            return
        self.kinds.append(kind)
        self.empty.append(empty)
        self.nested.append(self.masks > 0)
        self.phases.append(self.phase)

    def fill_path(self, _ctx: Any, path: Any, _even: Any, ctm: Any, *_a: Any) -> None:
        self._call(_FILL, _no_segment(path, ctm))

    def stroke_path(self, _ctx: Any, path: Any, _stroke: Any, ctm: Any, *_a: Any) -> None:
        self._call(_STROKE, _no_segment(path, ctm))

    def fill_text(self, *_a: Any) -> None:
        self._call(_TEXT)

    stroke_text = ignore_text = fill_text

    def fill_image(self, *_a: Any) -> None:
        self._call(_IMAGE)

    fill_image_mask = fill_image

    def fill_shade(self, *_a: Any) -> None:
        self._call(_SHADE)

    def begin_mask(self, *_a: Any) -> None:
        self.masks += 1

    def end_mask(self, *_a: Any) -> None:
        self.masks = max(0, self.masks - 1)


class _Nodes:
    """The elements a page's sequences and pictures name, and their ancestors, as the reader finds
    them: one node for each, numbered as it was first named, with the chain of `/K` indexes from
    the root that is its identity (`_Tree.chain_of`: an element is where its `/P` says and where
    that element's `/K` lists it, or it is none)."""

    def __init__(self, tree: _Tree) -> None:
        self.tree = tree
        self.links: list[Link] = []
        self.elements: list[Any] = []
        self.parents: list[int] = []
        self.by_key: dict[tuple[int, Link], int] = {}
        self.by_num: dict[int, int] = {}
        self.direct: list[tuple[int, Any]] = []  # nodes of elements written into their parent

    def node_of(self, element: Any) -> int:
        """The node of `element`, made (with its ancestors) where it is new; -3 where its `/P`
        links do not lead to the root. Raises `_Failed(LIMIT)` where this takes more than a page
        or a document may."""
        tree = self.tree
        number = int(mupdf.pdf_to_num(element))
        if number:
            tree.spend()
            found = self.by_num.get(number)
            if found is not None:
                return found
        else:
            tree.spend(len(self.direct) + 1)
            for node, held in self.direct:
                if _same(held, element):
                    return node
        reached = tree.chain_of(element)
        if reached is None:
            return -3
        chain, elements = reached
        node = -1
        for link, held in zip(chain, elements, strict=True):
            made = self.by_key.get((node, link))
            if made is None:
                tree.spend(1, ELEMENT_COST)
                if len(self.links) >= MAX_ELEMENTS:
                    raise _Failed(LIMIT)
                made = len(self.links)
                self.by_key[node, link] = made
                self.links.append(link)
                self.elements.append(held)
                self.parents.append(node)
                held_number = int(mupdf.pdf_to_num(held))
                if held_number:
                    self.by_num[held_number] = made
                else:
                    self.direct.append((made, held))
            node = made
        return node

    def chains(self) -> list[Chain]:
        """Every node's chain (a parent is made before its children)."""
        out: list[Chain] = []
        for node, link in enumerate(self.links):
            parent = self.parents[node]
            out.append((*out[parent], link) if parent >= 0 else (link,))
        return out


def _no_segment(path: Any, ctm: Any) -> bool:
    """Whether a path has no segment (a move and nothing drawn): PyMuPDF makes no drawing of it
    and does not number it. MuPDF bounds such a path by the empty rectangle."""
    try:
        box = mupdf.ll_fz_bound_path(path, None, ctm)
        return bool(box.x0 > box.x1)
    except Exception:
        return False


# ------------------------------------------------------------- what the operators say


@dataclass(slots=True)
class _Seq:
    """One marked-content sequence: its tag, its `MCID` (-1 for none), the `ParentTree` key of
    the content stream it is in (-1 for none), its alternate text, its enclosing sequence, and
    whether it holds a picture by reference (`objr`: the `ParentTree` key of that picture)."""

    tag: str
    mcid: int
    key: int
    alt: str
    parent: int
    objr: int = -1
    alt_cut: bool = False


# Operators that end a text object's accumulation (MuPDF paints the text it holds first).
# Measured against MuPDF's calls: every colour operator (even to the same colour), the line
# state operators, `cm`, the marked-content and marking-info operators, a clip.
_FLUSH_OPS = (
    "g", "G", "rg", "RG", "k", "K", "cs", "CS", "SC_color", "SC_pattern", "SC_shade",
    "sc_color", "sc_pattern", "sc_shade", "w", "J", "j", "M", "d", "ri", "MP", "DP", "n",
    "W", "Wstar", "ET",
)  # fmt: skip
_PAINT_OPS = {"f": (_FILL,), "F": (_FILL,), "fstar": (_FILL,), "S": (_STROKE,), "s": (_STROKE,),
              "B": (_FILL, _STROKE), "Bstar": (_FILL, _STROKE), "b": (_FILL, _STROKE),
              "bstar": (_FILL, _STROKE)}  # fmt: skip
# A run that records the sequences and the pictures only (`_run_marks(emit=False)`) looks at these
# operators; the probe at the ones that open marked content; a full run at every operator that
# makes a call MuPDF's device is told of, or changes how the next is made.
_SEQ_OPS = ("cm", "q", "Q", "Do_image", "Do_form", "BDC", "BMC", "EMC")
_PROBE_OPS = ("BDC", "BMC", "Do_form")
_FULL_OPS = tuple(dict.fromkeys((
    *_SEQ_OPS, "sc_pattern", "SC_pattern", *_FLUSH_OPS, *_PAINT_OPS, "Tj", "TJ", "squote", "dquote",
    "Tr", "sh", "BI",
)))  # fmt: skip

_Matrix = tuple[float, float, float, float, float, float]
_IDENTITY: _Matrix = (1.0, 0.0, 0.0, 1.0, 0.0, 0.0)


def _times(m: _Matrix, n: _Matrix) -> _Matrix:
    """`m` applied first, then `n` (the PDF's order for `cm`)."""
    return (
        m[0] * n[0] + m[1] * n[2],
        m[0] * n[1] + m[1] * n[3],
        m[2] * n[0] + m[3] * n[2],
        m[2] * n[1] + m[3] * n[3],
        m[4] * n[0] + m[5] * n[2] + n[4],
        m[4] * n[1] + m[5] * n[3] + n[5],
    )


class _Marks(mupdf.PdfProcessor2):  # type: ignore[misc]
    """Runs the page's content streams (and the forms they draw) as operators. It records the
    marked-content sequences, the painting each one holds as the list of calls MuPDF makes for
    it (`kinds`, with the sequence it is in: `seqs_of`), and the pictures that are an element's
    content by reference (`objrs`: key, box in user space). Without `emit` it records the
    sequences and the pictures only. With the structure tree moved out of the catalog MuPDF
    runs none of the tree's work on a page, so nothing here counts it."""

    def __init__(
        self, doc: Any, tree: _Tree, page_key: int, *, emit: bool, probe: bool = False
    ) -> None:
        super().__init__()
        for name in _PROBE_OPS if probe else _FULL_OPS if emit else _SEQ_OPS:
            getattr(self, "use_virtual_op_" + name)()
        self.probe = probe  # only whether there is a marked-content operator (`_has_marks`)
        self.found = False
        self.doc = doc
        self.tree = tree
        self.emit = emit
        self.cookie = mupdf.FzCookie()
        self.seqs: list[_Seq] = []
        self.open: list[int] = []  # open sequences, innermost last
        self.kinds: list[int] = []
        self.seqs_of: list[int] = []  # per call: the innermost sequence that is open (-1: none)
        self.objrs: list[tuple[int, tuple[float, float, float, float]]] = []
        # The `ParentTree` key in force for the attribution of a sequence (`keys`: -1 inside a
        # pattern cell, whose painting is stated as unmarked).
        self.keys = [page_key]
        self.resources: list[Any] = []
        self.ctm = _IDENTITY
        self.saved: list[tuple[_Matrix, int, tuple[int, int, str, str]]] = []
        self.mode = 0
        self.pending = False
        self.pending_mode = 0
        self.pending_seq = -1
        # text was shown that paints nothing (a clip): its characters have no call. The
        # sequences it was shown in (-1: none), which are the owners of those characters.
        self.unpainted: set[int] = set()
        # The fill and stroke colour: 0 plain, 1 tiling, 2 shading pattern; and the pattern names.
        self.pat: tuple[int, int, str, str] = (0, 0, "", "")
        self.unknown = False  # painting MuPDF's device calls for in a way not modelled
        self.forms = 0
        self.ops = 0
        self.over = False

    # -- bounds
    def _stop(self) -> None:
        """End the run (see `_Device._stop`)."""
        self.over = True
        self.cookie.set_abort()

    def _tick(self) -> None:
        self.ops += 1
        if self.ops > MAX_OPS:
            self._stop()

    def _emit(self, kind: int, seq: int) -> None:
        if self.over or not self.emit:
            return
        if len(self.kinds) >= MAX_CALLS:
            self._stop()
            return
        self.kinds.append(kind)
        self.seqs_of.append(seq)

    def _inner(self) -> int:
        return self.open[-1] if self.open else -1

    # -- text: MuPDF holds the text it is shown and paints it when something flushes it
    def _flush(self, *_a: Any) -> None:
        self._tick()
        if self.pending:
            self.pending = False
            if _TEXT_MODES.get(self.pending_mode, 1) == 0:
                self.unpainted.add(self.pending_seq)
            fill = self.pat[0] == 1 and self.pending_mode in (0, 2, 4, 6)
            stroke = self.pat[1] == 1 and self.pending_mode in (1, 2, 5, 6)
            if (self.pat[0] and self.pending_mode in (0, 2, 4, 6)) or (
                self.pat[1] and self.pending_mode in (1, 2, 5, 6)
            ):
                self.unknown = True
            for _ in range(_TEXT_MODES.get(self.pending_mode, 1)):
                self._emit(_TEXT, self.pending_seq)
            if fill:
                self._cell_paint(self.pat[2])
            if stroke:
                self._cell_paint(self.pat[3])

    def _show(self, filled: bool) -> None:
        self._tick()
        if not filled:
            return
        if self.pending and self.pending_mode != self.mode:
            self._flush()
        if not self.pending:
            self.pending = True
            self.pending_mode = self.mode
            self.pending_seq = self._inner()

    def op_Tj(self, _ctx: Any, _text: Any, length: int) -> None:
        self._show(length > 0)

    def op_squote(self, _ctx: Any, _text: Any, length: int) -> None:
        self._show(length > 0)

    def op_dquote(self, _ctx: Any, _aw: Any, _ac: Any, _text: Any, length: int) -> None:
        self._show(length > 0)

    def op_TJ(self, _ctx: Any, array: Any) -> None:
        filled = False
        for i in range(mupdf.ll_pdf_array_len(array)):
            item = mupdf.ll_pdf_array_get(array, i)
            if mupdf.ll_pdf_is_string(item) and mupdf.ll_pdf_to_str_len(item) > 0:
                filled = True
                break
        self._show(filled)

    def op_Tr(self, _ctx: Any, mode: int) -> None:
        self._tick()
        if self.pending and mode != self.mode:
            self._flush()
        self.mode = int(mode)

    # -- state
    def op_q(self, *_a: Any) -> None:
        self._tick()
        self.saved.append((self.ctm, self.mode, self.pat))

    def op_Q(self, *_a: Any) -> None:
        self._flush()
        if self.saved:
            self.ctm, self.mode, self.pat = self.saved.pop()

    def op_cm(self, _ctx: Any, a: float, b: float, c: float, d: float, e: float, f: float) -> None:
        self._flush()
        self.ctm = _times((a, b, c, d, e, f), self.ctm)

    # -- painting
    def _paint(self, kinds: tuple[int, ...]) -> None:
        """A path painted with a shading pattern is a clip and a shading to MuPDF, not a path;
        one painted with a tiling pattern is a clip and the calls of the pattern's cell, once
        (inline when the area is one cell, in a tile else; the device is told of neither)."""
        self._tick()
        seq = self._inner()
        for kind in kinds:
            pattern = self.pat[0 if kind == _FILL else 1] if kind in _PATHS else 0
            if pattern == 1:
                self._cell_paint(self.pat[2 if kind == _FILL else 3])
            else:
                self._emit(_SHADE if pattern == 2 else kind, seq)

    def _cell_paint(self, name: str) -> None:
        """One paint that uses the tiling pattern `name`: MuPDF runs the pattern's cell, once for
        each paint (a path's fill and its stroke are two, text shown between two operators that
        flush it is one, an image mask is one), whatever the area, and the device is told of its
        calls."""
        self._cell(name)

    def _cell(self, name: str) -> None:
        """The calls of a tiling pattern's cell: its content run, as a form's is. The attribution
        key is -1: its painting is stated as unmarked."""
        pattern = self._resource("Pattern", name)
        if pattern is None:
            self.unknown = True
            return
        self._run_stream(pattern, self._own_resources(pattern), key=-1, fresh=True)

    def _own_resources(self, stream: Any) -> Any:
        """The resources a stream names, else those of the stream that runs it."""
        with contextlib.suppress(Exception):
            own = mupdf.pdf_dict_gets(stream, "Resources")
            if mupdf.pdf_is_dict(own):
                return own
        return self.resources[-1] if self.resources else None

    def _run_stream(
        self,
        stream: Any,
        resources: Any,
        *,
        key: int,
        matrix: _Matrix = _IDENTITY,
        fresh: bool = False,
    ) -> None:
        """Run a content stream MuPDF runs, with its attribution `key`. `fresh`: the colours are
        those of a new graphics state (a pattern's cell)."""
        self.forms += 1
        if self.forms > MAX_FORMS or len(self.keys) > MAX_DEPTH:
            self._stop()
            return
        saved = (self.ctm, self.mode, self.pat)
        self.ctm = _times(matrix, self.ctm)
        if fresh:
            self.pat = (0, 0, "", "")
        self.resources.append(resources)
        self.keys.append(key)
        depth = len(self.open)
        try:
            self.pdf_process_contents(self.doc, resources, stream, self.cookie)
            self._flush()
        finally:
            del self.open[depth:]
            self.keys.pop()
            self.resources.pop()
            self.ctm, self.mode, self.pat = saved

    def op_sh(self, *_a: Any) -> None:
        self._flush()
        self._paint((_SHADE,))

    def op_BI(self, _ctx: Any, image: Any, *_a: Any) -> None:
        self._flush()
        self.unknown |= bool(self.pat[0])
        if self.pat[0] == 1:  # a mask is painted with the fill colour (any inline image is
            mask = True  # taken for one where it cannot be told: the count is then too high)
            with contextlib.suppress(Exception):
                mask = bool(image.imagemask())
            if mask:
                self._cell_paint(self.pat[2])
        self._paint((_IMAGE,))

    def _resource(self, group: str, name: str) -> Any:
        if not self.resources:
            return None
        with contextlib.suppress(Exception):
            table = mupdf.pdf_dict_gets(self.resources[-1], group)
            found = mupdf.pdf_dict_gets(table, name)
            if mupdf.pdf_is_dict(found):
                return found
        return None

    def op_Do_image(self, _ctx: Any, name: str, _image: Any) -> None:
        self._flush()
        self._tick()
        kinds = (_IMAGE,) if self.emit else ()
        image = self._resource("XObject", name)
        if self.pat[0] and image is not None:
            with contextlib.suppress(Exception):
                mask = mupdf.pdf_dict_gets(image, "ImageMask")
                if mupdf.pdf_to_bool(mask):
                    self.unknown = True
                    if self.pat[0] == 1:
                        self._cell_paint(self.pat[2])
        picture = -1
        if image is not None and self.tree.root is not None:
            with contextlib.suppress(Exception):
                key = mupdf.pdf_dict_gets(image, "StructParent")
                if mupdf.pdf_is_int(key):
                    picture = int(mupdf.pdf_to_int(key))
        if picture >= 0:
            m = self.ctm
            xs = (m[4], m[4] + m[0], m[4] + m[2], m[4] + m[0] + m[2])
            ys = (m[5], m[5] + m[1], m[5] + m[3], m[5] + m[1] + m[3])
            self.objrs.append((picture, (min(xs), min(ys), max(xs), max(ys))))
            if kinds:
                self.seqs.append(_Seq("", -1, -1, "", self._inner(), picture))
                self.open.append(len(self.seqs) - 1)
        self._paint(kinds)
        if picture >= 0 and kinds:
            self.open.pop()

    def op_Do_form(self, _ctx: Any, name: str, _form: Any) -> None:
        self._flush()
        self._tick()
        form = self._resource("XObject", name)
        if form is None:
            return
        matrix: _Matrix = _IDENTITY
        with contextlib.suppress(Exception):
            raw = mupdf.pdf_dict_gets(form, "Matrix")
            if mupdf.pdf_is_array(raw) and mupdf.pdf_array_len(raw) == 6:
                matrix = cast("_Matrix", tuple(mupdf.pdf_array_get_real(raw, i) for i in range(6)))
        self._run_stream(
            form,
            self._own_resources(form),
            key=_struct_key(form, "StructParents"),
            matrix=matrix,
        )

    # -- marked content
    def _begin(self, tag: str, props: Any) -> None:
        self._flush()
        if self.probe:
            self.found = True
            self._stop()
            return
        if self.over or len(self.seqs) >= MAX_SEQUENCES or len(self.open) >= MAX_DEPTH:
            self._stop()
            return
        mcid, alt, cut = -1, "", False
        if props is not None and mupdf.ll_pdf_is_dict(props):
            with contextlib.suppress(Exception):
                value = mupdf.ll_pdf_dict_gets(props, "MCID")
                if mupdf.ll_pdf_is_int(value) and int(mupdf.ll_pdf_to_int(value)) >= 0:
                    mcid = int(mupdf.ll_pdf_to_int(value))
                elif not mupdf.ll_pdf_is_null(
                    value
                ):  # an /MCID that no element is at: the sequence is no one's
                    mcid = BAD_MCID
            if self.emit:
                with contextlib.suppress(Exception):
                    value = mupdf.ll_pdf_dict_gets(props, "Alt")
                    if mupdf.ll_pdf_is_string(value):
                        try:  # charged by its length before it is decoded
                            self.tree.spend(
                                -(-int(mupdf.ll_pdf_to_str_len(value)) // ALT_BYTES_PER_UNIT), 1
                            )
                        except _Failed:  # an exception raised here would only be printed
                            self._stop()
                            return
                        alt, cut = cap_alt(str(mupdf.ll_pdf_to_text_string(value)))
        self.seqs.append(_Seq(tag, mcid, self.keys[-1], alt, self._inner(), alt_cut=cut))
        self.open.append(len(self.seqs) - 1)

    def op_BDC(self, _ctx: Any, tag: str, _raw: Any, props: Any) -> None:
        self._tick()
        self._begin(tag, props)

    def op_BMC(self, _ctx: Any, tag: str) -> None:
        self._tick()
        self._begin(tag, None)

    def op_EMC(self, *_a: Any) -> None:
        self._tick()
        # MuPDF flushes text at an EMC that closes a sequence; one with nothing open does not.
        if self.open:
            self._flush()
            self.open.pop()


def _colour_op(which: int, pattern: int) -> Any:
    def op(self: _Marks, _ctx: Any = None, name: Any = "", *_a: Any) -> None:
        self._flush()
        kinds = list(self.pat)
        kinds[which] = pattern
        kinds[2 + which] = name if pattern == 1 and isinstance(name, str) else ""
        self.pat = (kinds[0], kinds[1], kinds[2], kinds[3])

    return op


def _fill_in(cls: type[_Marks]) -> None:
    for name in _FLUSH_OPS:
        setattr(cls, "op_" + name, _Marks._flush)
    for name in ("g", "rg", "k", "cs", "sc_color"):
        setattr(cls, "op_" + name, _colour_op(0, 0))
    for name in ("G", "RG", "K", "CS", "SC_color"):
        setattr(cls, "op_" + name, _colour_op(1, 0))
    cls.op_sc_pattern = _colour_op(0, 1)
    cls.op_sc_shade = _colour_op(0, 2)
    cls.op_SC_pattern = _colour_op(1, 1)
    cls.op_SC_shade = _colour_op(1, 2)
    for name, kinds in _PAINT_OPS.items():
        setattr(cls, "op_" + name, lambda self, *_a, kinds=kinds: self._paint(kinds))


_fill_in(_Marks)


# ---------------------------------------------------------------------------------- one run


@dataclass(slots=True)
class _Run:
    """What one run of a page gave: MuPDF's calls (`device`), the operators' marked content
    (`marks`), the elements the sequences name (`nodes`) with the owner of each sequence
    (`owners`, see `_resolve`) and, once aligned, the paint (an index into `marks.kinds`) behind
    each call."""

    device: _Device
    marks: _Marks
    nodes: _Nodes
    owners: list[int] = field(default_factory=list)
    paint_of: list[int] = field(default_factory=list)


def _struct_key(owner: Any, name: str) -> int:
    """A structure key as the file's reader takes it (an integer, a real rounded, anything else
    and -1: no key)."""
    with contextlib.suppress(Exception):
        return int(mupdf.pdf_to_int_default(mupdf.pdf_dict_gets(owner, name), -1))
    return -1


def _device_cost(device: _Device) -> int:
    """The work the device's run took: its painting calls."""
    return len(device.kinds) * CALL_COST


def _run_marks(page: pymupdf.Page, tree: _Tree, *, emit: bool) -> _Marks:
    """Run the page's content streams through MuPDF's content-stream processor (and the forms
    and pattern cells they paint). `emit` records the painting calls too; without it only the
    marked-content sequences and the pictures are recorded. Raises `_Failed(LIMIT)` where that
    takes more than a page may."""
    doc = mupdf.pdf_document_from_fz_document(cast("pymupdf.Document", page.parent).this)
    pdf_page = mupdf.pdf_page_from_fz_page(page.this)
    marks = _Marks(doc, tree, _struct_key(pdf_page.obj(), "StructParents"), emit=emit)
    resources = mupdf.pdf_page_resources(pdf_page)
    marks.resources.append(resources)
    try:
        contents = mupdf.pdf_dict_get(pdf_page.obj(), mupdf.PDF_ENUM_NAME_Contents)
        # the binding's signature has five arguments; its stub lists a sixth that it fills in
        mupdf.pdf_process_contents(  # ty: ignore[missing-argument]
            marks, doc, resources, contents, marks.cookie
        )
        marks._flush()
    except Exception:
        if marks.over:
            raise _Failed(LIMIT) from None
        raise
    finally:
        mupdf.pdf_close_processor(marks)
        tree.charge(marks.ops * OP_COST)
    if marks.over:
        raise _Failed(LIMIT)
    return marks


def _scan(page: pymupdf.Page, tree: _Tree) -> _Run:
    """Run the page, once through MuPDF's content-stream processor and once through its device.
    Raises `_Failed(LIMIT)` where either takes more than a page may."""
    marks = _run_marks(page, tree, emit=True)
    return _Run(_paint(page, tree), marks, _Nodes(tree))


def _paint(page: pymupdf.Page, tree: _Tree) -> _Device:
    """Run the page through MuPDF's device: the painting calls it makes, charged to the
    document's work. Raises `_Failed(LIMIT)` where that takes more than a page may."""
    device = _Device()
    try:
        # What `fz_run_page` does, in its three parts: only the contents have operators.
        for phase, run_part in enumerate(
            (mupdf.fz_run_page_contents, mupdf.fz_run_page_annots, mupdf.fz_run_page_widgets)
        ):
            device.phase = phase
            run_part(page.this, device, mupdf.FzMatrix(), device.cookie)
        mupdf.fz_close_device(device)
    except Exception:
        tree.charge(_device_cost(device))
        if device.over:
            raise _Failed(LIMIT) from None
        raise
    tree.charge(_device_cost(device))
    if device.over:
        raise _Failed(LIMIT)
    return device


def _figures_of(
    nodes: _Nodes, marks: _Marks, tree: _Tree, page: pymupdf.Page
) -> tuple[Figure, ...]:
    """The `Figure` elements the page paints: those its sequences name, and the pictures an
    element holds by reference (`/K` is an `OBJR` to an image that carries `/StructParent`). An
    element is listed once, however many of its marked sequences, or its sequences and its
    references, the page paints (it is one picture to a reader): by its object number, or, for
    an element written directly into its parent, as the node it is."""
    found: list[tuple[int, int, Figure]] = []
    seen: set[int] = set()
    tree.spend(len(nodes.elements))
    for node, element in enumerate(nodes.elements):
        if tree.standard_type(element) == "Figure":
            number = int(mupdf.pdf_to_num(element))
            if number:
                if number in seen:  # before the read: an alternate text can be long
                    continue
                seen.add(number)
            figure = tree.figure_of(element, page)
            found.append((figure.xref, node, figure))
    for key, box in marks.objrs:
        tree.spend()
        element = tree.element_of(key)
        if element is None or tree.standard_type(element) != "Figure":
            continue
        number = int(mupdf.pdf_to_num(element))
        if number and number in seen:
            continue
        seen.add(number)
        figure = tree.figure_of(element, page)
        rect = pymupdf.Rect(*box) * page.transformation_matrix
        painted = (rect.x0, rect.y0, rect.x1, rect.y1)
        figure = Figure(figure.xref, figure.alt, painted, figure.placement, figure.alt_cut)
        found.append((figure.xref, len(nodes.links) + len(found), figure))
    return tuple(f for _, _, f in sorted(found, key=lambda item: item[:2]))


def unread(page: pymupdf.Page) -> bool:
    """True where `figures` did not read this page's figures (`LIMIT`, or an error): a count of
    figures over such a page is not a count of what it holds."""
    with contextlib.suppress(Exception):
        return page.number in _tree_of(page).unread
    return True


@dataclass(frozen=True, slots=True)
class Tags:
    """What one read of a page's structure tree gives a caller that wants no statement: the
    `Figure` elements the page paints and the headings it states, `(level 1 to 6, text)` in the
    tree's order. `left_out` counts the stated headings whose text the page cannot give, a loss
    (see `tags`); `empty` those whose element holds no text, which there is nothing to say of."""

    figures: tuple[Figure, ...] = ()
    headings: tuple[tuple[int, str], ...] = ()
    left_out: int = 0
    empty: int = 0


def figures(page: pymupdf.Page, statement: Statement | None = None) -> list[Figure]:
    """The `Figure` elements the page's structure tree names and the page paints, in the object
    order of the file (the same list as `Statement.figures`). A caller that already holds the
    page's `Statement` passes it and the page is not run again. Never raises; none for a file
    with no tree, for a page that is too much work (`LIMIT`) and for one MuPDF cannot run
    (`unread` says which pages were not read)."""
    if statement is not None:
        return list(statement.figures)
    return list(_read_tags(page, headings=False).figures)


def tags(page: pymupdf.Page) -> Tags:
    """The page's figures and headings from one read of its tree. The figures are `figures`'.
    A heading is an outermost element whose standard type (the `RoleMap` applied) is `H1` to `H6`
    (one inside another is part of the outer); its text is the characters its own marked sequences
    own (and those of the elements under it), as layout reads them (`font_codes`), whatever level
    the page can be stated at: a page whose other characters are ambiguous (`_attribute`) or that
    falls back to the marked or the order level still gives the headings whose own characters are
    not. A heading with a character that painting of another element may also have painted, and
    every heading of a page whose characters cannot be told apart at all, is left out and counted
    in `left_out`; a heading whose own characters spell nothing is counted in `empty`, not as a
    loss. The page's text is read, as for a statement, only where its sequences name a
    heading. A section number the file sets outside the heading's own subtree is not part of its
    text: two census books set a numbered heading as a list item, `L > LI > [Lbl, Lbody > H1]`,
    the number in the `Lbl` beside the `Lbody` the `H1` is in, so the stated text is the heading
    without its number. Never raises."""
    return _read_tags(page, headings=True)


def _read_tags(page: pymupdf.Page, *, headings: bool) -> Tags:
    try:
        tree = _tree_of(page)
        if tree.root is None:
            return Tags()
        tree.begin_page()
        page_type.turn_page(page)
        # The one content run of the page, for the figures and the headings both. Its painting
        # calls are recorded (the run that also runs the pattern cells) only for a page with a
        # tiling pattern, or one whose sequences may name a heading for a caller that wants them,
        # and MuPDF's device runs (`_paint`) only if they do.
        full = _reads_pattern_cells(page, tree) or (headings and _may_name_heading(page, tree))
        marks = _marks_or_none(page, tree) if full else None
        recorded = marks is not None
        if marks is None:  # the sequences alone: no painting is read, no heading is
            marks = _run_marks(page, tree, emit=False)
        nodes = _Nodes(tree)
        owners = _resolve(marks, nodes, tree)
        found = _figures_of(nodes, marks, tree, page)
    except _Failed as failure:  # more work than a page may take
        log.warning("stated: a page's figures were not read: %s", failure.why)
        return _unread_tags(page, headings)
    except Exception as exc:
        log.warning("stated: a page's figures could not be read: %s", type(exc).__name__)
        return _unread_tags(page, headings)
    if not headings:
        return Tags(found)
    shown, left_out, empty = _headings_of(page, tree, nodes, marks if recorded else None, owners)
    return Tags(found, shown, left_out, empty)


def _marks_or_none(page: pymupdf.Page, tree: _Tree) -> _Marks | None:
    """The page's run through the content-stream processor with its painting calls recorded, or
    None where that cannot be done (the figures are then read from its sequences alone, and the
    headings it names are left out and counted)."""
    try:
        return _run_marks(page, tree, emit=True)
    except _Failed as failure:
        log.warning("stated: a page's headings were not read: %s", failure.why)
    except Exception as exc:
        log.warning("stated: a page's headings could not be read: %s", type(exc).__name__)
    return None


def _unread_tags(page: pymupdf.Page, headings: bool) -> Tags:
    """What a page whose reading failed gives: no figures and no headings, the page marked
    unread, and (for a caller that wants the headings) the count of those its own sequences
    name (`_named_headings`), so the headings the failure took are left out and counted, not
    lost. Never raises."""
    left_out = 0
    with contextlib.suppress(Exception):
        tree = _tree_of(page)
        tree.unread.add(page.number or 0)
        if headings:
            left_out = _named_headings(page, tree)
    return Tags(left_out=left_out)


def _heading_above(tree: _Tree, element: Any) -> Any:
    """The outermost heading `element` is or is under (following `/P`), or None."""
    top = None
    for _ in range(MAX_DEPTH):
        if not mupdf.pdf_is_dict(element):
            break
        if _HEADING.fullmatch(tree.standard_type(element)):
            top = element
        element = mupdf.pdf_dict_get(element, mupdf.PDF_ENUM_NAME_P)
    return top


def _may_name_heading(page: pymupdf.Page, tree: _Tree) -> bool:
    """False only where the page's marked sequences cannot name a heading, decided without
    running the page, so that a page with none is not run with its painting recorded. The
    sequences the page's own content makes are the elements in the `ParentTree`'s array under its
    key; those a form makes are under the form's key, and a picture's element is its
    `/StructParent`'s: a page that draws a form or a keyed picture may name a heading, as does one
    that the walk cannot decide (a table or a `ParentTree` array over `MAX_SEQUENCES`, the most
    sequences a run takes, or over the work a page may take, an error). A tiling pattern's cell
    is another content stream, which only a run with its painting recorded runs
    (`_reads_pattern_cells`)."""
    try:
        pdf_page = mupdf.pdf_page_from_fz_page(page.this)
        table = mupdf.pdf_dict_gets(mupdf.pdf_page_resources(pdf_page), "XObject")
        if mupdf.pdf_is_dict(table):
            count = int(mupdf.pdf_dict_len(table))
            if count > MAX_SEQUENCES:
                return True
            tree.spend(count)
            for index in range(count):
                found = mupdf.pdf_dict_get_val(table, index)
                if mupdf.pdf_is_dict(found) and (
                    mupdf.pdf_to_name(mupdf.pdf_dict_gets(found, "Subtype")) != "Image"
                    or mupdf.pdf_is_int(mupdf.pdf_dict_gets(found, "StructParent"))
                ):
                    return True
        key = _struct_key(pdf_page.obj(), "StructParents")
        value = tree.parent_values().get(key) if key >= 0 else None
        if value is None or not mupdf.pdf_is_array(value):
            return False
        length = int(mupdf.pdf_array_len(value))
        if length > MAX_SEQUENCES:
            return True
        tree.spend(length)
        return any(
            _heading_above(tree, mupdf.pdf_array_get(value, index)) is not None
            for index in range(length)
        )
    except Exception:
        return True


def _drawn_resources(page: pymupdf.Page, tree: _Tree) -> tuple[list[Any], list[Any]] | None:
    """The resource dictionaries a page draws with, without running it: its own and those of the
    forms it paints, nested, and the XObjects found in them. A form is looked at once, however
    often it is listed, and so is a resource dictionary, by object number, however many forms
    share it (a cycle ends, and the walk grows with the distinct dictionaries, not with the forms
    that name them). None where the XObjects found are more than `MAX_FORMS`, the most forms a run
    of the page takes: the walk looks at what a run could paint, so a page it gives up on is one the
    run gives up on too. Each dictionary is charged to the page before it is read. Made once for
    a page (`_keys_of` and `_reads_pattern_cells` ask for it)."""
    if tree.drawn is not None and tree.drawn[0] == page.number:
        return tree.drawn[1]
    first = mupdf.pdf_page_resources(mupdf.pdf_page_from_fz_page(page.this))
    resources = [first]
    items: list[Any] = []
    held: set[int] = set()  # the forms looked at
    walked = {int(mupdf.pdf_to_num(first))}  # the resource dictionaries met (0: a direct one)
    walk: tuple[list[Any], list[Any]] | None = (resources, items)
    for found in resources:  # grows as forms are met
        xobjects = mupdf.pdf_dict_gets(found, "XObject")
        if not mupdf.pdf_is_dict(xobjects):
            continue
        count = int(mupdf.pdf_dict_len(xobjects))
        if len(items) + count > MAX_FORMS:
            walk = None
            break
        tree.spend(count)
        for index in range(count):
            item = mupdf.pdf_dict_get_val(xobjects, index)
            items.append(item)
            number = int(mupdf.pdf_to_num(item))
            if number:
                if number in held:
                    continue
                held.add(number)
            inner = mupdf.pdf_dict_gets(item, "Resources")
            if mupdf.pdf_is_dict(inner):
                where = int(mupdf.pdf_to_num(inner))
                if where:
                    if where in walked:
                        continue
                    walked.add(where)
                resources.append(inner)
    tree.drawn = (page.number or 0, walk)
    return walk


def _reads_pattern_cells(page: pymupdf.Page, tree: _Tree) -> bool:
    """Whether the resources the page draws with, its own and its forms', hold a tiling pattern
    (or the walk cannot tell). The cell of one is a content stream MuPDF runs for the page, whose
    forms and pictures keep their own `/StructParents`: only a run with its painting recorded
    (`emit=True`) runs it, so a page that has one is read by that run whatever its sequences
    name, for the figures as for the headings and the tables."""
    try:
        walk = _drawn_resources(page, tree)
        if walk is None:
            return True
        for found in walk[0]:
            table = mupdf.pdf_dict_gets(found, "Pattern")
            if not mupdf.pdf_is_dict(table):
                continue
            count = int(mupdf.pdf_dict_len(table))
            if count > MAX_SEQUENCES:
                return True
            tree.spend(count)
            if any(
                mupdf.pdf_is_dict(held)
                and mupdf.pdf_to_int_default(mupdf.pdf_dict_gets(held, "PatternType"), 0) == 1
                for held in (mupdf.pdf_dict_get_val(table, index) for index in range(count))
            ):
                return True
        return False
    except Exception:
        return True


def _named_headings(page: pymupdf.Page, tree: _Tree) -> int:
    """How many outermost headings the page's own marked sequences name, from the `ParentTree`'s
    array under the page's key, without running the page. It is the count of what a page that
    could not be read left out: at least that many, since a heading only a form's sequences name
    is under another key. 0 where the `ParentTree` cannot be read within the work a page may take
    (that page is then in `unread`, and its headings are not counted). Never raises."""
    try:
        pdf_page = mupdf.pdf_page_from_fz_page(page.this)
        key = _struct_key(pdf_page.obj(), "StructParents")
        tree.begin_page()  # the page's own budget was what ran out; this walk has a fresh one
        value = tree.parent_values().get(key) if key >= 0 else None
        if value is None or not mupdf.pdf_is_array(value):
            return 0
        length = min(int(mupdf.pdf_array_len(value)), MAX_ELEMENTS)
        tree.spend(length)
        numbers: set[int] = set()
        direct: list[Any] = []  # a heading written into its parent has no number
        for index in range(length):
            top = _heading_above(tree, mupdf.pdf_array_get(value, index))
            if top is None:
                continue
            number = int(mupdf.pdf_to_num(top))
            if number:
                numbers.add(number)
            elif not any(_same(top, held) for held in direct):
                direct.append(top)
        return len(numbers) + len(direct)
    except Exception:
        return 0


# ------------------------------------------------------------------- the two runs, aligned


def _align(run: _Run) -> None:
    """Give each call MuPDF made the painting operator that made it (`run.paint_of`; -1 for
    none). The operators' list of calls must be the device's list of the page's contents, call
    for call, in length and kind. Two kinds of call have no operator and are no part of that
    list: the calls made while a soft mask is drawn, and those of the page's annotations and
    widgets (their appearance streams are not the page's contents). Raises `_Failed(ALIGN)`
    where the lists differ."""
    device, marks = run.device, run.marks
    if marks.unknown:
        raise _Failed(ALIGN)
    top = [i for i, nested in enumerate(device.nested) if not nested and not device.phases[i]]
    if [device.kinds[i] for i in top] != marks.kinds:
        raise _Failed(ALIGN)
    paint = [-1] * len(device.kinds)
    for operator, call in enumerate(top):
        paint[call] = operator
    run.paint_of = paint


def _reconcile(
    kinds: Sequence[int], empty: Sequence[bool], drawings: Sequence[dict]
) -> tuple[list[int], set[int]]:
    """The call of each drawing, and the calls that are a drawing's stroke after its fill.
    PyMuPDF numbers the calls but not the paths with no segment; a drawing's `seqno` is its
    first call's number in that count. Raises `_Failed` where a drawing does not land on a call
    of its kind, or a path call is left that no drawing holds."""
    total = len(kinds)
    first: list[int] = []
    second: set[int] = set()
    claimed = 0
    c = n = 0
    for d in drawings:
        at = int(d.get("seqno", -1))
        want = {"f": [_FILL], "s": [_STROKE]}.get(d.get("type"), [_FILL, _STROKE])
        while c < total and n < at:
            if not (kinds[c] in _PATHS and empty[c]):
                n += 1
            c += 1
        for step, kind in enumerate(want):
            while c < total and kinds[c] in _PATHS and empty[c]:
                c += 1
            if n != at + step or c >= total or kinds[c] != kind:
                raise _Failed(CALLS)
            if step == 0:
                first.append(c)
            else:
                second.add(c)
            claimed += 1
            c += 1
            n += 1
    paths = sum(1 for i in range(total) if kinds[i] in _PATHS and not empty[i])
    if claimed != paths:
        raise _Failed(UNCLAIMED)
    return first, second


def _plain_chars(
    page: pymupdf.Page, raw: list[dict] | None = None
) -> tuple[list[tuple[tuple[int, int], str]], set[int]]:
    """The characters of the plain reading (origin key and text) and the ordinals that start a
    span. A caller that wants layout's reading of the same characters (`_spelled`) passes a list
    in `raw`, which gets the extraction's blocks, so the page is extracted once."""
    flags = page_type.TEXT_FLAGS | page_type.actualtext_flag(page)
    plain: list[tuple[tuple[int, int], str]] = []
    starts: set[int] = set()
    blocks = glyph_boxes.raw_blocks(page, flags=flags)
    if raw is not None:
        raw.extend(blocks)
    for block in blocks:
        if block.get("type") == 0:
            for line in block["lines"]:
                for span in line["spans"]:
                    starts.add(len(plain))
                    chars = span["chars"]
                    keys = page_type.origin_keys(c["origin"] for c in chars)
                    plain.extend(zip(keys, (c["c"] for c in chars), strict=True))
    return plain, starts


def _blank(code: int) -> bool:
    """A character that paints no ink: a space of any width, a control or a format character
    (a zero-width space, a soft hyphen). The text layer drops a call that holds only these, so no
    character of the plain reading is theirs."""
    if code in page_type.SPACES:
        return True
    return 0 <= code <= 0x10FFFF and unicodedata.category(chr(code)) in _BLANK


_BLANK = frozenset({"Zs", "Zl", "Zp", "Cc", "Cf"})


def _painted_by(
    page: pymupdf.Page,
) -> tuple[dict[tuple[int, int], list[tuple[int, int]]], set[int], set[int]]:
    """The glyphs the text trace holds (`get_texttrace`: the call numbers are those of the
    drawings' count with nothing left out but the text used as a clip), by origin: each as the
    number of the call that painted it and its character code; the calls the trace holds; and
    those of them that paint no ink on the page (only `_blank` characters, or glyphs the page
    does not hold: the text layer drops a glyph whose box misses the page)."""
    out: dict[tuple[int, int], list[tuple[int, int]]] = {}
    calls: set[int] = set()
    inked: set[int] = set()
    # the trace is in the unrotated page's space; plain numbers, as `pymupdf.Rect.intersects`
    # compares them (neither box empty or infinite, and the two overlap), with no `Rect` made
    fx0, fy0, fx1, fy1 = page.rect * page.derotation_matrix
    frame_open = fx0 < fx1 and fy0 < fy1 and not _unbounded(fx0, fy0, fx1, fy1)
    for span in glyph_boxes.trace(page):
        seq = int(span.get("seqno", -1))
        calls.add(seq)
        chars = span.get("chars", ())
        for ch, key in zip(chars, page_type.origin_keys(c[2] for c in chars), strict=True):
            out.setdefault(key, []).append((seq, int(ch[0])))
            if frame_open and seq not in inked and not _blank(int(ch[0])):
                x0, y0, x1, y1 = ch[3]
                if (
                    x0 < x1
                    and y0 < y1
                    and not _unbounded(x0, y0, x1, y1)
                    and x0 < fx1
                    and fx0 < x1
                    and y0 < fy1
                    and fy0 < y1
                ):
                    inked.add(seq)
    return out, calls, calls - inked


def _unbounded(x0: float, y0: float, x1: float, y1: float) -> bool:
    """The infinite rectangle (`pymupdf.Rect.is_infinite`)."""
    return x0 == y0 == pymupdf.FZ_MIN_INF_RECT and x1 == y1 == pymupdf.FZ_MAX_INF_RECT


def _calls_of(glyphs: Sequence[tuple[int, int]], text: str) -> tuple[int, ...]:
    """The calls that may have painted a character, from the glyphs the trace holds at its
    origin: those whose character code is the character's, or all of them where none is (the
    text layer reads ActualText and ligatures its own way)."""
    if len(glyphs) == 1:  # the one glyph there is: its call, whatever its code
        return (glyphs[0][0],)
    same = [call for call, code in glyphs if len(text) == 1 and code == ord(text)]
    return tuple(sorted(set(same or [call for call, _ in glyphs])))


def _ligature_part(
    painted: dict[tuple[int, int], list[tuple[int, int]]],
    plain: Sequence[tuple[tuple[int, int], str]],
    ordinal: int,
) -> bool:
    """Whether the character is the second letter of a ligature the character before it is the
    glyph of: the trace holds that glyph with this character's code as well, at its origin."""
    text = plain[ordinal][1]
    if ordinal == 0 or len(text) != 1:
        return False
    return any(code == ord(text) for _, code in painted.get(plain[ordinal - 1][0], ()))


@dataclass(slots=True)
class _Facts:
    """What conservation established: the call of each drawing, the plain reading and, for each
    character, the calls that may have painted it (one where the evidence is exact; none for a
    space nothing painted, or text that is only a clip)."""

    drawing_call: list[int]
    plain: list[tuple[tuple[int, int], str]]
    char_calls: list[tuple[int, ...] | None]
    starts: set[int]  # the ordinals that start a span of the plain reading


def _conserve(
    page: pymupdf.Page, drawings: Sequence[dict], run: _Run, raw: list[dict] | None = None
) -> _Facts:
    """Check what both levels rest on. Raises `_Failed` with the cause. `raw` is what
    `_plain_chars` hands back of its extraction."""
    device = run.device
    if device.over:
        raise _Failed(LIMIT)
    _align(run)
    first, _second = _reconcile(device.kinds, device.empty, drawings)
    plain, starts = _plain_chars(page, raw)
    painted, traced, blank = _painted_by(page)
    total = len(device.kinds)
    if any(not 0 <= c < total or device.kinds[c] != _TEXT for c in traced) or any(
        device.kinds[c] == _TEXT and c not in traced for c in range(total)
    ):
        raise _Failed(CHARS)
    char_calls: list[tuple[int, ...] | None] = []
    calls: tuple[int, ...] | None = None
    pointed: set[int] = set()
    for ordinal, (key, text) in enumerate(plain):
        # A character is matched to the call that painted a glyph at its origin (rounded to half
        # a point) and, where the trace holds more than one there, of its character code. One no
        # glyph has the origin of is a part of the glyph before it in its span (a ligature's
        # second letter), a space between two words that nothing painted, or text the page shows
        # as a clip (it paints nothing, so no call holds it and no group does).
        glyphs = painted.get(key)
        if glyphs:
            calls = _calls_of(glyphs, text)
            pointed.update(calls)
        elif ordinal in starts or (
            run.marks.unpainted and text.strip() and not _ligature_part(painted, plain, ordinal)
        ):
            # nothing painted it, in a span of its own or one that other text painted before
            # it: a clip's text, whose owner is the one it was shown in (`_collect`)
            calls = None
        if calls is None and text.strip() and not run.marks.unpainted:
            raise _Failed(CHARS)
        char_calls.append(calls)
    # every text call that paints ink on the page is a glyph some character is of
    if any(
        device.kinds[c] == _TEXT and not device.nested[c] and c not in pointed and c not in blank
        for c in range(total)
    ):
        raise _Failed(NO_CHAR)
    return _Facts(first, plain, char_calls, starts)


# ---------------------------------------------------------------------------- the owners


def _resolve(marks: _Marks, nodes: _Nodes, tree: _Tree) -> list[int]:
    """Per marked-content sequence: the element (a node of `nodes`) its painting belongs to, `-1`
    for what no element holds (outside every sequence, a sequence whose `/MCID` is no number the
    `ParentTree` has an element at, a picture's own sequence), `-2` for an artifact and `-3` for
    a sequence the `ParentTree` gives an element whose `/P` links do not reach the root. The
    reader never searches: a sequence is the element at its `MCID` in the array under the key of
    its content stream, or no one's. The elements of the pictures an element holds by reference
    are made nodes too. Raises `_Failed(LIMIT)` where this takes more than a page may."""
    resolved: list[int] = []
    for seq in marks.seqs:
        tree.spend()
        inner = resolved[seq.parent] if seq.parent >= 0 else -1
        if seq.tag == "Artifact":
            resolved.append(-2)
        elif seq.mcid >= 0 or seq.mcid == BAD_MCID:
            element = tree.element_at(seq.key, seq.mcid) if seq.key >= 0 else None
            resolved.append(nodes.node_of(element) if element is not None else -1)
        elif seq.objr >= 0:
            resolved.append(-1)
        else:
            resolved.append(inner)  # a sequence with no MCID is the one around it
    for key, _box in marks.objrs:
        element = tree.element_of(key)
        if element is not None:
            nodes.node_of(element)
    return resolved


def _check_reported(run: _Run, owners: list[int]) -> None:
    """Every sequence that paints resolves to an element the file's tree has (`-3` is a sequence
    whose element the `ParentTree` gives and whose `/P` links lead nowhere). MuPDF's own account
    of which element a call is in is not compared with it: MuPDF reports an element lazily, so
    the text a sequence ends with is in the element before it."""
    for paint in run.paint_of:
        if paint >= 0:
            seq = run.marks.seqs_of[paint]
            if seq >= 0 and owners[seq] == -3:
                raise _Failed(MCID)


# Owners that are no element: what is painted outside every sequence (or by one that resolves to
# no element, or by an annotation), inside `/Artifact`, and while a soft mask is drawn.
_UNMARKED, _ARTIFACT, _MASKED = -1, -2, -4
_DOUBT = -5  # `_attribute`: a character that several owners may have painted and no rule settles


def _shown_owners(run: _Run, owners: list[int], *, strict: bool = True) -> set[int]:
    """The owners of the marked content that text which paints nothing (a clip) was shown in,
    from the processor. Raises `_Failed(MCID)` for one in a sequence whose element the file's
    tree does not hold (`_check_reported`), unless `strict` is off (the headings, which read only
    the elements they name)."""
    found: set[int] = set()
    for seq in run.marks.unpainted:
        owner = owners[seq] if seq >= 0 else _UNMARKED
        if owner == -3 and strict:
            raise _Failed(MCID)
        found.add(owner)
    return found


def _owner_of_call(run: _Run, owners: list[int], call: int) -> int:
    if run.device.nested[call]:
        return _MASKED
    paint = run.paint_of[call]
    seq = run.marks.seqs_of[paint] if paint >= 0 else -1
    return owners[seq] if seq >= 0 else _UNMARKED


def _attribute(
    facts: _Facts, owner: Any, shown: set[int]
) -> tuple[dict[int, list[int]], dict[int, int], dict[int, frozenset[int]]]:
    """The drawings by owner and the owner of each character (`owned`, by ordinal), where
    `owner(call)` names it, and for the characters the page cannot give to one owner (`_DOUBT`
    in `owned`) the owners they may be of (`doubt`). Every character that a call painted goes to
    one owner; none is left out. Where calls of different owners may have painted it:

    - none of the owners is an element (what is painted outside every element: unmarked, an
      artifact, a soft mask's): it goes to the first of those in that order, so content wins over
      an artifact (`max` of the owner numbers, `_UNMARKED` > `_ARTIFACT` > `_MASKED`);
    - a blank character (a space, which two elements may both set at one place) goes to the owner
      of the character before it in its span, where that character has a single owner (as an
      unpainted space does); where there is none, the page cannot say whose it is (`_DOUBT`);
    - any other character with an element among its owners is one the page cannot give to an
      owner (`_DOUBT`, with the owners that painted it).

    A character no call painted (a space nothing painted, a ligature's second letter, text that
    is only a clip) goes to the owner of the character before it where it is in the same span, as
    the space and the letter are the span's, as is a blank that starts one (and a doubt of the one
    before is its doubt). Text that only a clip showed (a character that starts a span, or any
    that is no blank and follows an owner that showed no clip: a watermark on the line of an
    element's words, in their font) goes to the owner of the marked content that text was shown
    in, which the processor knows (`shown`, the owners of every such show on the page), where
    there is one; where there are several the page cannot say whose it is (`_DOUBT`, with
    `shown`)."""
    paths: dict[int, list[int]] = {}
    for index, call in enumerate(facts.drawing_call):
        paths.setdefault(owner(call), []).append(index)
    owned: dict[int, int] = {}
    doubt: dict[int, frozenset[int]] = {}
    sure: int | None = None  # the single owner of the character before, in the same span
    last: int | None = None  # the owner of the character before, whatever it was
    for ordinal, calls in enumerate(facts.char_calls):
        if ordinal in facts.starts:
            sure = None
        if calls is None:
            sure = None
            blank = all(_blank(ord(c)) for c in facts.plain[ordinal][1])
            if (ordinal in facts.starts and not (blank and last is not None)) or (
                not blank and last not in shown
            ):
                # text only a clip showed: the marked content the processor saw it shown in. Where
                # it follows the text of another owner in its span, it is no part of that text
                if len(shown) != 1:
                    owned[ordinal] = last = _DOUBT
                    doubt[ordinal] = frozenset(shown)
                    continue
                last = next(iter(shown))
            owned[ordinal] = last if last is not None else _UNMARKED
            if last == _DOUBT:
                doubt[ordinal] = doubt[ordinal - 1]
            continue
        owners = {owner(call) for call in calls}
        if len(owners) == 1:
            which = sure = next(iter(owners))
        elif max(owners) < 0:
            which, sure = max(owners), None
        elif sure is not None and all(_blank(ord(c)) for c in facts.plain[ordinal][1]):
            which = sure
        else:
            which, sure = _DOUBT, None
            doubt[ordinal] = frozenset(owners)
        owned[ordinal] = last = which
    return paths, owned, doubt


def _collect(
    facts: _Facts, owner: Any, shown: set[int]
) -> tuple[dict[int, list[int]], dict[int, list[int]]]:
    """The drawings and the characters by owner (`_attribute`). Raises `_Failed(CHARS)` where a
    character is one the page cannot give to an owner: a statement of the page has none."""
    paths, owned, doubt = _attribute(facts, owner, shown)
    if doubt:
        raise _Failed(CHARS)
    chars: dict[int, list[int]] = {}
    for ordinal in sorted(owned):
        chars.setdefault(owned[ordinal], []).append(ordinal)
    return paths, chars


def _outside(
    paths: dict[int, list[int]], chars: dict[int, list[int]]
) -> tuple[Group, Group, Group]:
    def group(evidence: str, owner: int) -> Group:
        return Group(evidence, tuple(paths.get(owner, ())), tuple(chars.get(owner, ())))

    return group(ARTIFACT, _ARTIFACT), group(UNMARKED, _UNMARKED), group(MASKED, _MASKED)


def _tree_statement(
    page: pymupdf.Page, run: _Run, tree: _Tree, facts: _Facts, figs: tuple[Figure, ...]
) -> Statement:
    """The tree level. Raises `_Failed` where the tree and the page disagree."""
    nodes, owners = run.nodes, run.owners
    _check_reported(run, owners)
    paths, chars = _collect(
        facts, lambda call: _owner_of_call(run, owners, call), _shown_owners(run, owners)
    )
    tree.spend(len(nodes.links))  # the chains and the reading order
    chains = nodes.chains()
    order = sorted(range(len(chains)), key=lambda n: tuple(i for _, i in chains[n]))
    rank = {node: r for r, node in enumerate(order)}
    groups: list[Group] = []
    for node in order:
        element = nodes.elements[node]
        name = tree.standard_type(element)
        groups.append(
            Group(
                TREE,
                tuple(paths.get(node, ())),
                tuple(chars.get(node, ())),
                role=chains[node][-1][0],
                standard=name,
                depth=len(chains[node]) - 1,
                parent=rank.get(nodes.parents[node], -1),
                reading=rank[node],
                figure=tree.figure_of(element, page) if name == "Figure" else None,
            )
        )
    artifact, unmarked, masked = _outside(paths, chars)
    return Statement(TREE, "", tuple(groups), tuple(facts.plain), figs, artifact, unmarked, masked)


def _marked_statement(
    run: _Run, facts: _Facts, why: str, figs: tuple[Figure, ...]
) -> Statement | None:
    """The marked level: the sequences are the groups. None when the page has none that holds
    painting."""
    marks = run.marks
    kind: list[int] = []  # per sequence: -2 artifact, -1 none, else the group's own number
    own: list[int] = []
    for seq in marks.seqs:
        if seq.tag == "Artifact":
            kind.append(-2)
        elif seq.tag == "OC" or seq.objr >= 0 or not seq.tag:
            kind.append(-1)  # a layer, or a picture's own sequence: the sequence around it
        else:
            kind.append(len(own))
            own.append(len(kind) - 1)
    resolved: list[int] = []
    above: list[int] = []  # per sequence: the nearest sequence around it that is a group
    levels: list[int] = []  # per sequence: how many groups are around it
    for s, seq in enumerate(marks.seqs):
        inner = resolved[seq.parent] if seq.parent >= 0 else -1
        resolved.append(kind[s] if kind[s] != -1 else inner)
        up = seq.parent if seq.parent < 0 or kind[seq.parent] >= 0 else above[seq.parent]
        above.append(up)
        levels.append(levels[up] + 1 if up >= 0 else 0)
    paths, chars = _collect(
        facts, lambda call: _marked_owner(run, resolved, call), _shown_owners(run, resolved)
    )
    held = {g for g in (*paths, *chars) if g >= 0}
    for s in range(len(marks.seqs) - 1, -1, -1):  # a group that holds something: so do those above
        if kind[s] in held and above[s] >= 0:
            held.add(kind[above[s]])
    if not held:
        return None
    order = sorted(held)
    index = {g: i for i, g in enumerate(order)}
    groups: list[Group] = []
    for g in order:
        s = own[g]
        seq = marks.seqs[s]
        up = above[s]
        standard = seq.tag if mupdf.fz_structure_from_string(seq.tag) >= 0 else ""
        figure = Figure(0, seq.alt, None, None, seq.alt_cut) if seq.tag == "Figure" else None
        groups.append(
            Group(
                MARKED,
                tuple(paths.get(g, ())),
                tuple(chars.get(g, ())),
                role=seq.tag,
                standard=standard,
                depth=levels[s],
                parent=index.get(kind[up], -1) if up >= 0 else -1,
                reading=index[g],
                figure=figure,
            )
        )
    artifact, unmarked, masked = _outside(paths, chars)
    return Statement(
        MARKED, why, tuple(groups), tuple(facts.plain), figs, artifact, unmarked, masked
    )


def _marked_owner(run: _Run, resolved: list[int], call: int) -> int:
    if run.device.nested[call]:
        return _MASKED
    paint = run.paint_of[call]
    seq = run.marks.seqs_of[paint] if paint >= 0 else -1
    return resolved[seq] if seq >= 0 else _UNMARKED


# ----------------------------------------------------------------------------- order level


def is_glyph(table: outline_table.OutlineTable, drawing: dict) -> bool:
    """Whether every contour of the drawing is one the outline table names (a glyph, or a thin
    rule), and there is at least one."""
    marks = list(outlines._marks_of(table, drawing.get("items") or [], False, drawing))
    return bool(marks) and not any(isinstance(m, outlines.Left) for m in marks)


def _bbox_empty(box: Any) -> bool:
    """MuPDF bounds a path with no segment by the empty rectangle, whose corners are the
    largest numbers it has."""
    try:
        x0, y0, x1, y1 = (float(v) for v in box)
    except Exception:
        return False
    return x0 > x1 or y0 > y1 or not all(math.isfinite(v) for v in (x0, y0, x1, y1))


def _read_order(
    page: pymupdf.Page, drawings: Sequence[dict], why: str, tags: tuple[Figure, ...]
) -> Statement:
    if page_type.too_complex(list(drawings)):
        return Statement(ORDER, LIMIT, (), figures=tags)
    calls = page.get_bboxlog()
    kinds = [
        _FILL if k == "fill-path" else _STROKE if k == "stroke-path" else _TEXT for k, _ in calls
    ]
    empty = [k in _PATH_KINDS and _bbox_empty(box) for k, box in calls]
    try:
        first, second = _reconcile(kinds, empty, drawings)
    except _Failed as failure:
        return Statement(ORDER, failure.why, (), figures=tags)
    at = {call: index for index, call in enumerate(first)}
    table = outline_table.load()
    runs: list[list[int]] = []
    run: list[int] = []
    for s, (kind, _box) in enumerate(calls):
        if s in at and is_glyph(table, drawings[at[s]]):
            run.append(at[s])
        elif s in second or kind == "ignore-text" or empty[s]:
            continue  # nothing is painted that would end the run
        elif run:
            runs.append(run)
            run = []
    if run:
        runs.append(run)
    return Statement(ORDER, why, tuple(Group(ORDER, tuple(r)) for r in runs), figures=tags)


# ----------------------------------------------------------------------------------- reading


def _has_marks(page: pymupdf.Page, tree: _Tree) -> bool:
    """Whether the page's content, or a form it draws, holds a marked-content operator."""
    with contextlib.suppress(Exception):
        doc = mupdf.pdf_document_from_fz_document(cast("pymupdf.Document", page.parent).this)
        pdf_page = mupdf.pdf_page_from_fz_page(page.this)
        page_key = _struct_key(pdf_page.obj(), "StructParents")
        probe = _Marks(doc, tree, page_key, emit=False, probe=True)
        resources = mupdf.pdf_page_resources(pdf_page)
        probe.resources.append(resources)
        try:
            contents = mupdf.pdf_dict_get(pdf_page.obj(), mupdf.PDF_ENUM_NAME_Contents)
            mupdf.pdf_process_contents(  # ty: ignore[missing-argument]
                probe, doc, resources, contents, probe.cookie
            )
        except Exception:
            if not probe.over:  # a stop is how the probe ends
                raise
        finally:
            mupdf.pdf_close_processor(probe)
            tree.charge(probe.ops * OP_COST)
        return probe.found
    return False


def _unreached(run: _Run) -> str:
    """Why a file with a tree has no element for the page's painting: MuPDF reported none.
    `NO_MARKS`: the page paints nothing inside a sequence that names an element. `NO_KEY`: it
    does, where no `ParentTree` key is stated (a page, or a form, with no `/StructParents`).
    `UNRESOLVED`: it does under a key, and the number tree gives that key no element."""
    marks = run.marks
    tagged: list[bool] = []  # per sequence: it, or one around it, has an MCID (no artifact)
    for seq in marks.seqs:
        own = seq.mcid >= 0 and seq.tag != "Artifact"
        tagged.append(own or (seq.parent >= 0 and tagged[seq.parent] and seq.tag != "Artifact"))
    keys = {
        marks.seqs[s].key
        for s in {marks.seqs_of[p] for p in run.paint_of if p >= 0 and marks.seqs_of[p] >= 0}
        if tagged[s]
    }
    if not keys:
        return NO_MARKS
    return UNRESOLVED if any(key >= 0 for key in keys) else NO_KEY


def _statement(
    page: pymupdf.Page, drawings: Sequence[dict], run: _Run, tree: _Tree, figs: tuple[Figure, ...]
) -> Statement:
    """The tree level, else the marked level. Raises `_Failed` with the cause where neither."""
    facts = _conserve(page, drawings, run)
    why = NO_TREE
    if tree.root is not None:
        if any(owner >= 0 for owner in run.owners):  # the reader found an owner on this page
            try:
                return _tree_statement(page, run, tree, facts, figs)
            except _Failed as failure:
                if failure.why not in (MCID, CHARS):
                    raise
                why = failure.why
        else:
            why = _unreached(run)
    marked = _marked_statement(run, facts, why, figs)
    if marked is None:
        raise _Failed(why)
    return marked


def read_page(page: pymupdf.Page) -> Statement:
    """The page's stated groups. A page it cannot read at the tree level is read at the marked
    level, one it cannot read there at the order level, with the cause in `why`. Never raises.
    Holds layout's PyMuPDF lock where the caller does."""
    try:
        return _read(page)
    except Exception as exc:
        log.warning("stated: a page could not be read: %s", type(exc).__name__)
        return Statement(ORDER, ERROR, ())


def _read(page: pymupdf.Page) -> Statement:
    tree = _tree_of(page)
    try:
        tree.begin_page()
    except _Failed:  # the document has spent its work: this page is not read
        return Statement(ORDER, LIMIT, ())
    page_type.turn_page(page)
    drawings: list[dict] = page.get_cdrawings()
    tree.charge(len(drawings) * DRAWING_COST)
    why = NO_TREE
    tags: tuple[Figure, ...] = ()
    if tree.root is not None or _has_marks(page, tree):
        try:
            run = _scan(page, tree)
            if tree.root is not None:
                run.owners = _resolve(run.marks, run.nodes, tree)
                tags = _figures_of(run.nodes, run.marks, tree, page)
            return _statement(page, drawings, run, tree, tags)
        except _Failed as failure:
            why = failure.why
        except Exception as exc:  # a page MuPDF cannot read: its order is read
            log.warning("stated: a page could not be run: %s", type(exc).__name__)
            why = ERROR
    try:
        return _read_order(page, drawings, why, tags)
    except Exception as exc:
        log.warning("stated: a page's order could not be read: %s", type(exc).__name__)
        return Statement(ORDER, ERROR, (), figures=tags)


_HEADING = re.compile(r"H([1-6])")


LIGATURE = 8  # the most letters one character's code is read as in a heading


def _spell(layout: list[str], stated: list[str]) -> list[str] | None:
    """What layout's reading spells for each character of the statement, or None where the two
    are not readings of the same text. Layout gives a ligature's code as the letters it draws
    ("ff" for one control code), so a statement character that layout does not read as itself
    takes the letters up to the one the next character is read as, at most `LIGATURE` of them."""
    out: list[str] = []
    at = 0
    for index, text in enumerate(stated):
        if at >= len(layout):
            return None
        if layout[at] == text:
            out.append(text)
            at += 1
            continue
        after = stated[index + 1] if index + 1 < len(stated) else None
        end = at + 1
        while end < len(layout) and layout[end] != after and end - at < LIGATURE:
            end += 1
        if after is not None and (end >= len(layout) or layout[end] != after):
            return None
        out.append("".join(layout[at:end]))
        at = end
    return out if at == len(layout) else None


def _spelled(page: pymupdf.Page, plain: Sequence[tuple[Any, str]], raw: list[dict]) -> list[str]:
    """The text of each character of the plain reading as layout reads it (the codes of TeX and
    symbol fonts as what they draw, `font_codes`), or as the reading's own where layout's has
    other characters (a font of drawn glyphs). `raw` is the extraction `_plain_chars` read, which
    layout's reading refines in place (it was read into `plain` before)."""
    from readablestem.pipeline.layout import rows  # layout's own reading of the characters

    blocks = [b for b in rows._refine_blocks(page, raw) if b.get("type") == 0]
    stated = [text for _, text in plain]
    return _spell(
        [c["c"] for block in blocks for line in block["lines"] for span in line["spans"]
         for c in span["chars"]],
        stated,
    ) or stated  # fmt: skip


def _outermost_headings(nodes: _Nodes, tree: _Tree) -> tuple[list[int], list[int], dict[int, int]]:
    """For each node of `nodes` the outermost heading element it is or is under (-1 for none), the
    nodes that are such headings, and each one's level."""
    head_of: list[int] = []
    tops: list[int] = []
    levels: dict[int, int] = {}
    for node, element in enumerate(nodes.elements):  # a parent is made before its children
        parent = nodes.parents[node]
        if parent >= 0 and head_of[parent] >= 0:
            head_of.append(head_of[parent])
            continue
        match = _HEADING.fullmatch(tree.standard_type(element))
        head_of.append(node if match else -1)
        if match:
            tops.append(node)
            levels[node] = int(match.group(1))
    return head_of, tops, levels


def _headings_of(
    page: pymupdf.Page, tree: _Tree, named: _Nodes, marks: _Marks | None, owners: list[int]
) -> tuple[tuple[tuple[int, str], ...], int, int]:
    """The page's headings, how many were left out (text the page could not give) and how many
    hold no text (nothing to say). `named` is the elements the page's
    sequences name, `marks` the run they were read from with its painting calls recorded (None
    where that could not be done) and `owners` the owner of each sequence. The page's painting
    and characters are read (`_paint`, `_attribute`) only where one of its elements is a heading,
    so a page with none costs nothing more. Never raises: a page that cannot be run for it leaves
    out every heading it names."""
    tops = _outermost_headings(named, tree)[1]
    if not tops:
        return (), 0, 0
    if marks is None:
        return (), len(tops), 0
    try:
        run = _Run(_paint(page, tree), marks, named, owners)
        return _read_headings(page, tree, run)
    except _Failed as failure:
        log.warning("stated: a page's headings were not read: %s", failure.why)
    except Exception as exc:
        log.warning("stated: a page's headings could not be read: %s", type(exc).__name__)
    return (), len(tops), 0


def _read_headings(
    page: pymupdf.Page, tree: _Tree, run: _Run
) -> tuple[tuple[tuple[int, str], ...], int, int]:
    raw: list[dict] = []  # the page's one extraction of its characters, kept for `_spelled`
    drawings: list[dict] = page.get_cdrawings()
    tree.charge(len(drawings) * DRAWING_COST)
    tree.spend(len(run.nodes.elements))
    head_of, tops, levels = _outermost_headings(run.nodes, tree)
    if not tops:
        return (), 0, 0
    try:
        facts = _conserve(page, drawings, run, raw)
    except _Failed as failure:  # no character can be given to an owner
        log.warning("stated: a page's headings were not read: %s", failure.why)
        return (), len(tops), 0
    _, owned, doubt = _attribute(
        facts,
        lambda call: _owner_of_call(run, run.owners, call),
        _shown_owners(run, run.owners, strict=False),
    )
    spoiled = {
        head_of[c]
        for candidates in doubt.values()
        for c in candidates
        if 0 <= c < len(head_of) and head_of[c] >= 0
    }
    own: dict[int, list[int]] = {}
    for ordinal in sorted(owned):
        owner = owned[ordinal]
        if 0 <= owner < len(head_of) and head_of[owner] >= 0:
            own.setdefault(head_of[owner], []).append(ordinal)
    tree.spend(len(run.nodes.links))  # the chains and the reading order
    chains = run.nodes.chains()
    spelled = _spelled(page, facts.plain, raw)
    out: list[tuple[int, str]] = []
    empty = 0  # a heading whose own characters spell nothing: stated, and nothing to say
    for top in sorted(
        (t for t in tops if t not in spoiled), key=lambda n: [i for _, i in chains[n]]
    ):
        text = " ".join("".join(spelled[o] for o in own.get(top, ())).split())
        if text:
            out.append((levels[top], text))
        else:
            empty += 1
    return tuple(out), len(spoiled), empty

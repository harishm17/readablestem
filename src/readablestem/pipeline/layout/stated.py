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
to that element (tree level), or any sequence (marked level). Painting inside `/Artifact`
(a running head, a page number, a rule) is stated as artifact; painting outside every
sequence, inside one whose `MCID` resolves to no element, or by an annotation or widget, as
unmarked; and painting made while a soft mask is drawn as masked. These are `Statement.artifact`,
`.unmarked` and `.masked`, groups of their own that no element's group holds.

What the members are. A path is an index into `page.get_cdrawings()`, the list layout's paths
index (`_Path.source`). A character is an ordinal into `Statement.chars`: the characters of
`page.get_text("rawdict", flags=TEXT_FLAGS | actualtext_flag(page))` as that call returns them,
in block, line, span, character order, before layout's own changes (`font_codes`, the glyphs of
drawing fonts taken out, hidden or covered text left out). Each is given with its `origin_key`,
the key layout already matches covered characters by.

How the page is read. MuPDF is run on the page twice. Its content-stream processor reports the
marked-content operators and the painting operators that produced the calls, and counts the
changes of the marked element in every content stream MuPDF runs with the structure key in force
(the walk MuPDF makes for each is charged before the device runs the page; see "Work is bounded"
for which streams those are). Its device reports every call that paints, in the order PyMuPDF
numbers them (`seqno` of a drawing, of a text-trace span), and the structure elements it reaches.
The device runs the page's contents, its annotations and its widgets one after the other, and the
processor only the contents. The painting operators are turned into the calls MuPDF makes for them
(a filled and stroked path is two, text shown between two operators that flush it is one) and the
device's calls for the contents, soft-mask content left out, must be that list in length and kind.
A page where they are not is read at the order level with `ALIGN` as the cause: the reader never
guesses where an element ends.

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
- at the tree level every element MuPDF reports is an element of the file's tree (the same role
  name at the same place in its parent's `/K`) that no other chain also reaches, the structure
  calls are balanced, and every sequence that paints resolves through the `ParentTree` to an
  element whose `/P` links reach the root. MuPDF's own account of which element a call is in
  is not compared with the `ParentTree`'s: it reports an element lazily, so the text a sequence
  ends with is in the element before it.

A page that fails is read at the next level with the cause as `why` (the constants below say
what each cause means).

What it does not do. It does not decide which groups are formulas, apply any filter of what a
single mark is, read geometry or clip regions, or change anything layout makes. A page it cannot
read gives the order level and a reason; it never raises and it never fails a conversion.

Work is bounded. Every walk over what the file controls (the tree and what an element lists,
the `ParentTree`, a page's resources, the processor's operators, MuPDF's calls, MuPDF's own walk
of the siblings of an element at each change of the marked element) counts every entry it looks
at against a budget, in units of about a microsecond (the constants say what each kind of step
costs and what was measured), and charges a listing before it reads it; what an element lists
is indexed once for the document, so an object the file lists in many places is read once and
charged once. One that runs out ends
the page in `LIMIT`. The budget of a page is `MAX_TREE_WORK` for the tree and `MAX_CALLS`,
`MAX_OPS`, `MAX_ELEMENTS`, `MAX_DEPTH` for the page's own parts; that of a document, kept by its
tree reader over every page asked for, is `MAX_DOC_WORK`: the pages after it runs out say `LIMIT`
at once. MuPDF's own walk is charged before MuPDF runs the page: the processor counts the
changes of the marked element, and each is charged the walk that finds its element again
(`_Tree.charge_walk`). Which key it walks with, in which content stream, is MuPDF's, and the
count follows its table (MuPDF 1.28.2, `source/pdf`; measured 2026-12-07 on a small file with
two elements alternating 2,000 times behind 20,000 listings of one small element, each through
MuPDF's render: 0.32 to 0.36 s where it walks, 0.01 s where it does not):

- the page's contents: the page's `/StructParents` (`pdf-run.c:175-176`, in
  `pdf_run_page_contents_with_usage_imp`, passed to the processor, which sets it at
  `pdf-op-run.c:3567`). Counted with that key.
- a form XObject (`Do`): the form's own `/StructParent`, and none (-1) where it has none:
  neither the page's key, nor the form's `/StructParents` (`pdf-op-run.c:2449`, `pdf_run_xobject`,
  which saves the key and puts it back at `2574`). Counted with that key (`_run_stream`).
- an annotation's appearance stream: its own `/StructParent`, as a form's (`pdf_process_annot`,
  `pdf-interpret.c:1918`, runs it as a form, through `pdf_run_xobject`); the annotation's key and
  the page's `/StructParent` (`pdf-run.c:70`) give the processor a key that the form replaces.
  Run only to see (`_blind`).
- a soft-mask group: its own `/StructParent`, as a form's, once for each paint under the mask
  (`begin_softmask` calls `pdf_run_xobject` at `pdf-op-run.c:442`). Run only to see (`_blind`).
- the cell of a tiling pattern: the key in force at the paint that uses it, once for each paint
  (`pdf_show_pattern`, `pdf-op-run.c:805` and `850`, runs `pdf_process_contents` on the same
  processor). Counted with the key of the paint (`_cell`).
- a Type 3 glyph procedure: none (-1), with a keyed form inside it walked as anywhere
  (`pdf_run_glyph`, `pdf-run.c:427`), with the font's own resources. Run only to see (`_blind`).

A key is read as MuPDF reads it (`pdf_to_int_default`: an integer, a real rounded, anything else
none; `_walk_key`), and -1 is none: any other number, a negative one too, is looked up. A stream
MuPDF runs with a key that the count does not follow is run only to see whether marked content
(or a picture) is met with a key in force: where it is, the count cannot say what it costs and
the page ends in `LIMIT`; one with none costs nothing, and is not run again.

The walk key and the attribution key (`keys`: which element a character belongs to) are two keys
and differ in one place: a form. The file format puts the marked content of a form under the
form's `/StructParents` (the attribution key), and MuPDF's walk uses the form's `/StructParent`
(the key of the form as a content item) and, to the file format, nothing else's. Everywhere else
they are one.

- what cannot be followed ends the count in `LIMIT`, so `walk_cost` is `None` and the upload
  reads the file without its tree: a cell run beyond a page's budget, a stream MuPDF walks that
  the count does not follow (above), and a fill colour and a stroke colour that are both tiling
  patterns in one graphics state around a cell with marked content. That last is MuPDF's own
  cost of a fill and a stroke that are both tiling patterns, not the walk's: it grows with the
  square of the cell whatever the cell holds (marked content or none, with a tree or without:
  0.44 s for 1,000 sequences, 1.7 s for 2,000, 7.2 s for 4,000), and stripping the tree takes
  away the walk's share of it only. It is not modelled, so the page is `LIMIT` where the cell
  holds marked content. What bounds it, for a file tagged or not, is the probe child's page
  checks: its memory cap refuses a page with such a cell of about 1,000 sequences or more as
  unreadable (700 pass, in 0.22 s), at upload and in the conversion's page probe.
  A page MuPDF cannot read raises `WalkUnreadable` (a pattern that paints itself does not reach
  it through the upload: the probe refuses the file as unreadable before the count runs; no file
  reaching it has been built, and it stays as a fail-closed backstop).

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
import heapq
import logging
import math
import unicodedata
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any, cast

import pymupdf

from readablestem.core.types import BBox
from readablestem.pipeline import page_type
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
STACK = "stack"  # structure calls out of balance
# A character no text call painted, or one that two calls with different owners, one of them an
# element, both put at its place, so that the page cannot say whose it is (a blank one takes the
# owner of the character before it in its span, and one that only what is outside every element
# claims is the unmarked's: no failure).
CHARS = "chars"
# A text call paints ink and no character of the text layer is one of its glyphs, whatever the
# call's glyphs are (one the font does not map to text reads as U+FFFD; one the text layer left
# out, as a root sign did on a census page, maps well): the call is no character's, so no one's.
NO_CHAR = "no_char"
# The tree and what MuPDF reports of it disagree: an element MuPDF reports that the tree has not
# at that place, or reaches by two chains. The census (400 course files) has two kinds, both of
# files that break the standard: an element type that is neither standard nor in the `RoleMap`
# (MuPDF skips it, so every chain below it is one level shorter), and an element its own `/P` does
# not list in `/K`.
TREE_MISMATCH = "tree"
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
ELEMENT_COST = (
    13  # an element MuPDF reports (the device's two callbacks, as a page's own): 10 to 13
)
SIBLINGS_PER_UNIT = 100  # MuPDF's own walk of the siblings of an element: 7 to 10 ns a sibling
LOOKUP_COST = 100  # one lookup in the `ParentTree`: 22 us flat, 96 us nested 1,000 deep or more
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
# MuPDF's own walk of the structure tree. Each time the marked element changes, MuPDF finds the
# element again: it walks the siblings before it in its parent's `/K` and before each ancestor
# in theirs (7 to 10 ns a sibling), inside the one call that runs the page (`fz_run_page_contents`,
# and the text layer's with the structure collected, and a render's), so no budget of ours can stop
# it once it has begun. A sequence that repeats the one before costs nothing; alternating between
# two figures costs a whole walk each time (a parent with 100,000 elements and 10,000 changes:
# 8 to 15 s a page); an element its parent does not list costs the parent's whole `/K` at every
# change. `_Tree.charge_walk` charges every change `climb` of its element, before the run.
SKIPPED_DEPTH = 4  # levels of skipped elements `_below_skipped` looks through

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


_MANY = object()  # `_reach`: two different elements are at the link


def _merge(found: dict[Link, Any], link: Link, element: Any) -> None:
    """Note `element` as the one at `link`; `_MANY` where another element is there already."""
    held = found.get(link)
    if held is None:
        found[link] = element
    elif held is not _MANY and (element is _MANY or not _same(held, element)):
        found[link] = _MANY


class _Tree:
    """The file's structure tree: its elements by the chain of `/K` indexes MuPDF reports for
    them, and what its `ParentTree` says. Made once a document; it keeps what it resolved."""

    def __init__(self, doc: pymupdf.Document) -> None:
        self.root: Any = None
        self.parents: Any = None
        self.roles: Any = None
        self.objects: dict[Chain, Any] = {}
        self.values: dict[int, Any] = {}
        self.skipped: dict[Chain, dict[Link, Any]] = {}  # what `_below_skipped` indexed
        self.reached: dict[tuple[int, int], dict[Link, Any]] = {}
        self.listed: dict[int, dict[Link, Any]] = {}  # `_children`, by object number
        self.slots: dict[int, dict[int, int]] = {}  # parent number -> kid number -> index in /K
        self.climbed: dict[int, int] = {}  # element number -> its and its ancestors' indexes
        self.walked: dict[int, int] = {}  # page number -> the units its walk was charged
        self.page_work = 0  # steps taken on this page, and on the document so far
        self.doc_work = 0
        self.limited: set[int] = set()  # pages (their numbers) that `figures` ended in `LIMIT`
        self.unread: set[int] = set()  # pages whose figures were not read: `LIMIT` or an error
        try:
            trailer = mupdf.pdf_trailer(pymupdf._as_pdf_document(doc))
            root = mupdf.pdf_dict_get(
                mupdf.pdf_dict_get(trailer, mupdf.PDF_ENUM_NAME_Root),
                mupdf.PDF_ENUM_NAME_StructTreeRoot,
            )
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
        """Count work done outside the tree (operators, painting calls, elements) against the
        document, in the units of the constants above."""
        self.doc_work += units

    # -- MuPDF's own walk. To report an element, `fz_run_page_contents` looks at the siblings
    # before it in its parent's `/K`, and before each ancestor in its parent's (a few ns each,
    # inside the one call that runs the page, so no budget of ours can stop it). The reader does
    # not run the page until it has charged that walk: for each element the page's `ParentTree`
    # entries and the pictures and forms it draws name, the sum of its and its ancestors' indexes.
    def _slot(self, parent: Any, node: Any, number: int) -> int:
        """The index of `node` (object number `number`, 0 for a direct one) in `/K` of `parent`:
        the length of the array where it is not there. The array is charged before it is read; an
        indirect parent is indexed once for the document."""
        kids = mupdf.pdf_dict_get(parent, mupdf.PDF_ENUM_NAME_K)
        if not mupdf.pdf_is_array(kids):
            self.spend()
            return 0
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
            return table.get(number, count)
        self.spend(count)
        for i in range(count):
            if _same(mupdf.pdf_array_get(kids, i), node):
                return i
        return count

    def climb(self, element: Any) -> int:
        """What MuPDF's walk looks at to report `element`: its index in its parent's `/K` and
        those of its ancestors, up to the root, found by the `/P` links (what is above an
        element is summed once, by object number). Raises `_Failed(LIMIT)` where indexing takes
        more work than a page or a document may, and for a chain deeper than `MAX_DEPTH` (the
        reader reads none: a sum that stopped short would leave the rest of the walk uncharged)."""
        path: list[tuple[int, int]] = []
        base = 0
        node = element
        for _ in range(MAX_DEPTH + 1):
            number = int(mupdf.pdf_to_num(node))
            if number and number in self.climbed:
                base = self.climbed[number]
                break
            up = mupdf.pdf_dict_get(node, mupdf.PDF_ENUM_NAME_P)
            if not mupdf.pdf_is_dict(up):
                break
            path.append((number, self._slot(up, node, number)))
            if _same(up, self.root):
                break
            node = up
        else:
            raise _Failed(LIMIT)
        total = base
        for number, index in reversed(path):
            total += index
            if number:
                self.climbed[number] = total
        return total

    def charge_walk(self, switches: dict[tuple[int, int], int]) -> int:
        """Charge MuPDF's walk of the structure tree for one run of a page that collects the
        structure, before it runs. MuPDF finds the element of a marked-content sequence again at
        every change of the marked element (a sequence with the same `MCID` as the one before
        costs nothing; going back to an element after another costs the whole walk again), by
        looking at the siblings before it in its parent's `/K` and before each ancestor in
        theirs. `switches` is what the processor counted (`_Marks.switches`): for each
        `(ParentTree key, MCID)`, or `(key, -1)` for a picture the element holds, how often the
        marked element changed to it. Each change is charged `climb` of its element, the most a
        report can walk. Returns the units charged; raises `_Failed(LIMIT)` where that is more
        than the page or the document may spend."""
        steps = 0
        for (key, mcid), times in switches.items():
            self.spend()
            element = self.element_at(key, mcid) if mcid >= 0 else self.element_of(key)
            if element is not None:
                steps += times * self.climb(element)
        units = -(-steps // SIBLINGS_PER_UNIT)
        self.spend(units, 1)
        return units

    def object_of(self, chain: Chain) -> Any:
        """The element `chain` names, or None when the file's tree has none there. Raises
        `_Failed(LIMIT)` where finding it takes more work than a page or a document may."""
        if chain in self.objects:
            return self.objects[chain]
        self.spend(len(chain))
        found = None
        try:
            parent = self.root if len(chain) == 1 else self.object_of(chain[:-1])
            if parent is not None:
                found = self._child(parent, chain[-1]) or self._below_skipped(chain, parent)
        except _Failed:
            raise
        except Exception as exc:
            log.warning("stated: a tree element could not be read: %s", type(exc).__name__)
        self.objects[chain] = found
        return found

    @staticmethod
    def _child(parent: Any, link: Link) -> Any:
        """The element of `/K` of `parent` at index `link[1]`, if it is called `link[0]`."""
        kids = mupdf.pdf_dict_get(parent, mupdf.PDF_ENUM_NAME_K)
        index = link[1]
        child = None
        if mupdf.pdf_is_array(kids):
            if 0 <= index < mupdf.pdf_array_len(kids):
                child = mupdf.pdf_array_get(kids, index)
        elif index == 0 and mupdf.pdf_is_dict(kids):
            child = kids
        if child is None or not mupdf.pdf_is_dict(child):
            return None
        named = mupdf.pdf_to_name(mupdf.pdf_dict_get(child, mupdf.PDF_ENUM_NAME_S))
        return child if named == link[0] else None

    def _below_skipped(self, chain: Chain, parent: Any) -> Any:
        """MuPDF reports no element whose type is neither standard nor in the `RoleMap` (a file
        that breaks the standard), so what is below one is reported as the child of the element
        above it, indexed in the skipped one's `/K`. The one element so named below the skipped
        children of `parent` (the element `chain[:-1]` names); None where there is none or more
        than one. What is below the skipped children of a parent is indexed once, for every link
        at a time, and kept (`skipped`): a parent with many figures below it costs its subtree,
        not its subtree for each figure."""
        index = self.skipped.get(chain[:-1])
        if index is None:
            index = self.skipped[chain[:-1]] = self._reach(parent, SKIPPED_DEPTH)
        found = index.get(chain[-1])
        return None if found is _MANY else found

    def _reach(self, holder: Any, depth: int) -> dict[Link, Any]:
        """For each link, the one element at it among the children of the skipped children of
        `holder` (and, where a skipped child has none at that link, of theirs, `depth` levels
        down), or `_MANY` where there are two different ones. A skipped element the file lists in
        many places is looked at once (a tree is a graph in a hostile file); what `holder` gives
        is kept by its object number."""
        number = int(mupdf.pdf_to_num(holder))
        if number and (number, depth) in self.reached:
            return self.reached[number, depth]
        kids = mupdf.pdf_dict_get(holder, mupdf.PDF_ENUM_NAME_K)
        listed = mupdf.pdf_array_len(kids) if mupdf.pdf_is_array(kids) else 1
        self.spend(listed)
        out: dict[Link, Any] = {}
        seen: set[int] = set()
        for i in range(listed):
            kid = mupdf.pdf_array_get(kids, i) if mupdf.pdf_is_array(kids) else kids
            if not mupdf.pdf_is_dict(kid):
                continue
            kid_number = int(mupdf.pdf_to_num(kid))
            if kid_number:
                if kid_number in seen:
                    continue
                seen.add(kid_number)
            if mupdf.fz_structure_from_string(self.standard(kid)) >= 0:
                continue
            own = self._children(kid)
            below = self._reach(kid, depth - 1) if depth > 1 else {}
            self.spend(len(own) + len(below))
            for link, element in own.items():
                _merge(out, link, element)
            for link, element in below.items():
                if link not in own:  # the search does not go below an element that has one
                    _merge(out, link, element)
        if number:
            self.reached[number, depth] = out
        return out

    def _children(self, parent: Any) -> dict[Link, Any]:
        """The elements of `/K` of `parent` by link: each with its type's name and its index. Each
        entry of the array is charged, whatever it is (an array of 100,000 integers is 100,000
        steps), and what an element lists is indexed once for the document (`listed`, by object
        number): a skipped element many holders list costs its `/K` once."""
        number = int(mupdf.pdf_to_num(parent))
        if number and number in self.listed:
            return self.listed[number]
        kids = mupdf.pdf_dict_get(parent, mupdf.PDF_ENUM_NAME_K)
        count = mupdf.pdf_array_len(kids) if mupdf.pdf_is_array(kids) else 1
        self.spend(count)
        out: dict[Link, Any] = {}
        for index in range(count):
            child = mupdf.pdf_array_get(kids, index) if mupdf.pdf_is_array(kids) else kids
            if mupdf.pdf_is_dict(child):
                name = mupdf.pdf_to_name(mupdf.pdf_dict_get(child, mupdf.PDF_ENUM_NAME_S))
                out[name, index] = child
        if number:
            self.listed[number] = out
        return out

    def parent_value(self, key: int) -> Any:
        """What the `ParentTree` holds under `key` (an array of elements by MCID, or one element),
        or None."""
        if self.parents is None:
            return None
        if key not in self.values:
            self.spend(1, LOOKUP_COST)
            value = None
            with contextlib.suppress(Exception):
                found = mupdf.pdf_lookup_number(self.parents, key)
                value = found if found is not None and found.m_internal else None
            self.values[key] = value
        return self.values[key]

    def element_at(self, key: int, mcid: int) -> Any:
        """The element the `ParentTree` gives marked-content sequence `mcid` of the content stream
        with `key`, or None."""
        value = self.parent_value(key)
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
        value = self.parent_value(key)
        with contextlib.suppress(Exception):
            if value is not None and mupdf.pdf_is_dict(value):
                return value
        return None

    def chain_of(self, element: Any) -> Chain | None:
        """The chain of `/K` indexes from the root to `element`, found by its `/P` links; None
        where they do not lead to the root, or are deeper than `MAX_DEPTH`. It is the chain
        MuPDF reports for an element it reports. Raises `_Failed(LIMIT)` where finding it takes
        more work than a page or a document may."""
        out: list[Link] = []
        node = element
        try:
            for _ in range(MAX_DEPTH + 1):
                up = mupdf.pdf_dict_get(node, mupdf.PDF_ENUM_NAME_P)
                if not mupdf.pdf_is_dict(up):
                    return None
                kids = mupdf.pdf_dict_get(up, mupdf.PDF_ENUM_NAME_K)
                index = -1
                if mupdf.pdf_is_array(kids):
                    count = mupdf.pdf_array_len(kids)
                    self.spend(count)
                    for i in range(count):
                        if _same(mupdf.pdf_array_get(kids, i), node):
                            index = i
                            break
                elif mupdf.pdf_is_dict(kids) and _same(kids, node):
                    self.spend()
                    index = 0
                if index < 0:
                    return None
                name = mupdf.pdf_to_name(mupdf.pdf_dict_get(node, mupdf.PDF_ENUM_NAME_S))
                out.append((name, index))
                if _same(up, self.root):
                    return tuple(reversed(out))
                node = up
        except _Failed:
            raise
        except Exception:
            return None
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
    """Runs the page. It records every call PyMuPDF numbers (its class, whether its path has no
    segment, whether it is made inside a mask, and what it is made for: the page's contents, an
    annotation or a widget) and the elements MuPDF reports. `lite` records the elements only."""

    def __init__(self, *, lite: bool) -> None:
        super().__init__()
        names = ["begin_structure", "end_structure"]
        if not lite:
            names += [*_KIND_OF, "begin_mask", "end_mask"]
        for name in names:
            getattr(self, "use_virtual_" + name)()
        self.kinds: list[int] = []
        self.empty: list[bool] = []  # a path call whose path has no segment
        self.nested: list[bool] = []  # made while a soft mask is drawn: no operator names it
        self.phases: list[int] = []  # 0 the page's contents, 1 its annotations, 2 its widgets
        self.phase = 0
        self.links: list[Link] = []  # per element: its role name and index
        self.standards: list[int] = []
        self.parents: list[int] = []
        self.depths: list[int] = []
        self.by_key: dict[tuple[int, str, int], int] = {}
        self.stack: list[int] = []
        self.balanced = True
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

    def begin_structure(self, _ctx: Any, standard: int, raw: Any, idx: int) -> None:
        parent = self.stack[-1] if self.stack else -1
        link = (str(raw or ""), int(idx))
        if self.over:
            return
        if idx < 0 and link[0] == "Artifact":
            # An element of type Artifact its parent does not list: MuPDF reports it with no index.
            # What an artifact holds is no element's, so the element around it stays the owner.
            self.stack.append(parent)
            return
        node = self.by_key.get((parent, *link))
        if node is None:
            depth = self.depths[parent] + 1 if parent >= 0 else 1
            if len(self.links) >= MAX_ELEMENTS or depth > MAX_DEPTH:
                self._stop()
                return
            node = len(self.links)
            self.by_key[(parent, *link)] = node
            self.links.append(link)
            self.standards.append(int(standard))
            self.parents.append(parent)
            self.depths.append(depth)
        self.stack.append(node)

    def adopt(self, chain: Chain, standards: Sequence[int]) -> int:
        """The node of `chain`, made (with its ancestors) when MuPDF did not report it: it does
        not report an element whose `/Pg` is another page than the one a `/MCR` of it names."""
        node = -1
        for depth, link in enumerate(chain, 1):
            found = self.by_key.get((node, *link))
            if found is None:
                if len(self.links) >= MAX_ELEMENTS:
                    self.over = True
                    raise _Failed(LIMIT)
                found = len(self.links)
                self.by_key[(node, *link)] = found
                self.links.append(link)
                self.standards.append(standards[depth - 1])
                self.parents.append(node)
                self.depths.append(depth)
            node = found
        return node

    def end_structure(self, *_a: Any) -> None:
        if self.over:
            return
        if self.stack:
            self.stack.pop()
        else:
            self.balanced = False


def _no_segment(path: Any, ctm: Any) -> bool:
    """Whether a path has no segment (a move and nothing drawn): PyMuPDF makes no drawing of it
    and does not number it. MuPDF bounds such a path by the empty rectangle."""
    try:
        box = mupdf.ll_fz_bound_path(path, None, ctm)
        return bool(box.x0 > box.x1)
    except Exception:
        return False


def _chain(device: _Device, node: int) -> Chain:
    out: list[Link] = []
    while node >= 0:
        out.append(device.links[node])
        node = device.parents[node]
    return tuple(reversed(out))


_STANDARD_NAMES: dict[int, str] = {}


def _standard_name(code: int) -> str:
    if code not in _STANDARD_NAMES:
        _STANDARD_NAMES[code] = str(mupdf.fz_structure_to_string(code) or "")
    return _STANDARD_NAMES[code]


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
# `lite` looks at the pictures and counts the changes of the marked element (`_Marks._switch`),
# and for the colour operators that choose a tiling pattern: a page that has none is read with
# these alone, one that has is read again with every operator (`_run_marks`), because MuPDF runs
# the pattern's cell for each paint that uses it.
_LITE_OPS = (
    "cm", "q", "Q", "Do_image", "Do_form", "BDC", "sc_pattern", "SC_pattern", "gs_begin", "Tf",
)  # fmt: skip
_PROBE_OPS = ("BDC", "BMC", "Do_form")
_FULL_OPS = tuple(dict.fromkeys((
    *_LITE_OPS, *_FLUSH_OPS, *_PAINT_OPS, "BMC", "EMC", "Tj", "TJ", "squote", "dquote", "Tr", "sh",
    "BI",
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
    content by reference (`objrs`: key, box in user space). Whatever the mode, it counts the
    times the marked element changes (`switches`). `lite` looks at pictures and that count only."""

    def __init__(
        self,
        doc: Any,
        tree: _Tree,
        page_key: int,
        *,
        lite: bool,
        probe: bool = False,
        tiling: bool = False,
    ) -> None:
        super().__init__()
        # `tiling`: the page chooses a tiling pattern, so a `lite` run looks at every painting
        # operator too, to run the pattern's cell for each paint that uses it.
        for name in _PROBE_OPS if probe else _LITE_OPS if lite and not tiling else _FULL_OPS:
            getattr(self, "use_virtual_op_" + name)()
        self.probe = probe  # only whether there is a marked-content operator (`_has_marks`)
        self.found = False
        # How often MuPDF has to find an element again: for each (ParentTree key, MCID), or
        # (picture's key, -1), the number of times the marked element changed to it. MuPDF
        # reports an element lazily, when a sequence names one other than the last it reported,
        # so a sequence that repeats the one before it, an artifact and the end of a sequence
        # change nothing.
        self.switches: dict[tuple[int, int], int] = {}
        self.switched = 0
        self.marked = 0  # sequences with an MCID (and pictures an element holds) the run met
        self.last: tuple[int, int] | None = None
        self.chose_tiling = False  # a colour operator chose a tiling pattern
        # MuPDF's cost of something met is not its walk (`_cell_paint`), or a stream it walks
        # with a key is one the count does not follow (`_blind`)
        self.unmodelled = False
        self.inert: set[int] = set()  # streams (their object numbers) that hold no marked content
        self.blind = 0  # depth of streams run only to see whether they walk (`_blind`)
        self.glyph_fonts: set[int] = set()  # Type 3 fonts whose glyph procedures `_blind` ran
        self.doc = doc
        self.tree = tree
        self.lite = lite
        self.cookie = mupdf.FzCookie()
        self.seqs: list[_Seq] = []
        self.open: list[int] = []  # open sequences, innermost last
        self.kinds: list[int] = []
        self.seqs_of: list[int] = []  # per call: the innermost sequence that is open (-1: none)
        self.objrs: list[tuple[int, tuple[float, float, float, float]]] = []
        # The `ParentTree` key in force for the attribution of a sequence (`keys`: -1 inside a
        # pattern cell, whose painting is stated as unmarked) and for MuPDF's walk (`walks`: a
        # cell runs with the key of the paint that uses it).
        self.keys = [page_key]
        self.walks = [page_key]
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
        if self.over or self.lite:
            return
        if len(self.kinds) >= MAX_CALLS:
            self._stop()
            return
        self.kinds.append(kind)
        self.seqs_of.append(seq)

    def _inner(self) -> int:
        return self.open[-1] if self.open else -1

    def _switch(self, key: int, mcid: int) -> None:
        """The marked element is now (`key`, `mcid`). More changes than a page may be charged
        for end the run (`MAX_TREE_WORK` at the least a step each)."""
        self.marked += 1
        if self.blind:  # a stream the count does not follow walks with a key: it cannot say what
            self.unmodelled |= key != -1
            return
        if (key, mcid) == self.last:
            return
        self.last = (key, mcid)
        self.switches[key, mcid] = self.switches.get((key, mcid), 0) + 1
        self.switched += 1
        if self.switched > MAX_TREE_WORK // STEP_COST:
            self._stop()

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
        flush it is one, an image mask is one), whatever the area, with the `ParentTree` key in
        force at the paint. Where the fill and the stroke colour are both tiling patterns MuPDF's
        own cost of the paint grows with the square of the cell, whatever the cell holds (a plain
        cell too, and with no tree: 0.44 s for 1,000 sequences, 7.2 s for 4,000; one of the two
        colours plain, 0.01 s). Stripping the tree takes away only the walk's share of it. It is
        not modelled: where the cell holds marked content the page is `LIMIT`."""
        before = self.marked
        self._cell(name)
        if self.pat[0] == 1 and self.pat[1] == 1 and self.marked > before:
            self.unmodelled = True

    def _cell(self, name: str) -> None:
        """The calls of a tiling pattern's cell: its content run, as a form's is, with the key
        of the paint (`walks`; the attribution key is -1: its painting is stated as unmarked).
        A `lite` run that finds a cell holds no marked content does not run it again."""
        pattern = self._resource("Pattern", name)
        if pattern is None:
            self.unknown = True
            return
        number = int(mupdf.pdf_to_num(pattern))
        if self.lite and number in self.inert:
            return
        marked = self.marked
        self._run_stream(
            pattern, self._own_resources(pattern), key=-1, walk=self.walks[-1], fresh=True
        )
        if number and self.marked == marked and not self.over:
            self.inert.add(number)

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
        walk: int,
        matrix: _Matrix = _IDENTITY,
        fresh: bool = False,
        blind: bool = False,
    ) -> None:
        """Run a content stream MuPDF runs, with its attribution `key` and the `walk` key MuPDF
        runs it with (see the module text). `fresh`: the colours are those of a new graphics
        state (a pattern's cell). `blind`: see `_blind`."""
        self.forms += 1
        if self.forms > MAX_FORMS or len(self.keys) > MAX_DEPTH:
            self._stop()
            return
        saved = (self.ctm, self.mode, self.pat, self.lite)
        self.ctm = _times(matrix, self.ctm)
        if fresh:
            self.pat = (0, 0, "", "")
        if blind:
            self.lite = True
            self.blind += 1
        self.resources.append(resources)
        self.keys.append(key)
        self.walks.append(walk)
        depth = len(self.open)
        try:
            self.pdf_process_contents(self.doc, resources, stream, self.cookie)
            self._flush()
        finally:
            del self.open[depth:]
            self.walks.pop()
            self.keys.pop()
            self.resources.pop()
            self.blind -= blind
            self.ctm, self.mode, self.pat, self.lite = saved

    def _blind(self, stream: Any, walk: int, resources: Any = None) -> None:
        """Run a stream MuPDF runs but the count does not follow (an annotation's appearance, a
        soft-mask group, a Type 3 glyph procedure: it runs it once for each paint, glyph shown or
        annotation) only to see whether it walks: it says nothing, and where marked content in it
        is run with a key (or a picture is), the count cannot say what it costs: `unmodelled`.
        A stream that holds none is not run again."""
        number = int(mupdf.pdf_to_num(stream))
        if number in self.inert:
            return
        marked = self.marked
        self._run_stream(
            stream, resources or self._own_resources(stream), key=-1, walk=walk, blind=True
        )
        if number and self.marked == marked and not self.over:
            self.inert.add(number)

    def op_gs_begin(self, _ctx: Any, _name: str, state: Any) -> None:
        """An ExtGState (a raw object): its soft mask's group and its font are streams MuPDF
        runs."""
        self._flush()
        self._tick()
        with contextlib.suppress(Exception):
            mask = mupdf.ll_pdf_dict_gets(state, "SMask")
            if mupdf.ll_pdf_is_dict(mask):
                group = mupdf.PdfObj(mupdf.ll_pdf_keep_obj(mupdf.ll_pdf_dict_gets(mask, "G")))
                if mupdf.pdf_is_stream(group):
                    self._blind(group, _walk_key(group, "StructParent"))
            font = mupdf.ll_pdf_dict_gets(state, "Font")
            if mupdf.ll_pdf_is_array(font):
                self._glyph_procs(
                    mupdf.PdfObj(mupdf.ll_pdf_keep_obj(mupdf.ll_pdf_array_get(font, 0)))
                )

    def op_Tf(self, _ctx: Any, name: str, _font: Any, _size: float) -> None:
        self._tick()
        self._glyph_procs(self._resource("Font", name))

    def _glyph_procs(self, font: Any) -> None:
        """A Type 3 font's glyph procedures, run once for each glyph shown: MuPDF runs them with
        no key, and with the font's own resources and nothing else's."""
        with contextlib.suppress(Exception):
            if font is None or mupdf.pdf_to_name(mupdf.pdf_dict_gets(font, "Subtype")) != "Type3":
                return
            number = int(mupdf.pdf_to_num(font))
            if number in self.glyph_fonts:
                return
            self.glyph_fonts.add(number)
            procs = mupdf.pdf_dict_gets(font, "CharProcs")
            resources = mupdf.pdf_dict_gets(font, "Resources")
            for i in range(mupdf.pdf_dict_len(procs) if mupdf.pdf_is_dict(procs) else 0):
                proc = mupdf.pdf_dict_get_val(procs, i)
                if mupdf.pdf_is_stream(proc) and not self.over:
                    self._blind(proc, -1, resources if mupdf.pdf_is_dict(resources) else None)

    def annotations(self, page: Any) -> None:
        """The appearance streams of the page's annotations, which MuPDF runs after the page's
        contents (every state of each is run here: MuPDF runs the one the annotation is in)."""
        with contextlib.suppress(Exception):
            annots = mupdf.pdf_dict_gets(page.obj(), "Annots")
            for i in range(mupdf.pdf_array_len(annots) if mupdf.pdf_is_array(annots) else 0):
                self._tick()
                normal = mupdf.pdf_dict_gets(
                    mupdf.pdf_dict_gets(mupdf.pdf_array_get(annots, i), "AP"), "N"
                )
                states = [normal]
                if mupdf.pdf_is_dict(normal) and not mupdf.pdf_is_stream(normal):
                    states = [
                        mupdf.pdf_dict_get_val(normal, j) for j in range(mupdf.pdf_dict_len(normal))
                    ]
                for stream in states:
                    if mupdf.pdf_is_stream(stream) and not self.over:
                        self._blind(stream, _walk_key(stream, "StructParent"))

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
        kinds = () if self.lite else (_IMAGE,)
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
            self._switch(picture, -1)
        if picture >= 0 and not self.blind:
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
            key=_walk_key(form, "StructParents"),
            walk=_walk_key(form, "StructParent"),
            matrix=matrix,
        )

    # -- marked content
    def _begin(self, tag: str, props: Any) -> None:
        self._flush()
        if self.probe:
            self.found = True
            self._stop()
            return
        if self.over or (
            not self.lite and (len(self.seqs) >= MAX_SEQUENCES or len(self.open) >= MAX_DEPTH)
        ):
            self._stop()
            return
        mcid, alt, cut = -1, "", False
        if props is not None and mupdf.ll_pdf_is_dict(props):
            with contextlib.suppress(Exception):
                value = mupdf.ll_pdf_dict_gets(props, "MCID")
                if mupdf.ll_pdf_is_int(value):
                    mcid = int(mupdf.ll_pdf_to_int(value))
            if not self.lite:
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
        if mcid >= 0:
            self._switch(self.walks[-1], mcid)
        if self.lite:  # no EMC is read: no sequences are kept
            return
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
        self.chose_tiling |= pattern == 1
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
    """What one run of a page gave: MuPDF's calls and elements (`device`), the operators'
    marked content (`marks`) and, once aligned, the paint (an index into `marks.kinds`) behind
    each call."""

    device: _Device
    marks: _Marks
    paint_of: list[int] = field(default_factory=list)


def _walk_key(owner: Any, name: str) -> int:
    """A structure key as MuPDF reads it (`pdf_to_int_default(..., -1)`): an integer, a real
    rounded, anything else (and -1) no key."""
    with contextlib.suppress(Exception):
        return int(mupdf.pdf_to_int_default(mupdf.pdf_dict_gets(owner, name), -1))
    return -1


def _device_cost(device: _Device) -> int:
    """The work the device's run took: its painting calls and the elements it was told of."""
    return len(device.kinds) * CALL_COST + len(device.links) * ELEMENT_COST


def _run_marks(page: pymupdf.Page, tree: _Tree, *, lite: bool) -> _Marks:
    """Run the page's content streams through MuPDF's content-stream processor (and the forms
    and pattern cells they paint). A `lite` run that meets a colour operator that chooses a
    tiling pattern is made again with every painting operator, to run the cell for each paint
    that uses it. Raises `_Failed(LIMIT)` where that takes more than a page may, and where the
    page holds a cost that is not MuPDF's walk (`_Marks._cell_paint`)."""
    doc = mupdf.pdf_document_from_fz_document(cast("pymupdf.Document", page.parent).this)
    pdf_page = mupdf.pdf_page_from_fz_page(page.this)
    marks = _run_once(doc, pdf_page, tree, lite=lite, tiling=False)
    if lite and marks.chose_tiling:
        marks = _run_once(doc, pdf_page, tree, lite=True, tiling=True)
    return marks


def _run_once(doc: Any, pdf_page: Any, tree: _Tree, *, lite: bool, tiling: bool) -> _Marks:
    marks = _Marks(doc, tree, _walk_key(pdf_page.obj(), "StructParents"), lite=lite, tiling=tiling)
    resources = mupdf.pdf_page_resources(pdf_page)
    marks.resources.append(resources)
    try:
        contents = mupdf.pdf_dict_get(pdf_page.obj(), mupdf.PDF_ENUM_NAME_Contents)
        # the binding's signature has five arguments; its stub lists a sixth that it fills in
        mupdf.pdf_process_contents(  # ty: ignore[missing-argument]
            marks, doc, resources, contents, marks.cookie
        )
        marks._flush()
        marks.annotations(pdf_page)
    except Exception:
        if marks.over:
            raise _Failed(LIMIT) from None
        raise
    finally:
        mupdf.pdf_close_processor(marks)
        tree.charge(marks.ops * OP_COST)
    if marks.over or marks.unmodelled:
        raise _Failed(LIMIT)
    return marks


def _count_walk(page: pymupdf.Page, tree: _Tree) -> int:
    """The units MuPDF's walk of the structure tree costs one run of `page` that collects the
    structure, charged to the tree's budget and kept (`_Tree.walked`). The processor counts
    the changes of the marked element first, so the charge is made before MuPDF runs the page:
    a walk is inside one call (`fz_run_page_contents`) that no budget of ours can stop once it
    has begun. Raises `_Failed(LIMIT)` where it is more than the page or the document may
    spend."""
    marks = _run_marks(page, tree, lite=True)
    units = tree.walked[page.number] = tree.charge_walk(marks.switches)
    return units


class WalkUnreadable(Exception):
    """`walk_cost` could not count: MuPDF failed to load a page or to run its operators."""


def walk_cost(doc: pymupdf.Document, *, window: int, limit: int | None = None) -> int | None:
    """What MuPDF's walk of the file's structure tree costs the most that one pass over `window`
    pages that collect the structure (a render, the text layer with its structure, the reader)
    can: the sum of the `window` largest pages' charges (`_Tree.charge_walk`), in units. Found
    from the tree and the pages' marked-content operators, with MuPDF's device never run, so
    the count is made before any pass pays it. 0 for a file with no tree; None where the cost
    cannot be bounded (a page past what a page may spend, a chain of elements deeper than
    `MAX_DEPTH`, content in a pattern cell that is not MuPDF's walk). With `limit` it stops as
    soon as the sum is past it: a page added never lowers it. Raises `WalkUnreadable` where a
    page could not be read at all."""
    try:
        tree = _Tree(doc)
        if tree.root is None or tree.parents is None:
            return 0
        largest: list[int] = []  # a min-heap of the `window` largest charges so far
        for number in range(doc.page_count):
            tree.begin_page()
            tree.doc_work = 0  # a document's budget is for one conversion; the sum is ours
            units = _count_walk(doc[number], tree)
            if len(largest) < window:
                heapq.heappush(largest, units)
            else:
                heapq.heappushpop(largest, units)
            if limit is not None and sum(largest) > limit:
                break
        return sum(largest)
    except _Failed:
        return None
    except Exception as exc:
        log.warning("stated: the walk of the tree could not be counted: %s", type(exc).__name__)
        raise WalkUnreadable from None


def _scan(page: pymupdf.Page, tree: _Tree, *, lite: bool) -> _Run:
    """Run the page, once through MuPDF's content-stream processor and once through its device.
    Raises `_Failed(LIMIT)` where either takes more than a page may. The processor goes first,
    so MuPDF's walk of the tree (`_Tree.charge_walk`) is charged before the device runs."""
    marks = _run_marks(page, tree, lite=lite)
    tree.walked[page.number] = tree.charge_walk(marks.switches)
    device = _Device(lite=lite)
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
    if device.stack:
        device.balanced = False
    return _Run(device, marks)


def _figures_of(run: _Run, tree: _Tree, page: pymupdf.Page) -> tuple[Figure, ...]:
    """The `Figure` elements the page paints: those MuPDF reports, and the pictures an element
    holds by reference (`/K` is an `OBJR` to an image that carries `/StructParent`). An element
    is listed once, however many of its marked sequences, or its sequences and its references,
    the page paints (it is one picture to a reader): by its object number, or, for an element
    written directly into its parent, by its place in the tree."""
    found: list[tuple[int, int, Figure]] = []
    device = run.device
    seen: set[Any] = set()
    for node, code in enumerate(device.standards):
        if _standard_name(code) == "Figure":
            tree.spend(device.depths[node])
            chain = _chain(device, node)
            element = tree.object_of(chain)
            if element is None:
                continue
            number = int(mupdf.pdf_to_num(element))
            if (number or chain) in seen:  # before the read: an alternate text can be long
                continue
            seen.add(number or chain)
            figure = tree.figure_of(element, page)
            found.append((figure.xref, node, figure))
    for key, box in run.marks.objrs:
        element = tree.element_of(key)
        if element is None or tree.standard(element) != "Figure":
            continue
        number = int(mupdf.pdf_to_num(element))
        if number and number in seen:
            continue
        seen.add(number)
        figure = tree.figure_of(element, page)
        rect = pymupdf.Rect(*box) * page.transformation_matrix
        painted = (rect.x0, rect.y0, rect.x1, rect.y1)
        figure = Figure(figure.xref, figure.alt, painted, figure.placement, figure.alt_cut)
        found.append((figure.xref, len(device.links) + len(found), figure))
    return tuple(f for _, _, f in sorted(found, key=lambda item: item[:2]))


def too_much(page: pymupdf.Page) -> bool:
    """True where the reader gave up on this page for the work it asks (`LIMIT`): a caller that
    reads the page another way for the same file, at a cost the file controls, can leave it."""
    with contextlib.suppress(Exception):
        return page.number in _tree_of(page).limited
    return False


def unread(page: pymupdf.Page) -> bool:
    """True where `figures` did not read this page's figures (`LIMIT`, or an error): a count of
    figures over such a page is not a count of what it holds."""
    with contextlib.suppress(Exception):
        return page.number in _tree_of(page).unread
    return True


def may_run(page: pymupdf.Page) -> bool:
    """Whether MuPDF may be run on the page once more with its structure collected (the text
    layer's `TEXT_COLLECT_STRUCTURE`): False, with the page marked as given up on, where the
    walk of the file's tree that run makes is more than the page or the document may spend
    (`_Tree.charge_walk`). A page `_scan` has run is charged what it was charged then. Never
    raises."""
    try:
        tree = _tree_of(page)
        if tree.root is None:
            return True
        tree.begin_page()
        if page.number in tree.walked:
            tree.spend(tree.walked[page.number], 1)
        else:
            _count_walk(page, tree)
        return True
    except _Failed as failure:
        log.warning("stated: a page was not run again: %s", failure.why)
    except Exception as exc:
        log.warning("stated: a page's walk could not be counted: %s", type(exc).__name__)
    with contextlib.suppress(Exception):
        tree = _tree_of(page)
        tree.limited.add(page.number)
        tree.unread.add(page.number)
    return False


def figures(page: pymupdf.Page, statement: Statement | None = None) -> list[Figure]:
    """The `Figure` elements the page's structure tree names and the page paints, in the object
    order of the file (the same list as `Statement.figures`). A caller that already holds the
    page's `Statement` passes it and the page is not run again. Never raises; none for a file
    with no tree, for a page that is too much work (`LIMIT`) and for one MuPDF cannot run
    (`unread` says which pages were not read)."""
    if statement is not None:
        return list(statement.figures)
    try:
        tree = _tree_of(page)
        if tree.root is None:
            return []
        tree.begin_page()
        page_type.turn_page(page)
        return list(_figures_of(_scan(page, tree, lite=True), tree, page))
    except _Failed as failure:  # more work than a page may take
        log.warning("stated: a page's figures were not read: %s", failure.why)
        with contextlib.suppress(Exception):
            tree = _tree_of(page)
            tree.limited.add(page.number)
            tree.unread.add(page.number)
        return []
    except Exception as exc:
        log.warning("stated: a page's figures could not be read: %s", type(exc).__name__)
        with contextlib.suppress(Exception):
            _tree_of(page).unread.add(page.number)
        return []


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
    frame = page.rect * page.derotation_matrix  # the trace is in the unrotated page's space
    for span in page.get_texttrace():
        seq = int(span.get("seqno", -1))
        calls.add(seq)
        for ch in span.get("chars", ()):
            out.setdefault(page_type.origin_key(ch[2]), []).append((seq, int(ch[0])))
            if not _blank(int(ch[0])) and pymupdf.Rect(ch[3]).intersects(frame):
                inked.add(seq)
    return out, calls, calls - inked


def _calls_of(glyphs: Sequence[tuple[int, int]], text: str) -> tuple[int, ...]:
    """The calls that may have painted a character, from the glyphs the trace holds at its
    origin: those whose character code is the character's, or all of them where none is (the
    text layer reads ActualText and ligatures its own way)."""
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


def _conserve(page: pymupdf.Page, drawings: Sequence[dict], run: _Run) -> _Facts:
    """Check what both levels rest on. Raises `_Failed` with the cause."""
    device = run.device
    if device.over:
        raise _Failed(LIMIT)
    _align(run)
    first, _second = _reconcile(device.kinds, device.empty, drawings)
    plain, starts = _plain_chars(page)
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


def _adopt(
    device: _Device,
    tree: _Tree,
    element: Any,
    by_num: dict[int, int],
    direct: list[tuple[int, Any]],
) -> int:
    """The node of an element the `ParentTree` gives a sequence and MuPDF did not report, made
    from the file's own `/P` links; -3 where those lead nowhere."""
    chain = tree.chain_of(element)
    if chain is None:
        return -3
    tree.spend(len(chain) * len(chain))  # the element of each prefix of the chain is looked up
    standards = [
        int(mupdf.fz_structure_from_string(tree.standard(tree.object_of(chain[:k]))))
        for k in range(1, len(chain) + 1)
    ]
    node = device.adopt(chain, standards)
    tree.objects[chain] = element
    number = int(mupdf.pdf_to_num(element))
    if number:
        by_num[number] = node
    else:
        direct.append((node, element))
    return node


def _tree_owners(run: _Run, tree: _Tree) -> list[int]:
    """Per marked-content sequence: the element (a node of the device) its painting belongs to,
    `-1` for what no element holds (outside every sequence, a sequence whose MCID resolves to no
    element, a picture's own sequence) and `-2` for an artifact. A sequence that the `ParentTree`
    gives to an element MuPDF does not report raises `_Failed(MCID)`."""
    device, marks = run.device, run.marks
    by_num: dict[int, int] = {}
    direct: list[tuple[int, Any]] = []
    tree.spend(sum(device.depths))  # a pass over every chain
    for node in range(len(device.links)):
        element = tree.object_of(_chain(device, node))
        if element is None:
            raise _Failed(TREE_MISMATCH)
        number = int(mupdf.pdf_to_num(element))
        if number:
            by_num[number] = node
        else:
            direct.append((node, element))
    resolved: list[int] = []
    for seq in marks.seqs:
        inner = resolved[seq.parent] if seq.parent >= 0 else -1
        if seq.tag == "Artifact":
            resolved.append(-2)
        elif seq.mcid >= 0:
            element = tree.element_at(seq.key, seq.mcid) if seq.key >= 0 else None
            node = -1
            if element is not None:
                number = int(mupdf.pdf_to_num(element))
                if not number:
                    tree.spend(len(direct))
                node = (
                    by_num.get(number, -3)
                    if number
                    else next((n for n, e in direct if mupdf.pdf_objcmp(e, element) == 0), -3)
                )
                if node == -3:
                    node = _adopt(device, tree, element, by_num, direct)
            resolved.append(node)
        elif seq.objr >= 0:
            resolved.append(-1)
        else:
            resolved.append(inner)  # a sequence with no MCID is the one around it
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


def _shown_owners(run: _Run, owners: list[int]) -> set[int]:
    """The owners of the marked content that text which paints nothing (a clip) was shown in,
    from the processor. Raises `_Failed(MCID)` for one in a sequence whose element the file's
    tree does not hold (`_check_reported`)."""
    found: set[int] = set()
    for seq in run.marks.unpainted:
        owner = owners[seq] if seq >= 0 else _UNMARKED
        if owner == -3:
            raise _Failed(MCID)
        found.add(owner)
    return found


def _owner_of_call(run: _Run, owners: list[int], call: int) -> int:
    if run.device.nested[call]:
        return _MASKED
    paint = run.paint_of[call]
    seq = run.marks.seqs_of[paint] if paint >= 0 else -1
    return owners[seq] if seq >= 0 else _UNMARKED


def _collect(
    facts: _Facts, owner: Any, shown: set[int]
) -> tuple[dict[int, list[int]], dict[int, list[int]]]:
    """The drawings and the characters by owner, where `owner(call)` names it. Every character
    that a call painted goes to one owner; none is left out. Where calls of different owners may
    have painted it:

    - none of the owners is an element (what is painted outside every element: unmarked, an
      artifact, a soft mask's): it goes to the first of those in that order, so content wins over
      an artifact (`max` of the owner numbers, `_UNMARKED` > `_ARTIFACT` > `_MASKED`);
    - a blank character (a space, which two elements may both set at one place) goes to the owner
      of the character before it in its span, where that character has a single owner (as an
      unpainted space does); where there is none, the page cannot say whose it is and
      `_Failed(CHARS)` is raised;
    - any other character with an element among its owners is one the page cannot give to an
      owner: `_Failed(CHARS)`.

    A character no call painted (a space nothing painted, a ligature's second letter, text that
    is only a clip) goes to the owner of the character before it where it is in the same span, as
    the space and the letter are the span's, as is a blank that starts one. Text that only a clip
    showed (a character that starts a span, or any that is no blank and follows an owner that
    showed no clip: a watermark on the line of an element's words, in their font) goes to the owner
    of the marked content that text was shown in, which the processor knows (`shown`, the owners
    of every such show on the page), where there is one; where there are several the page cannot
    say whose it is and `_Failed(CHARS)` is raised."""
    paths: dict[int, list[int]] = {}
    for index, call in enumerate(facts.drawing_call):
        paths.setdefault(owner(call), []).append(index)
    owned: dict[int, int] = {}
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
                    raise _Failed(CHARS)
                last = next(iter(shown))
            owned[ordinal] = last if last is not None else _UNMARKED
            continue
        owners = {owner(call) for call in calls}
        if len(owners) == 1:
            which = sure = next(iter(owners))
        elif max(owners) < 0:
            which, sure = max(owners), None
        elif sure is not None and all(_blank(ord(c)) for c in facts.plain[ordinal][1]):
            which = sure
        else:
            raise _Failed(CHARS)
        owned[ordinal] = last = which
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
    device = run.device
    if not device.balanced:
        raise _Failed(STACK)
    owners = _tree_owners(run, tree)  # first: it adds the elements MuPDF did not report
    tree.spend(sum(device.depths))  # another pass over every chain, and the reading order's
    chains = [_chain(device, node) for node in range(len(device.links))]
    reached: dict[int, Chain] = {}
    for chain in chains:
        element = tree.object_of(chain)
        number = int(mupdf.pdf_to_num(element)) if element is not None else 0
        if element is None or (number and reached.setdefault(number, chain) != chain):
            raise _Failed(TREE_MISMATCH)
    _check_reported(run, owners)
    paths, chars = _collect(
        facts, lambda call: _owner_of_call(run, owners, call), _shown_owners(run, owners)
    )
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
                tuple(chars.get(node, ())),
                role=chains[node][-1][0],
                standard=name,
                depth=len(chains[node]) - 1,
                parent=rank.get(device.parents[node], -1),
                reading=rank[node],
                figure=tree.figure_of(element, page) if element is not None else None,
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
        probe = _Marks(doc, tree, _walk_key(pdf_page.obj(), "StructParents"), lite=True, probe=True)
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
        if run.device.links:
            try:
                return _tree_statement(page, run, tree, facts, figs)
            except _Failed as failure:
                if failure.why not in (STACK, TREE_MISMATCH, MCID, CHARS):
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
            run = _scan(page, tree, lite=False)
            if tree.root is not None:
                tags = _figures_of(run, tree, page)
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

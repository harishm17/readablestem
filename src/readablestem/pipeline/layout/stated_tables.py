"""The tables a tagged page states: each outermost `Table` element of the file's structure tree,
read as a grid of rows and cells, with the characters the tree gives to each cell and where they
are painted.

`read` gives the page's `STable`s; `decide` says whether one is a data table the page paints as
the file states it (`accept`), a layout table the file states for placement (`layout`) or a
statement the page does not bear out (`refuse`), and for an accepted one the `Lattice` of its
rows and columns. `layout.stated_claim` turns that into a `tables.PageTable`. Only numbers and
codes are kept here; the words of a cell are the page's own, placed by `tables.fill`.

A page whose file is not tagged, has no tree, or names no `Table` is not read (`read` gives None):
its tables are the detector's, as before the structure tree was moved out of MuPDF's sight."""

from __future__ import annotations

import itertools
import logging
import statistics
from collections import Counter
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field, replace

import pymupdf
from pymupdf import mupdf

from readablestem.core import structure_move
from readablestem.core.types import MAX_TABLE_CELLS, MAX_TABLE_COLS, MAX_TABLE_ROWS, BBox, union
from readablestem.pipeline import page_type
from readablestem.pipeline.layout import stated

log = logging.getLogger(__name__)

CONTAINERS = frozenset({"THead", "TBody", "TFoot"})
CELLS = frozenset({"TH", "TD"})
MAX_WALK = 20_000  # elements read under one Table: more is a hostile or broken tree
MAX_WALK_DEPTH = 40
BAND_TOL = 1.0  # points: two cells of different columns (rows) may overlap this much
PAD = 2.0  # points a slot reaches past the characters it holds
SLOT_TOL = 3.0  # points a cell's characters may reach out of its slot
MAX_PAGE_SHARE = 0.85  # a grid this share of the page is not a table drawn on it
CLAIM_PAD = 2.0  # points: a character this close to the grid's box is taken as inside it
# A table of data has short cells. These two are fitted on the census (seven tables with a cell
# that is a paragraph and six with one row or column, all left to the page's own text): a cell
# this many characters long, or a cell this share of the page's height, makes the table a page
# layout.
LAYOUT_CELL_CHARS = 250
LAYOUT_CELL_HEIGHT = 0.2

ACCEPT, LAYOUT, REFUSE = "accept", "layout", "refuse"


@dataclass
class Cell:
    r: int  # stated row, the first of `rows`
    c: int  # column, the first of `cols`
    th: bool
    rows: int = 1  # how many rows and columns it covers (`RowSpan`, `ColSpan`)
    cols: int = 1
    nchars: int = 0
    box: BBox | None = None  # the union of the boxes of the characters the tree gives the cell
    nested: bool = False  # a list or a table inside the cell

    @property
    def slots(self) -> list[tuple[int, int]]:
        return list(
            itertools.product(range(self.r, self.r + self.rows), range(self.c, self.c + self.cols))
        )


@dataclass
class PageChars:
    """The page's characters that are not blank, with the stated table (an index into the page's
    tables, -1 for none) each is owned by."""

    tree: stated._Tree
    boxes: list[BBox] = field(default_factory=list)
    table: list[int] = field(default_factory=list)


@dataclass
class STable:
    chars: PageChars
    index: int  # in the page's tables
    status: str = "ok"  # ok, or why the grid was not read: walk_over, caps, span, ragged...
    rows: int = 0
    cols: int = 0
    cells: list[Cell] = field(default_factory=list)
    heads: list[bool] = field(default_factory=list)  # per stated row: in a THead
    row_here: list[bool] = field(default_factory=list)  # per stated row: the page paints it
    loose: bool = False  # a cell with no row
    stray: bool = False  # a character or a Figure in a child of a row that is no cell
    region: BBox | None = None  # the union of the boxes of every character the table owns
    spoiled: bool = False  # a character that the table and something else may have painted
    figures: list[BBox] = field(default_factory=list)  # one box for each Figure in the table


@dataclass
class Lattice:
    """Where the rows and columns of the kept rows of a table stand: `xs` and `ys` are the edges
    (one more than columns and rows), from the stated rows `first` to `last`."""

    xs: list[float]
    ys: list[float]
    first: int
    last: int

    @property
    def box(self) -> BBox:
        return self.xs[0], self.ys[0], self.xs[-1], self.ys[-1]


@dataclass
class Decision:
    kind: str
    why: str = ""
    lattice: Lattice | None = None
    cells: list[Cell] = field(default_factory=list)  # the cells of the rows kept


def _attribute(obj: object, name: str) -> int | None:
    """The integer `name` (ColSpan, RowSpan) an element's attributes state, -1 for one that is no
    integer, None where it states none."""
    attrs = mupdf.pdf_dict_get(obj, mupdf.PDF_ENUM_NAME_A)
    found = [attrs] if mupdf.pdf_is_dict(attrs) else []
    if mupdf.pdf_is_array(attrs):
        found = [mupdf.pdf_array_get(attrs, i) for i in range(min(mupdf.pdf_array_len(attrs), 16))]
    for held in found:
        if mupdf.pdf_is_dict(held):
            value = mupdf.pdf_dict_gets(held, name)
            if mupdf.pdf_is_int(value):
                return int(mupdf.pdf_to_int(value))
            if mupdf.pdf_is_number(value):
                return -1
    return None


@dataclass
class _El:
    std: str
    obj: object
    node: int  # the node of the page's elements it is, -1 for none
    kids: list[int] = field(default_factory=list)


def _walk(
    tree: stated._Tree, nodes: stated._Nodes, root: object, root_node: int
) -> list[_El] | None:
    """The elements under a Table (the Table first, a parent before its children), by an
    explicit stack, an element listed twice read once, every element charged to the page. None
    where there are more than `MAX_WALK` or they lie deeper than `MAX_WALK_DEPTH`. An element's
    node is found by where it stands, which is the identity the page's nodes have: its parent's
    node, its role and its index in the parent's `/K`."""
    els: list[_El] = []
    seen: set[int] = set()
    stack: list[tuple[object, int, int, int]] = [(root, -1, 0, -1)]
    while stack:
        obj, parent, depth, slot = stack.pop()
        if len(els) >= MAX_WALK or depth > MAX_WALK_DEPTH:
            return None
        tree.spend()
        number = int(mupdf.pdf_to_num(obj))
        if number:
            if number in seen:
                continue
            seen.add(number)
        name = mupdf.pdf_to_name(mupdf.pdf_dict_get(obj, mupdf.PDF_ENUM_NAME_S))
        if parent < 0:
            node = root_node
        else:
            above = els[parent].node
            node = nodes.by_key.get((above, (name, slot)), -1) if above >= 0 else -1
        index = len(els)
        els.append(_El(tree.standard_type(obj) or name, obj, node))
        if parent >= 0:
            els[parent].kids.append(index)
        kids = mupdf.pdf_dict_get(obj, mupdf.PDF_ENUM_NAME_K)
        if mupdf.pdf_is_array(kids):
            count = mupdf.pdf_array_len(kids)
            tree.spend(count)
            items = [mupdf.pdf_array_get(kids, i) for i in range(count)]
        elif mupdf.pdf_is_null(kids):
            items = []
        else:
            items = [kids]
        for i in range(len(items) - 1, -1, -1):
            kid = items[i]
            if mupdf.pdf_is_dict(kid) and not mupdf.pdf_is_null(
                mupdf.pdf_dict_get(kid, mupdf.PDF_ENUM_NAME_S)
            ):
                stack.append((kid, index, depth + 1, i))
    return els


def _grid(st: STable, els: list[_El]) -> list[list[int]] | None:
    """The rows of the Table (its `TR`s in order, through `THead`, `TBody` and `TFoot`) as the
    elements of their cells, with the size of the grid and its cells set in `st` (`_place`).
    None, with `st.status` set, where the table is over the caps (`caps`), states a span that is
    no whole number of rows or columns (`span`), or its rows do not fill one grid (`ragged`). A
    child of a row that is no cell (a `Span` that holds the row's rules and shading) states
    nothing of the grid and is left out; `read` marks the table where such a child owns a
    character or a Figure (`STable.stray`), which `decide` refuses."""
    rows: list[list[int]] = []
    stack = [(k, False) for k in reversed(els[0].kids)]
    cells = 0
    while stack:
        index, head = stack.pop()
        std = els[index].std
        if std in CONTAINERS:
            stack.extend((k, head or std == "THead") for k in reversed(els[index].kids))
        elif std == "TR":
            members = [k for k in els[index].kids if els[k].std in CELLS]
            cells += len(members)
            if (
                len(rows) >= MAX_TABLE_ROWS
                or len(members) > MAX_TABLE_COLS
                or cells > MAX_TABLE_CELLS
            ):
                st.status = "caps"
                return None
            rows.append([index, *members])
            st.heads.append(head)
        elif std in CELLS:
            st.loose = True  # a cell no row holds
        # a Caption, or anything else the file puts in a Table, is no part of the grid
    st.rows = len(rows)
    st.status = _place(st, els, rows)
    return rows if st.status == "ok" else None


def _place(st: STable, els: list[_El], rows: list[list[int]]) -> str:
    """The cells of `rows` set in `st.cells`, in order, each in the first columns of its row that no
    cell above reaches down into, as HTML places them; "ok", or why they make no grid. A row of
    one cell that states no span, in a table of more columns, is the whole width of the table.
    Every other row must fill the table's columns, once each."""
    taken: set[tuple[int, int]] = set()
    alone: list[Cell] = []
    for r, row in enumerate(rows):
        col = 0
        for k in row[1:]:
            across, down = (_attribute(els[k].obj, name) for name in ("ColSpan", "RowSpan"))
            cols, height = 1 if across is None else across, 1 if down is None else down
            if cols < 1 or height < 1:
                return "span"
            while (r, col) in taken:
                col += 1
            height = min(height, st.rows - r)
            if col + cols > MAX_TABLE_COLS or len(taken) + cols * height > MAX_TABLE_CELLS:
                return "caps"
            cell = Cell(r, col, els[k].std == "TH", height, cols)
            if not taken.isdisjoint(cell.slots):
                return "ragged"
            taken.update(cell.slots)
            st.cells.append(cell)
            if len(row) == 2 and cell.slots == [(r, 0)]:
                alone.append(cell)
    st.cols = max((c for _, c in taken), default=-1) + 1
    for cell in alone:
        if not any((cell.r, c) in taken for c in range(1, st.cols)):
            cell.cols = st.cols
            taken.update(cell.slots)
    return "ok" if len(taken) == st.rows * st.cols else "ragged"


def read(page: pymupdf.Page) -> list[STable] | None:
    """The outermost `Table`s the page paints, each as its stated grid with the page's evidence:
    None where the file is not tagged, has no tree, or the page names no `Table`. The page is read
    under one budget (`stated._Tree.begin_page`); where that is spent, or anything else fails, the
    page is not read (None, one content-free line in the log) and keeps the detector's tables.
    Never raises."""
    try:
        if not structure_move.marked(page.parent):  # ty: ignore[invalid-argument-type]
            return None
        tree = stated._tree_of(page)
        if tree.root is None:
            return None
        return _read(page, tree)
    except stated._Failed as failure:
        log.warning("stated tables: a page was not read: %s", failure.why)
    except Exception as exc:
        log.warning("stated tables: a page could not be read: %s", type(exc).__name__)
    return None


def _keys_of(page: pymupdf.Page, tree: stated._Tree) -> set[int] | None:
    """The `ParentTree` keys the page's sequences can be under: its own, those of the forms it
    paints (through their own resources) and those of its pictures; None where the resources are
    more than `stated.MAX_FORMS` objects."""
    walk = stated._drawn_resources(page, tree)
    if walk is None:
        return None
    tree.spend(len(walk[1]))
    keys = {stated._struct_key(mupdf.pdf_page_from_fz_page(page.this).obj(), "StructParents")}
    for item in walk[1]:
        keys.add(stated._struct_key(item, "StructParent"))
        keys.add(stated._struct_key(item, "StructParents"))
    keys.discard(-1)
    return keys


def _may_hold_table(page: pymupdf.Page, tree: stated._Tree) -> bool:
    """Whether the structure tree lets the page hold a stated `Table`, read from the `ParentTree`
    alone, without running the page: some element a sequence of the page can name is a `Table` or
    is under one. A superset of the pages `_read` finds a `Table` on (the sequences it runs are
    under the keys `_keys_of` lists), so a page this refuses has none."""
    keys = _keys_of(page, tree)
    if keys is None:
        return True
    values = tree.parent_values()
    verdict: dict[int, bool] = {}  # an element's object number -> a Table is it or above it
    for key in keys:
        value = values.get(key)
        if value is None:
            continue
        if mupdf.pdf_is_array(value):
            length = int(mupdf.pdf_array_len(value))
            if length > stated.MAX_SEQUENCES:  # more than a run takes: left to it
                return True
            tree.spend(length)
            elements = [mupdf.pdf_array_get(value, i) for i in range(length)]
        else:
            elements = [value]
        for element in elements:
            path: list[int] = []
            found = False
            for _ in range(stated.MAX_DEPTH):
                if not mupdf.pdf_is_dict(element):
                    break
                number = int(mupdf.pdf_to_num(element))
                if number and number in verdict:
                    found = verdict[number]
                    break
                if number:
                    path.append(number)
                if tree.standard_type(element) == "Table":
                    found = True
                    break
                element = mupdf.pdf_dict_get(element, mupdf.PDF_ENUM_NAME_P)
            else:
                found = True  # deeper than the reader looks: left to it
            if found:
                return True
            verdict.update(dict.fromkeys(path, False))
    return False


def _read(page: pymupdf.Page, tree: stated._Tree) -> list[STable] | None:
    tree.begin_page()
    # A page that draws with a tiling pattern has sequences the cheap run does not name (only the
    # run with the painting recorded runs a pattern's cell), so the gate, which cannot know them,
    # does not refuse it, and its elements are named by the run that follows.
    patterned = stated._reads_pattern_cells(page, tree)
    if not patterned and not _may_hold_table(page, tree):
        return None
    page_type.turn_page(page)
    if not patterned:
        named = stated._run_marks(page, tree, emit=False)  # the sequences alone: no painting yet
        first = stated._Nodes(tree)
        stated._resolve(named, first, tree)
        tree.spend(len(first.elements))
        if not any(tree.standard_type(e) == "Table" for e in first.elements):
            return None
    drawings = page.get_cdrawings()
    tree.charge(len(drawings) * stated.DRAWING_COST)
    run = stated._scan(page, tree)
    run.owners = stated._resolve(run.marks, run.nodes, tree)
    nodes = run.nodes
    count = len(nodes.elements)
    tree.spend(count)
    kinds = [tree.standard_type(e) for e in nodes.elements]
    if "Table" not in kinds:
        return None
    # the outermost Table a node is in (a parent is made before its children)
    top = [-1] * count
    for node in range(count):
        above = nodes.parents[node]
        if above >= 0 and top[above] >= 0:
            top[node] = top[above]
        elif kinds[node] == "Table":
            top[node] = node
    chars = PageChars(tree)
    index_of = {n: i for i, n in enumerate(n for n in range(count) if top[n] == n)}
    tables = [STable(chars, i) for i in range(len(index_of))]
    cell_of: dict[int, tuple[int, int]] = {}  # the node of a cell -> (its table, its cell)
    stray_nodes: set[int] = set()  # the nodes of the children of a row that are no cell
    for node, i in index_of.items():
        st = tables[i]
        els = _walk(tree, nodes, nodes.elements[node], node)
        if els is None:
            st.status = "walk_over"
            continue
        rows = _grid(st, els)
        if rows is None:
            continue
        tree.spend(len(els))
        members = [k for row in rows for k in row[1:]]
        for at, k in enumerate(members):  # the cells of `st` are in this order (`_place`)
            if els[k].node >= 0:
                cell_of[els[k].node] = (i, at)
        for row in rows:
            st.row_here.append(els[row[0]].node >= 0)
            stray_nodes.update(
                els[k].node
                for k in els[row[0]].kids
                if els[k].std not in CELLS and els[k].node >= 0
            )
    raw: list[dict] = []
    try:
        facts = stated._conserve(page, drawings, run, raw)
    except stated._Failed as failure:
        for st in tables:
            if st.status == "ok":
                st.status = "unattributable:" + failure.why
        return tables
    dpaths, owned, doubt = stated._attribute(
        facts,
        lambda call: stated._owner_of_call(run, run.owners, call),
        stated._shown_owners(run, run.owners),
    )
    # the cell, and the Figure, a node is in (a parent is made before its children)
    cell_at: list[tuple[int, int] | None] = [None] * count
    figure_at = [-1] * count
    strayed = [False] * count  # in a child of a row that is no cell
    for node in range(count):
        above = nodes.parents[node]
        strayed[node] = node in stray_nodes or (above >= 0 and strayed[above])
        cell_at[node] = cell_of.get(node) or (cell_at[above] if above >= 0 else None)
        figure_at[node] = (
            node if kinds[node] == "Figure" else (figure_at[above] if above >= 0 else -1)
        )
        at = cell_at[node]
        if at is not None and (
            kinds[node] == "L" or (kinds[node] == "Table" and top[node] != node)
        ):
            tables[at[0]].cells[at[1]].nested = True
    boxes = _char_boxes(raw, page.rotation_matrix)
    per_cell: dict[tuple[int, int], list[BBox]] = {}
    owned_by: dict[int, list[BBox]] = {}
    tree.spend(len(owned))
    for ordinal, owner in owned.items():
        if ordinal >= len(boxes) or not facts.plain[ordinal][1].strip():
            continue
        t = index_of.get(top[owner], -1) if 0 <= owner < count else -1
        chars.boxes.append(boxes[ordinal])
        chars.table.append(t)
        if t >= 0:
            tables[t].stray = tables[t].stray or strayed[owner]
            owned_by.setdefault(t, []).append(boxes[ordinal])
            at = cell_at[owner]
            if at is not None and at[0] == t:
                tables[t].cells[at[1]].nchars += 1
                per_cell.setdefault(at, []).append(boxes[ordinal])
    for candidates in doubt.values():
        for c in candidates:
            if 0 <= c < count and top[c] >= 0:
                tables[index_of[top[c]]].spoiled = True
    for (t, k), bs in per_cell.items():
        tables[t].cells[k].box = union(bs)
    for t, bs in owned_by.items():
        tables[t].region = union(bs)
    # one box for each Figure the tables hold: the union of the drawings it owns
    rm = page.rotation_matrix
    figure_boxes: dict[int, BBox] = {}
    for owner, indexes in dpaths.items():
        if 0 <= owner < count and top[owner] >= 0 and figure_at[owner] >= 0:
            tree.spend(len(indexes))
            rects = []
            for ix in indexes:
                r = pymupdf.Rect(drawings[ix]["rect"]) * rm
                rects.append((r.x0, r.y0, r.x1, r.y1))
            f = figure_at[owner]
            if strayed[f]:
                tables[index_of[top[f]]].stray = True
            figure_boxes[f] = (
                union([figure_boxes[f], *rects]) if f in figure_boxes else union(rects)
            )
    for f, box in figure_boxes.items():
        tables[index_of[top[f]]].figures.append(box)
    return tables


def _char_boxes(raw: list[dict], rm: pymupdf.Matrix) -> list[BBox]:
    """The box of each character, displayed, in the order of the plain reading
    (`stated._plain_chars`) of the blocks `raw` holds."""
    boxes: list[BBox] = []
    for block in raw:
        if block.get("type") == 0:
            for line in block["lines"]:
                for span in line["spans"]:
                    for c in span["chars"]:
                        r = pymupdf.Rect(c["bbox"]) * rm
                        boxes.append((r.x0, r.y0, r.x1, r.y1))
    return boxes


def foreign_boxes(st: STable) -> list[BBox]:
    """The boxes of the page's characters the tree does not give to this table (every character
    of the page is looked at, and charged)."""
    st.chars.tree.spend(len(st.chars.boxes), 1)
    return [b for b, t in zip(st.chars.boxes, st.chars.table, strict=True) if t != st.index]


# ------------------------------------------------------------------------------ the decision
def _layout_like(
    st: STable, cells: list[Cell], height: float, equation: Callable[[Cell], bool]
) -> str | None:
    """Why the table is the page's layout and not data (a code), or None. `equation` says whether
    the page's own path would write a cell's characters as a display equation. A column of
    them (every body cell with characters is one) is a "name | formula" table, which the page
    reads as names and equations; one equation among other cells is a table of data."""
    if len({c.r for c in cells}) < 2 or st.cols < 2:
        return "one_row_or_column"
    if any(c.nchars >= LAYOUT_CELL_CHARS for c in cells):
        return "prose_cell"
    if any(c.box and c.box[3] - c.box[1] >= LAYOUT_CELL_HEIGHT * height for c in cells):
        return "tall_cell"
    if any(c.nested for c in cells):
        return "list_or_table_in_cell"
    filled = Counter(c.r for c in cells if c.box and c.nchars)
    # The body: not a header, and in a row of more than one cell (a note under the pairs, "where
    # ...", is a row of one: it is no pair).
    body = [
        c for c in cells if c.box and c.nchars and not (c.th or st.heads[c.r]) and filled[c.r] > 1
    ]
    if any(all(equation(c) for c in body if c.c == col) for col in {c.c for c in body}):
        return "equation_cell"
    return None


def decide(st: STable, width: float, height: float, equation: Callable[[Cell], bool]) -> Decision:
    """Whether the page paints the stated table as a table of data. A statement the page does
    not bear out is refused with the check that failed: structure (a cell with no row, or a
    character or a Figure in a child of a row that is no cell), spoiled
    (a character the table and something else may have painted), no_chars, the lattice
    (`bands`, `cell_outside_slot`), too_wide, and
    foreign (a character the tree gives to anything else inside the grid's box, where the cells'
    words are taken from). The rows kept are those the page paints, and those between them: a
    table that goes on over pages is cut for each, and so is a cell that covers rows on both
    sides of the cut. `equation` is asked of the body cells with
    characters (`_layout_like`)."""
    if st.status != "ok":
        return Decision(REFUSE, st.status)
    here = [r for r, held in enumerate(st.row_here) if held]
    if not here:
        return Decision(REFUSE, "no_rows_here")
    first, last = here[0], here[-1]
    cells = []
    for c in st.cells:
        top, end = max(c.r, first), min(c.r + c.rows, last + 1)
        if top < end:
            cells.append(replace(c, r=top, rows=end - top))
    kind = _layout_like(st, cells, height, equation)
    if kind:
        return Decision(LAYOUT, kind)
    if st.loose or st.stray:
        return Decision(REFUSE, "structure")
    if st.spoiled:
        return Decision(REFUSE, "spoiled")
    if not any(c.box for c in cells):
        return Decision(REFUSE, "no_chars")
    lattice = build_lattice(cells, st.cols, first, last, width, height)
    if isinstance(lattice, str):
        return Decision(REFUSE, lattice)
    box = lattice.box
    if (box[2] - box[0]) * (box[3] - box[1]) > MAX_PAGE_SHARE * width * height:
        return Decision(REFUSE, "too_wide")
    if foreign_in(st, box):
        return Decision(REFUSE, "foreign")
    return Decision(ACCEPT, lattice=lattice, cells=cells)


def foreign_in(st: STable, box: BBox) -> int:
    """How many characters the tree does not give to the table lie in its box (the region the
    words of its cells are taken from); every character of the page is looked at, and charged."""
    st.chars.tree.spend(len(st.chars.boxes), 1)
    x0, y0, x1, y1 = box[0] - CLAIM_PAD, box[1] - CLAIM_PAD, box[2] + CLAIM_PAD, box[3] + CLAIM_PAD
    return sum(
        1
        for b, t in zip(st.chars.boxes, st.chars.table, strict=True)
        if t != st.index and x0 <= (b[0] + b[2]) / 2 <= x1 and y0 <= (b[1] + b[3]) / 2 <= y1
    )


# --------------------------------------------------------------------------------- lattice
def _edges(
    bands: dict[int, list[tuple[float, float]]],
    count: int,
    limit: tuple[float, float],
    rules: Sequence[float],
) -> list[float] | str:
    """The `count + 1` edges of the columns (rows) whose characters lie in `bands` (by index: the
    spans the cells' boxes cover). A column with no characters is placed between its neighbours
    (the gap between them shared out), or beside the last one by the median width of the others.
    Between two columns that have characters the edge is a drawn rule that lies in the gap
    between them (`rules`), where there is one, and else the middle of the gap. A code where the
    bands of two columns overlap."""
    low = {i: min(a for a, _ in bs) for i, bs in bands.items()}
    high = {i: max(b for _, b in bs) for i, bs in bands.items()}
    known = sorted(bands)
    if not known:
        return "no_bands"
    for a, b in itertools.pairwise(known):
        if high[a] > low[b] + BAND_TOL:
            return "bands"
    width = statistics.median(high[i] - low[i] for i in known)
    edges: list[float] = [0.0] * (count + 1)
    for a, b in itertools.pairwise(known):
        gap = low[b] - high[a]
        n = b - a  # edges in this gap
        wanted = [high[a] + gap * (j + 0.5) / n for j in range(n)]
        inside = sorted(
            {round(x, 1) for x in rules if high[a] - BAND_TOL <= x <= low[b] + BAND_TOL}
        )
        if len(inside) == n:
            wanted = list(inside)
        else:
            near = gap / n / 2
            wanted = [
                min(
                    (x for x in inside if abs(x - w) <= near),
                    key=lambda x, w=w: abs(x - w),
                    default=w,
                )
                for w in wanted
            ]
        for j in range(n):
            edges[a + 1 + j] = wanted[j]
    lead, tail = known[0], known[-1]
    edges[lead] = max(limit[0], low[lead] - (width / 2 if lead else PAD))
    for k in range(lead - 1, -1, -1):  # columns before the first with characters
        edges[k] = max(limit[0], edges[k + 1] - width)
    edges[tail + 1] = min(limit[1], high[tail] + (width / 2 if tail < count - 1 else PAD))
    for k in range(tail + 2, count + 1):  # and after the last
        edges[k] = min(limit[1], edges[k - 1] + width)
    return edges if all(a <= b for a, b in itertools.pairwise(edges)) else "bands"


def _on_rules(edges: list[float], rules: Sequence[float]) -> bool:
    """Where the page draws exactly as many rules between the outer edges as the grid has interior
    edges, those are the interior edges (columns with no character are placed by it), and the
    answer is True. A rule within `BAND_TOL` of an outer edge is that edge's own border, drawn a
    hair inside it, not an interior one."""
    inner: list[float] = []
    for x in sorted(r for r in rules if edges[0] + BAND_TOL < r < edges[-1] - BAND_TOL):
        if not inner or x - inner[-1] > 2 * BAND_TOL:
            inner.append(x)
    if len(inner) == len(edges) - 2:
        edges[1:-1] = inner
        return True
    return False


def _fit_outer(
    edges: list[float],
    bands: dict[int, list[tuple[float, float]]],
    extent: tuple[float, float],
    reach: tuple[float, float],
    rules: Sequence[float],
) -> list[float]:
    """`edges` with the outer edges at `extent`, the grid's painted extent (`reach` is how far the
    characters of the cells reach). A grid's own outer edge is drawn where it was read from, so
    the outer edge only widens to the extent. But where the grid has columns (rows) beyond the
    characters on a side, that edge is a guess made from the others' width, and the extent, which
    has grown to the drawn border of those columns, is where it is: it is moved there where the
    page draws the rules between them (`_on_rules`), whether that moves it in or out. Where it
    draws none, the guess is kept and only widened, as for any side."""
    known = sorted(bands)
    wide = list(edges)
    wide[0], wide[-1] = min(edges[0], extent[0]), max(edges[-1], extent[1])
    drawn = list(edges)
    drawn[0] = extent[0] if known[0] > 0 and extent[0] < reach[0] - BAND_TOL else wide[0]
    drawn[-1] = (
        extent[1] if known[-1] < len(edges) - 2 and extent[1] > reach[1] + BAND_TOL else wide[-1]
    )
    if drawn != wide and _on_rules(drawn, rules):
        return drawn
    _on_rules(wide, rules)
    return wide


def build_lattice(
    cells: list[Cell],
    cols: int,
    first: int,
    last: int,
    width: float,
    height: float,
    *,
    vrules: Sequence[float] = (),
    hrules: Sequence[float] = (),
    outer: BBox | None = None,
) -> Lattice | str:
    """The `Lattice` of the rows `first` to `last`: the column edges from the bands the cells'
    characters cover (a cell over several columns tells of none), the row edges likewise, interior
    edges on the drawn rules `vrules` and `hrules` where there are any (`_edges`), and the
    outer edges at `outer` (the grid's painted extent) where that is wider. A code where the
    cells cannot be told apart by where they are, or one's characters leave its slot."""
    rows = last - first + 1
    column_bands: dict[int, list[tuple[float, float]]] = {}
    row_bands: dict[int, list[tuple[float, float]]] = {}
    for c in cells:
        if c.box is None:
            continue
        if c.cols == 1:
            column_bands.setdefault(c.c, []).append((c.box[0], c.box[2]))
        if c.rows == 1:
            row_bands.setdefault(c.r - first, []).append((c.box[1], c.box[3]))
    xs = _edges(column_bands, cols, (0.0, width), vrules)
    ys = _edges(row_bands, rows, (0.0, height), hrules)
    if isinstance(xs, str) or isinstance(ys, str):
        return xs if isinstance(xs, str) else str(ys)
    if outer is not None:
        held = [c.box for c in cells if c.box is not None]
        reach = union(held)
        xs = _fit_outer(xs, column_bands, (outer[0], outer[2]), (reach[0], reach[2]), vrules)
        ys = _fit_outer(ys, row_bands, (outer[1], outer[3]), (reach[1], reach[3]), hrules)
    for c in cells:
        if c.box is None:
            continue
        x0, x1 = xs[c.c], xs[c.c + c.cols]
        y0, y1 = ys[c.r - first], ys[c.r - first + c.rows]
        b = c.box
        if (
            b[0] < x0 - SLOT_TOL
            or b[2] > x1 + SLOT_TOL
            or b[1] < y0 - SLOT_TOL
            or b[3] > y1 + SLOT_TOL
        ):
            return "cell_outside_slot"
    return Lattice(xs, ys, first, last)

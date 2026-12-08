"""MuPDF never runs a page of a file that has a structure tree.

MuPDF does structure work for every page it runs when the catalog has a `/StructTreeRoot`: it
looks a marked-content number up in the file's tree, finds the element again at each change of
the marked element, reports it to the text layer and the display list, and does the same for each
form, pattern cell, annotation and soft mask it runs. That work is inside calls no budget of ours
can stop, and four reviews each found another file of 1 to 40 KB that made it cost 8 to 34 s a
page. Modelling it was the wrong bound. The bound here is that it never happens:

- `move` turns a PDF's bytes into bytes MuPDF may run. The file is opened, its catalog's
  `/StructTreeRoot` is moved to `PRIVATE_KEY`, it is written, and the bytes are opened to check
  that the catalog has no `/StructTreeRoot` and that MuPDF did not repair them. Where MuPDF
  repairs the file while it is written (an object it cannot find: a repair finds the catalog
  again from the trailer and drops what was edited in memory, so it would put the tree back),
  the file is written first, then edited and written again. Where the check still fails the file
  is read as untagged (the tree dropped, no `PRIVATE_KEY`), never with the tree. The writes keep
  every object number and every stream as it was (`WRITE`), so what the file holds is the same;
  object streams are written out as plain objects, so the bytes are larger than the file's.
- Our own reader (`pipeline.layout.stated`) reads the tree from `PRIVATE_KEY`, with object reads
  only, bounded by its own counts. `Document.select` keeps only five catalog keys and drops the
  private one, so a cut carries it (`web.pdf_probe._catalog_keys`, `web.tagged_cut`).
- `MOVED_KEY` says the bytes were written by `move`, so that a later open of them (a review
  image, a part, a conversion's child) needs no second write: `for_pages` passes such a file
  through after checking its catalog. A file without it (stored before this change, or from
  outside) is moved first. `REPAIRED_KEY` keeps the one fact the first write loses: that MuPDF
  had to repair the file (`pipeline.source_facts.repair_notices` says so).

A key an uploaded file already carries is dropped first: a file cannot say it was moved.
"""

from __future__ import annotations

import hashlib
import logging
import re
from collections.abc import Callable

import pymupdf

from readablestem.core import content_budget

log = logging.getLogger(__name__)

PRIVATE_KEY = "RSStructTreeRoot"
MOVED_KEY = "RSStructMoved"
REPAIRED_KEY = "RSRepaired"
# Every write: the same objects under the same numbers, streams as they are (no garbage collection,
# no recompression, no object streams), so the same file gives the same bytes.
WRITE = {"garbage": 0, "deflate": False, "use_objstms": 0}

mupdf = pymupdf.mupdf


class NotMoved(Exception):
    """The bytes could not be made into a file MuPDF may run (it cannot be opened or written)."""


def _catalog(doc: pymupdf.Document) -> pymupdf.mupdf.PdfObj:
    trailer = mupdf.pdf_trailer(pymupdf._as_pdf_document(doc))
    return mupdf.pdf_dict_get(trailer, mupdf.PDF_ENUM_NAME_Root)


def has_tree(doc: pymupdf.Document) -> bool:
    """Whether the catalog of `doc` has a `/StructTreeRoot` (MuPDF would walk it)."""
    return bool(mupdf.pdf_dict_get(_catalog(doc), mupdf.PDF_ENUM_NAME_StructTreeRoot).m_internal)


def is_moved(doc: pymupdf.Document) -> bool:
    """Whether `doc` was written by `move` and has no `/StructTreeRoot`."""
    catalog = _catalog(doc)
    return bool(mupdf.pdf_dict_gets(catalog, MOVED_KEY).m_internal) and not has_tree(doc)


def private_root(doc: pymupdf.Document) -> pymupdf.mupdf.PdfObj:
    """The structure tree's root as `move` left it, or a null object."""
    return mupdf.pdf_dict_gets(_catalog(doc), PRIVATE_KEY)


def _open(data: bytes) -> pymupdf.Document:
    try:
        doc = pymupdf.open(stream=data, filetype="pdf")
    except Exception as exc:
        raise NotMoved from exc
    if not doc.is_pdf:
        doc.close()
        raise NotMoved
    return doc


_ID = re.compile(rb"(/ID\s*\[\s*<[0-9A-Fa-f]*>\s*<)([0-9A-Fa-f]*)(>\s*\])")


def _write(doc: pymupdf.Document) -> bytes:
    """The bytes of `doc`, with the second half of the trailer's `/ID` (which MuPDF makes new at
    each write) made from the bytes themselves, so the same file gives the same bytes."""
    try:
        out = bytes(doc.tobytes(**WRITE))
    except Exception as exc:
        raise NotMoved from exc
    tail = max(0, len(out) - 4096)
    matches = list(_ID.finditer(out, tail))
    if not matches:
        return out
    found = matches[-1]  # the trailer's
    width = len(found.group(2))
    digest = hashlib.sha256(out[: found.start(2)] + out[found.end(2) :]).hexdigest()
    return out[: found.start(2)] + digest[:width].upper().encode() + out[found.end(2) :]


def _edit(doc: pymupdf.Document, *, keep_tree: bool, repaired: bool) -> None:
    """Move (or, without `keep_tree`, drop) the catalog's tree and say the file was moved."""
    catalog = _catalog(doc)
    if not mupdf.pdf_is_dict(catalog):
        raise NotMoved
    tree = mupdf.pdf_dict_get(catalog, mupdf.PDF_ENUM_NAME_StructTreeRoot)
    mupdf.pdf_dict_dels(catalog, PRIVATE_KEY)  # a file cannot say it was moved
    mupdf.pdf_dict_dels(catalog, MOVED_KEY)
    mupdf.pdf_dict_dels(catalog, REPAIRED_KEY)
    if tree.m_internal and keep_tree:
        mupdf.pdf_dict_puts(catalog, PRIVATE_KEY, tree)
    mupdf.pdf_dict_del(catalog, mupdf.PDF_ENUM_NAME_StructTreeRoot)
    mupdf.pdf_dict_puts(catalog, MOVED_KEY, mupdf.PdfObj(mupdf.PDF_TRUE))
    if repaired:
        mupdf.pdf_dict_puts(catalog, REPAIRED_KEY, mupdf.PdfObj(mupdf.PDF_TRUE))


def move(data: bytes) -> bytes:
    """`data` as bytes MuPDF may run (see the module text). Raises `NotMoved` where the file
    cannot be opened or written, and `content_budget.ContentTooLarge` where its objects inflate
    past the budget (writing the file would expand them: `check_objects` runs first, as the
    upload does before it calls this). Deterministic: the same bytes give the same bytes."""
    doc = _open(data)
    try:
        if doc.needs_pass:  # no page of it runs without the password: callers say "encrypted"
            return data
        if _page_count(doc) == 0:  # no page to run (and MuPDF writes none): callers say "no_pages"
            return data
        try:
            content_budget.check_objects(doc)
        except content_budget.ContentTooLarge:
            raise
        except Exception:  # a cross-reference table MuPDF cannot read
            raise NotMoved from None
        # The usual file is edited and written once. A file MuPDF repairs while it is written (an
        # object it cannot find: the repair finds the catalog again from the trailer and drops
        # what was edited in memory) is written first, so the repair is made before the edit.
        before = _repaired(doc)
        _edit(doc, keep_tree=True, repaired=before)
        moved = _write(doc)
        if _repaired(doc) == before and _clean(moved):
            return moved
        doc.close()
        doc = _open(data)
        first = _write(doc)  # loads every object: any repair is made here, on this copy
        repaired = _repaired(doc)
    finally:
        doc.close()
    for keep_tree in (True, False):
        doc = _open(first)
        try:
            _edit(doc, keep_tree=keep_tree, repaired=repaired)
            moved = _write(doc)
        finally:
            doc.close()
        if _clean(moved):
            return moved
        log.warning("structure_move: the tree could not be moved: it is dropped")
    raise NotMoved


def _page_count(doc: pymupdf.Document) -> int:
    try:
        return int(doc.page_count)
    except Exception:
        return -1  # damaged: `_repaired` and the write say what is left of it


def _clean(moved: bytes) -> bool:
    """Whether `moved` opens without a repair and has no `/StructTreeRoot` in its catalog."""
    check = _open(moved)
    try:
        return not has_tree(check) and not check.is_repaired
    finally:
        check.close()


def _repaired(doc: pymupdf.Document) -> bool:
    """Whether MuPDF had to repair the file when it loaded it (counting the pages is what repairs
    a lost page tree)."""
    try:
        doc.page_count  # noqa: B018
    except Exception:
        return bool(doc.is_repaired)
    return bool(doc.is_repaired)


def repaired(doc: pymupdf.Document) -> bool:
    """Whether `doc` is a file `move` wrote from one MuPDF had to repair, or one MuPDF repaired
    when it opened it."""
    return bool(mupdf.pdf_dict_gets(_catalog(doc), REPAIRED_KEY).m_internal) or _repaired(doc)


_KEPT: list[tuple[bytes, bytes]] = []  # the last few (bytes, what `for_pages` made of them)


def for_pages(data: bytes) -> bytes:
    """`data` where MuPDF may run its pages: itself where `move` wrote it (its catalog is
    checked), else `move(data)`. The last few answers are kept by the identity of the bytes, so
    a file that must be moved is moved once however many passes ask. Raises `NotMoved`."""
    for held, made in _KEPT:
        if held is data:
            return made
    doc = None
    try:
        doc = _open(data)
        made = data if is_moved(doc) else None
    except NotMoved:
        made = None
    finally:
        if doc is not None:
            doc.close()
    if made is None:
        made = move(data)
    _KEPT.append((data, made))
    del _KEPT[:-4]
    return made


def open_for_pages(data: bytes) -> pymupdf.Document:
    """A document of `for_pages(data)`: the one way a pass of the pipeline opens a PDF it runs
    pages of. Raises `NotMoved`."""
    return _open(for_pages(data))


# --------------------------------------------------------------------------- number trees

MAX_NUMBER_TREE_DEPTH = 64


def read_number_tree(
    root: pymupdf.mupdf.PdfObj, spend: Callable[[int], None]
) -> dict[int, pymupdf.mupdf.PdfObj]:
    """The entries of a number tree (a structure tree's `ParentTree`) by key, read once. Every
    node and every entry is charged to `spend(steps)` before it is read, and `spend` raises where
    the caller has no more to give, so a tree of 800,000 entries costs 800,000 steps, not one
    lookup each. A node is read once (a tree is a graph in a hostile file: a `/Kids` that lists
    an ancestor, or one node many times); a node deeper than `MAX_NUMBER_TREE_DEPTH` is not read.
    A key is the first entry's; one that is no integer, or has no value, is not an entry. The
    `/Limits` are not trusted: every entry is read, so a missing key is a dict miss."""
    out: dict[int, pymupdf.mupdf.PdfObj] = {}
    seen: set[int] = set()
    stack = [(root, 0)]
    while stack:
        node, depth = stack.pop()
        spend(1)
        number = int(mupdf.pdf_to_num(node))
        if number:
            if number in seen:
                continue
            seen.add(number)
        nums = mupdf.pdf_dict_gets(node, "Nums")
        if mupdf.pdf_is_array(nums):
            count = mupdf.pdf_array_len(nums)
            spend(count // 2 + 1)
            for i in range(0, count - 1, 2):
                key = mupdf.pdf_array_get(nums, i)
                if mupdf.pdf_is_int(key):
                    out.setdefault(int(mupdf.pdf_to_int(key)), mupdf.pdf_array_get(nums, i + 1))
        kids = mupdf.pdf_dict_gets(node, "Kids")
        if mupdf.pdf_is_array(kids) and depth < MAX_NUMBER_TREE_DEPTH:
            count = mupdf.pdf_array_len(kids)
            spend(count)
            for i in range(count - 1, -1, -1):
                kid = mupdf.pdf_array_get(kids, i)
                if mupdf.pdf_is_dict(kid):
                    stack.append((kid, depth + 1))
    return out

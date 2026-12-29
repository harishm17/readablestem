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
  every object number as it was and the same objects (`WRITE`: object streams where the file
  allows them, unfiltered streams deflated, the `/ID` set and not made new), so what the file
  holds is the same, but for two cases: an object MuPDF cannot parse, in a file cut off or
  damaged, is written as null, as MuPDF reads it; and where the write makes MuPDF repair the
  file, the repair can drop the content stream of a page, so a page of the moved file can be
  empty where a fresh open of the file read its text. Such bytes carry `REPAIRED_KEY`, and the
  notice of `pipeline.source_facts.repair_notices` fires (`file_cut_off` where the file's last
  pages are the empty ones, else `file_repaired`). The bytes are about the size of the file's,
  and the same file gives the same bytes. The bytes are at most `moved_cap` of the file's size
  and the caller's limit: over it, `MovedTooLarge`.
- Our own reader (`pipeline.pdf_pages.stated`) reads the tree from `PRIVATE_KEY`, with object reads
  only, bounded by its own counts. `Document.select` keeps only five catalog keys and drops the
  private one, so a cut carries it (`web.pdf_probe._catalog_keys`, `web.tagged_cut`).
- No marker in a file is trusted. A file can carry any key, and MuPDF repairs a damaged one on
  the first page it runs by reading the last catalog again, so a file that says it was moved
  could put its tree back. Trust comes from the server, never from the bytes. `for_pages` passes
  bytes through only where `move` made them in this process (the identity of the bytes object,
  kept for the last few) or where the server vouches for them: an upload's moved bytes are
  stored with their digest (`web.db.Blob.moved_sha256`), and `vouch` makes `Moved` of the stored
  bytes only where the digest is the record's. A child process is told so by its parent
  (`childenv.MOVED_ENV`, set for a `Moved`) and `trust`s the bytes it reads from stdin. Every other
  bytes, stored before the record existed or uploaded or read from disk, whatever keys they
  carry, are moved, and moving bytes that were moved already keeps the tree where it is (the
  private key stays, and is replaced only where the file has a `/StructTreeRoot` again).
  `REPAIRED_KEY` keeps the one fact the first write loses: that MuPDF had to repair the file
  (`pipeline.source_facts.repair_notices` says so). A file can carry it too, and then says only
  that it was repaired: a notice, nothing MuPDF runs.
"""

from __future__ import annotations

import hashlib
import hmac
import logging
import os
import re
from collections.abc import Callable

import pymupdf

from readablestem.core import content_budget
from readablestem.core.childenv import MOVED_ENV

log = logging.getLogger(__name__)

PRIVATE_KEY = "RSStructTreeRoot"
REPAIRED_KEY = "RSRepaired"
# Every write: the same objects under the same numbers (no garbage collection), written the way a
# producer writes a PDF (object streams, unfiltered streams deflated), so a file does not grow by
# what its own object streams saved. `no_new_id`: the `/ID` is set (`_write`), never made new by
# MuPDF, so the same file gives the same bytes.
# A file with an object that is not where its table says (a real book had one) cannot be written
# with object streams: MuPDF stops at the object. It is written without them (`UNPACKED`).
WRITE = {"garbage": 0, "deflate": True, "use_objstms": 1, "no_new_id": True}
UNPACKED = {**WRITE, "use_objstms": 0}

mupdf = pymupdf.mupdf


class NotMoved(Exception):
    """The bytes could not be made into a file MuPDF may run (it cannot be opened or written).
    `repaired` is whether MuPDF had to repair the file to read it: it is damaged, not merely
    unreadable."""

    repaired = False


class MovedTooLarge(NotMoved):
    """The moved bytes are over `moved_cap`: the file holds more than a file of its size should."""


class OutOfMemory(NotMoved):
    """An allocation failed while the file was opened, checked, edited or written (the address
    space a child has is used up). The file is too much to move: it is never tried again without
    object streams, which holds the same objects, and it is refused as too large."""


def out_of_memory(exc: BaseException) -> bool:
    """Whether `exc` is the address-space cap ending an allocation (`MemoryError`, MuPDF's own
    report of one, or MuPDF's report that a callback of ours raised one: a write that hands its
    bytes to Python says `Director error: <class 'MemoryError'>`). Only the kind is read: the
    text of a MuPDF error quotes the PDF."""
    text = str(exc).lower()
    return (
        isinstance(exc, MemoryError)
        or "alloc" in text
        or "out of memory" in text
        or "memoryerror" in text
    )


class Encrypted(NotMoved):
    """The file needs a password: no page of it runs, and no bytes are given for it."""


class NoPages(NotMoved):
    """The file has no pages once MuPDF has opened it, loaded its object streams (the object
    check) and counted its pages (`repaired`: after a repair, so it is damaged rather than
    empty). A file whose pages MuPDF finds only once it is written is refused too, which is the
    safe direction: it is never given on as it was. There are no bytes to give for it."""

    def __init__(self, repaired: bool) -> None:
        super().__init__("no_pages")
        self.repaired = repaired


# What a moved file may be: `MAX_GROWTH` times the bytes it came from, but at least `MIN_ROOM`
# (a few kilobytes of file and its cross-reference table are some tens), and no more than the
# upload limit the caller gives. Written with object streams and deflate a file does not grow:
# real books come out smaller, a hostile file of many tiny objects is what grows.
MAX_GROWTH = 4
MIN_ROOM = 1_000_000


def moved_cap(size: int, limit: int | None = None) -> int:
    """The most bytes `move` may give for `size` bytes, given the caller's `limit`."""
    cap = max(MAX_GROWTH * size, MIN_ROOM)
    return cap if limit is None else min(cap, max(limit, size))


def _catalog(doc: pymupdf.Document) -> pymupdf.mupdf.PdfObj:
    trailer = mupdf.pdf_trailer(pymupdf._as_pdf_document(doc))
    return mupdf.pdf_dict_get(trailer, mupdf.PDF_ENUM_NAME_Root)


def has_tree(doc: pymupdf.Document) -> bool:
    """Whether the catalog of `doc` has a `/StructTreeRoot` (MuPDF would walk it)."""
    return bool(mupdf.pdf_dict_get(_catalog(doc), mupdf.PDF_ENUM_NAME_StructTreeRoot).m_internal)


def marked(doc: pymupdf.Document) -> bool:
    """Whether the catalog says the file is tagged (`/MarkInfo /Marked true`). Never raises."""
    try:
        kind, value = doc.xref_get_key(doc.pdf_catalog(), "MarkInfo/Marked")
    except Exception:
        return False
    return str(kind) == "bool" and str(value).strip() == "true"


def private_root(doc: pymupdf.Document) -> pymupdf.mupdf.PdfObj:
    """The structure tree's root as `move` left it, or a null object."""
    return mupdf.pdf_dict_gets(_catalog(doc), PRIVATE_KEY)


def _open(data: bytes) -> pymupdf.Document:
    try:
        doc = pymupdf.open(stream=data, filetype="pdf")
    except Exception as exc:
        raise (OutOfMemory if out_of_memory(exc) else NotMoved) from exc
    if not doc.is_pdf:
        doc.close()
        raise NotMoved
    return doc


_ID = re.compile(r"\[\s*<([0-9A-Fa-f]{32})>\s*<[0-9A-Fa-f]*>\s*\]")


class _CannotWrite(NotMoved):
    """MuPDF cannot write the file the way `options` say (packed: an object the table has no
    place for): the move starts again, from the original bytes, with the next way. `repaired`
    is what MuPDF says of the file once the write was tried (`doc.is_repaired`): a write loads
    every object, and the repair an object it cannot find makes is made there."""


def _write(doc: pymupdf.Document, ident: str, cap: int, options: dict) -> bytes:
    """The bytes of `doc` (at most `cap`), written as `options` say, with the trailer's `/ID` set
    before the write. Its first half is the file's own (where it has one of the usual 16 bytes),
    its second `ident`, a digest of the bytes the move began with. MuPDF makes the second half
    new at each write unless `WRITE` tells it not to, and a patch of the written bytes cannot
    find an ID that sits in a cross-reference stream."""
    try:
        first = ident
        kind, value = doc.xref_get_key(-1, "ID")
        found = _ID.fullmatch(value.strip()) if kind == "array" else None
        if found:
            first = found.group(1).upper()
        doc.xref_set_key(-1, "ID", f"[<{first}> <{ident}>]")
        out = bytes(doc.tobytes(**options))
    except Exception as exc:
        if out_of_memory(exc):
            raise OutOfMemory from exc
        err = _CannotWrite()
        err.repaired = bool(doc.is_repaired)
        raise err from exc
    if len(out) > cap:
        raise MovedTooLarge
    return out


def _edit(doc: pymupdf.Document, *, keep_tree: bool, repaired: bool) -> None:
    """Move (or, without `keep_tree`, drop) the catalog's tree. Where there is none, a tree
    already under the private key stays (the file was moved before)."""
    catalog = _catalog(doc)
    if not mupdf.pdf_is_dict(catalog):
        raise NotMoved
    tree = mupdf.pdf_dict_get(catalog, mupdf.PDF_ENUM_NAME_StructTreeRoot)
    if tree.m_internal:
        mupdf.pdf_dict_dels(catalog, PRIVATE_KEY)
        if keep_tree:
            mupdf.pdf_dict_puts(catalog, PRIVATE_KEY, tree)
        mupdf.pdf_dict_del(catalog, mupdf.PDF_ENUM_NAME_StructTreeRoot)
    elif not keep_tree:
        mupdf.pdf_dict_dels(catalog, PRIVATE_KEY)
    if repaired:
        mupdf.pdf_dict_puts(catalog, REPAIRED_KEY, mupdf.PdfObj(mupdf.PDF_TRUE))


def move(data: bytes, *, limit: int | None = None) -> bytes:
    """`data` as bytes MuPDF may run (see the module text). Raises `Encrypted` where the file
    needs a password, `NoPages` where it has no page once its object streams are loaded and its
    pages counted, `NotMoved` where it cannot be opened or written, `MovedTooLarge` where the
    bytes written are over `moved_cap` (with the caller's `limit`), `OutOfMemory` where an
    allocation failed anywhere in the move (never tried again unpacked), and
    `content_budget.ContentTooLarge` where its objects inflate past the budget (writing the
    file would expand them: `check_objects` runs first, as the upload does before it calls
    this). Never the bytes it was given: a file's pages and tree are decided on what MuPDF has
    once it has loaded the object streams and made any repair that counting the pages makes,
    which a file can arrange to differ from what a fresh open shows (a file whose pages appear
    only after a write is refused as `NoPages`). Written packed (`WRITE`) and, where MuPDF cannot
    write the file so, again from the original bytes without object streams (`UNPACKED`).
    Deterministic: the same bytes give the same bytes."""
    ident = hashlib.sha256(data).hexdigest()[:32].upper()
    cap = moved_cap(len(data), limit)
    try:
        return _move(data, ident, cap, WRITE)
    except _CannotWrite as packed:  # an object the table has no place for: no object streams
        try:
            return _move(data, ident, cap, UNPACKED)
        except _CannotWrite as unpacked:
            raise _not_moved(packed.repaired or unpacked.repaired) from None


def _move(data: bytes, ident: str, cap: int, options: dict) -> bytes:
    """One attempt of `move`, from the original bytes, writing as `options` say."""
    doc = _open(data)
    try:
        if doc.needs_pass:  # no page of it runs without the password
            raise Encrypted
        try:
            content_budget.check_objects(doc)
        except content_budget.ContentTooLarge:
            raise
        except Exception as exc:  # a cross-reference table MuPDF cannot read
            raise (OutOfMemory if out_of_memory(exc) else NotMoved) from None
        # The usual file is edited and written once. A file MuPDF repairs while it is written (an
        # object it cannot find: the repair finds the catalog again from the trailer and drops
        # what was edited in memory) is written first, so the repair is made before the edit.
        # Counting the pages is what makes MuPDF repair a lost page tree, so the repair is
        # known before the file is judged to have none.
        before = _repaired(doc)
        if _page_count(doc) == 0:  # no page to run (and MuPDF writes none)
            raise NoPages(before)
        moved, shape = _edited_and_written(doc, ident, cap, options, True, before)
        if _repaired(doc) == before and _clean(moved, shape):
            return _made(moved)
        doc.close()
        doc = _open(data)
        first, _ = _write_blanking(doc, ident, cap, options)  # loads every object: any repair
        repaired = _repaired(doc)  # is made here, and is judged once the write was tried
    finally:
        doc.close()
    for keep_tree in (True, False):
        doc = _open(first)
        try:
            moved, shape = _edited_and_written(doc, ident, cap, options, keep_tree, repaired)
        finally:
            doc.close()
        if _clean(moved, shape):
            return _made(moved)
        log.warning("structure_move: the tree could not be moved: it is dropped")
    raise _not_moved(repaired)


def _not_moved(repaired: bool) -> NotMoved:
    err = NotMoved()
    err.repaired = repaired
    return err


def _edited_and_written(
    doc: pymupdf.Document, ident: str, cap: int, options: dict, keep_tree: bool, repaired: bool
) -> tuple[bytes, list[tuple[int, str]] | None]:
    """`doc` with its tree moved (`_edit`), the pages it was written from (`_shape`) and the bytes
    written. A file cut off in the middle of an object (a download that stopped) lists objects
    MuPDF cannot parse and so cannot write: each is blanked (`_blank_unreadable`), as MuPDF reads
    it when it runs a page, and the file is written again; the pages are read after that."""
    _edit(doc, keep_tree=keep_tree, repaired=repaired)
    shape = _shape(doc, missing_ok=repaired)
    out, blanked = _write_blanking(doc, ident, cap, options)
    return out, _shape(doc, missing_ok=repaired) if blanked else shape


def _write_blanking(
    doc: pymupdf.Document, ident: str, cap: int, options: dict
) -> tuple[bytes, bool]:
    """The bytes of `doc` (`_write`) and whether objects had to be blanked to write it. Every
    write of the move goes through here: an object MuPDF cannot parse is blanked
    (`_blank_unreadable`) and the file is written again. Raises `_CannotWrite` where there is
    none to blank, or the write still fails."""
    try:
        return _write(doc, ident, cap, options), False
    except _CannotWrite:
        if not _blank_unreadable(doc):
            raise
    return _write(doc, ident, cap, options), True


def _blank_unreadable(doc: pymupdf.Document) -> bool:
    """Replace each object of `doc` that MuPDF cannot parse (the end of a cut-off file, a
    malformed object) with null, and say whether there was one. MuPDF reads such an object as
    null wherever a page uses it, so the blanking changes no page; the objects it can parse are
    not touched. (The write after it can still make MuPDF repair a file it could not read, and a
    repair drops the content stream of a page it cannot place: the module text says what the
    bytes then carry.) The same file blanks the same objects."""
    mu = pymupdf.mupdf
    pdf = pymupdf._as_pdf_document(doc)
    blanked = False
    for xref in range(1, mu.pdf_xref_len(pdf)):
        # Only the entries in use (as `content_budget.measure_objects` reads them): a file whose
        # repair numbers one object in the millions has millions of free entries to skip.
        entry = mu.ll_pdf_get_xref_entry_no_null(pdf.m_internal, xref)
        if entry.type not in (ord("n"), "n", ord("o"), "o"):
            continue
        try:
            doc.xref_object(xref, compressed=True)
        except Exception as exc:
            if out_of_memory(exc):
                raise OutOfMemory from exc
            doc.update_object(xref, "null")
            blanked = True
    return blanked


def _page_count(doc: pymupdf.Document) -> int:
    try:
        return int(doc.page_count)
    except Exception as exc:
        if out_of_memory(exc):
            raise OutOfMemory from exc
        return -1  # damaged: `_repaired` and the write say what is left of it


def _shape(doc: pymupdf.Document, *, missing_ok: bool = False) -> list[tuple[int, str]] | None:
    """What a page is made of, from the page objects alone (nothing is run): each page's object
    number and its `/Contents` entry. The writes keep every object number, so a written file
    has the same. None where the pages cannot be read: nothing is then known of them, and no
    written file is said to have kept them (`_clean`). With `missing_ok` (a file MuPDF repaired:
    one cut off lists pages whose objects it lacks) such a page is listed as missing, not
    unreadable."""
    try:
        return [_page_shape(doc, number, missing_ok) for number in range(doc.page_count)]
    except Exception as exc:
        if out_of_memory(exc):
            raise OutOfMemory from exc
        return None


def _page_shape(doc: pymupdf.Document, number: int, missing_ok: bool) -> tuple[int, str]:
    """One page's object number and `/Contents`. A page the file lists whose object it does not
    have (a file cut off before it) is `(-1, "")`: the page is there and empty, as MuPDF reads
    it, and a written file must say the same of it."""
    try:
        xref = doc.page_xref(number)
        return xref, doc.xref_get_key(xref, "Contents")[1]
    except Exception as exc:
        if out_of_memory(exc):
            raise OutOfMemory from exc
        if missing_ok:
            return -1, ""
        raise


def _clean(moved: bytes, shape: list[tuple[int, str]] | None) -> bool:
    """Whether `moved` opens without a repair, has no `/StructTreeRoot` in its catalog and keeps
    the pages it was written from, each with its contents (`shape`). A `shape` that could not be
    read, or one of the written file that cannot, is not clean: two unreadable page lists are not
    the same pages."""
    check = _open(moved)
    try:
        if shape is None or has_tree(check) or check.is_repaired:
            return False
        return _shape(check, missing_ok=True) == shape
    finally:
        check.close()


def _repaired(doc: pymupdf.Document) -> bool:
    """Whether MuPDF had to repair the file when it loaded it (counting the pages is what repairs
    a lost page tree)."""
    try:
        doc.page_count  # noqa: B018
    except Exception as exc:
        if out_of_memory(exc):
            raise OutOfMemory from exc
        return bool(doc.is_repaired)
    return bool(doc.is_repaired)


def repaired(doc: pymupdf.Document) -> bool:
    """Whether `doc` is a file `move` wrote from one MuPDF had to repair, or one MuPDF repaired
    when it opened it."""
    return bool(mupdf.pdf_dict_gets(_catalog(doc), REPAIRED_KEY).m_internal) or _repaired(doc)


_KEPT: list[tuple[bytes, bytes]] = []  # the last few (bytes, bytes MuPDF may run)

# A parent that gives a child bytes it vouches for (`Moved`) sets `childenv.MOVED_ENV`, and the
# child `trust`s the bytes it reads from stdin: said by the parent, never by anything in the bytes.


class Moved(bytes):
    """Bytes the server vouches `move` wrote: made by `vouch` and nowhere else. A bytes object
    from a file, an upload, a stored row without its record or a child's output is never one."""


def digest(moved: bytes) -> str:
    """What the server records of the bytes `move` wrote for an upload."""
    return hashlib.sha256(moved).hexdigest()


def vouch(stored: bytes, recorded: str | None) -> bytes:
    """`stored` as `Moved` where `recorded` (what was kept of the bytes `move` wrote, with the
    job) is their digest; else `stored` as it is, and a pass over it moves it."""
    if recorded and hmac.compare_digest(digest(stored), recorded):
        return Moved(stored)
    return stored


def trust(data: bytes) -> None:
    """In a child that was told (`told_moved`) its stdin bytes are moved: `for_pages` passes
    this very bytes object through."""
    _KEPT.append((data, data))
    del _KEPT[:-8]


def told_moved() -> bool:
    """Whether the parent of this process vouched for the bytes it is given."""
    return os.environ.get(MOVED_ENV) == "1"


def _made(moved: bytes) -> bytes:
    """`moved`, noted as written by `move` in this process (the one thing `for_pages` trusts)."""
    trust(moved)
    return moved


def for_pages(data: bytes) -> bytes:
    """`data` where MuPDF may run its pages: itself where `move` wrote it in this process (the
    same bytes object) or the server vouches for it (`Moved`), else `move(data)`, whatever the
    bytes say of themselves. The last few answers are kept by the identity of the bytes, so a
    file that must be moved is moved once however many passes ask. Raises `NotMoved`."""
    if isinstance(data, Moved):
        return data
    for held, made in _KEPT:
        if held is data:
            return made
    made = move(data)
    _KEPT.append((data, made))
    del _KEPT[:-8]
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

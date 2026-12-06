"""Cutting a tagged PDF's structure tree down to the pages a part keeps (`pdf_probe.extract`).

`Document.select` keeps the whole book's structure tree in the part: every element still points
at its page, so the pages it was meant to drop stay alive and the part is as large as the book
(and as slow to save). It can also leave a kept page's `/ParentTree` entry without its elements,
so the part says it is tagged and nothing resolves. A part must be a correct small tagged PDF of
its own pages, or carry no tree.

`prune(doc, pages)` runs before `select`, on the whole file:

- the elements that hold content on a kept page are the ones the `/ParentTree` gives the kept
  pages' content streams (their `/StructParents`, the `/StructParent` of the pictures and
  annotations they show, the `/StructParents` of the forms they draw); the elements to keep are
  those and their ancestors, found by the `/P` links;
- each kept element's `/K` is rewritten to the kids that are kept elements or content on a kept
  page; its `/Pg` is dropped where it names a page the part does not hold;
- the `/ParentTree` is rebuilt as one flat number tree of the kept keys, every entry naming kept
  elements only; `/RoleMap` and `/ClassMap` stay; the `/IDTree` and an element's `/Ref` (they
  point at elements anywhere) go;
- the tree is taken off the catalog while `select` runs (it would work on the whole tree) and put
  back after it (`TreeCut.attach`), where it is checked: every kept page that resolved in the
  source resolves in the part. A tree that cannot be cut (work bounds, a broken `/P` chain) or
  does not resolve is dropped, and the part does not say it is tagged.

Every walk is bounded in work and depth (uploads are hostile files)."""

from __future__ import annotations

import contextlib
import logging
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    import pymupdf

log = logging.getLogger(__name__)

MAX_DEPTH = 64  # of the tree, of a chain of `/P` links, of nested forms
MAX_STEPS = 6_000_000  # elements, kids and keys looked at in one cut
MAX_KEYS = 400_000  # `/ParentTree` keys the kept pages hold


class _TooMuch(Exception):
    """A tree this module will not cut: more work than a part may take, or one that does not
    hang together (a `/P` chain that does not reach the root)."""


@dataclass(slots=True)
class TreeCut:
    """A pruned tree taken off the catalog until `select` is done: its root's object number, and
    the number of kept pages whose content stream resolved in the source."""

    root: int
    resolved: int

    def attach(self, doc: pymupdf.Document) -> bool:
        """Put the tree back on the (selected) document. True if it resolves for the pages it
        resolved for in the source; else it is left off and the part is not tagged."""
        catalog = doc.pdf_catalog()
        try:
            doc.xref_set_key(catalog, "StructTreeRoot", f"{self.root} 0 R")
            if self.resolved > 0 and _resolved_pages(doc) == self.resolved:
                return True
        except Exception as exc:
            log.warning("tagged_cut: the cut tree could not be put back: %s", type(exc).__name__)
        with contextlib.suppress(Exception):
            doc.xref_set_key(catalog, "StructTreeRoot", "null")
        return False


def prune(doc: pymupdf.Document, pages: list[int]) -> TreeCut | None:
    """Prune the structure tree of `doc` to the 0-based `pages` and take it off the catalog.
    None when the file has no tree, or it cannot be cut (then it is off the catalog too)."""
    import pymupdf

    catalog = doc.pdf_catalog()
    kind, value = doc.xref_get_key(catalog, "StructTreeRoot")
    if kind != "xref":
        return None
    root_number = int(value.split()[0])
    mupdf = pymupdf.mupdf
    pdf = pymupdf._as_pdf_document(doc)
    root = mupdf.pdf_dict_get(
        mupdf.pdf_dict_get(mupdf.pdf_trailer(pdf), mupdf.PDF_ENUM_NAME_Root),
        mupdf.PDF_ENUM_NAME_StructTreeRoot,
    )
    doc.xref_set_key(catalog, "StructTreeRoot", "null")  # off, whatever happens below
    try:
        if not mupdf.pdf_is_dict(root):
            return None
        cutter = _Cutter(mupdf, pdf, root, doc, pages)
        resolved = cutter.run()
    except Exception as exc:
        log.warning("tagged_cut: the structure tree was dropped: %s", type(exc).__name__)
        return None
    return TreeCut(root_number, resolved) if resolved else None


def _resolved_pages(doc: pymupdf.Document) -> int:
    """How many pages of `doc` have a `/StructParents` that the tree gives elements for."""
    import pymupdf

    mupdf = pymupdf.mupdf
    pdf = pymupdf._as_pdf_document(doc)
    root = mupdf.pdf_dict_get(
        mupdf.pdf_dict_get(mupdf.pdf_trailer(pdf), mupdf.PDF_ENUM_NAME_Root),
        mupdf.PDF_ENUM_NAME_StructTreeRoot,
    )
    tree = mupdf.pdf_dict_gets(root, "ParentTree")
    count = 0
    for number in range(doc.page_count):
        page = mupdf.pdf_lookup_page_obj(pdf, number)
        key = mupdf.pdf_dict_gets(page, "StructParents")
        if not mupdf.pdf_is_int(key):
            continue
        value = mupdf.pdf_lookup_number(tree, int(mupdf.pdf_to_int(key)))
        if value is not None and value.m_internal and _holds_element(mupdf, value):
            count += 1
    return count


def _holds_element(mupdf: Any, value: Any) -> bool:
    if mupdf.pdf_is_array(value):
        return any(
            mupdf.pdf_is_dict(mupdf.pdf_array_get(value, i))
            for i in range(mupdf.pdf_array_len(value))
        )
    return bool(mupdf.pdf_is_dict(value))


class _Cutter:
    def __init__(
        self, mupdf: Any, pdf: Any, root: Any, doc: pymupdf.Document, pages: list[int]
    ) -> None:
        self.m = mupdf
        self.pdf = pdf
        self.root = root
        self.doc = doc
        self.steps = 0
        self.kept_pages = {int(mupdf.pdf_to_num(mupdf.pdf_lookup_page_obj(pdf, p))) for p in pages}
        self.page_objects = [mupdf.pdf_lookup_page_obj(pdf, p) for p in pages]
        self.live: dict[int, Any] = {}  # element number -> element, for the elements to keep
        self.pg_cache: dict[int, int] = {}
        self.old_tree = mupdf.pdf_dict_gets(root, "ParentTree")
        self.annots: set[int] = set()  # the annotations on the kept pages

    # -- bounds
    def _step(self, n: int = 1) -> None:
        self.steps += n
        if self.steps > MAX_STEPS:
            raise _TooMuch

    def _same(self, a: Any, b: Any) -> bool:
        m = self.m
        number = int(m.pdf_to_num(a))
        if number or int(m.pdf_to_num(b)):
            return number == int(m.pdf_to_num(b))
        return bool(m.pdf_objcmp(a, b) == 0)

    def _ref(self, obj: Any) -> Any:
        """The object as an entry of an array: a reference where it has a number."""
        number = int(self.m.pdf_to_num(obj))
        return self.m.pdf_new_indirect(self.pdf, number, 0) if number else obj

    # -- keys of the kept pages' content
    def _keys(self) -> list[int]:
        m = self.m
        keys: set[int] = set()
        seen: set[int] = set()
        stack: list[tuple[Any, int]] = []

        def add(obj: Any, name: str) -> None:
            value = m.pdf_dict_gets(obj, name)
            if m.pdf_is_int(value):
                keys.add(int(m.pdf_to_int(value)))

        for page in self.page_objects:
            add(page, "StructParents")
            annots = m.pdf_dict_get(page, m.PDF_ENUM_NAME_Annots)
            if m.pdf_is_array(annots):
                for i in range(m.pdf_array_len(annots)):
                    self._step()
                    annot = m.pdf_array_get(annots, i)
                    if m.pdf_is_dict(annot):
                        add(annot, "StructParent")
            resources = m.pdf_dict_get_inheritable(page, m.PDF_ENUM_NAME_Resources)
            stack.append((resources, 0))
        while stack:
            resources, depth = stack.pop()
            table = m.pdf_dict_gets(resources, "XObject") if m.pdf_is_dict(resources) else None
            if table is None or not m.pdf_is_dict(table):
                continue
            for i in range(m.pdf_dict_len(table)):
                self._step()
                xobject = m.pdf_dict_get_val(table, i)
                number = int(m.pdf_to_num(xobject))
                if number and number in seen:
                    continue
                seen.add(number)
                subtype = m.pdf_to_name(m.pdf_dict_get(xobject, m.PDF_ENUM_NAME_Subtype))
                if subtype == "Image":
                    add(xobject, "StructParent")
                elif subtype == "Form":
                    add(xobject, "StructParents")
                    if depth < MAX_DEPTH:
                        stack.append((m.pdf_dict_gets(xobject, "Resources"), depth + 1))
        if len(keys) > MAX_KEYS:
            raise _TooMuch
        return sorted(keys)

    def _value(self, key: int) -> Any:
        value = self.m.pdf_lookup_number(self.old_tree, key)
        return value if value is not None and value.m_internal else None

    # -- the elements to keep
    def _mark_live(self, element: Any) -> None:
        """`element` and its ancestors, by the `/P` links to the root."""
        m = self.m
        node = element
        for _ in range(MAX_DEPTH + 1):
            self._step()
            number = int(m.pdf_to_num(node))
            if not number:  # a direct element has no /P path to it: its parent keeps it
                return
            if number in self.live:
                return
            self.live[number] = node
            up = m.pdf_dict_get(node, m.PDF_ENUM_NAME_P)
            if not m.pdf_is_dict(up):
                raise _TooMuch
            if self._same(up, self.root):
                return
            node = up
        raise _TooMuch

    def _page_of(self, element: Any) -> int:
        """The number of the page `element` states its content is on: its own `/Pg`, else the
        nearest ancestor's; 0 for none."""
        m = self.m
        chain: list[int] = []
        node = element
        found = 0
        for _ in range(MAX_DEPTH + 1):
            self._step()
            number = int(m.pdf_to_num(node))
            if number in self.pg_cache:
                found = self.pg_cache[number]
                break
            page = m.pdf_dict_gets(node, "Pg")
            if m.pdf_is_dict(page):
                found = int(m.pdf_to_num(page))
                break
            if number:
                chain.append(number)
            up = m.pdf_dict_get(node, m.PDF_ENUM_NAME_P)
            if not m.pdf_is_dict(up) or self._same(up, self.root):
                break
            node = up
        for number in chain:
            self.pg_cache[number] = found
        return found

    def _content_kept(self, element: Any, kid: Any) -> bool:
        """Whether a `/K` entry that is not an element is content on a kept page."""
        m = self.m
        if m.pdf_is_int(kid):
            return self._page_of(element) in self.kept_pages
        if not m.pdf_is_dict(kid):
            return False
        page = m.pdf_dict_gets(kid, "Pg")
        number = int(m.pdf_to_num(page)) if m.pdf_is_dict(page) else self._page_of(element)
        if number not in self.kept_pages:
            return False
        target = m.pdf_dict_gets(kid, "Obj")
        if m.pdf_is_dict(target):  # an annotation counts when it is on a kept page
            subtype = m.pdf_to_name(m.pdf_dict_get(target, m.PDF_ENUM_NAME_Subtype))
            if subtype not in ("Image", "Form"):
                return int(m.pdf_to_num(target)) in self.annots
        return True

    def _is_element(self, kid: Any) -> bool:
        m = self.m
        return bool(m.pdf_is_dict(kid) and m.pdf_is_name(m.pdf_dict_get(kid, m.PDF_ENUM_NAME_S)))

    def _kids(self, element: Any, depth: int) -> list[Any]:
        """The kept entries of `element`'s `/K`, as they go into the new array."""
        m = self.m
        raw = m.pdf_dict_get(element, m.PDF_ENUM_NAME_K)
        if not (m.pdf_is_array(raw) or m.pdf_is_dict(raw) or m.pdf_is_int(raw)):
            return []
        entries = (
            [m.pdf_array_get(raw, i) for i in range(m.pdf_array_len(raw))]
            if m.pdf_is_array(raw)
            else [raw]
        )
        self._step(len(entries))
        kept: list[Any] = []
        for kid in entries:
            if self._is_element(kid):
                number = int(m.pdf_to_num(kid))
                if number:
                    if number in self.live:
                        kept.append(self._ref(kid))
                elif depth < MAX_DEPTH and self._rewrite(kid, depth + 1):
                    kept.append(kid)  # a direct element: kept where it holds something
            elif self._content_kept(element, kid):
                kept.append(self._ref(kid))
        return kept

    def _rewrite(self, element: Any, depth: int) -> bool:
        """Rewrite `element`'s `/K` to what is kept; False when nothing is."""
        m = self.m
        kids = self._kids(element, depth)
        page = m.pdf_dict_gets(element, "Pg")
        if m.pdf_is_dict(page) and int(m.pdf_to_num(page)) not in self.kept_pages:
            m.pdf_dict_dels(element, "Pg")
        m.pdf_dict_dels(element, "Ref")
        if not kids:
            return False
        array = m.pdf_new_array(self.pdf, len(kids))
        for kid in kids:
            m.pdf_array_push(array, kid)
        m.pdf_dict_put(element, m.PDF_ENUM_NAME_K, array)
        return True

    def run(self) -> int:
        """Prune; return how many kept pages resolve. Raises `_TooMuch`."""
        m = self.m
        self.annots = {
            int(m.pdf_to_num(a)) for page in self.page_objects for a in _annots_of(m, page)
        }
        keys = self._keys()
        values: dict[int, Any] = {}
        for key in keys:
            self._step()
            value = self._value(key)
            if value is None:
                continue
            values[key] = value
            entries = (
                [m.pdf_array_get(value, i) for i in range(m.pdf_array_len(value))]
                if m.pdf_is_array(value)
                else [value]
            )
            self._step(len(entries))
            for element in entries:
                if m.pdf_is_dict(element):
                    self._mark_live(element)
        resolved = sum(
            1
            for page in self.page_objects
            if (k := m.pdf_dict_gets(page, "StructParents")) is not None
            and m.pdf_is_int(k)
            and int(m.pdf_to_int(k)) in values
            and _holds_element(m, values[int(m.pdf_to_int(k))])
        )
        for element in list(self.live.values()):
            self._rewrite(element, 0)
        self._rewrite(self.root, 0)
        nums = m.pdf_new_array(self.pdf, 2 * len(values))
        for key in sorted(values):
            m.pdf_array_push(nums, m.pdf_new_int(key))
            m.pdf_array_push(nums, self._entry(values[key]))
        tree = m.pdf_new_dict(self.pdf, 1)
        m.pdf_dict_puts(tree, "Nums", nums)
        m.pdf_dict_puts(self.root, "ParentTree", m.pdf_add_object(self.pdf, tree))
        m.pdf_dict_dels(self.root, "IDTree")
        return resolved

    def _entry(self, value: Any) -> Any:
        """A `/ParentTree` value with only kept elements in it (null for the others)."""
        m = self.m
        if m.pdf_is_array(value):
            array = m.pdf_new_array(self.pdf, m.pdf_array_len(value))
            for i in range(m.pdf_array_len(value)):
                element = m.pdf_array_get(value, i)
                number = int(m.pdf_to_num(element)) if m.pdf_is_dict(element) else -1
                keep = number in self.live or (number == 0 and m.pdf_is_dict(element))
                m.pdf_array_push(array, self._ref(element) if keep else m.PdfObj(m.PDF_ENUM_NULL))
            return array
        return self._ref(value)


def _annots_of(m: Any, page: Any) -> list[Any]:
    annots = m.pdf_dict_get(page, m.PDF_ENUM_NAME_Annots)
    if not m.pdf_is_array(annots):
        return []
    return [
        a
        for a in (m.pdf_array_get(annots, i) for i in range(m.pdf_array_len(annots)))
        if m.pdf_is_dict(a)
    ]

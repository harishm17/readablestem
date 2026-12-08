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
- every kept element's page (its own `/Pg`, else the nearest ancestor's) is resolved before
  anything is written, so a change to one element cannot change what another inherits; then each
  kept element's `/K` is rewritten to the kids that are kept elements or content on a kept page
  (an empty array where no kid is kept, so a dropped element is not kept alive by the one that
  held it), and its `/Pg` is dropped where it names a page the part does not hold;
- the `/ParentTree` is rebuilt as one flat number tree of the kept keys, every entry naming kept
  elements only; `/RoleMap` and `/ClassMap` stay; the `/IDTree` and an element's `/Ref` (they
  point at elements anywhere) go;
- the tree is taken off the catalog while `select` runs (it would work on the whole tree; `select`
  keeps five catalog keys and drops the private one the file's tree was moved to,
  `structure_move.PRIVATE_KEY`) and put back after it (`TreeCut.attach`). `select` also drops the
  link annotations that point at pages the part does not hold, so `attach` first takes out the
  object references to annotations that are no longer on a page of the part, then checks the
  tree: every kept page that resolved in the source resolves in the part. A tree that cannot be
  cut (work bounds, a broken `/P` chain) or does not resolve is dropped, and the part does not
  say it is tagged.

The property of a pruned tree, that the tests and the proof check: every element of the part's
tree is a kept element; every kid of every element is a kept element or a content reference
(a marked-content number or an object reference) that, with the page it resolved to in the
book, is a page of the part; no `/Pg` names a page the part does not hold; and the pages a
content reference resolves to are the ones it resolved to in the book, mapped to the part's.

Every walk is bounded in work and depth (uploads are hostile files): each visits an element once
and counts against `MAX_STEPS`, the walk that takes out the references to the annotations
`select` deleted (`TreeCut.attach`) going on from the count the cut ended at, so a cut takes at
most `MAX_STEPS` in all."""

from __future__ import annotations

import contextlib
import logging
from collections.abc import Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from readablestem.core import structure_move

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
    steps: int = 0  # the work `prune` took, which `attach` goes on counting from

    def attach(self, doc: pymupdf.Document) -> bool:
        """Put the tree back on the (selected) document. True if it resolves for the pages it
        resolved for in the source; else it is left off and the part is not tagged."""
        catalog = doc.pdf_catalog()
        try:
            doc.xref_set_key(catalog, structure_move.PRIVATE_KEY, f"{self.root} 0 R")
            _drop_gone_annotations(doc, self.steps)
            if self.resolved > 0 and _resolved_pages(doc) == self.resolved:
                return True
        except Exception as exc:
            log.warning("tagged_cut: the cut tree could not be put back: %s", type(exc).__name__)
        with contextlib.suppress(Exception):
            doc.xref_set_key(catalog, structure_move.PRIVATE_KEY, "null")
        return False


def prune(doc: pymupdf.Document, pages: list[int]) -> TreeCut | None:
    """Prune the structure tree of `doc` to the 0-based `pages` and take it off the catalog.
    None when the file has no tree, or it cannot be cut (then it is off the catalog too)."""
    import pymupdf

    catalog = doc.pdf_catalog()
    kind, value = doc.xref_get_key(catalog, structure_move.PRIVATE_KEY)
    if kind == "null":
        return None
    mupdf = pymupdf.mupdf
    pdf = pymupdf._as_pdf_document(doc)
    root = structure_move.private_root(doc)
    doc.xref_set_key(catalog, structure_move.PRIVATE_KEY, "null")  # off, whatever happens below
    try:
        if kind != "xref" or not mupdf.pdf_is_dict(root):
            # A root written into the catalog has no object number to take it off by or to point
            # the elements' `/P` links at: they cannot lead to it. The whole tree is left out.
            log.warning("tagged_cut: the structure tree is not an object of its own: dropped")
            return None
        root_number = int(value.split()[0])
        cutter = _Cutter(mupdf, pdf, root, doc, pages)
        resolved = cutter.run()
    except Exception as exc:
        log.warning("tagged_cut: the structure tree was dropped: %s", type(exc).__name__)
        return None
    return TreeCut(root_number, resolved, cutter.steps) if resolved else None


def _drop_gone_annotations(doc: pymupdf.Document, steps: int) -> None:
    """Take out of the part's tree the object references (`OBJR`) to an annotation that is no
    longer on a page of the part: `Document.select` deletes the links to pages it dropped, and an
    element that still pointed at one would hold content that is not there. Each element is
    visited once, and the walk goes on counting from the `steps` the cut took (`MAX_STEPS` is
    the bound of the cut and of this walk together). An element's `/K` is written once, whatever
    number of its entries go."""
    import pymupdf

    m = pymupdf.mupdf
    pdf = pymupdf._as_pdf_document(doc)
    root = structure_move.private_root(doc)
    spent = [steps]

    def step(n: int) -> None:
        spent[0] += n
        if spent[0] > MAX_STEPS:
            raise _TooMuch

    on_pages = _annotations_of(
        m, [m.pdf_lookup_page_obj(pdf, number) for number in range(doc.page_count)], step
    )
    steps = spent[0]
    seen: set[int] = set()
    stack = [root]
    while stack:
        element = stack.pop()
        raw = m.pdf_dict_get(element, m.PDF_ENUM_NAME_K)
        if m.pdf_is_array(raw):
            count = m.pdf_array_len(raw)
            steps += count + 1
            if steps > MAX_STEPS:
                raise _TooMuch
            kept = []
            for i in range(count):
                kid = m.pdf_array_get(raw, i)
                if _gone(m, kid, on_pages):
                    continue
                kept.append(kid)
                if _is_element_object(m, kid):
                    _visit(m, kid, seen, stack)
            if len(kept) < count:
                put_array(m, pdf, element, m.PDF_ENUM_NAME_K, kept)
        elif _gone(m, raw, on_pages):
            m.pdf_dict_put(element, m.PDF_ENUM_NAME_K, m.pdf_new_array(pdf, 0))
        elif _is_element_object(m, raw):
            _visit(m, raw, seen, stack)


def array_of(m: Any, pdf: Any, items: list[Any]) -> Any:
    """A new array of `items`, each an object of the file kept as a reference to it. Where entries
    of a long array go, one array is made once: deleting them one at a time moves the rest each
    time, so it costs the length of the array for each."""
    array = m.pdf_new_array(pdf, len(items))
    for item in items:
        number = int(m.pdf_to_num(item))
        m.pdf_array_push(array, m.pdf_new_indirect(pdf, number, 0) if number else item)
    return array


def put_array(m: Any, pdf: Any, owner: Any, key: Any, items: list[Any]) -> None:
    """`owner[key]` becomes an array of `items` (`array_of`). Where the key's value is an object
    of its own (an `/Annots` or a `/K` that other dictionaries may share), that object is
    rewritten in place, so every holder of it reads the new array: a new array put only into
    `owner` would leave the others with the old one, whose entries the cut has deleted."""
    array = array_of(m, pdf, items)
    current = m.pdf_dict_get(owner, key)
    if m.pdf_is_indirect(current):
        m.pdf_update_object(pdf, int(m.pdf_to_num(current)), array)
    else:
        m.pdf_dict_put(owner, key, array)


def _visit(m: Any, element: Any, seen: set[int], stack: list[Any]) -> None:
    number = int(m.pdf_to_num(element))
    if number and number in seen:
        return
    seen.add(number)
    stack.append(element)


def _is_element_object(m: Any, kid: Any) -> bool:
    return bool(m.pdf_is_dict(kid) and m.pdf_is_name(m.pdf_dict_get(kid, m.PDF_ENUM_NAME_S)))


def _gone(m: Any, kid: Any, on_pages: set[int]) -> bool:
    """Whether `kid` is an object reference to an annotation that is not on a page of the part."""
    if not m.pdf_is_dict(kid) or m.pdf_to_name(m.pdf_dict_gets(kid, "Type")) != "OBJR":
        return False
    target = m.pdf_dict_gets(kid, "Obj")
    if not m.pdf_is_dict(target):
        return True
    subtype = m.pdf_to_name(m.pdf_dict_get(target, m.PDF_ENUM_NAME_Subtype))
    return subtype not in ("Image", "Form") and int(m.pdf_to_num(target)) not in on_pages


def _resolved_pages(doc: pymupdf.Document) -> int:
    """How many pages of `doc` have a `/StructParents` that the tree gives elements for."""
    import pymupdf

    mupdf = pymupdf.mupdf
    pdf = pymupdf._as_pdf_document(doc)
    root = structure_move.private_root(doc)
    tree = mupdf.pdf_dict_gets(root, "ParentTree")
    if not mupdf.pdf_is_dict(tree):
        return 0
    steps = [0]

    def step(n: int) -> None:
        steps[0] += n
        if steps[0] > MAX_STEPS:
            raise _TooMuch

    values = structure_move.read_number_tree(tree, step)
    count = 0
    for number in range(doc.page_count):
        page = mupdf.pdf_lookup_page_obj(pdf, number)
        key = mupdf.pdf_dict_gets(page, "StructParents")
        if not mupdf.pdf_is_int(key):
            continue
        value = values.get(int(mupdf.pdf_to_int(key)))
        if value is not None and _holds_element(mupdf, value):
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
        self.plans: list[tuple[Any, list[Any]]] = []  # per element to rewrite: the kids it keeps
        self.pg_cache: dict[int, int] = {}
        self.old_tree = mupdf.pdf_dict_gets(root, "ParentTree")
        self._values: dict[int, Any] | None = None  # the old `ParentTree`, read once (`_value`)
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
        """What the old `ParentTree` holds under `key`. The tree is read once, every entry
        charged to the cut's steps: a lookup for each key would walk a flat tree to its end for
        each key it has not."""
        if self._values is None:
            if not self.m.pdf_is_dict(self.old_tree):
                self._values = {}
            else:
                self._values = structure_move.read_number_tree(self.old_tree, self._step)
        return self._values.get(key)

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
        """The kept entries of `element`'s `/K`, as they go into the new array. Nothing is
        changed here: the page of every element is read from the tree as the file wrote it."""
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
                elif depth < MAX_DEPTH and self._plan(kid, depth + 1):
                    kept.append(kid)  # a direct element: kept where it holds something
            elif self._content_kept(element, kid):
                kept.append(self._ref(kid))
        return kept

    def _plan(self, element: Any, depth: int) -> list[Any]:
        """What `element`'s `/K` will hold (kept elements and content on kept pages)."""
        kids = self._kids(element, depth)
        self.plans.append((element, kids))
        return kids

    def _apply(self) -> None:
        """Write every plan: `/K` becomes the kept kids (an empty array where none is kept), a
        `/Pg` that names a page the part does not hold goes, and so does `/Ref`."""
        m = self.m
        for element, kids in self.plans:
            page = m.pdf_dict_gets(element, "Pg")
            if m.pdf_is_dict(page) and int(m.pdf_to_num(page)) not in self.kept_pages:
                m.pdf_dict_dels(element, "Pg")
            m.pdf_dict_dels(element, "Ref")
            array = m.pdf_new_array(self.pdf, len(kids))
            for kid in kids:
                m.pdf_array_push(array, kid)
            m.pdf_dict_put(element, m.PDF_ENUM_NAME_K, array)

    def run(self) -> int:
        """Prune; return how many kept pages resolve. Raises `_TooMuch`."""
        m = self.m
        self.annots = _annotations_of(m, self.page_objects, self._step)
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
            self._plan(element, 0)
        self._plan(self.root, 0)
        self._apply()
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


def _annotations_of(m: Any, pages: list[Any], step: Callable[[int], None]) -> set[int]:
    """The object numbers of the annotations on `pages`. `step(n)` is called with the length of
    each array before it is read (and raises where the work is over its bound); an `/Annots`
    that is an object of its own and is the array of several pages is read once."""
    found: set[int] = set()
    read: set[int] = set()
    for page in pages:
        annots = m.pdf_dict_get(page, m.PDF_ENUM_NAME_Annots)
        if not m.pdf_is_array(annots):
            continue
        number = int(m.pdf_to_num(annots))
        if number:
            if number in read:
                continue
            read.add(number)
        count = int(m.pdf_array_len(annots))
        step(count)
        for i in range(count):
            annot = m.pdf_array_get(annots, i)
            if m.pdf_is_dict(annot):
                found.add(int(m.pdf_to_num(annot)))
    return found

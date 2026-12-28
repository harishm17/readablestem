"""A converted document cut at its page breaks.

The student page is one HTML file. Two screens show a part of it beside the picture of one PDF
page: the public comparison (`routes.demo_compare`) and the review screen's page-by-page one
(`one_page`); the document's own page shows how it starts (`opening`). All cut the file as it was
written, between the children of its `<main>`, so what they show is what students get.

A page is turned again and again, so where the blocks of a file stand (`places`, numbers only) is
found once and kept beside the file (`web.drafts`); a page is then a few slices of it.
"""

from __future__ import annotations

import contextlib
import json
import math
import re
from collections.abc import Sequence
from dataclasses import dataclass
from html.parser import HTMLParser

VOID = frozenset({"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "wbr"})
PAGE_BREAK = re.compile(r"pagebreak-(\d+)")
# The document's own furniture between its pages: contents list, first notice, last section.
FURNITURE = frozenset({"toc", "checked-notice", "about"})
_TAG = re.compile(r"<[^>]*>")
_SKIP_LINK = re.compile(r'<a class="skip-link[^>]*>.*?</a>', re.S)
NOTHING_HERE = "<p>Nothing on this page of the PDF is in the student page.</p>"


@dataclass(frozen=True)
class Block:
    """One child of `<main>`: its HTML, and the first and last PDF page it stands on (from 1).
    Page 0: before the first page break."""

    html: str
    first: int
    last: int
    classes: frozenset[str]
    start: int  # where its HTML stands in the document

    @property
    def is_break(self) -> bool:
        return "pagebreak" in self.classes

    @property
    def is_furniture(self) -> bool:
        return bool(FURNITURE & self.classes)


class _Enough(Exception):
    """The blocks read so far hold the text asked for."""


class _Cutter(HTMLParser):
    """The blocks of a document; with `characters`, up to the one that brings its text to that."""

    def __init__(self, document: str, characters: float = math.inf) -> None:
        super().__init__(convert_charrefs=False)
        self.document = document
        self.lines = [0, *(found.end() for found in re.finditer("\n", document))]
        self.blocks: list[Block] = []
        self.start = 0  # where the inside of <main> starts
        self.depth = -1  # inside <main>: how many elements are open
        self.page = 0
        self.opened = (0, 0, frozenset[str]())  # the open child: its place, page and classes
        self.text_left = characters
        with contextlib.suppress(_Enough):
            self.feed(document)
            self.close()

    def _at(self) -> int:
        line, column = self.getpos()
        return self.lines[line - 1] + column

    def _after(self) -> int:
        return self._at() + len(self.get_starttag_text() or "")

    def _open(self, attrs: list[tuple[str, str | None]]) -> None:
        values = dict(attrs)
        if self.depth == 0:
            classes = frozenset((values.get("class") or "").split())
            self.opened = (self._at(), self.page, classes)
        if found := PAGE_BREAK.fullmatch(values.get("id") or ""):
            self.page = int(found[1])

    def _close(self, end: int) -> None:
        start, first, classes = self.opened
        block = Block(self.document[start:end], first, self.page, classes, start)
        self.blocks.append(block)
        if self.text_left < math.inf and not block.is_furniture:
            self.text_left -= len(_TAG.sub("", block.html))
            if self.text_left <= 0:
                raise _Enough

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag == "main":
            self.depth, self.start = 0, self._after()
        elif self.depth >= 0:
            self._open(attrs)
            if tag not in VOID:
                self.depth += 1
            elif self.depth == 0:
                self._close(self._after())

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if self.depth >= 0:
            self._open(attrs)
            if self.depth == 0:
                self._close(self._after())

    def handle_endtag(self, tag: str) -> None:
        if self.depth < 0 or tag in VOID:
            return
        self.depth -= 1  # </main> takes it to -1
        if self.depth == 0:
            self._close(self.document.index(">", self._at()) + 1)


def blocks(document: str) -> list[Block]:
    """The children of the document's `<main>`, in order."""
    return _Cutter(document).blocks


def page_marker(source_pages: Sequence[int], page: int) -> int:
    """The number in the marker of a document's 0-based `page`: a part of a longer file is
    numbered as the whole file is (`DocumentResult.source_pages`)."""
    return (source_pages[page] if page < len(source_pages) else page) + 1


def places(document: str, source_pages: Sequence[int], first: int | None) -> bytes:
    """Where each page of the PDF stands in `document`, in the bytes of its UTF-8, for `one_page`:
    its blocks, each with the first and last page it is shown on. Whole blocks, so a list that
    runs over a page break is on both pages. `first`: the 0-based page of the first element, for a
    document with content on one page only, which has no page breaks; None when it has none."""
    cut = _Cutter(document)
    begins = page_marker(source_pages, first) if first is not None else None
    begins = min((block.last for block in cut.blocks if block.last), default=begins)

    def shown(block: Block) -> tuple[int, int | None]:
        if block.is_break:
            return block.last, block.last
        if block.last:
            return block.first, block.last
        return (0, None) if begins is None else (begins, begins)  # before the first page break

    kept = [(b.start, b.start + len(b.html), *shown(b)) for b in cut.blocks if not b.is_furniture]
    byte, at, before = dict[int, int](), 0, 0
    for place in sorted({cut.start, *(end for block in kept for end in block[:2])}):
        at += len(document[before:place].encode("utf-8"))
        byte[place], before = at, place
    blocks = [(byte[start], byte[end], since, until) for start, end, since, until in kept]
    found = {"main": byte[cut.start], "blocks": blocks, "source_pages": list(source_pages)}
    return json.dumps(found).encode("ascii")


def one_page(document: bytes, found: bytes, page: int) -> bytes:
    """The student page with only what stands on the 0-based `page` of the PDF. `found`: the
    `places` of this very document."""
    where = json.loads(found)
    number = page_marker(where["source_pages"], page)
    body = b"\n".join(
        document[start:end]
        for start, end, since, until in where["blocks"]
        if since <= number and (until is None or number <= until)
    )
    head = document[: where["main"]].decode("utf-8")
    return _with_main(head, (body or NOTHING_HERE.encode()).decode("utf-8")).encode("utf-8")


def opening(document: str, characters: int) -> str:
    """The student page up to the block that brings its text to `characters`: enough for a small
    picture of how it starts, without the pictures of the pages after it."""
    cut = _Cutter(document, characters)
    return _with_main(document[: cut.start], "\n".join(block.html for block in cut.blocks))


def _with_main(head: str, body: str) -> str:
    return f"{_SKIP_LINK.sub('', head)}\n{body}\n</main>\n</body>\n</html>\n"

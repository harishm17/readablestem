"""A converted document cut at its page breaks.

The student page is one HTML file. Two screens show a part of it beside the picture of one PDF
page: the public comparison (`routes.demo_compare`) and the review screen's page-by-page one
(`one_page`); the document's own page shows how it starts (`opening`). All cut the file as it was
written, between the children of its `<main>`, so what they show is what students get.
"""

from __future__ import annotations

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


@dataclass(frozen=True)
class Block:
    """One child of `<main>`: its HTML, and the first and last PDF page it stands on (from 1).
    Page 0: before the first page break."""

    html: str
    first: int
    last: int
    classes: frozenset[str]

    @property
    def is_break(self) -> bool:
        return "pagebreak" in self.classes

    @property
    def is_furniture(self) -> bool:
        return bool(FURNITURE & self.classes)


class _Cutter(HTMLParser):
    def __init__(self, document: str) -> None:
        super().__init__(convert_charrefs=False)
        self.document = document
        self.lines = [0, *(found.end() for found in re.finditer("\n", document))]
        self.blocks: list[Block] = []
        self.start = 0  # where the inside of <main> starts
        self.depth = -1  # inside <main>: how many elements are open
        self.page = 0
        self.opened = (0, 0, frozenset[str]())  # the open child: its place, page and classes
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
        self.blocks.append(Block(self.document[start:end], first, self.page, classes))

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


def one_page(document: str, number: int, first: int) -> str:
    """The student page with only what stands on the page whose marker is `number`: whole blocks,
    so a list that runs over a page break is on both pages. `first`: the marker of the first page
    with anything on it, for a document with content on one page only, which has no page breaks."""
    cut = _Cutter(document)
    first_page = min((block.last for block in cut.blocks if block.last), default=first)

    def shown(block: Block) -> bool:
        if block.is_furniture:
            return False
        if block.is_break:
            return block.last == number
        if not block.last:  # before the first page break
            return number == first_page
        return block.first <= number <= block.last

    body = "\n".join(block.html for block in cut.blocks if shown(block))
    body = body or "<p>Nothing on this page of the PDF is in the student page.</p>"
    return _with_main(document, cut, body)


def opening(document: str, characters: int) -> str:
    """The student page up to the block that brings its text to `characters`: enough for a small
    picture of how it starts, without the pictures of the pages after it."""
    cut = _Cutter(document)
    shown: list[str] = []
    text = 0
    for block in cut.blocks:
        shown.append(block.html)
        if not block.is_furniture:
            text += len(_TAG.sub("", block.html))
        if text >= characters:
            break
    return _with_main(document, cut, "\n".join(shown))


def _with_main(document: str, cut: _Cutter, body: str) -> str:
    head = _SKIP_LINK.sub("", document[: cut.start])
    return f"{head}\n{body}\n</main>\n</body>\n</html>\n"

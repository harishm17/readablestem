"""What the student page says, page by page: the part of a replay record that holds words.

Counts of decisions cannot see a heading, a sentence or a minus sign that is gone. So the
replay (`eval.measure`, `eval burden`) also keeps, for each page of each upload, what Listen
says of it: the text with its headings, lists, tables and picture descriptions, and each
formula in spoken words, one line for each thing said (`pipeline.listening`). A formula is read
from the MathML on the page, which is what a screen reader reads; where the reading stored beside
it, which Listen plays, says something else, the line holds both. What the tool itself puts around
a document (the note before it, the contents list, the closing note) is left out, so a change of
that wording is no change of a document.

A file that may be in the repository (`corpus.Entry.may_commit`) is kept as its lines, and a
page that comes out different is printed as a diff. Of any other file only a hash and two
counts are kept: enough to say that a page changed, and nothing of what it says.
"""

from __future__ import annotations

import difflib
import hashlib
from collections.abc import Iterator, Mapping, Sequence
from typing import Any

from readablestem.core.types import DocumentResult
from readablestem.pipeline import listening

# The tool's own parts of a student page, by class (`pipeline.assemble`).
OWN_PARTS = ("checked-notice", "about", "toc")
# Lines of one upload's diff that are printed; the record's own diff in git has them all.
DIFF_LINES = 40


def said(html: str, stored: Mapping[str, str]) -> list[tuple[str, list[str]]]:
    """The pages of a student page, each with its label and one line for each thing said.
    `stored`: element id -> the reading of its formula that Listen plays."""
    built = listening.parse(html)
    main = next((node for node in _nodes(built.root) if node.tag == "main"), built.root)
    kept = [
        child
        for child in main.children
        if isinstance(child, str) or not any(child.has_class(name) for name in OWN_PARTS)
    ]
    part = listening.Node("main", children=kept)
    pages: list[tuple[str, list[str]]] = [("", [])]
    for item, played in zip(
        listening.said_of(built, part), listening.said_of(built, part, stored), strict=True
    ):
        if item.kind == "page-break":
            pages.append((item.text, []))
            continue
        other = "" if played.say == item.say else f" [Listen: {played.say}]"
        pages[-1][1].append(f"{item.kind}: {item.say}{other}")
    # A page break opens each page; words before the first one are a page of their own.
    return pages if pages[0][1] else pages[1:]


def _nodes(node: listening.Node) -> Iterator[listening.Node]:
    yield node
    for child in node.children:
        if isinstance(child, listening.Node):
            yield from _nodes(child)


def pages_of(result: DocumentResult, *, in_clear: bool) -> list[dict[str, Any]]:
    """The pages of a conversion as a record keeps them: `lines` for a file that may be in the
    repository (`in_clear`), else the hash of the lines and how many lines and words they are."""
    from readablestem.web.listen import stored_speeches

    return [
        {"page": label, "lines": lines}
        if in_clear
        else {
            "page": label,
            "sha256": hashlib.sha256("\n".join(lines).encode()).hexdigest(),
            "count": len(lines),
            "words": sum(len(line.split()) for line in lines),
        }
        for label, lines in said(result.html, stored_speeches(result))
    ]


def changed(now: Sequence[dict[str, Any]], before: Sequence[dict[str, Any]]) -> list[str]:
    """What differs between two readings of one upload, as lines to print: a diff of the words
    where both hold them, else the pages that differ with their counts."""
    if list(now) == list(before):
        return []
    if all("lines" in page for page in (*now, *before)):
        old, new = (
            [line for page in pages for line in (f"[{page['page']}]", *page["lines"])]
            for pages in (before, now)
        )
        diff = [
            line
            for line in difflib.unified_diff(old, new, n=0, lineterm="")
            if not line.startswith(("---", "+++", "@@"))
        ]
        more = len(diff) - DIFF_LINES
        return diff[:DIFF_LINES] + ([f"... and {more} more lines"] if more > 0 else [])
    if len(now) != len(before):
        return [f"{len(now)} pages, {len(before)} in the record"]
    return [
        f"{one['page']}: other words ({one.get('words')} now, {other.get('words')} in the record)"
        for one, other in zip(now, before, strict=True)
        if one != other
    ]

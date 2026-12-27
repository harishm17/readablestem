"""Transcriber's notes that only say something is in a box, as the student's page writes them.

A box says "these belong together". A heading, a sidebar or a bold label at the start of the box
says that too, so the note goes; before any other box it is one short sentence
(`BOX_NOTE`). A note that says more than that (what the box is for, its color, what is written in
it, which answer it is round) is kept as the reader wrote it. The stored note is never changed:
the reviewer reads all of it.
"""

from __future__ import annotations

import re
from collections import defaultdict
from collections.abc import Sequence

from readablestem.core.types import IMAGE_PAGE_ORIGINAL_REASON, Element, Kind, Note
from readablestem.pipeline.inline_text import STUDENT_NOTE_KINDS, hosts_notes

BOX_NOTE = "The next part is in a box."

_BOX = frozenset(
    {
        "box", "boxed", "boxes", "frame", "framed", "border", "bordered", "enclose", "enclosed",
        "encloses", "enclosing",
    }
)  # fmt: skip
# The parts of a page a box is said to hold: a note with none of them says which words or answer
# are in the box, and that is the student's to know.
_PART = frozenset(
    {
        "all", "below", "everything", "following", "heading", "headings", "next", "note", "page",
        "paragraph", "paragraphs", "part", "parts", "question", "questions", "section",
        "sections", "text", "whole",
    }
)  # fmt: skip
# The other words of a note that says nothing but where the box starts and ends.
_PLAIN = frozenset(
    {
        "a", "an", "and", "another", "apart", "are", "around", "at", "before", "by", "each",
        "end", "ends", "first", "five", "four", "from", "has", "have", "horizontal", "in",
        "inside", "is", "it", "its", "itself", "last", "of", "on", "one", "options", "or", "own",
        "rest", "rule", "second", "separate", "separately", "set", "six", "starting", "starts",
        "surrounds", "that", "the", "their", "them", "these", "this", "three", "through", "title",
        "to", "together", "two", "under", "until", "up", "with", "within",
    }
)  # fmt: skip
_FORWARD = re.compile(r"\b(?:next|following|below)\b", re.IGNORECASE)
_NAME = re.compile(r"“[^”]*”|\"[^\"]*\"|(?<=[\w,] )[A-Z]\w*")  # a title: quoted, or in capitals
# Where the box ends, by the name of what stands last in it.
_END = re.compile(r"\b(?:through|until|to)\b(?=\s+(?:the\s+)?[“\"A-Z])")
_WORD = re.compile(r"[^\W_]+(?:['\u2019]s\b)?")


def _words(text: str) -> set[str]:
    return {re.sub(r"['\u2019]s$", "", word.lower()) for word in _WORD.findall(text)}


def _only_a_box(text: str, title: str) -> bool:
    """Does the note say that a part of the page (`title`: the heading it stands at, or "") is in
    a box, and nothing more?"""
    words = _words(_NAME.sub(" ", text))
    return bool(words & _BOX and words & _PART) and words <= _BOX | _PART | _PLAIN | _words(title)


def _named(element: Element) -> bool:
    """Does the block start with something that sets it apart without the box: a heading, a
    sidebar's own name, a bold label?"""
    label = any(run.kind == "strong" and run.start == 0 for run in element.runs)
    return element.kind is Kind.HEADING or element.role == "aside" or element.bold or label


def _printed_names(element: Element) -> set[str]:
    """The words of a heading or of a bold label at the start: what the student meets as a name.
    A word that only stands in a sentence names nothing."""
    text = element.text or ""
    if element.kind is Kind.HEADING or element.bold:
        return _words(text)
    label = [r.end for r in element.runs if r.kind == "strong" and r.start == 0]
    return _words(text[: max(label, default=0)])


def _written(
    note: Note, host: Element, after: Element | None, printed: set[str], page: set[str]
) -> Note | None:
    """`note` of `host` as the page writes it, or None; `after`: the block after the host,
    `printed`: the words of the names printed on the page (`_printed_names`), `page`: the words
    of its whole text."""
    heading = host.kind is Kind.HEADING
    title = (host.text or "") if heading else ""
    if note.kind not in STUDENT_NOTE_KINDS or not _only_a_box(note.text, title):
        return note
    within = hosts_notes(host)
    first = within and note.at == 0 and not note.apart
    if first or (heading and not _FORWARD.search(note.text)):
        boxed = host
    elif _FORWARD.search(note.text) and (not within or note.at >= len(host.text or "")):
        boxed = after
    else:
        return note  # in the middle of the words, or about the words before it
    if boxed is None:
        return note
    name, *last = (_words(" ".join(_NAME.findall(s))) for s in _END.split(note.text, maxsplit=1))
    start = _words(" ".join(_WORD.findall(boxed.text or "")[: len(name)]))
    if not name <= printed | start | _PLAIN | _PART or any(end - page - _PLAIN for end in last):
        return note  # a name the student meets nowhere else
    if _named(boxed):
        return None
    return note.model_copy(update={"text": BOX_NOTE, "apart": within and not first})


def shortened(ordered: Sequence[Element]) -> list[Element]:
    """The elements, in reading order, with the box notes the student's page writes."""
    printed: defaultdict[int, set[str]] = defaultdict(set)
    words: defaultdict[int, set[str]] = defaultdict(set)
    for element in ordered:
        words[element.page] |= _words(element.text or "")
        printed[element.page] |= _printed_names(element)
    out: list[Element] = []
    after: Element | None = None
    for element in reversed(ordered):
        if element.notes:
            there = after if after is not None and after.page == element.page else None
            names, page = printed[element.page], words[element.page]
            written = (_written(note, element, there, names, page) for note in element.notes)
            notes = [note for note in written if note is not None]
            element = element.model_copy(update={"notes": notes})
        out.append(element)
        if element.display != "inline" and IMAGE_PAGE_ORIGINAL_REASON not in element.reasons:
            after = element
    return out[::-1]

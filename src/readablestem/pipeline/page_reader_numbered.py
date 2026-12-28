r"""Problems written as paragraphs, as the list they are.

A problem sheet often sets its problems as plain paragraphs that begin with their number
("**24** A cube ...", "H6.1 Consider ...", "(b) Find ..."), with parts, tables and answers between
them, and the reader writes them as it sees them: `<p>` after `<p>`. Someone who listens can then
not go from one problem to the next. Paragraphs of one place whose printed numbers are of one form
and count up by one are the items of a list here, before the page is built, and what stands
between two of them stands inside the first: the walk then treats them as any list of the answer
(the printed number is the item's marker, and no word is added, moved or lost)."""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass

from readablestem.pipeline.page_reader_answer import Node

_NUMBER = re.compile(r"\s*(\(?[A-Z]?(?:\d{1,3}\.)*)(\d{1,3}|[a-z])([.):]{0,2})(?=\s|$)")
_HEADINGS = frozenset({"h1", "h2", "h3", "h4", "h5", "h6"})
_PLACES = frozenset({"div", "blockquote", "li", "ol"})


@dataclass(frozen=True)
class _Label:
    form: tuple[str, str, bool, bool]  # what stands around the number, bold, and a letter?
    value: int
    text: str
    words: list[Node | str]  # the paragraph's words without it

    @property
    def lettered(self) -> bool:
        return self.form[3]


def _label(node: Node | str) -> _Label | None:
    """The number a paragraph begins with. A letter needs a sign of its own ("a.", "(a)"), and a
    number without one stands before the start of a sentence ("4 Find", not "2 pts")."""
    if not isinstance(node, Node) or node.tag != "p" or node.classes or "data-label" in node.attrs:
        return None
    words = list(node.children)
    while words and isinstance(words[0], str) and not words[0].strip():
        words.pop(0)
    if not words:
        return None
    first = words.pop(0)
    bold = isinstance(first, Node)
    if isinstance(first, Node) and first.tag not in {"b", "strong"}:
        return None
    text = first.text() if isinstance(first, Node) else first
    match = _NUMBER.match(text)
    if match is None or (bold and text[match.end() :].strip()):
        return None
    before, number, after = match.groups()
    rest = text[match.end() :].lstrip()
    if rest:
        words.insert(0, rest)
    elif words and isinstance(words[0], str):
        words[0] = words[0].lstrip()
    if not after and (number.isalpha() or Node("p", children=words).text().lstrip()[:1].islower()):
        return None
    value = int(number) if number.isdigit() else ord(number) - ord("a") + 1
    form = (before, after, bold, number.isalpha())
    return _Label(form, value, match[0].strip(), words)


type _Labels = dict[int, _Label]  # by the place of the paragraph among its neighbours


def _labels(nodes: Sequence[Node | str]) -> _Labels:
    return {at: label for at, node in enumerate(nodes) if (label := _label(node)) is not None}


def _runs(labels: _Labels, *, lettered: bool) -> list[list[int]]:
    """Where the labels of one form count up by one, two of them or more; one that begins among
    another's is part of it."""
    runs: list[list[int]] = []
    for at, label in labels.items():
        if label.lettered is not lettered:
            continue
        last = next((run for run in reversed(runs) if labels[run[0]].form == label.form), None)
        if last is not None and labels[last[-1]].value + 1 == label.value:
            last.append(at)
        else:
            runs.append([at])
    out: list[list[int]] = []
    for run in runs:
        if len(run) > 1 and (not out or run[0] > out[-1][-1]):
            out.append(run)
    return out


def _tail(nodes: Sequence[Node | str], labels: _Labels, run: list[int], stop: int) -> int:
    """Where the last item ends: at the next heading when the others hold more than their words
    (its answer, as theirs), and else after the lists and the lettered parts that follow it."""

    def is_list(node: Node | str) -> bool:
        return node.tag in {"ol", "ul"} if isinstance(node, Node) else not node.strip()

    if any(not is_list(nodes[at]) and at not in labels for at in range(run[0], run[-1])):
        return stop
    end = run[-1] + 1
    while end < stop and is_list(nodes[end]):
        end += 1
    part = labels.get(end) if end < stop else None
    if part is not None and part.lettered and part.value <= 2:
        after = {at: label for at, label in labels.items() if end <= at < stop}
        end = next((run[-1] + 1 for run in _runs(after, lettered=True)), end)
    return end


def _item(node: Node, label: _Label, held: list[Node | str]) -> Node:
    """The item of a numbered paragraph, with what stands under it. Its own words are the first
    part when they begin with that part's letter and the next part follows ("4: (a) Find")."""
    words = label.words
    first = Node("p", {k: v for k, v in node.attrs.items() if k == "data-src"}, children=words)
    part = _label(first)
    parts = _labels(held).values()
    if (
        part
        and part.lettered
        and any((p.form, p.value - 1) == (part.form, part.value) for p in parts)
    ):
        words = [first]
    return Node("li", {**node.attrs, "data-label": label.text}, children=[*words, *held])


def _lists(nodes: list[Node | str], *, lettered: bool) -> list[Node | str]:
    labels = _labels(nodes)
    headings = [i for i, n in enumerate(nodes) if isinstance(n, Node) and n.tag in _HEADINGS]
    out: list[Node | str] = []
    done = 0
    for run in _runs(labels, lettered=lettered):
        if run[0] < done:
            continue
        stop = next((i for i in headings if i > run[-1]), len(nodes))
        ends = [*run[1:], _tail(nodes, labels, run, stop)]
        out.extend(nodes[done : run[0]])
        items: list[Node | str] = []
        for at, end in zip(run, ends, strict=True):
            node = nodes[at]
            assert isinstance(node, Node)
            cut = next((i for i in headings if at < i < end), end)
            items.append(_item(node, labels[at], nodes[at + 1 : cut]))
            if cut < end:  # (a heading among the problems is no part of one)
                out.extend([Node("ol", children=items), *nodes[cut:end]])
                items = []
        if items:
            out.append(Node("ol", children=items))
        done = ends[-1]
    return [*out, *nodes[done:]]


def numbered(nodes: list[Node | str]) -> list[Node | str]:
    """`nodes` with the numbered paragraphs of each place as lists: the numbers first, then the
    letters, which are the parts of a numbered problem as often as they stand alone."""
    out = _lists(_lists(nodes, lettered=False), lettered=True)
    for node in out:
        if isinstance(node, Node) and node.tag in _PLACES:
            node.children = numbered(node.children)
    return out

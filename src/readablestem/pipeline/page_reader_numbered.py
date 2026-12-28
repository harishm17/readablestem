r"""Problems written as paragraphs, as the list they are.

A problem sheet often sets its problems as plain paragraphs that begin with their number
("**24** A cube ...", "H6.1 Consider ...", "(b) Find ..."), with parts, tables and answers between
them, and the reader writes them as it sees them: `<p>` after `<p>`. Someone who listens can then
not go from one problem to the next. Paragraphs of one place whose printed numbers are of one form
and count up are the items of a list here, before the page is built, and what stands
between two of them stands inside the first: the walk then treats them as any list of the answer
(the printed number is the item's marker, and no word is added, moved or lost)."""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass
from itertools import pairwise

from readablestem.pipeline.page_reader_answer import INLINE, Node

_NUMBER = re.compile(r"\s*(\(?[A-Z]?(?:\d{1,3}\.)*)(\d{1,3}|[a-z])([.):]{0,2})(?:(?<=\))|(?=\s|$))")
# "Problem 2.", "Question 2 (10 points)", "Exercise #1.2:", "Part II:"; in bold also "Problem 2"
_NAMED = re.compile(r"\s*[^\W\d_]+\s+#?(?:\d+(?:\.\d+)*|[IVX]+)\s*([.:(]|$)")
_MONTH = re.compile(
    r"\s*(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*\.?(?:,?\s+\d|\s*$)"
)
_HEADINGS = frozenset({"h1", "h2", "h3", "h4", "h5", "h6"})
_OF_WORDS = frozenset({"data-src", "lang", "data-medium"})  # what a block says of its words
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

    def follows(self, before: _Label) -> bool:
        """Is it the next one? The numbers of the problems set from a book leave some out
        ("9.17", "9.18", "9.21"); letters and bare numbers do not."""
        lead, after, bold, lettered = self.form
        gaps = not lettered and bool(lead or after or bold)
        step = self.value - before.value
        return self.form == before.form and (step >= 1 if gaps else step == 1)


def _label(node: Node | str) -> _Label | None:
    """The number a paragraph begins with. A letter needs a sign of its own ("a.", "(a)"), and a
    number without one stands before the start of a sentence ("4 Find", not "2.5 mg" or
    "12 March 1938"). A number with a mark of its own (a doubt, a deletion) stays as written.
    A list of one item is such a problem too: the answer under it cut the list ("1." a question,
    its answer, "2." the next)."""
    if isinstance(node, Node) and (item := _lone_item(node)) is not None:
        return _item_label(node, item)
    if not isinstance(node, Node) or node.tag != "p" or node.classes or "data-label" in node.attrs:
        return None
    words = list(node.children)
    while words and isinstance(words[0], str) and not words[0].strip():
        words.pop(0)
    if not words:
        return None
    first = words.pop(0)
    bold = isinstance(first, Node)
    if isinstance(first, Node) and (
        first.tag not in {"b", "strong"} or any(isinstance(c, Node) for c in first.children)
    ):
        return None
    text = first.text() if isinstance(first, Node) else first
    match = _NUMBER.match(text)
    if match is None:
        return None
    before, number, after = match.groups()
    rest = text[match.end() :].lstrip()
    if isinstance(first, Node) and rest:
        if rest[0] not in "([":
            return None  # ("**2.16 Definition:**" is a title; "**7. [8 marks]**" is not)
        words.insert(0, Node(first.tag, first.attrs, first.classes, [rest]))
    elif rest:
        words.insert(0, rest)
    elif words and isinstance(words[0], str):
        words[0] = words[0].lstrip()
    if not after and number.isalpha():
        return None
    said = Node("p", children=words).text().lstrip()
    if not after and (said[:1].islower() or (not before and _MONTH.match(said))):
        return None
    value = int(number) if number.isdigit() else ord(number) - ord("a") + 1
    form = (before, after, bold, number.isalpha())
    return _Label(form, value, match[0].strip(), words)


def _items(node: Node | str) -> list[Node]:
    """The items of a numbered list that holds nothing else."""
    if not isinstance(node, Node) or node.tag != "ol" or "type" in node.attrs:
        return []
    items = [c for c in node.children if isinstance(c, Node) or c.strip()]
    found = [c for c in items if isinstance(c, Node) and c.tag == "li"]
    return found if len(found) == len(items) else []


def _lone_item(node: Node) -> Node | None:
    """The one item of a list, with what its list says of it (the language, the hand)."""
    items = _items(node)
    if len(items) != 1:
        return None
    said = {k: v for k, v in node.attrs.items() if k in _OF_WORDS}
    return Node("li", {**said, **items[0].attrs}, items[0].classes, items[0].children)


def _apart(nodes: Sequence[Node | str]) -> list[Node | str]:
    """The items of a list that counts on from a list of one item, each as a list of one: the last
    questions, which nothing stands under, are of the same list as those before them."""
    out: list[Node | str] = []
    before: _Label | None = None
    for node in nodes:
        items = _items(node)
        if not items or not isinstance(node, Node):
            out.append(node)
            continue
        start = node.attrs.get("start", "1")
        first = int(start) if start.isdecimal() else 1
        ones = [
            Node("ol", {**node.attrs, "start": str(first + i)}, node.classes, [item])
            for i, item in enumerate(items)
        ]
        labels = [_label(one) for one in ones]
        counts = all(a and b and b.follows(a) for a, b in pairwise([before, *labels]))
        out.extend(ones if counts else [node])
        if counts or len(items) == 1:  # (not the options under a question)
            before = labels[-1]
    return out


def _item_label(node: Node, item: Node) -> _Label | None:
    text = (
        item.attrs.get("data-label")
        or f"{item.attrs.get('value') or node.attrs.get('start', '1')}."
    )
    match = _NUMBER.fullmatch(text.strip())
    if match is None:
        return None
    before, number, _ = match.groups()
    value = int(number) if number.isdigit() else ord(number) - ord("a") + 1
    return _Label((before, "", False, number.isalpha()), value, text.strip(), item.children)


type _Labels = dict[int, _Label]  # by the place of the paragraph among its neighbours


def _labels(nodes: Sequence[Node | str]) -> _Labels:
    return {at: label for at, node in enumerate(nodes) if (label := _label(node)) is not None}


def _runs(labels: _Labels, *, lettered: bool) -> list[list[int]]:
    """Where the labels of one form count up, two of them or more; one that begins among
    another's is part of it."""
    runs: list[list[int]] = []
    for at, label in labels.items():
        if label.lettered is not lettered:
            continue
        last = next((run for run in reversed(runs) if labels[run[0]].form == label.form), None)
        if last is not None and label.follows(labels[last[-1]]):
            last.append(at)
        else:
            runs.append([at])
    out: list[list[int]] = []
    for run in runs:
        if len(run) > 1 and (not out or run[0] > out[-1][-1]):
            out.append(run)
    return out


def _is_next_problem(node: Node | str, label: _Label | None) -> bool:
    """A numbered paragraph, or a list of them that does not begin at one ("2.11", "2.12")."""
    if label is not None:
        return not label.lettered
    if not isinstance(node, Node) or node.tag != "ol" or not node.children:
        return False
    item = node.children[0]
    match = _NUMBER.match(item.attrs.get("data-label", "")) if isinstance(item, Node) else None
    return match is not None and match[2].isdigit() and int(match[2]) > 1


def _first_word(node: Node | str) -> str:
    text = node.text() if isinstance(node, Node) and node.tag == "p" else ""
    found = re.match(r"\W*([^\W\d_]+)", text)
    return found[1].casefold() if found else ""


def _is_title(node: Node | str) -> bool:
    """A paragraph that names what follows: "Problem 2. A block ...", the same in bold with no
    sign after it, or one wholly in bold."""
    if not isinstance(node, Node) or node.tag != "p":
        return False
    said = [c for c in node.children if isinstance(c, Node) or c.strip()]
    bold = bool(said) and all(isinstance(c, Node) and c.tag in {"b", "strong"} for c in said)
    named = _NAMED.match(node.text()) is not None
    first = said[0] if said and isinstance(said[0], Node) else None
    if first is not None and first.tag in {"b", "strong"}:
        named = named or _NAMED.match(first.text()) is not None
    return bold or named


def _is_block(node: Node | str) -> bool:
    """Does it stand on its own? Not a list, a formula on its own line or the rest of a sentence
    after one, which belong to the item before them wherever it is."""
    if isinstance(node, Node) and node.tag != "p":
        return node.tag not in {"ol", "ul"}
    text = (node.text() if isinstance(node, Node) else node).strip()
    return bool(text) and not _is_display(node) and not text[0].islower()


def _tail(nodes: Sequence[Node | str], labels: _Labels, run: list[int], stop: int) -> int:
    """Where the last item ends, which nothing on the page says: before the next problem or a
    title that none of the other items holds one like, and with no more blocks after its words,
    or after the last of its lettered parts, than the others hold after theirs."""
    within = range(run[0] + 1, run[-1])
    words = {_first_word(nodes[at]) for at in within}
    lettered = labels[run[0]].lettered

    # (a list under the last of such lists is in it only when others hold one)
    apart = bool(_items(nodes[run[0]]))
    lists = {n.tag for at in within if at not in labels and isinstance(n := nodes[at], Node)}

    def ends(at: int) -> bool:
        node = nodes[at]
        if apart and isinstance(node, Node) and node.tag in {"ol", "ul"} - lists:
            return True
        if lettered and _is_next_problem(nodes[at], labels.get(at)):
            return True
        return _is_title(nodes[at]) and _first_word(nodes[at]) not in words

    stop = next((at for at in range(run[-1] + 1, stop) if ends(at)), stop)
    most = held = 0
    for at in within:
        held = 0 if at in labels else held + _is_block(nodes[at])
        most = max(most, held)
    end, held = run[-1] + 1, 0
    inner = _label(Node("p", children=labels[run[-1]].words))  # ("2. (a) Find z.")
    while end < stop:
        part = labels.get(end)
        if part is not None and inner is not None and inner.lettered and part.follows(inner):
            inner, end, held = part, end + 1, 0
            continue
        if part is not None and part.lettered and part.value <= 2 and not lettered:
            parts = {at: label for at, label in labels.items() if end <= at < stop}
            last = next((r[-1] for r in _runs(parts, lettered=True) if r[0] == end), None)
            if last is not None:
                end, held = last + 1, 0
                continue
        held += _is_block(nodes[end])
        if held > most:
            break
        end += 1
    return end


def _marked(content: Sequence[Node | str], own: dict[str, str]) -> list[Node | str]:
    """The content of an item with what is said of it on each of its blocks; the words between
    them are paragraphs."""
    out: list[Node | str] = []
    words: list[Node | str] = []

    def close() -> None:
        if any(isinstance(w, Node) or w.strip() for w in words):
            out.append(Node("p", own, children=list(words)))
        words.clear()

    for child in content:
        if isinstance(child, str) or child.tag in INLINE:
            words.append(child)
            continue
        close()
        out.append(Node(child.tag, {**own, **child.attrs}, child.classes, child.children))
    close()
    return out


def _item(node: Node, label: _Label, held: list[Node | str]) -> Node:
    """The item of a numbered paragraph, with what stands under it. Its own words are the first
    part when they begin with that part's letter and the next part follows ("4: (a) Find"). The
    language and the hand they are in are said of them alone (`_marked`), and a formula on its
    own line that is all the item holds stays on its own line."""
    node = _lone_item(node) or node
    own = {k: v for k, v in node.attrs.items() if k in _OF_WORDS}
    first = Node("p", own, children=label.words)
    part = _label(first)
    parts = _labels(held).values()
    follows = any((p.form, p.value - 1) == (part.form, part.value) for p in parts if part)
    words = label.words
    attrs = {**node.attrs, "data-label": label.text}
    if (part and part.lettered and follows) or (words and held and len(own) > ("data-src" in own)):
        words = _marked(label.words, own)
        attrs = {k: v for k, v in attrs.items() if k not in {"lang", "data-medium"}}
    children: list[Node | str] = [*words, *held]
    said = [c for c in children if isinstance(c, Node) or c.strip()]
    if len(said) == 1 and _is_display(said[0]):
        line = said[0] if isinstance(said[0], Node) else first
        children = [Node("div", children=[line])]
    return Node("li", attrs, children=children)


def _is_display(node: Node | str) -> bool:
    if isinstance(node, Node) and (node.tag != "p" or node.classes or "data-label" in node.attrs):
        return False
    text = (node.text() if isinstance(node, Node) else node).strip()
    return text.startswith("\\[") and text.endswith("\\]")


def _lists(nodes: list[Node | str], *, lettered: bool) -> list[Node | str]:
    nodes = _apart(nodes)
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

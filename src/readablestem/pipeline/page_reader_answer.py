"""The page reader's answer as a tree: `<page_html>` and `<page_report>` read against the
closed vocabulary (`page_reader.VOCABULARY`).

The answer is the model's, so it is untrusted data. Nothing of it is ever written as markup:
this module reads it into `Node`s (a tag, the attributes the vocabulary allows, children that
are nodes or text) and `page_reader_build` turns those into elements whose text is escaped on
output like every other text. Markup the vocabulary has no place for cannot reach the output:

- an element outside the vocabulary fails the page (`AnswerRefused`, code "unknown_tag"): the
  prompt asks for those elements only, so another one means the answer is not what was
  asked for. The page then goes down the image-page path. The exception is a tag the
  vocabulary lists as `unwrapped` (`u`): its words stay, the tag is counted;
- an attribute or class the vocabulary does not allow on that element, or with a value it
  does not allow, is dropped and counted by name (`Answer.dropped`). `href`, `src` and
  `on*` are no part of the vocabulary, so they are always dropped;
- the wrappers must be there and closed: no `<page_html>` or one never closed is
  "no_page_html" / "unclosed"; text outside the two wrappers is dropped and counted;
- `<page_report>` is JSON; a report that is not a JSON object is empty and counted
  (`report_unreadable`), as the page's words do not depend on it. Keys outside the
  vocabulary are dropped and counted.

Counts only ever name tags, attributes and classes (words of the vocabulary or the model's own
names for what it left out), never the text of the page.
"""

from __future__ import annotations

import json
import re
from collections import Counter
from dataclasses import dataclass, field
from html.parser import HTMLParser
from typing import Any, Final

from readablestem.pipeline.page_reader import VOCABULARY, Vocabulary

# How deep the answer may nest and how many nodes it may hold: the answer is bounded by the
# output limit, these only keep a hostile one from costing more than reading it.
MAX_DEPTH: Final = 40
MAX_NODES: Final = 20_000
VOID: Final = frozenset({"br"})
# `data-kind` means different things on different elements: the values each may take.
KIND_BY_HOST: Final = {
    "pre": frozenset({"program", "algorithm"}),
    "li": frozenset({"label", "entity", "relation", "value"}),
    "span": frozenset({"slip", "look"}),
}
# Opening one of these closes a `p` or `li` that is still open (HTML's own rule, as the model
# sometimes leaves a `</p>` out).
_CLOSES_P: Final = frozenset(
    {"p", "ul", "ol", "table", "pre", "figure", "div", "aside", "dl", "details"}
    | {"h1", "h2", "h3", "h4", "h5", "h6"}
)


class AnswerRefused(ValueError):
    """The answer cannot be used as a page. `code` is one word for the record."""

    def __init__(self, code: str, detail: str = "") -> None:
        super().__init__(f"{code}: {detail}" if detail else code)
        self.code = code
        self.detail = detail


@dataclass
class Node:
    tag: str
    attrs: dict[str, str] = field(default_factory=dict)
    classes: tuple[str, ...] = ()
    children: list[Node | str] = field(default_factory=list)

    def text(self) -> str:
        """The words under this node, in order (no markup)."""
        return "".join(c if isinstance(c, str) else c.text() for c in self.children)

    def find(self, tag: str) -> list[Node]:
        """The direct children with this tag."""
        return [c for c in self.children if isinstance(c, Node) and c.tag == tag]


@dataclass
class Report:
    """The page report, as the prompt describes it. Entries are kept as the model wrote them
    (they are untrusted text: `page_reader_build` keeps them in memory for the step after this
    one and records only their counts)."""

    page_label: str | None = None
    logical_pages: list[dict[str, str]] = field(default_factory=list)
    left_out: list[dict[str, str]] = field(default_factory=list)
    unreadable: list[dict[str, str]] = field(default_factory=list)
    continues_from_previous: bool = False
    continues_to_next: bool = False
    too_dense: list[dict[str, str]] = field(default_factory=list)
    reviewer_notes: list[str] = field(default_factory=list)


@dataclass
class Answer:
    nodes: list[Node]
    report: Report
    # Counts of what the parser saw and did, by name (content-free).
    seen: Counter[str] = field(default_factory=Counter)  # tag name -> how many
    dropped: Counter[str] = field(default_factory=Counter)  # "attr:x", "class:x", "value:x"
    unwrapped: Counter[str] = field(default_factory=Counter)  # tag name -> how many
    outside_chars: int = 0  # characters outside the two wrappers
    report_unreadable: bool = False


# A wrapper's text holds no further opening of a wrapper: a stray `<page_report>` the model
# wrote before the real answer does not swallow the answer (it counts as text outside).
_WRAPPER = re.compile(
    r"<(page_html|page_report)\s*>((?:(?!<(?:page_html|page_report)\s*>).)*?)</\1\s*>",
    re.DOTALL | re.IGNORECASE,
)


def _wrapped(text: str) -> tuple[dict[str, str], int]:
    """The text of each wrapper (the first of each) and the characters outside them."""
    found: dict[str, str] = {}
    covered = 0
    for match in _WRAPPER.finditer(text):
        covered += match.end() - match.start()
        found.setdefault(match.group(1).lower(), match.group(2))
    return found, max(0, len(text.strip()) - covered)


def parse_answer(text: str, vocabulary: Vocabulary = VOCABULARY) -> Answer:
    """The answer's two parts as an `Answer`; `AnswerRefused` when `<page_html>` is missing,
    is not closed, or uses an element outside the vocabulary."""
    parts, outside = _wrapped(text)
    if "page_html" not in parts:
        opened = re.search(r"<page_html\s*>", text, re.IGNORECASE)
        raise AnswerRefused("unclosed" if opened else "no_page_html")
    answer = Answer(nodes=[], report=Report(), outside_chars=outside)
    answer.nodes = _Tree(vocabulary, answer).read(parts["page_html"])
    if "page_report" in parts:
        answer.report = _report(parts["page_report"], answer, vocabulary)
    else:
        answer.report_unreadable = True
    return answer


class _Tree(HTMLParser):
    def __init__(self, vocabulary: Vocabulary, answer: Answer) -> None:
        super().__init__(convert_charrefs=True)
        self._vocabulary = vocabulary
        self._answer = answer
        self._root = Node("#root")
        self._stack: list[Node] = [self._root]
        self._count = 0

    def read(self, html: str) -> list[Node]:
        self.feed(html)
        self.close()
        for child in self._root.children:
            if isinstance(child, str):  # words between blocks belong to no block: counted
                self._answer.outside_chars += len(child.strip())
        return [c for c in self._root.children if isinstance(c, Node)]

    # -- the parser's events -------------------------------------------------------------

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        tag = tag.lower()
        if tag in self._vocabulary.unwrapped:
            self._answer.unwrapped[tag] += 1
            return  # its words stay in the parent; there is no node for it
        if tag not in self._vocabulary.elements:
            raise AnswerRefused("unknown_tag", tag)
        self._count += 1
        if self._count > MAX_NODES or len(self._stack) > MAX_DEPTH:
            raise AnswerRefused("too_large")
        self._answer.seen[tag] += 1
        self._close_open_for(tag)
        node = Node(tag)
        self._allow(node, attrs)
        self._stack[-1].children.append(node)
        if tag not in VOID:
            self._stack.append(node)

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self.handle_starttag(tag, attrs)
        if tag.lower() not in VOID and self._stack[-1].tag == tag.lower():
            self._stack.pop()

    def handle_endtag(self, tag: str) -> None:
        tag = tag.lower()
        if tag in self._vocabulary.unwrapped or tag in VOID:
            return
        for depth in range(len(self._stack) - 1, 0, -1):
            if self._stack[depth].tag == tag:
                del self._stack[depth:]
                return
        # a closing tag nothing opened is ignored

    def handle_data(self, data: str) -> None:
        if data:
            self._stack[-1].children.append(data)

    # -- the rules ------------------------------------------------------------------------

    def _close_open_for(self, tag: str) -> None:
        """HTML's implied end tags for the few the model leaves out."""
        top = self._stack[-1]
        if top.tag == "p" and tag in _CLOSES_P:
            self._stack.pop()
        elif top.tag == "li" and tag == "li":
            self._stack.pop()
        elif top.tag in {"td", "th"} and tag in {"td", "th", "tr"}:
            self._stack.pop()
            if tag == "tr" and self._stack[-1].tag == "tr":
                self._stack.pop()
        elif top.tag == "tr" and tag == "tr":
            self._stack.pop()

    def _allow(self, node: Node, attrs: list[tuple[str, str | None]]) -> None:
        """Keep the attributes and classes the vocabulary allows on this element, with a value
        it allows; count the others by name."""
        vocabulary = self._vocabulary
        classes: list[str] = []
        for name, raw in attrs:
            name = name.lower()
            value = (raw or "").strip()
            if name == "class":
                for word in value.split():
                    hosts = vocabulary.classes.get(word, frozenset())
                    if word in vocabulary.classes and (hosts is None or node.tag in hosts):
                        classes.append(word)
                    else:
                        self._answer.dropped[f"class:{word}"] += 1
                continue
            rule = vocabulary.attributes.get(name)
            if rule is None:
                self._answer.dropped[f"attr:{name}"] += 1
                continue
            values, hosts = rule
            if hosts is not None and node.tag not in hosts:
                self._answer.dropped[f"attr:{name}"] += 1
            elif values is not None and value not in values:
                self._answer.dropped[f"value:{name}"] += 1
            elif name == "data-kind" and value not in KIND_BY_HOST.get(node.tag, frozenset()):
                self._answer.dropped[f"value:{name}"] += 1
            else:
                node.attrs[name] = value
        node.classes = tuple(dict.fromkeys(classes))


_STR_LIST = ("reviewer_notes",)
_OBJECT_LISTS = ("logical_pages", "left_out", "unreadable", "too_dense")


def _entry(value: Any) -> dict[str, str]:
    return {str(k): str(v) for k, v in value.items()} if isinstance(value, dict) else {}


def _report(text: str, answer: Answer, vocabulary: Vocabulary) -> Report:
    try:
        raw = json.loads(text.strip())
    except ValueError:
        answer.report_unreadable = True
        return Report()
    if not isinstance(raw, dict):
        answer.report_unreadable = True
        return Report()
    report = Report()
    for key, value in raw.items():
        if key not in vocabulary.report_keys:
            answer.dropped[f"report:{key}"] += 1
        elif key == "page_label":
            report.page_label = value if isinstance(value, str) and value.strip() else None
        elif key in _OBJECT_LISTS and isinstance(value, list):
            setattr(report, key, [e for e in (_entry(v) for v in value) if e])
        elif key in _STR_LIST and isinstance(value, list):
            report.reviewer_notes = [str(v) for v in value if isinstance(v, str) and v.strip()]
        elif key in ("continues_from_previous", "continues_to_next"):
            setattr(report, key, value is True)
    return report


def page_html_of(text: str) -> str | None:
    """The text of the answer's `<page_html>` wrapper exactly as the model wrote it (the first
    one), or None when there is none."""
    return _wrapped(text)[0].get("page_html")

"""The page reader's answer as a tree: `<page_html>` and `<page_report>` read against the
closed vocabulary (`page_reader.VOCABULARY`).

The answer is the model's, so it is untrusted data. Nothing of it is ever written as markup:
this module reads it into `Node`s (a tag, the attributes the vocabulary allows, children that
are nodes or text) and `page_reader_build` turns those into elements whose text is escaped on
output like every other text. Markup the vocabulary has no place for cannot reach the output:

- an element outside the vocabulary never fails the page; what is done with it depends on
  what losing it would cost (`_Tree.handle_starttag`):
  1. an alias that keeps the meaning is read as the vocabulary's element (`ALIASES`: `i` as
     `em`, `b` as `strong`, `s` and `strike` as `del`); `sup` and `sub` are rewritten into
     inline maths (`^{..}` / `_{..}`) where the base is unambiguous (a number, a single
     letter, a closing bracket, or the end of a formula, with a short plain script) and
     otherwise kept as a doubt mark (`mark.unsure`, the other reading "raised" or "lowered"):
     the reviewer decides, because unwrapping 10<sup>5</sup> would read "105";
  2. `DROPPED` elements go with their content (`script`, `style`, `iframe`, ...; Python's
     `HTMLParser` hands the body of `script` and `style` to `handle_data`, so a skip depth
     keeps it out). `math`, `svg`, `img` and `input` (`LOSSY`) lose what a reader would have
     had: a doubt mark with an empty reading stands where it was, and `Answer.marked` counts it;
  3. any other tag is unwrapped: its words stay in place and the tag is counted
     (`Answer.unwrapped`, by tag). A block-level one closes an open `p` first, as
     `_CLOSES_P` does, and at the top of the page holds its words in a `div` (words there
     belong to no block and would be lost).
  A tag, attribute, class or report key named in a mark or a count is limited to
  `[a-z0-9_-]{1,20}`, else "other" (the model chose it). The marks are the product's own
  words, never added to the model's `reviewer_notes`. `u` is unwrapped as before
  (`Vocabulary.unwrapped`);
- a printed label (`data-label`) is a field only where the build reads a list item (its
  marker) or a paragraph (its text's start or its equation's number) as a block of its own;
  anywhere else (an option's number on a table cell or on a paragraph in one, a figure's
  number) it is put back as words where the page prints it and counted
  (`Answer.labels_as_text`; an unwrapped tag's where the tag stood). Where the build drops
  the element's words (a figure's part it does not read, a list's, table's or row's child
  that is no item, row or cell, a caption outside its table) the label goes with them and
  is counted as a dropped `data-label` (`_Labels`, `FLOW_READERS`);
- an attribute or class the vocabulary does not allow on that element, or with a value it
  does not allow, is dropped and counted by name (`Answer.dropped`). `href`, `src` and
  `on*` are no part of the vocabulary, so they are always dropped;
- a raw `<` inside a formula (`\\(a<b\\)`) is less-than, not markup: it is written `&lt;` before
  the parser reads the answer (`escape_lt_in_maths`), so the formula is one piece of text;
  elsewhere a `<` that begins no tag (`if a<b:` in code) is written `&lt;` too
  (`escape_stray_lt`);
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

from readablestem.pipeline.maths_marks import formulas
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
# Elements outside the vocabulary, tier 1: aliases that keep their meaning.
ALIASES: Final = {"i": "em", "b": "strong", "s": "del", "strike": "del"}
SCRIPTS: Final = {"sup": "^", "sub": "_"}
# Tier 2: dropped with their content. `LOSSY` ones lose what a reader would have had (a doubt
# mark stands in their place). `img`, `input` and `embed` have no content of their own.
LOSSY: Final = frozenset({"math", "svg", "img", "input"})
DROPPED: Final = (
    frozenset({"script", "style", "iframe", "object", "embed", "template", "noscript"}) | LOSSY
)
_VOID_DROPPED: Final = frozenset({"img", "input", "embed"})
# Tier 3 elements that are blocks: they end the paragraph before them.
_BLOCK_UNWRAPPED: Final = frozenset(
    {"blockquote", "section", "article", "header", "footer", "nav", "main", "address"}
    | {"fieldset", "form", "center", "hgroup", "body", "html", "menu", "legend"}
)
_TAG_NAME: Final = re.compile(r"[a-z0-9_-]{1,20}")
# Only a short plain script on a base with no other reading is rewritten into maths.
_SCRIPT_TEXT: Final = re.compile(r"[+\-−]?\d{1,4}|[A-Za-z][+\-−]?\d?|[+\-−*]")
_BASE_NUMBER: Final = re.compile(r"(?<![A-Za-z0-9.])\d+(?:\.\d+)?$")
_BASE_LETTER: Final = re.compile(r"(?<![A-Za-z0-9])[A-Za-z]$")
_BRACKET_TEXT: Final = re.compile(r"[A-Za-z0-9+\-*/=., ]{1,30}")
_PAIRS: Final = {")": "(", "]": "["}
_SCRIPT_PREFIX: Final = "#"  # the stand-in node of an open `sup` / `sub` on the stack
# Where a printed label (`data-label`) is a field and where it is words (`_Labels`). The build
# reads a paragraph or a list item as a block of its own only in the page's flow: the children
# of the page and of what `page_reader_build._Walker.blocks` walks (`FLOW_READERS`, when they
# are in the flow themselves), a list's items and lists there, an item's own lists, and an
# item read alone in the flow (`_Walker.block`'s `li`). There a paragraph's label is its text's
# start or its display equation's number and an item's is its marker, as is an item's of a list
# in a figure's long description (`_Walker._lines`). Anywhere else (a cell, a figure's parts, a
# caption, a paragraph inside an item, a transcriber's note `tn`, which is read as a note) the
# build reads only the words, so the label becomes words where the page prints it.
FLOW_READERS: Final = frozenset(
    {"#root", "div", "details", "aside", "summary", "thead", "tbody", "tr", "td", "th"}
    | {"dd", "dt"}
)
_INLINE_TAGS: Final = frozenset({"em", "strong", "span", "mark", "del", "code", "br"})
# A block whose own words never start with a label handed to it (`_Labels._put`)
_OWN_PLACE: Final = frozenset({"table", "figure", "pre", "dl", "ul", "ol"})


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
    # "tag:x", "attr:x", "class:x", "value:x" (an allowed attribute with a value it may not
    # take) and "report:x"
    dropped: Counter[str] = field(default_factory=Counter)
    # tag name -> how many: an alias, a `sup` / `sub` (rewritten or kept) or an unwrapped tag,
    # by the tag the model wrote (`[a-z0-9_-]{1,20}`, else "other")
    unwrapped: Counter[str] = field(default_factory=Counter)
    outside_chars: int = 0  # characters outside the two wrappers
    # Doubt marks the parser made (`mark.unsure`): a raised or lowered text kept as words, or
    # the place of dropped content (`LOSSY`). Each is a decision for the reviewer, so a figure
    # close-up that has any may not replace the reader's figure.
    marked: int = 0
    # printed labels on an element with no field for one, put back as its first words
    labels_as_text: int = 0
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
    is not closed, or is larger than the limits. An element outside the vocabulary does not
    refuse it (module docstring)."""
    parts, outside = _wrapped(text)
    if "page_html" not in parts:
        opened = re.search(r"<page_html\s*>", text, re.IGNORECASE)
        raise AnswerRefused("unclosed" if opened else "no_page_html")
    answer = Answer(nodes=[], report=Report(), outside_chars=outside)
    html = escape_stray_lt(escape_lt_in_maths(parts["page_html"]))
    answer.nodes = _Tree(vocabulary, answer).read(html)
    if "page_report" in parts:
        answer.report = _report(parts["page_report"], answer, vocabulary)
    else:
        answer.report_unreadable = True
    return answer


# A formula's span, `\( .. \)` or `\[ .. \]`; a span that holds the end of a block is two
# unpaired delimiters with markup between them, not one formula.
_BLOCK_END: Final = re.compile(
    r"</(?:p|li|ul|ol|td|th|tr|table|figure|figcaption|caption|div|pre|aside|dl|dd|dt"
    r"|h[1-6])\s*>",
    re.IGNORECASE,
)


# A `<` that begins a tag: a name, then attributes (a name, optionally `=` and a quoted or bare
# value), then `>` or `/>`. Code such as `i<n;` or `a<b && c>d` is not one.
_TAG_START: Final = re.compile(
    r"</?[A-Za-z][A-Za-z0-9-]*"
    r"(?:\s+[A-Za-z_:][-\w:.]*(?:\s*=\s*(?:\"[^\"]*\"|'[^']*'|[^\s\"'<>=`]+))?)*"
    r"\s*/?>"
)


def escape_stray_lt(html: str) -> str:
    """`html` with each `<` that does not begin a tag written as `&lt;`, outside maths as
    `escape_lt_in_maths` does inside it. `HTMLParser` reads `if a<b: x` in a `pre` as a tag
    `b:`, which swallows the rest of the code and nests the next block inside it; the
    less-than reads back as `<`."""
    if "<" not in html:
        return html
    pieces: list[str] = []
    at = 0
    for found in re.finditer("<", html):
        if _TAG_START.match(html, found.start()):
            continue
        pieces.append(html[at : found.start()])
        pieces.append("&lt;")
        at = found.end()
    pieces.append(html[at:])
    return "".join(pieces)


def escape_lt_in_maths(html: str) -> str:
    r"""`html` with each raw `<` inside a formula written as `&lt;`. `HTMLParser` reads a `<`
    in text as markup: `\(a<b\)` opens a tag `b\)` and swallows the words up to the next `>`,
    and `\(x<y_1\) z</p>` swallows the closing `</p>` as well. A `<` in maths is less-than, and
    `&lt;` reads back as `<` (the parser converts character references)."""

    if "<" not in html:
        return html
    pieces: list[str] = []
    at = 0
    for found in formulas(html):
        whole = html[found.start : found.end]
        if "<" in whole and not _BLOCK_END.search(whole):
            whole = whole.replace("<", "&lt;")
        pieces.append(html[at : found.start])
        pieces.append(whole)
        at = found.end
    pieces.append(html[at:])
    return "".join(pieces)


def _safe(tag: str) -> str:
    """The model's tag name as it may appear in a count or a mark."""
    return tag if _TAG_NAME.fullmatch(tag) else "other"


def _join_script(parent: Node, body: str) -> bool:
    """Write `body` (`^{5}` or `_{i}`) into the maths it belongs to, when the words before it
    say what its base is without doubt: the end of a formula, a number, a single letter or a
    closing bracket with plain text in it. False when they do not (a word, a footnote marker, a
    number inside a name), and nothing is changed."""
    prev = parent.children[-1] if parent.children else None
    if not isinstance(prev, str):
        return False
    open_formula = prev.rfind("\\(") > prev.rfind("\\)")
    if prev.endswith("\\)"):
        inside = prev[:-2]
        if prev.rfind("\\(") < 0 or not re.search(r"[A-Za-z0-9)\]]$", inside):
            return False
        parent.children[-1] = f"{inside}{body}\\)"
        return True
    if open_formula:
        return False
    if prev[-1:] in _PAIRS:
        opener = _PAIRS[prev[-1]]
        depth = 0
        for at in range(len(prev) - 1, -1, -1):
            if prev[at] == prev[-1]:
                depth += 1
            elif prev[at] == opener:
                depth -= 1
                if depth == 0:
                    break
        else:
            return False
        group = prev[at:]
        inner = group[1:-1]
        if (
            not _BRACKET_TEXT.fullmatch(inner)
            or re.search(r"[A-Za-z]{2}", inner)
            or (at > 0 and prev[at - 1].isalnum())
        ):
            return False
        parent.children[-1] = f"{prev[:at]}\\({group}{body}\\)"
        return True
    found = _BASE_NUMBER.search(prev) or _BASE_LETTER.search(prev)
    if found is None:
        return False
    parent.children[-1] = f"{prev[: found.start()]}\\({found.group()}{body}\\)"
    return True


class _Tree(HTMLParser):
    def __init__(self, vocabulary: Vocabulary, answer: Answer) -> None:
        super().__init__(convert_charrefs=True)
        self._vocabulary = vocabulary
        self._answer = answer
        self._root = Node("#root")
        self._stack: list[Node] = [self._root]
        self._count = 0
        # A dropped element whose content is being skipped, and how deep the same tag nests in it.
        self._drop: str | None = None
        self._drop_depth = 0
        # The block-level tags outside the vocabulary that are open: the `div` made to hold the
        # words of each at the top of the page (None: none was needed) and the depth of the
        # paragraph it ended (0: it ended none).
        self._wrapped: list[tuple[str, Node | None, int]] = []

    def read(self, html: str) -> list[Node]:
        self.feed(html)
        self.close()
        self._pop_to(1)  # an open `sup` / `sub` is read as if it were closed
        _Labels(self._answer).walk(self._root, flow=True)
        for child in self._root.children:
            if isinstance(child, str):  # words between blocks belong to no block: counted
                self._answer.outside_chars += len(child.strip())
        return [c for c in self._root.children if isinstance(c, Node)]

    # -- the parser's events -------------------------------------------------------------

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        tag = tag.lower()
        if self._drop is not None:  # inside dropped content: only its own end is looked for
            self._drop_depth += tag == self._drop
            return
        self._start(tag, attrs, closed=False)

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        tag = tag.lower()
        if self._drop is not None:
            return
        pushed = self._start(tag, attrs, closed=True)
        if pushed is not None and self._stack[-1] is pushed:
            self._pop_to(len(self._stack) - 1)

    def handle_endtag(self, tag: str) -> None:
        tag = tag.lower()
        if self._drop is not None:
            if tag == self._drop:
                self._drop_depth -= 1
                if self._drop_depth == 0:
                    self._drop = None
            return
        if tag in self._vocabulary.unwrapped or tag in VOID:
            return
        tag = ALIASES.get(tag, tag)
        if tag in _BLOCK_UNWRAPPED:
            self._close_wrapper(tag)
            return
        want = _SCRIPT_PREFIX + tag if tag in SCRIPTS else tag
        for depth in range(len(self._stack) - 1, 0, -1):
            if self._stack[depth].tag == want:
                self._pop_to(depth)
                return
        # a closing tag nothing opened is ignored

    def handle_data(self, data: str) -> None:
        if data and self._drop is None:
            self._stack[-1].children.append(data)

    # -- elements outside the vocabulary --------------------------------------------------

    def _start(self, tag: str, attrs: list[tuple[str, str | None]], *, closed: bool) -> Node | None:
        """An opening tag. The node it pushed on the stack, if any."""
        vocabulary = self._vocabulary
        if tag in vocabulary.unwrapped:
            self._answer.unwrapped[tag] += 1
            self._label_here(attrs)
            return None  # its words stay in the parent; there is no node for it
        if tag in ALIASES:
            self._answer.unwrapped[tag] += 1
            tag = ALIASES[tag]
        elif tag in DROPPED:
            self._drop_element(tag, closed=closed)
            return None
        elif tag in SCRIPTS:
            return self._open_script(tag)
        elif tag not in vocabulary.elements:
            self._unwrap(tag)
            self._label_here(attrs)
            return None
        self._count += 1
        if self._count > MAX_NODES or len(self._stack) > MAX_DEPTH:
            raise AnswerRefused("too_large")
        self._answer.seen[tag] += 1
        self._close_open_for(tag)
        node = Node(tag)
        self._allow(node, attrs)
        self._stack[-1].children.append(node)
        if tag in VOID:
            return None
        self._stack.append(node)
        return node

    def _label_here(self, attrs: list[tuple[str, str | None]]) -> None:
        """An unwrapped tag's printed label: words where the tag stood (`_Labels`)."""
        label = next((v for k, v in attrs if k.lower() == "data-label" and v), None)
        if label is None:
            return
        if self._stack[-1] is self._root:  # (loose words there are dropped, as its own are)
            self._answer.dropped["attr:data-label"] += 1
        else:
            self._stack[-1].children.append(f"{label} ")
            self._answer.labels_as_text += 1

    def _drop_element(self, tag: str, *, closed: bool) -> None:
        """Tier 2: the element and what it holds go. Content a reader would have had (`LOSSY`)
        leaves a doubt mark where it was."""
        self._answer.dropped[f"tag:{_safe(tag)}"] += 1
        if tag in LOSSY:
            self._mark([], f"content of a {_safe(tag)} mark was not kept")
        if tag not in _VOID_DROPPED and not closed:
            self._drop, self._drop_depth = tag, 1

    def _unwrap(self, tag: str) -> None:
        """Tier 3: no node, its words stay where they are. A block-level tag ends the paragraph
        before it, and at the top of the page (where words belong to no block) holds its words
        in a paragraph of its own."""
        self._answer.unwrapped[_safe(tag)] += 1
        if tag not in _BLOCK_UNWRAPPED:
            return
        reopen = 0  # the depth the paragraph it ended was in: words after it go in a new one
        if self._stack[-1].tag == "p":
            self._stack.pop()
            reopen = len(self._stack)
        made: Node | None = None
        if self._stack[-1] is self._root:
            made = Node("div")
            self._root.children.append(made)
            self._stack.append(made)
        self._wrapped.append((tag, made, reopen))

    def _close_wrapper(self, tag: str) -> None:
        for at in range(len(self._wrapped) - 1, -1, -1):
            if self._wrapped[at][0] == tag:
                _, made, reopen = self._wrapped.pop(at)
                where = [i for i, n in enumerate(self._stack) if n is made]
                if where:
                    self._pop_to(where[0])
                if reopen and len(self._stack) == reopen:
                    again = Node("p")
                    self._stack[-1].children.append(again)
                    self._stack.append(again)
                return

    def _mark(self, words: list[Node | str], other: str) -> None:
        """A doubt the product raises: `words` are what is kept, `other` what it may be instead
        (the reviewer's card shows both). Never the model's own words."""
        self._answer.marked += 1
        node = Node("mark", {"data-alt": other}, ("unsure",), list(words))
        self._stack[-1].children.append(node)

    def _open_script(self, tag: str) -> Node:
        self._answer.unwrapped[tag] += 1
        self._count += 1
        if self._count > MAX_NODES or len(self._stack) > MAX_DEPTH:
            raise AnswerRefused("too_large")
        node = Node(_SCRIPT_PREFIX + tag)
        self._stack[-1].children.append(node)
        self._stack.append(node)
        return node

    def _pop_to(self, depth: int) -> None:
        """Leave every open node above `depth`; an open `sup` / `sub` is settled as it goes."""
        while len(self._stack) > max(depth, 1):
            node = self._stack.pop()
            if node.tag.startswith(_SCRIPT_PREFIX):
                self._settle_script(node, self._stack[-1])

    def _settle_script(self, node: Node, parent: Node) -> None:
        """Raised or lowered text: inline maths where its base is unambiguous, otherwise its
        words kept under a doubt mark (read plainly, 10<sup>5</sup> would be "105")."""
        parent.children[:] = [c for c in parent.children if c is not node]
        words = node.children
        plain = None if any(isinstance(c, Node) for c in words) else "".join(map(str, words))
        if plain is not None and not plain.strip():
            return  # nothing is raised
        mark = SCRIPTS[node.tag[len(_SCRIPT_PREFIX) :]]
        if plain is not None and _SCRIPT_TEXT.fullmatch(plain.strip()):
            body = f"{mark}{{{plain.strip().replace(chr(0x2212), '-')}}}"
            if _join_script(parent, body):
                return
        name = node.tag[len(_SCRIPT_PREFIX) :]
        self._mark(words, f"{'raised' if mark == '^' else 'lowered'} text ({name})")

    # -- the rules ------------------------------------------------------------------------

    def _close_open_for(self, tag: str) -> None:
        """HTML's implied end tags for the few the model leaves out."""
        top = self._stack[-1]
        if (top.tag == "p" and tag in _CLOSES_P) or (top.tag == "li" and tag == "li"):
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
                        self._answer.dropped[f"class:{_safe(word)}"] += 1
                continue
            rule = vocabulary.attributes.get(name)
            if rule is None:
                self._answer.dropped[f"attr:{_safe(name)}"] += 1
                continue
            values, hosts = rule
            if hosts is not None and node.tag not in hosts:
                self._answer.dropped[f"attr:{_safe(name)}"] += 1
            elif (values is not None and value not in values) or (
                name == "data-kind" and value not in KIND_BY_HOST.get(node.tag, frozenset())
            ):
                self._answer.dropped[f"value:{_safe(name)}"] += 1
            else:
                node.attrs[name] = value
        node.classes = tuple(dict.fromkeys(classes))


_STR_LIST = ("reviewer_notes",)
_OBJECT_LISTS = ("logical_pages", "left_out", "unreadable", "too_dense")


class _Labels:
    """Every printed label the build has no field for, put back as words where the page
    prints it (`FLOW_READERS`): on a heading, paragraph, cell, item, note or other holder of
    words its first words, after any note (a `pre`'s first line; beside a `br`, doubt mark,
    blank or checkbox, never inside it); a table's in its caption, or in its figure's
    figcaption when it is in a figure, and a figure's in its figcaption (made when there is
    none); a table group's in the caption when it is the first, else its first row's words;
    a list's in its first item when it is in a list, an item or a figure's facts, else a
    paragraph of its own before it, as for a holder that starts with a table, figure, `pre`,
    list or a block with a label of its own. Counted (`Answer.labels_as_text`). Where the
    build drops the element's words (`_lost`) the label goes with them, counted as a dropped
    `data-label`."""

    def __init__(self, answer: Answer) -> None:
        self._answer = answer
        self._worded: dict[int, bool] = {}  # (by `id`: whether a node holds words)
        self._parent: dict[int, Node] = {}

    def walk(self, node: Node, *, flow: bool, long_list: bool = False) -> None:
        """Children first: a label still on a child after its walk is a field."""
        shift = 0  # what was put in `node.children` so far moves the later children
        for at, child in enumerate(list(node.children)):
            if not isinstance(child, Node):
                continue
            self._parent[id(child)] = node
            inner = flow and (
                node.tag in FLOW_READERS
                or (node.tag in {"ul", "ol"} and child.tag in {"li", "ul", "ol"})
                or (node.tag == "li" and child.tag in {"ul", "ol"})
            )
            in_long = (  # (a figure's long description: its lists' items read their labels)
                node.tag == "div"
                and "long" in node.classes
                and self._parent.get(id(node), node).tag == "figure"
                and child.tag in {"ul", "ol"}
            )
            self.walk(child, flow=inner, long_list=in_long)
            label = child.attrs.get("data-label", "")
            field = (child.tag in {"p", "li"} and inner and "tn" not in child.classes) or (
                child.tag == "li" and node.tag in {"ul", "ol"} and long_list
            )
            if not label or field:
                continue
            del child.attrs["data-label"]
            added = None if _lost(node, child) else self._put(node, at + shift, child, label)
            if added is None:
                self._answer.dropped["attr:data-label"] += 1
                continue
            self._answer.labels_as_text += 1
            shift += added

    def _put(self, parent: Node, at: int, node: Node, label: str) -> int | None:
        """`label` put back for `node` (at `at` in `parent`); how many children it added to
        `parent` (a caption it makes goes last, moving nothing), None when there is nowhere
        the build reads."""
        if node.tag in VOID or node.tag == "mark" or _drawn(node):  # (beside it)
            words: str | Node = f" {label} " if node.tag in VOID else f"{label} "
            if parent.tag == "#root":  # (loose words on the page itself are not read: an
                words = Node("span", children=[f"{label} "])  # inline run with it is)
            parent.children.insert(at + 1 if node.tag in VOID else at, words)
            return 1
        if node.tag == "pre":
            node.children.insert(0, f"{label}\n")
            return 0
        if node.tag in {"figure", "table"} or (
            node.tag in {"thead", "tbody"}
            and parent.tag == "table"
            and next(c for c in parent.children if _group(c)) is node
        ):
            table = parent if node.tag in {"thead", "tbody"} else node
            held = table
            outer = self._parent.get(id(table))
            if table.tag == "table" and outer is not None and outer.tag == "figure":
                # (the build reads the figure's caption for a table in a figure, unless it
                # lifts the table out with a caption of its own: `_Walker._lift_tables`)
                lifted = (
                    outer.attrs.get("data-role") == "table-image" or "data" not in table.classes
                )
                own = any(isinstance(c, Node) and c.tag == "caption" for c in table.children)
                held = table if lifted and own else outer
            kind = "figcaption" if held.tag == "figure" else "caption"
            caption = next(
                (c for c in held.children if isinstance(c, Node) and c.tag == kind), None
            )
            if caption is None:
                caption = Node(kind)
                held.children.append(caption)
            self._put(held, _index(held, caption), caption, label)
            return 0
        if node.tag in {"ul", "ol", "dl"}:
            if parent.tag in {"ul", "ol", "li", "figure"}:  # (its first item's)
                items = {"li"} if node.tag != "dl" else {"dt", "dd"}
                first = next(
                    (c for c in node.children if isinstance(c, Node) and c.tag in items), None
                )
                if first is not None:
                    return None if self._put(node, _index(node, first), first, label) is None else 0
                if parent.tag != "li":  # (a list there with no item: no words are read)
                    return None
            parent.children.insert(at, Node("p", children=[f"{label} "]))
            return 1
        found = next(
            (
                (k, c)
                for k, c in enumerate(node.children)
                if not (isinstance(c, Node) and "tn" in c.classes) and self._has_words(c)
            ),
            None,
        )
        if found is None:  # (only notes, or nothing: the label is its words)
            if node.tag == "tr":  # (a row's words are its cells')
                cell = next(
                    (c for c in node.children if isinstance(c, Node) and c.tag in {"td", "th"}),
                    None,
                )
                return None if cell is None else self._put(node, _index(node, cell), cell, label)
            node.children.append(f"{label} ")
            self._worded[id(node)] = True
            return 0
        k, first = found
        if isinstance(first, Node) and first.tag not in _INLINE_TAGS:
            if first.tag in _OWN_PLACE or first.attrs.get("data-label"):
                node.children.insert(k, Node("p", children=[f"{label} "]))
                return 0
            # (a heading, paragraph, cell or other holder of words: its first words)
            return None if self._put(node, k, first, label) is None else 0
        if node.tag == "tr":
            return None
        node.children.insert(k, f"{label} ")  # (before a doubt mark, blank or checkbox too)
        return 0

    def _has_words(self, child: Node | str) -> bool:
        """Whether `child` holds words the build reads (a blank or checkbox is drawn)."""
        if isinstance(child, str):
            return bool(child.strip())
        known = self._worded.get(id(child))
        if known is None:
            known = _drawn(child) or any(self._has_words(c) for c in child.children)
            self._worded[id(child)] = known
        return known


def _drawn(node: Node) -> bool:
    return node.tag == "span" and bool({"blank", "checkbox"} & set(node.classes))


def _group(child: Node | str) -> bool:
    """Whether `child` of a table is one of its rows or row groups."""
    return isinstance(child, Node) and child.tag in {"thead", "tbody", "tr"}


def _lost(parent: Node, child: Node) -> bool:
    """Whether the build drops `child`'s words where it stands in `parent` (`_Walker`: what a
    figure, list, definition list, table, group and row read; a caption out of its holder)."""
    if child.tag in {"span", "p"} and "tn" in child.classes:
        return False  # (a note is read wherever it is)
    if child.tag == "caption" and parent.tag != "table":
        return True
    if child.tag == "figcaption" and parent.tag != "figure":
        return True
    reads: dict[str, set[str]] = {
        "ul": {"li", "ul", "ol"},
        "ol": {"li", "ul", "ol"},
        "dl": {"dt", "dd"},
        "table": {"caption", "thead", "tbody", "tr"},
        "thead": {"tr"},
        "tbody": {"tr"},
        "tr": {"td", "th"},
        "figure": {"figcaption", "p", "table", "div", "ul"},
    }
    if parent.tag not in reads:
        return False
    if child.tag not in reads[parent.tag]:
        return True
    return parent.tag == "figure" and (
        (child.tag == "div" and "long" not in child.classes)
        or (child.tag == "ul" and "facts" not in child.classes)
    )


def _index(parent: Node, child: Node) -> int:
    """Where `child` is in `parent` (by identity: two nodes may be equal)."""
    return next(k for k, c in enumerate(parent.children) if c is child)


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
            answer.dropped[f"report:{_safe(str(key))}"] += 1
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

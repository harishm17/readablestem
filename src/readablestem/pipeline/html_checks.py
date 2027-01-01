"""Checks on generated HTML.

`static_checks` is pure Python, fast enough to run each time a file is made: a page written as
ours are is read by `_read_plain`, any other by `html.parser`.
It returns one `Check` per rule, passed or not, so a report shows what was checked:

| Check name | Code when it fails | What it catches |
|---|---|---|
| html.lang | missing_lang | no `lang` on `<html>` (screen readers pick the wrong voice) |
| html.title | missing_title | empty or missing `<title>` |
| html.main | main_count | not exactly one `<main>` landmark |
| html.heading_order | heading_skip | a heading more than one level below the previous one |
| html.heading_text | empty_heading | a heading with no text (or img alt) in it |
| html.img_alt | img_missing_alt | `<img>` without an `alt` attribute (`alt=""` is allowed) |
| html.img_alt_content | empty_alt_content | `alt=""` on an `<img>` not marked as decoration |
| html.unique_ids | duplicate_id | an id used twice |
| html.list_structure | list_structure | an `<li>` outside a list, or anything but `<li>` in one |
| html.math_display | math_missing_display | `<math>` with no block/inline display (warning) |
| html.self_contained | external_resource | scripts, links, frames, or any non-data: URL |
| html.wording | banned_wording | a compliance claim (`_BANNED`) in text the tool wrote |
| html.link_text | empty_link | an `<a>` with no text (or img alt) in it |
| html.link_href | unsafe_link | an `<a>` href that is not http, https, mailto or a "#id" here |
| html.lang_tags | invalid_lang | a `lang` value that is not a well-formed BCP 47 tag |
| html.characters | unreadable_character | a character that is not text, or the gap for one |
| html.sentence_holes | sentence_hole | a gap in a sentence of a page kept for unread content |

A link in the text (`<a href>`) loads nothing, so it is not an external resource; the
link rules check it instead. The link and lang rules are the text work's
(docs/output.md "Links and cross-references", "Language").

The wording rule only reads text inside
elements carrying `assemble.AUTHORED_CLASS` (the notes and the about section). Course
text is the instructor's, not a claim by this tool: mechanics uses "compliance" for the
flexibility of a beam. Two things inside those elements are not the tool's words either, so
they are left out: an address (the instructor's contact line, "compliance@example.edu") and a
transcriber's note, which says what stands on the page (`inline_text.NOTE_CLASS`).

The sentence-hole rule is only in documents with a page kept as a picture for unread
content whose text is written too (`assemble.UNREAD_PARTS_CLASS` opens that text). Between
that note and the picture, a sentence with punctuation straight after a space ("the law is
.", "Acceleration, , is") or an article before a hyphen ("the -direction") is where
something drawn on the page (an equation drawn with lines) was read into nothing (F-451).
Maths, pictures and the tool's own words inside the text count as something there.

The character rule (`output_chars`) fails on a private-use character, U+FFFD, a
noncharacter or a control other than tab and line end, anywhere in the file, and on the
marked gap the student page writes in place of one: each is a place a screen reader says
nothing or "question mark".

The empty-alt rule allows `alt=""` only inside an element with `assemble.DECORATIVE_CLASS`,
which the renderer writes only for decoration with evidence (`pipeline.decoration`,
WS6.4): any other picture with empty alt text is content screen readers skip.

Documents with a `<table>` get five more rules (`_table_rules`, docs/tables.md), so a
document without one gets exactly the rules above:

| Check name | Code when it fails | What it catches |
|---|---|---|
| html.table_headers | table_no_headers | a data table without a single `<th>` |
| html.table_header_scope | th_without_scope | a `<th>` with no `scope` (see below) |
| html.table_header_text | empty_th | a `<th>` with no text outside maths (or img alt, aria-label) |
| html.table_caption | table_caption_missing | a caption left in the text (warning, below) |
| html.table_layout | layout_table | a table with `role="presentation"` or `"none"` |

A `<th>` without `scope` passes when it has an id and its table uses `headers` (the
serialiser's irregular tables). The caption rule fails for a data table without
`<caption>` right beside a "Table N ..." paragraph (layout's caption pattern, so "Table 2
shows that ..." is not one). The output never uses a table for layout, so the last rule
only fails on HTML made some other way.

`axe_checks` runs the vendored axe-core (vendor/README.md) in headless Chromium when the
`browser` dependency group and its browser are installed, and returns one skipped
warning otherwise. Results carry rule ids and impact only, never page content.
"""

from __future__ import annotations

import logging
import re
import string
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass, field
from functools import cache
from html import parser, unescape
from html.parser import HTMLParser
from importlib import resources
from itertools import pairwise
from typing import Any, Literal

from readablestem.core.captions import TABLE_CAPTION
from readablestem.core.types import Check, is_safe_href
from readablestem.pipeline import output_chars, page_type
from readablestem.pipeline.assemble import AUTHORED_CLASS, DECORATIVE_CLASS, UNREAD_PARTS_CLASS
from readablestem.pipeline.inline_text import NOTE_CLASS
from readablestem.pipeline.language import is_language_tag

log = logging.getLogger(__name__)

Severity = Literal["error", "warning"]

VOID_ELEMENTS = frozenset(
    {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "source",
     "track", "wbr"}
)  # fmt: skip
# Elements that load or run something; none belongs in a self-contained output file.
EXTERNAL_ELEMENTS = frozenset({"script", "link", "iframe", "frame", "object", "embed", "base"})
URL_ATTRIBUTES = frozenset({"src", "href", "srcset", "poster", "data", "action", "formaction"})
_HEADING = re.compile(r"h([1-6])")
LISTS = frozenset({"ul", "ol", "menu"})
LIST_CHILDREN = frozenset({"li", "script", "template"})
_BANNED = re.compile(r"\bcomplian(?:t|ce)\b", re.IGNORECASE)
_ADDRESS = re.compile(r"(?<!\S)\S*(?:@|://)\S*")  # of a person or an office: no word of the tool's
_CSS_EXTERNAL = re.compile(r"@import|url\(\s*['\"]?(?!data:)", re.IGNORECASE)
# A gap in a sentence: punctuation straight after a space, or an article before a hyphen.
_HOLE = re.compile(r"(?:^|(?<=\s))[.,;:](?=\s|$)|\b(?:a|an|the)\s+-[^\W\d_]", re.IGNORECASE)
# Blocks of text the sentence-hole rule reads one by one.
_TEXT_BLOCKS = frozenset(
    {"p", "li", "dt", "dd", "td", "th", "figcaption", "h1", "h2", "h3", "h4", "h5", "h6"}
)
_SOMETHING = "\ufffc"  # stands for maths, a picture or the tool's words inside a sentence


def has_hole(text: str) -> bool:
    """Whether a block of text has a gap in a sentence. Maths, a picture or the tool's own
    words inside it stand as U+FFFC, so the words on either side of one are not a gap."""
    return bool(_HOLE.search(" ".join(text.split())))


AXE_VERSION = "4.14.0"
AXE_SHA256 = "20c09fe157a8a34a30e241aaa1fcdade657734f08ab379ecfbeb7d45cc46e878"
AXE_TAGS = ("wcag2a", "wcag2aa", "wcag21aa", "wcag22aa")
AXE_ERROR_IMPACTS = frozenset({"serious", "critical"})
AXE_SKIPPED = Check(name="axe", passed=True, severity="warning", code="skipped")
_AXE_RULE_ID = re.compile(r"[a-z0-9-]{1,64}")
# Only rule ids, impact and node counts leave the page: never node HTML or selectors.
_AXE_RUN = """async (tags) => {
  const results = await axe.run(document, {
    runOnly: { type: "tag", values: tags },
    resultTypes: ["violations"],
  });
  return results.violations.map((v) => ({ id: v.id, impact: v.impact, nodes: v.nodes.length }));
}"""


# --------------------------------------------------------------------------- static


class _Collector(HTMLParser):
    """One pass over the document, gathering what the static rules need."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.lang: str | None = None
        self.title: list[str] = []
        self.mains = 0
        self.headings: list[tuple[int, str]] = []
        self.imgs_without_alt = 0
        self.content_imgs_empty_alt = 0  # alt="" outside decoration
        self.ids: Counter[str] = Counter()
        self.maths_without_display = 0
        self.external = 0
        self.authored_text: list[str] = []
        self.list_errors = 0  # <li> outside a list, or other content directly in one
        # (tag, inside authored text, inside decoration, inside a transcriber's note)
        self._stack: list[tuple[str, bool, bool, bool]] = []
        self._heading: tuple[int, list[str]] | None = None
        self._in_title = False
        self._in_style = False
        # The text work's rules: each <a> as (href, its text), every lang value.
        self.links: list[tuple[str | None, str]] = []
        self.langs: list[str] = []
        self._link: tuple[str | None, list[str]] | None = None
        # The sentence-hole rule: notes opening the text of a page kept as a picture for
        # unread content, and that text, block by block, until the picture.
        self.unread_notes = 0
        self.unread_text: list[list[str]] = []
        self._unread = False
        self._maths = 0

    # ----- parser callbacks

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self._start(tag, dict(attrs), void=tag in VOID_ELEMENTS)

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self._start(tag, dict(attrs), void=True)
        self.handle_endtag(tag)

    def handle_endtag(self, tag: str) -> None:
        if tag == "title":
            self._in_title = False
        elif tag == "style":
            self._in_style = False
        elif self._heading is not None and tag == f"h{self._heading[0]}":
            level, parts = self._heading
            self.headings.append((level, "".join(parts)))
            self._heading = None
        elif tag == "a" and self._link is not None:
            self.links.append((self._link[0], "".join(self._link[1])))
            self._link = None
        if tag == "math" and self._maths:
            self._maths -= 1
        if self._stack and self._stack[-1][0] == tag:
            self._stack.pop()
            return
        names = [name for name, *_ in self._stack]
        if tag in names:  # pop to the matching start tag (closes anything left open)
            del self._stack[len(names) - 1 - names[::-1].index(tag) :]

    def handle_data(self, data: str) -> None:
        if self._in_title:
            self.title.append(data)
        if self._in_style and _CSS_EXTERNAL.search(data):
            self.external += 1
        if self._heading is not None:
            self._heading[1].append(data)
        if self._link is not None:
            self._link[1].append(data)
        if self._stack and self._stack[-1][1]:
            if not self._stack[-1][3]:
                self.authored_text.append(data)
        elif self._unread and self.unread_text and not self._maths:
            self.unread_text[-1].append(data)
        if self._stack and self._stack[-1][0] in LISTS and data.strip():
            self.list_errors += 1  # text directly inside <ul>/<ol>

    # ----- helpers

    def _start(self, tag: str, attrs: dict[str, str | None], *, void: bool) -> None:
        parent = self._stack[-1][0] if self._stack else None
        if (tag == "li" and parent not in LISTS) or (parent in LISTS and tag not in LIST_CHILDREN):
            self.list_errors += 1
        if tag == "html":
            self.lang = attrs.get("lang")
        elif tag == "title":
            self._in_title = True
        elif tag == "style":
            self._in_style = True
        elif tag == "img":
            self._img(attrs)
        elif tag == "math" and attrs.get("display") not in ("block", "inline"):
            self.maths_without_display += 1
        if tag == "main" or attrs.get("role") == "main":
            self.mains += 1
        if (match := _HEADING.fullmatch(tag)) and self._heading is None:
            self._heading = (int(match.group(1)), [])
        if element_id := (attrs.get("id") or "").strip():
            self.ids[element_id] += 1
        if tag == "a" and self._link is None:
            self._link = (attrs.get("href"), [])
        if (lang := attrs.get("lang")) is not None:
            self.langs.append(lang)
        self._external(tag, attrs)
        classes = (attrs.get("class") or "").split()
        self._unread_text(tag, attrs, classes)
        if tag == "math" and not void:
            self._maths += 1
        if not void:
            _, authored, decorative, note = self._stack[-1] if self._stack else ("", *[False] * 3)
            authored = authored or AUTHORED_CLASS in classes
            decorative = decorative or DECORATIVE_CLASS in classes
            note = note or NOTE_CLASS in classes
            self._stack.append((tag, authored, decorative, note))

    def _unread_text(self, tag: str, attrs: dict[str, str | None], classes: Sequence[str]) -> None:
        if UNREAD_PARTS_CLASS in classes:
            self.unread_notes += 1
            self._unread = True
            return
        if not self._unread:
            return
        if attrs.get("data-reason") in _PICTURE_AFTER_TEXT:  # the page's text is over
            self._unread = False
        elif tag in _TEXT_BLOCKS:
            self.unread_text.append([])
        elif (tag in ("math", "img") or AUTHORED_CLASS in classes) and self.unread_text:
            self.unread_text[-1].append(_SOMETHING)

    def _img(self, attrs: dict[str, str | None]) -> None:
        alt = attrs.get("alt")
        if alt is None:
            self.imgs_without_alt += 1
        elif not alt.strip() and not (self._stack and self._stack[-1][2]):
            self.content_imgs_empty_alt += 1
        elif self._heading is not None:
            self._heading[1].append(alt)
        if alt is not None and self._link is not None:
            self._link[1].append(alt)

    def _external(self, tag: str, attrs: dict[str, str | None]) -> None:
        if tag in EXTERNAL_ELEMENTS:
            self.external += 1
            return
        # A link's href loads nothing (the link rules check it); any other URL does.
        navigation = {"href"} if tag == "a" else set()
        for name in (URL_ATTRIBUTES & attrs.keys()) - navigation:
            value = (attrs[name] or "").strip().lower()
            if value and not value.startswith(("data:", "#")):
                self.external += 1
        if _CSS_EXTERNAL.search(attrs.get("style") or ""):
            self.external += 1


def _check(name: str, passed: bool, code: str, severity: Severity = "error") -> Check:
    if passed:
        return Check(name=name, passed=True, severity=severity)
    return Check(name=name, passed=False, severity=severity, code=code)


def _skips_a_level(levels: list[int]) -> bool:
    """True if any heading is more than one level below the heading before it."""
    return any(b > a + 1 for a, b in pairwise(levels))


# An embedded picture, as the page's `<img>`s are written, up to its data.
_PICTURE = re.compile(r'<img src="data:image/[a-z]+;base64,')
_BASE64 = (string.ascii_letters + string.digits + "+/=").encode("ascii")


def _without_pictures(html: str) -> str:
    """The page without the data of its pictures: most of many pages, and nothing a rule reads.
    Only base64 letters between their data URL's comma and its closing quote are left out, so
    whatever a document puts there, no character that is not text goes unseen. One picture is
    one step: a search holds the interpreter's lock until it ends, and one over a page of 29 MB
    kept every other request waiting for seconds."""
    parts, at = [], 0
    while (picture := _PICTURE.search(html, at)) is not None:
        start, end = picture.end(), html.find('"', picture.end())
        if end == -1:
            break
        data = html[start:end]
        parts.append(html[at:start])
        only_base64 = data.isascii() and not data.encode("ascii").translate(None, _BASE64)
        at = end if only_base64 else start
    return "".join([*parts, html[at:]])


# Text, then a tag as the page's own code writes one: small letters, one space before each
# attribute, every value in double quotes. A title or a stylesheet comes whole, as its content is
# no markup. It matches wherever it is tried: with no tag it is at the end of the page, or at
# markup written some other way.
_MARKUP = re.compile(
    r"([^<]*+)(?:<(?:"
    r"(title|style)>((?:[^<]++|<(?!/))*+)</\2>"
    r'|(/?)([a-z][a-z0-9]*+)((?: [a-z][a-z0-9:-]*+(?:="[^"]*+")?+)*+)(/?)>'
    r")?+)?+"
)
_ATTRIBUTE = re.compile(r' ([a-z][a-z0-9:-]*+)(="([^"]*+)")?+')
# How `HTMLParser` reads the references in a value: from Python 3.13 on not as in a text.
_unescape_value = getattr(parser, "_unescape_attrvalue", unescape)
_DOCTYPE = "<!doctype html>"
# What `HTMLParser` does not read as the elements around it.
_RAW_TEXT = frozenset(
    {*HTMLParser.CDATA_CONTENT_ELEMENTS, "textarea", "title", "plaintext", "noscript"}
)


def _read_plain(html: str, readers: Sequence[HTMLParser]) -> bool:
    """Call `readers` as `HTMLParser` would for `html`, in a third of its time. False, with some
    calls made, when anything in the page is not written as `_MARKUP` says."""
    starts = [r.handle_starttag for r in readers]
    ends = [r.handle_endtag for r in readers]
    texts = [r.handle_data for r in readers]
    for found in _MARKUP.finditer(html, len(_DOCTYPE) if html.startswith(_DOCTYPE) else 0):
        text, raw, inside, closing, tag, written, void = found.groups()
        if text:
            if "&" in text:
                text = unescape(text)
            for handle in texts:
                handle(text)
        if raw:
            if raw == "title":
                inside = unescape(inside)
            for reader in readers:
                reader.handle_starttag(raw, [])
                if inside:
                    reader.handle_data(inside)
                reader.handle_endtag(raw)
        elif tag is None:
            return found.end() == found.end(1)  # the end of the page, or a "<" of no plain tag
        elif closing:
            if written or void:
                return False
            for handle in ends:
                handle(tag)
        else:
            attrs = [
                (name, _unescape_value(value) if given else None)
                for name, given, value in (_ATTRIBUTE.findall(written) if written else ())
            ]
            if void:
                for reader in readers:
                    reader.handle_startendtag(tag, attrs)
            elif tag in _RAW_TEXT:
                return False
            else:
                for handle in starts:
                    handle(tag, attrs)
    return False


def _read(html: str) -> tuple[_Collector, _Tables]:
    """What the rules need of the page, read once for both. A page that is not written as ours
    are (`_read_plain`) is read by `HTMLParser`, from its start."""
    doc, tables = _Collector(), _Tables()
    if not _read_plain(html, (doc, tables) if "<table" in html else (doc,)):
        doc, tables = _Collector(), _Tables()
        for reader in (doc, tables):
            reader.feed(html)
            reader.close()
    return doc, tables


def static_checks(html: str) -> list[Check]:
    """One Check per rule (see the module docstring). Content-free: codes only."""
    html = _without_pictures(html)
    doc, tables = _read(html)
    authored = _ADDRESS.sub(" ", " ".join(doc.authored_text))
    return [
        _check("html.lang", bool((doc.lang or "").strip()), "missing_lang"),
        _check("html.title", bool("".join(doc.title).strip()), "missing_title"),
        _check("html.main", doc.mains == 1, "main_count"),
        _check(
            "html.heading_order",
            not _skips_a_level([level for level, _ in doc.headings]),
            "heading_skip",
        ),
        _check("html.heading_text", all(text.strip() for _, text in doc.headings), "empty_heading"),
        _check("html.img_alt", doc.imgs_without_alt == 0, "img_missing_alt"),
        _check("html.img_alt_content", doc.content_imgs_empty_alt == 0, "empty_alt_content"),
        _check("html.unique_ids", all(n == 1 for n in doc.ids.values()), "duplicate_id"),
        _check("html.list_structure", doc.list_errors == 0, "list_structure"),
        _check(
            "html.math_display",
            doc.maths_without_display == 0,
            "math_missing_display",
            severity="warning",
        ),
        _check("html.self_contained", doc.external == 0, "external_resource"),
        _check("html.wording", not _BANNED.search(authored), "banned_wording"),
        _check(
            "html.characters",
            not output_chars.count(html) and output_chars.UNREADABLE not in html,
            "unreadable_character",
        ),
        *_text_checks(doc),
        *_unread_page_rules(doc),
        # Only for documents with a <table>, so they come last.
        *_table_rules(tables),
    ]


# --------------------------------------------------------------------------- tables

PRESENTATIONAL_ROLES = frozenset({"presentation", "none"})
# Blocks that can sit between a paragraph and a table (wrapper <div>s do not count: a
# rebuilt table sits in one).
_TABLE_NEIGHBOUR_BLOCKS = frozenset(
    {"h1", "h2", "h3", "h4", "h5", "h6", "ul", "ol", "dl", "figure", "pre", "blockquote",
     "hr", "img", "math", "aside", "section"}
)  # fmt: skip


@dataclass
class _HeaderCell:
    scope: bool
    has_id: bool
    text: list[str] = field(default_factory=list)


@dataclass
class _TableFacts:
    presentational: bool
    caption: bool = False
    uses_headers: bool = False  # a cell lists its headers (`headers`/`id` instead of scope)
    headers: list[_HeaderCell] = field(default_factory=list)


class _Tables(HTMLParser):
    """One pass gathering what the table rules need: each table's header cells and
    caption, and the order of paragraphs, tables and other blocks outside tables."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.tables: list[_TableFacts] = []
        # ("p", text), ("table", index into `tables`) or ("block", ""), in document order.
        self.blocks: list[tuple[str, str | int]] = []
        self._open: list[int] = []  # tables being read (nested ones too)
        self._header: _HeaderCell | None = None
        self._math = 0  # depth of <math> inside the header cell being read
        self._paragraph: list[str] | None = None

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        values = dict(attrs)
        if tag == "table":
            role = (values.get("role") or "").strip().lower()
            self.tables.append(_TableFacts(presentational=role in PRESENTATIONAL_ROLES))
            if not self._open:
                self._end_paragraph()
                self.blocks.append(("table", len(self.tables) - 1))
            self._open.append(len(self.tables) - 1)
        elif self._open:
            self._in_table(tag, values)
        elif tag == "p":
            self._end_paragraph()
            self._paragraph = []
        elif tag in _TABLE_NEIGHBOUR_BLOCKS and self._paragraph is None:
            self.blocks.append(("block", ""))

    def _in_table(self, tag: str, values: dict[str, str | None]) -> None:
        table = self.tables[self._open[-1]]
        if tag == "caption":
            table.caption = True
        if tag in ("td", "th") and (values.get("headers") or "").strip():
            table.uses_headers = True
        if tag == "th":
            self._header = _HeaderCell(
                scope=bool((values.get("scope") or "").strip()),
                has_id=bool((values.get("id") or "").strip()),
            )
            self._header.text.append(values.get("aria-label") or "")
            table.headers.append(self._header)
        elif tag == "img" and self._header is not None:
            self._header.text.append(values.get("alt") or "")
        elif tag == "math" and self._header is not None:
            self._math += 1  # Chromium names a header from its text, never from MathML

    def handle_endtag(self, tag: str) -> None:
        if tag == "table" and self._open:
            self._open.pop()
            self._header = None
        elif tag == "th":
            self._header = None
            self._math = 0
        elif tag == "math" and self._math:
            self._math -= 1
        elif tag == "p":
            self._end_paragraph()

    def handle_data(self, data: str) -> None:
        if self._header is not None and not self._math:
            self._header.text.append(data)
        if self._paragraph is not None and not self._open:
            self._paragraph.append(data)

    def _end_paragraph(self) -> None:
        if self._paragraph is not None:
            self.blocks.append(("p", " ".join("".join(self._paragraph).split())))
            self._paragraph = None

    def caption_left_in_text(self, index: int) -> bool:
        """Is a "Table N ..." paragraph right before or after table `index`?"""
        at = self.blocks.index(("table", index))
        beside = [self.blocks[i] for i in (at - 1, at + 1) if 0 <= i < len(self.blocks)]
        return any(
            kind == "p" and isinstance(text, str) and bool(TABLE_CAPTION.match(text))
            for kind, text in beside
        )


def _table_rules(doc: _Tables) -> list[Check]:
    """The table rules (see the module docstring); none for a document without tables."""
    if not doc.tables:
        return []
    data = [(i, t) for i, t in enumerate(doc.tables) if not t.presentational]
    top_level = {index for kind, index in doc.blocks if kind == "table"}
    return [
        _check("html.table_headers", all(t.headers for _, t in data), "table_no_headers"),
        _check(
            "html.table_header_scope",
            all(h.scope or (t.uses_headers and h.has_id) for _, t in data for h in t.headers),
            "th_without_scope",
        ),
        _check(
            "html.table_header_text",
            all("".join(h.text).strip() for t in doc.tables for h in t.headers),
            "empty_th",
        ),
        _check(
            "html.table_caption",
            not any(
                not t.caption and i in top_level and doc.caption_left_in_text(i) for i, t in data
            ),
            "table_caption_missing",
            severity="warning",
        ),
        _check("html.table_layout", not any(t.presentational for t in doc.tables), "layout_table"),
    ]


def _safe_link(href: str | None, ids: Counter[str]) -> bool:
    """A web or email address, or "#id" of an element in this file."""
    href = (href or "").strip()
    if href.startswith("#"):
        return ids[href[1:]] > 0
    return is_safe_href(href)


def _text_checks(doc: _Collector) -> list[Check]:
    """The text work's rules: links and lang values."""
    return [
        _check("html.link_text", all(text.strip() for _, text in doc.links), "empty_link"),
        _check("html.link_href", all(_safe_link(h, doc.ids) for h, _ in doc.links), "unsafe_link"),
        _check(
            "html.lang_tags",
            all(is_language_tag(value.strip()) for value in doc.langs if value.strip()),
            "invalid_lang",
        ),
    ]


# The reasons of a page's picture that stands after the text the note opens (`assemble.lead`).
_PICTURE_AFTER_TEXT = page_type.UNREAD_BY_READER | {page_type.UNREAD_PAGE}


def _unread_page_rules(doc: _Collector) -> list[Check]:
    """The sentence-hole rule, only in documents with a page kept as a picture for unread
    content whose text is written too (module docstring)."""
    if not doc.unread_notes:
        return []
    holes = any(has_hole("".join(block)) for block in doc.unread_text)
    return [_check("html.sentence_holes", not holes, "sentence_hole")]


# --------------------------------------------------------------------------- axe-core


@cache
def axe_source() -> str:
    """The vendored axe.min.js (see vendor/README.md for version and checksum)."""
    path = resources.files("readablestem.pipeline").joinpath("vendor", "axe.min.js")
    return path.read_text(encoding="utf-8")


def violations_to_checks(violations: list[dict[str, Any]]) -> list[Check]:
    """axe violations -> Checks. serious/critical are errors, the rest warnings."""
    checks = []
    for violation in violations:
        rule = str(violation.get("id", ""))
        if not _AXE_RULE_ID.fullmatch(rule):
            rule = "unknown"
        severity: Severity = "error" if violation.get("impact") in AXE_ERROR_IMPACTS else "warning"
        checks.append(Check(name=f"axe.{rule}", passed=False, severity=severity, code=rule))
    return checks or [Check(name="axe", passed=True)]


def axe_checks(html: str, *, color_scheme: Literal["light", "dark"] = "light") -> list[Check]:
    """Run axe-core (WCAG 2.0 A/AA and 2.1 AA rules) on `html` in headless Chromium, with
    the browser asking for light or dark colours (`color_scheme`, T3-14).

    The page runs offline: the document cannot load anything even if it tried. Returns
    `AXE_SKIPPED` when Playwright or its Chromium is not installed, and a single
    `axe_error` warning if axe itself fails, so a missing browser never fails a
    conversion.
    """
    try:
        from playwright.sync_api import Error as PlaywrightError
        from playwright.sync_api import sync_playwright
    except ImportError:
        return [AXE_SKIPPED]
    try:
        with sync_playwright() as playwright:
            try:
                browser = playwright.chromium.launch()
            except PlaywrightError:  # browser not installed (or cannot start here)
                return [AXE_SKIPPED]
            try:
                context = browser.new_context(offline=True, color_scheme=color_scheme)
                page = context.new_page()
                page.set_content(html, wait_until="load")
                page.add_script_tag(content=axe_source())
                violations = page.evaluate(_AXE_RUN, list(AXE_TAGS))
            finally:
                browser.close()
    except Exception as exc:  # a broken browser setup must never fail a conversion
        log.warning("axe_checks failed: %s", type(exc).__name__)
        return [Check(name="axe", passed=False, severity="warning", code="axe_error")]
    return violations_to_checks(violations)
